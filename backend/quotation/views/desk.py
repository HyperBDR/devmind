from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.access import get_effective_feature_keys
from invoice.models import InvoiceAccessGrant, InvoiceAccessRole
from invoice.permissions import (
    _is_automatic_invoice_manager,
    get_invoice_access_role,
)
from quotation.audit import record_audit_event
from quotation.models import (
    ApprovalTrigger,
    AuditEvent,
    DeskPolicy,
    QuotationMembership,
    QuotationMembershipRole,
)
from quotation.permissions import desk_role
from quotation.services import authorization
from quotation.views.memberships import (
    _has_managed_platform_access,
    _require_admin,
)


class Rule(serializers.Serializer):
    revision = serializers.IntegerField(required=False)
    authorization = authorization.MemberRule(required=False)
    quote = serializers.ChoiceField(
        choices=["", *QuotationMembershipRole.values]
    )
    invoice = serializers.ChoiceField(choices=["", *InvoiceAccessRole.values])
    quote_all = serializers.BooleanField(allow_null=True)
    invoice_all = serializers.BooleanField(allow_null=True)
    credit_enabled = serializers.BooleanField()
    mode = serializers.ChoiceField(
        choices=["default", "always", "conditional", "exempt"], required=False
    )
    trigger_mode = serializers.ChoiceField(
        choices=ApprovalTrigger.values, required=False
    )
    limits = serializers.DictField(
        child=serializers.DecimalField(max_digits=18, decimal_places=2),
        required=False,
    )
    discount = serializers.DecimalField(
        max_digits=5, decimal_places=2, required=False
    )

    def validate(self, data):
        if "authorization" in data and (
            "revision" not in data
            or "mode" in data
            or data["quote"] not in ("quotation_user", "quotation_admin")
        ):
            raise serializers.ValidationError("Invalid member authorization.")
        if "mode" not in data:
            if {"limits", "discount", "trigger_mode"} & data.keys():
                raise serializers.ValidationError("Use an authorization plan.")
            return data
        data.setdefault("limits", {})
        data.setdefault("discount", 0)
        normalized = {k.upper(): v for k, v in data["limits"].items()}
        if len(normalized) != len(data["limits"]):
            raise serializers.ValidationError("Duplicate currency")
        data["limits"] = normalized
        if data["quote"] not in ("quotation_user", "quotation_admin"):
            data["mode"] = "default"
        if data["mode"] != "conditional":
            data.update(limits={}, discount=0)
        if data["mode"] == "conditional" and (
            not data["limits"]
            or not 0 <= data["discount"] <= 100
            or any(
                k not in {"CNY", "USD", "EUR", "MYR", "HKD"} or v <= 0
                for k, v in data["limits"].items()
            )
        ):
            raise serializers.ValidationError("Invalid approval thresholds.")
        data["limits"] = {k: str(v) for k, v in data["limits"].items()}
        return data


def member(user):
    policy = getattr(user, "deskpolicy", None) or DeskPolicy()
    eligible = "quotation_management" in get_effective_feature_keys(user)
    quote = desk_role(user) if eligible else None
    invoice = get_invoice_access_role(user)
    return dict(
        id=user.pk,
        name=user.get_full_name() or user.username,
        email=user.email,
        eligible=eligible,
        automatic=_is_automatic_invoice_manager(user),
        quote=quote or "",
        invoice=invoice or "",
        quote_all=True if quote == "quotation_admin" else policy.quote_all,
        invoice_all=True if invoice == "invoice_admin" else policy.invoice_all,
        credit_enabled=policy.credit_enabled,
        mode=policy.mode,
        trigger_mode=policy.trigger_mode,
        limits=policy.limits,
        discount=str(policy.discount),
    )


class DeskMembers(APIView):
    def get(self, request, user_id=None):
        _require_admin(request.user)
        users = (
            User.objects.filter(
                is_staff=False, is_superuser=False, is_active=True
            )
            .select_related("deskpolicy")
            .order_by("username")
        )
        return Response(
            [member(u) for u in users if _has_managed_platform_access(u)]
        )

    @transaction.atomic
    def put(self, request, user_id=None):
        _require_admin(request.user)
        config = authorization.lock_config()
        user = (
            User.objects.select_for_update()
            .filter(
                pk=user_id, is_staff=False, is_superuser=False, is_active=True
            )
            .first()
        )
        if (
            not user
            or user == request.user
            or not _has_managed_platform_access(user)
        ):
            raise PermissionDenied()
        serializer = Rule(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data.copy()
        if data.pop("revision", config.revision) != config.revision:
            raise serializers.ValidationError("Refresh member permissions.")
        selection = data.pop("authorization", None)
        before = member(user)
        quote = data.pop("quote")
        invoice = data.pop("invoice")
        if quote and not before["eligible"]:
            raise serializers.ValidationError("Grant platform access first.")
        if before["automatic"] and invoice != before["invoice"]:
            raise PermissionDenied()
        if (
            quote != before["quote"]
            or not QuotationMembership.objects.filter(
                user=user, is_active=True
            ).exists()
        ):
            QuotationMembership.objects.filter(
                user=user, is_active=True
            ).update(is_active=False)
            if quote:
                QuotationMembership.objects.create(
                    user=user, role=quote, assigned_by=request.user
                )
            elif (
                before["quote"]
                and not QuotationMembership.objects.filter(user=user).exists()
            ):
                QuotationMembership.objects.create(
                    user=user,
                    role=before["quote"],
                    is_active=False,
                    assigned_by=request.user,
                )
        if invoice != before["invoice"]:
            from invoice.permissions import _active_grant

            old_grant = _active_grant(user)
            expiry = old_grant.expires_at if old_grant else None
            InvoiceAccessGrant.objects.filter(
                user=user, is_active=True
            ).update(is_active=False, revoked_at=timezone.now())
            if invoice:
                InvoiceAccessGrant.objects.create(
                    user=user,
                    role=invoice,
                    granted_by=request.user,
                    expires_at=expiry,
                )
        if "mode" in data:
            state = authorization.context()
            if (
                user.pk in state["personal"]
                or any(
                    user.pk in g["user_ids"] for g in state["groups"].values()
                )
                or state["default_plan"] is not None
            ):
                raise serializers.ValidationError(
                    "Manage approval rules through authorization plans."
                )
        if selection:
            state = authorization.context()
            before["authorization"] = authorization.effective(user.pk, state)
            data.update(
                authorization.apply_member_rule(user, selection, state)
            )
        DeskPolicy.objects.update_or_create(user=user, defaults=data)
        config.revision += 1
        config.save(update_fields=["revision"])
        user.refresh_from_db()
        after = member(user)
        if selection:
            after["authorization"] = authorization.for_actor(user)
        record_audit_event(
            request=request,
            module="permissions",
            action="update_role",
            result=AuditEvent.RESULT_SUCCEEDED,
            target_type="desk_policy",
            target_id=str(user.id),
            target_label=after["name"],
            summary="Updated workspace permissions and approval rules.",
            before_summary=before,
            after_summary=after,
        )
        return Response(after)


class DeskAuthorizations(APIView):
    """Manage reusable quote rules after an explicit impact preview."""

    def get(self, request):
        _require_admin(request.user)
        data = authorization.context()
        users = User.objects.filter(
            is_active=True, is_staff=False, is_superuser=False
        ).values_list("pk", flat=True)
        return Response(authorization.presentation(data, users))

    @transaction.atomic
    def post(self, request):
        _require_admin(request.user)
        operation = request.data.get("operation")
        payload = request.data.get("payload")
        confirm = request.data.get("confirm")
        if confirm is not None and not isinstance(confirm, str):
            raise serializers.ValidationError("Invalid confirmation.")
        result = authorization.change(
            request.user, operation, payload, confirm
        )
        if result.get("applied"):
            record_audit_event(
                request=request,
                module="permissions",
                action="update_role",
                result=AuditEvent.RESULT_SUCCEEDED,
                target_type="quote_plan",
                target_label=str(operation),
                target_id=str((payload or {}).get("plan_id") or ""),
                summary="Updated quote authorization.",
                after_summary=dict(
                    operation=operation,
                    change=payload,
                    impact=result["impact"],
                ),
            )
        return Response(result)
