"""Quote approval settings and scoped operator actions."""

from django.conf import settings
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from quotation.access import get_accessible_quotation
from quotation.audit import record_audit_event
from quotation.models import (
    AuditEvent,
    QuotationMembershipRole,
    QuoteApproval,
    StorageAuthMode,
    StorageConnection,
    StorageConnectionStatus,
)
from quotation.permissions import DeskAccess, desk_role
from quotation.services.approval_events import receive_event
from quotation.services.approval_form import FormError
from quotation.services.approval_gate import (
    ApprovalBlocked,
    current_version,
    require_writer,
)
from quotation.services.approval_settings import (
    config_for_desk,
    disable_mapping,
    inspect_mapping,
    preview_mapping,
    save_mapping,
    subscribe_events,
    sync_active,
)
from quotation.services.approvals import (
    approval_details,
    queue_check,
    request_retry,
    save_submission_note,
    withdraw,
)
from quotation.services.feishu_approval import ApprovalRemoteError


class SelectionSerializer(serializers.Serializer):
    path = serializers.CharField(max_length=660)
    business_key = serializers.CharField(max_length=40, allow_blank=True)


class SettingsActionSerializer(serializers.Serializer):
    action = serializers.ChoiceField(
        choices=[
            "discover",
            "preview",
            "draft",
            "activate",
            "disable",
            "sync",
            "subscribe",
        ]
    )
    connection_id = serializers.UUIDField(required=False)
    approval_code = serializers.RegexField(
        r"\A[A-Za-z0-9_-]{1,64}\Z", required=False
    )
    fingerprint = serializers.RegexField(r"\A[a-f0-9]{64}\Z", required=False)
    revision = serializers.IntegerField(min_value=0, required=False)
    currency = serializers.ChoiceField(
        settings.QUOTATION_ALLOWED_CURRENCIES, required=False
    )
    selections = SelectionSerializer(required=False, many=True, max_length=500)

    def validate(self, attrs):
        action = attrs["action"]
        if (
            action in {"preview", "draft", "activate", "discover"}
            and not {
                "connection_id",
                "approval_code",
            }
            <= attrs.keys()
        ):
            raise serializers.ValidationError(
                "Select an app and approval code."
            )
        if (
            action in {"preview", "draft", "activate", "disable"}
            and "revision" not in attrs
        ):
            raise serializers.ValidationError(
                "Reload the current configuration."
            )
        if (
            action in {"preview", "draft", "activate"}
            and "fingerprint" not in attrs
        ):
            raise serializers.ValidationError(
                "Fetch the current definition first."
            )
        rows = attrs.get("selections")
        if rows is not None:
            selections = {row["path"]: row["business_key"] for row in rows}
            if len(selections) != len(rows):
                raise serializers.ValidationError(
                    "A field can only be mapped once."
                )
            attrs["selections"] = selections
        return attrs


def _admin(user):
    return desk_role(user) == QuotationMembershipRole.ADMIN


def _connections():
    return (
        StorageConnection.objects.filter(
            provider="feishu",
            auth_mode=StorageAuthMode.TENANT_APP,
            status=StorageConnectionStatus.ACTIVE,
        )
        .exclude(app_id="")
        .exclude(external_tenant_id="")
        .exclude(app_secret="")
    )


def _inspection_only():
    return getattr(settings, "QUOTATION_APPROVAL_INSPECTION_ONLY", False)


def _config_data(config):
    active = config.active
    return {
        "inspection_only": _inspection_only(),
        "enabled": config.enabled,
        "revision": config.revision,
        "last_sync_at": config.last_sync_at,
        "sync_issues": config.sync_issues,
        "draft_binding": config.draft.get("scope"),
        "active": active
        and {
            "connection_id": active.connection_id,
            "app_id": active.app_id,
            "tenant_key": active.tenant_key,
            "approval_code": active.approval_code,
            "name": active.definition["name"],
            "version": active.pk,
            "fingerprint": active.fingerprint,
        },
    }


def _error_response(exc):
    if isinstance(exc, FormError):
        return Response({"issue": exc.issue}, status=409)
    reason = {
        1390002: "definition_not_found",
        99991672: "app_scope_missing",
    }.get(exc.code, "feishu_unavailable")
    return Response(
        {"issue": {"code": reason, "provider_code": exc.code}},
        status=502,
    )


class QuoteApprovalSettingsView(APIView):
    permission_classes = [DeskAccess]

    def get(self, request):
        if not _admin(request.user):
            raise PermissionDenied()
        config = config_for_desk()
        return Response(
            {
                **_config_data(config),
                "connections": list(
                    _connections().values(
                        "id",
                        "display_name",
                        "external_tenant_id",
                    )
                ),
            }
        )

    def post(self, request):
        if not _admin(request.user):
            raise PermissionDenied()
        serializer = SettingsActionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        action = data["action"]
        if _inspection_only() and action not in {"discover", "preview"}:
            return _error_response(FormError("inspection_only"))
        config = config_for_desk()
        try:
            if action == "disable":
                config = disable_mapping(data["revision"])
            elif action == "sync":
                sync_active(config)
                config.refresh_from_db()
            elif action == "subscribe":
                if not config.active or not subscribe_events(config.active):
                    raise FormError("subscription_unavailable")
                return Response({**_config_data(config), "subscribed": True})
            else:
                if "revision" in data and data["revision"] != config.revision:
                    raise FormError("stale_configuration")
                connection = (
                    _connections()
                    .filter(pk=str(data["connection_id"]))
                    .first()
                )
                if not connection:
                    raise FormError("connection_unavailable")
                selections = data.get("selections")
                result = inspect_mapping(
                    config,
                    connection,
                    data["approval_code"],
                    selections=selections,
                )
                if (
                    action != "discover"
                    and data["fingerprint"] != result["fingerprint"]
                ):
                    raise FormError("stale_configuration")
                result["preview"] = (
                    preview_mapping(result, data.get("currency"))
                    if action == "preview"
                    else []
                )
                if action in {"draft", "activate"}:
                    if action == "activate" and result["issues"]:
                        return Response(
                            {**_config_data(config), **result}, status=409
                        )
                    config = save_mapping(
                        result,
                        data["revision"],
                        activate=action == "activate",
                        actor=request.user,
                    )
                    self._audit(request, config, action)
                    if action == "activate":
                        result["subscribed"] = subscribe_events(config.active)
                return Response({**_config_data(config), **result})
        except (ApprovalRemoteError, FormError) as exc:
            return _error_response(exc)
        if action == "disable":
            self._audit(request, config, action)
        return Response(_config_data(config))

    def _audit(self, request, config, action):
        record_audit_event(
            request=request,
            module="quotation",
            action=f"approval_settings_{action}",
            result=AuditEvent.RESULT_SUCCEEDED,
            target_type="approval_mapping",
            target_id=str(config.active_id or config.pk),
        )


class ApprovalActionSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=["refresh", "withdraw", "retry", "save_note", "submit"])
    approval_note = serializers.CharField(max_length=1000, allow_blank=True, required=False, default="")
    revision = serializers.IntegerField(min_value=1)
    submitter_user_id = serializers.CharField(
        max_length=128, required=False, default="", allow_blank=True
    )


class QuoteApprovalView(APIView):
    permission_classes = [DeskAccess]

    def get(self, request, quotation_id):
        quotation, denied = get_accessible_quotation(
            request.user, quotation_id
        )
        if denied:
            return denied
        return Response(
            approval_details(
                quotation,
                actor=request.user,
                admin=_admin(request.user),
            )
            or {}
        )

    def post(self, request, quotation_id):
        require_writer(request.user)
        quotation, denied = get_accessible_quotation(
            request.user, quotation_id
        )
        if denied:
            return denied
        serializer = ApprovalActionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        action = serializer.validated_data["action"]
        revision = serializer.validated_data["revision"]
        version = current_version(quotation)
        if not version or revision != version.version_no:
            raise ApprovalBlocked("stale_quotation_revision")
        try:
            if action in {"save_note", "submit"}:
                save_submission_note(
                    quotation.pk, revision, request.user,
                    serializer.validated_data["approval_note"],
                    submit=action == "submit",
                    user_id=serializer.validated_data["submitter_user_id"]
                    if action == "submit" else "",
                )
            elif action == "withdraw":
                withdraw(quotation.pk, revision, request.user)
            elif action == "retry":
                request_retry(
                    quotation.pk,
                    revision,
                    request.user,
                    admin=_admin(request.user),
                )
            else:
                attempt = (
                    QuoteApproval.objects.filter(version=version)
                    .order_by("-round")
                    .first()
                )
                if attempt:
                    queue_check(attempt.pk, force=True)
        except (FormError, ApprovalRemoteError) as exc:
            return _error_response(exc)
        return Response(
            approval_details(
                quotation,
                actor=request.user,
                admin=_admin(request.user),
            )
            or {},
            status=202,
        )


class QuoteApprovalEventView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request, connection_id):
        connection = _connections().filter(pk=str(connection_id)).first()
        if not connection:
            return Response(status=403)
        try:
            return Response(receive_event(request, connection))
        except (ValueError, TypeError, AttributeError, RecursionError):
            return Response(status=403)
