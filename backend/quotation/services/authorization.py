"""Resolve quote authorization without expanding document access."""

from copy import deepcopy
from decimal import Decimal, InvalidOperation

from django.contrib.auth.models import User
from django.core import signing
from django.db import transaction
from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from quotation.models import ApprovalTrigger, DeskPolicy
from quotation.models import QuoteAuthorizationAssignment as Assignment
from quotation.models import QuoteAuthorizationConfig as Config
from quotation.models import QuoteAuthorizationGroup as Group
from quotation.models import QuoteAuthorizationPlan as Plan
from quotation.models import UserQuotationCatalog

CURRENCIES = {"USD", "MYR", "HKD", "CNY", "EUR"}


def rule(plan):
    return dict(
        id=plan.pk,
        name=plan.name,
        description=plan.description,
        active=plan.active,
        revision=plan.revision,
        limits=plan.limits,
        discount=str(plan.discount) if plan.discount is not None else None,
        unrestricted=plan.unrestricted,
        trigger_mode=plan.trigger_mode,
    )


def legacy(policy):
    return dict(
        id=None,
        name="Legacy authorization",
        revision=None,
        active=True,
        unrestricted=policy.mode == "exempt",
        limits=(
            policy.limits if policy.mode in {"conditional", "amount"} else {}
        ),
        discount=(
            str(policy.discount) if policy.mode == "conditional" else None
        ),
        trigger_mode=policy.trigger_mode,
    )


def context():
    config = Config.objects.filter(pk=1).first() or Config(pk=1)
    return dict(
        revision=config.revision,
        default_plan=config.default_plan_id,
        plans={p.pk: rule(p) for p in Plan.objects.order_by("pk")},
        groups={
            g.pk: dict(
                id=g.pk,
                name=g.name,
                plan_id=g.plan_id,
                user_ids=sorted(u.pk for u in g.members.all()),
            )
            for g in Group.objects.prefetch_related("members").order_by("pk")
        },
        personal=dict(Assignment.objects.values_list("user_id", "plan_id")),
        legacy={
            p.user_id: legacy(p)
            for p in DeskPolicy.objects.exclude(mode="default")
        },
    )


def effective(user_id, data, system=False):
    """Personal override, inherited groups, then safe default."""
    plans = data["plans"]
    if user_id in data["personal"]:
        ids = [data["personal"][user_id]]
        source = "personal"
        groups = []
    elif user_id in data["legacy"]:
        return dict(
            source="legacy",
            plans=[data["legacy"][user_id]],
            group_names=[],
            conflict=False,
        )
    elif system:
        return dict(source="default", plans=[], group_names=[], conflict=False)
    else:
        groups = [
            g
            for g in data["groups"].values()
            if user_id in g["user_ids"] and g["plan_id"] is not None
        ]
        ids = sorted({g["plan_id"] for g in groups})
        source = "group" if ids else "default"
        if not ids and data["default_plan"] is not None:
            ids = [data["default_plan"]]
    resolved = [plans.get(i) for i in ids]
    if any(not p or not p["active"] for p in resolved):
        return dict(source="invalid", plans=[], group_names=[], conflict=False)
    return dict(
        source=source,
        plans=resolved,
        conflict=len(resolved) > 1,
        group_names=[g["name"] for g in groups],
    )


def for_actor(actor):
    return effective(actor.pk, context(), actor.is_staff or actor.is_superuser)


def lock_config():
    config, _ = Config.objects.get_or_create(pk=1)
    return Config.objects.select_for_update().get(pk=config.pk)


class RuleSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    description = serializers.CharField(
        max_length=2000, allow_blank=True, default=""
    )
    limits = serializers.DictField(
        child=serializers.DecimalField(
            max_digits=18, decimal_places=2, min_value=Decimal("0.01")
        ),
        default=dict,
    )
    discount = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        allow_null=True,
        default=None,
        min_value=Decimal("0"),
        max_value=Decimal("100"),
    )
    unrestricted = serializers.BooleanField(default=False)
    trigger_mode = serializers.ChoiceField(
        choices=["any", "all"], default="any"
    )

    def validate(self, attrs):
        limits = {k.upper(): v for k, v in attrs["limits"].items()}
        if len(limits) != len(attrs["limits"]) or not set(limits).issubset(
            CURRENCIES
        ):
            raise ValidationError("Invalid currency.")
        attrs["limits"] = {k: str(v) for k, v in limits.items()}
        discount = attrs["discount"]
        attrs["discount"] = str(discount) if discount is not None else None
        if attrs["unrestricted"] and (limits or discount is not None):
            raise ValidationError(
                "Unlimited authorization cannot have limits."
            )
        if attrs["trigger_mode"] == "all" and not (
            limits and discount is not None
        ):
            attrs["trigger_mode"] = "any"
        return attrs


class MemberRule(serializers.Serializer):
    """A single member override, independent of shared plan contents."""

    source = serializers.ChoiceField(choices=["inherit", "plan", "custom"])
    plan_id = serializers.IntegerField(required=False)
    rule = RuleSerializer(required=False)

    def validate(self, data):
        expected = {
            "inherit": set(),
            "plan": {"plan_id"},
            "custom": {"rule"},
        }
        if set(data) - {"source"} != expected[data["source"]]:
            raise ValidationError("Select a plan or specify a personal rule.")
        return data


def apply_member_rule(user, selection, state):
    """Save only this user's override under the caller's config lock."""
    plan_id = selection.get("plan_id")
    if plan_id is not None:
        active_plan(plan_id, state)
        Assignment.objects.update_or_create(
            user=user, defaults={"plan_id": plan_id}
        )
    else:
        Assignment.objects.filter(user=user).delete()

    rule_data = selection.get("rule")
    if rule_data is None:
        return dict(mode="default", limits={}, discount=0, trigger_mode="any")
    if rule_data["unrestricted"]:
        mode = "exempt"
    elif rule_data["discount"] is not None:
        mode = "conditional"
    elif rule_data["limits"]:
        mode = "amount"
    else:
        mode = "always"
    return dict(
        mode=mode,
        limits=rule_data["limits"],
        discount=rule_data["discount"] or 0,
        trigger_mode=rule_data["trigger_mode"],
    )


def fail(message):
    raise ValidationError(message)


def ids(value, allowed):
    if not isinstance(value, list) or any(
        type(i) is not int or i not in allowed for i in value
    ):
        fail("Invalid or unavailable target.")
    return sorted(set(value))


def active_plan(value, state, optional=False):
    if value is None and optional:
        return None
    if type(value) is not int or not state["plans"].get(value, {}).get(
        "active"
    ):
        fail("Select an active authorization plan.")
    return value


def managed_users(actor):
    from accounts.access import get_effective_feature_keys
    from quotation.permissions import desk_role

    return {
        u.pk: u
        for u in User.objects.filter(
            is_active=True, is_staff=False, is_superuser=False
        ).order_by("pk")
        if "quotation_management" in get_effective_feature_keys(u)
        and desk_role(u) in ("quotation_admin", "quotation_user")
        and u.pk != actor.pk
    }


def rule_bucket(result):
    """Identify a member's effective rule in the simplified rule center."""
    plans = result["plans"]
    if result["conflict"]:
        return "legacy"
    if not plans:
        return "always"
    plan = plans[0]
    if plan["unrestricted"]:
        return "exempt"
    if not plan["limits"] and plan["discount"] is None:
        return "always"
    return plan["id"] if plan["id"] is not None else "legacy"


def builtin_plan(state, kind):
    """Reuse an equivalent built-in rule, or create a temporary proposal."""
    for key, plan in state["plans"].items():
        if (
            plan["active"]
            and rule_bucket({"plans": [plan], "conflict": False}) == kind
        ):
            return key
    base = {
        "always": "All quotes require approval",
        "exempt": "No approval required",
    }[kind]
    names = {p["name"].casefold() for p in state["plans"].values()}
    name, index = base, 2
    while name.casefold() in names:
        name = f"{base} ({index})"
        index += 1
    key = min([0, *state["plans"]]) - 1
    state["plans"][key] = dict(
        id=key,
        name=name,
        description="",
        limits={},
        discount=None,
        unrestricted=kind == "exempt",
        trigger_mode="any",
        active=True,
        revision=1,
    )
    return key


def save_rule_proposal(data, payload, allowed):
    """Save conditions and exact eligible membership in one reviewed change."""
    revision = payload.get("revision")
    if type(revision) is not int or revision != data["revision"]:
        fail("Stale authorization. Refresh member permissions.")
    if "user_ids" not in payload:
        fail("Select members explicitly.")
    targets = ids(payload["user_ids"], allowed)
    kind = payload.get("kind")
    if kind == "exempt":
        new = deepcopy(data)
        key = builtin_plan(new, "exempt")
        previous = "exempt"
    elif kind == "conditional":
        plan_id = payload.get("plan_id")
        operation = "create" if plan_id is None else "update"
        if plan_id is not None:
            active_plan(plan_id, data)
            if (
                rule_bucket(
                    {"plans": [data["plans"][plan_id]], "conflict": False}
                )
                != plan_id
            ):
                fail("Built-in rules cannot be edited.")
        new = proposal(data, operation, payload, allowed)
        key = -1 if plan_id is None else plan_id
        reserved_names = {
            "全部审批",
            "免审批",
            "all quotes require approval",
            "no approval required",
        }
        if new["plans"][key]["name"].casefold() in reserved_names:
            fail("Reserved rule name.")
        previous = plan_id
        if (
            rule_bucket({"plans": [new["plans"][key]], "conflict": False})
            != key
        ):
            fail("Specify at least one limit for a custom rule.")
    else:
        fail("Select a valid approval rule.")
    current = {
        user_id
        for user_id in allowed
        if rule_bucket(effective(user_id, data)) == previous
    }
    for user_id in targets:
        if user_id not in current:
            new["personal"][user_id] = key
            new["legacy"].pop(user_id, None)
    for user_id in current - set(targets):
        new["personal"].pop(user_id, None)
        new["legacy"].pop(user_id, None)
        # Removing a member must never restore a more permissive old group.
        if rule_bucket(effective(user_id, new)) != "always":
            new["personal"][user_id] = builtin_plan(new, "always")
    return new


def proposal(data, operation, payload, allowed):
    """Simulate changes before persisting; no writes in a preview."""
    new = deepcopy(data)
    if not isinstance(payload, dict):
        fail("Invalid change.")
    if operation == "save_rule":
        return save_rule_proposal(data, payload, allowed)
    if operation in ("create", "update"):
        serializer = RuleSerializer(data=payload.get("rule", {}))
        serializer.is_valid(raise_exception=True)
        value = serializer.validated_data
        key = (
            -1
            if operation == "create"
            else active_plan(payload.get("plan_id"), data)
        )
        if any(
            p["name"].casefold() == value["name"].casefold()
            for i, p in data["plans"].items()
            if i != key
        ):
            fail("Authorization name already exists.")
        rev = data["plans"][key]["revision"] + 1 if key != -1 else 1
        new["plans"][key] = dict(value, id=key, active=True, revision=rev)
    elif operation == "disable":
        key = active_plan(payload.get("plan_id"), data)
        replacement = active_plan(payload.get("replacement_id"), data, True)
        if replacement == key:
            fail("Replacement must be different.")
        referenced = (
            key == data["default_plan"]
            or key in data["personal"].values()
            or any(g["plan_id"] == key for g in data["groups"].values())
        )
        if referenced and replacement is None:
            fail("Select a replacement for referenced authorization.")
        new["plans"][key]["active"] = False
        new["plans"][key]["revision"] += 1
        new["personal"] = {
            u: replacement if p == key else p
            for u, p in data["personal"].items()
        }
        for g in new["groups"].values():
            if g["plan_id"] == key:
                g["plan_id"] = replacement
        if new["default_plan"] == key:
            new["default_plan"] = replacement
    elif operation == "default":
        new["default_plan"] = active_plan(payload.get("plan_id"), data, True)
    elif operation == "assign":
        plan_id = active_plan(payload.get("plan_id"), data, True)
        targets = ids(payload.get("user_ids", []), allowed)
        groups = ids(payload.get("group_ids", []), data["groups"])
        if not targets and not groups:
            fail("Select members or groups.")
        for g in groups:
            if not set(new["groups"][g]["user_ids"]).issubset(allowed):
                fail("Group contains unavailable members.")
            new["groups"][g]["plan_id"] = plan_id
        for u in targets:
            new["legacy"].pop(u, None)
            if plan_id is None:
                new["personal"].pop(u, None)
            else:
                new["personal"][u] = plan_id
    elif operation == "group":
        key = payload.get("group_id")
        if key is None:
            key = -1
        elif type(key) is not int or key not in data["groups"]:
            fail("Unknown group.")
        name = payload.get("name", "")
        if not isinstance(name, str):
            fail("Enter a valid group name.")
        name = name.strip()
        if (
            not name
            or len(name) > 120
            or any(
                g["name"].casefold() == name.casefold()
                for i, g in data["groups"].items()
                if i != key
            )
        ):
            fail("Enter a unique group name.")
        new["groups"][key] = dict(
            id=key,
            name=name,
            user_ids=ids(payload.get("user_ids", []), allowed),
            plan_id=active_plan(payload.get("plan_id"), data, True),
        )
    else:
        fail("Unsupported change.")
    return new


def changes(before, after, users, operation, payload):
    targets = set()
    if operation == "save_rule":
        targets.update(payload.get("user_ids", []))
    elif operation == "assign":
        targets.update(payload.get("user_ids", []))
        for key in payload.get("group_ids", []):
            targets.update(before["groups"][key]["user_ids"])
    elif operation == "group":
        targets.update(payload.get("user_ids", []))
        key = payload.get("group_id")
        if key is not None:
            targets.update(before["groups"][key]["user_ids"])
    result = []
    for key, user in users.items():
        system = user.is_staff or user.is_superuser
        old = effective(key, before, system)
        new = effective(key, after, system)
        if old != new or key in targets:
            result.append(
                dict(
                    id=key,
                    name=user.get_full_name() or user.username,
                    before=old,
                    after=new,
                    changed=old != new,
                    personal_exception=old["source"] in ("personal", "legacy")
                    and new == old,
                )
            )
    return result


def persist(old, new, config):
    """Apply exactly the already-reviewed state under the singleton lock."""
    created_ids = {}
    for key, plan in new["plans"].items():
        if old["plans"].get(key) == plan:
            continue
        fields = {k: v for k, v in plan.items() if k != "id"}
        if key < 0:
            created_ids[key] = Plan.objects.create(**fields).pk
        else:
            Plan.objects.filter(pk=key).update(**fields)
    for key, group in new["groups"].items():
        if old["groups"].get(key) == group:
            continue
        fields = dict(name=group["name"], plan_id=group["plan_id"])
        if key == -1:
            obj = Group.objects.create(**fields)
        else:
            obj = Group.objects.get(pk=key)
            obj.name, obj.plan_id = fields["name"], fields["plan_id"]
            obj.save()
        obj.members.set(group["user_ids"])
    for user_id in set(old["personal"]) | set(new["personal"]):
        plan_id = new["personal"].get(user_id)
        plan_id = created_ids.get(plan_id, plan_id)
        if plan_id is None:
            Assignment.objects.filter(user_id=user_id).delete()
        elif old["personal"].get(user_id) != plan_id:
            Assignment.objects.update_or_create(
                user_id=user_id, defaults={"plan_id": plan_id}
            )
    DeskPolicy.objects.filter(
        user_id__in=set(old["legacy"]) - set(new["legacy"])
    ).update(mode="default")
    config.default_plan_id = new["default_plan"]
    config.revision += 1
    config.save(update_fields=["default_plan", "revision"])


def presentation(data, users):
    return dict(
        revision=data["revision"],
        default_plan=data["default_plan"],
        plans=list(data["plans"].values()),
        groups=list(data["groups"].values()),
        members={key: effective(key, data) for key in users},
    )


@transaction.atomic
def change(actor, operation, payload, token=None):
    config = lock_config()
    before = context()
    users = managed_users(actor)
    all_users = {
        u.pk: u for u in User.objects.filter(is_active=True).order_by("pk")
    }
    after = proposal(before, operation, payload, users)
    impact = changes(before, after, all_users, operation, payload)
    if any(row["id"] == actor.pk and row["changed"] for row in impact):
        fail("You cannot change your own authorization.")
    stamp = dict(
        actor=actor.pk,
        operation=operation,
        payload=payload,
        revision=config.revision,
        impact=impact,
        eligible=sorted(users),
        all_users=sorted(all_users),
    )
    if token is None:
        return dict(impact=impact, token=signing.dumps(stamp))
    try:
        approved = signing.loads(token, max_age=600)
    except (signing.BadSignature, TypeError):
        fail("Preview expired. Review the change again.")
    if approved != stamp:
        fail("Authorization changed. Review the impact again.")
    persist(before, after, config)
    return dict(impact=impact, applied=True)


@transaction.atomic
def evaluate_quote_authorization(actor, quote, items):
    """Return the pure decision and exact rule snapshot; no external calls."""
    from quotation.permissions import desk_role

    lock_config()
    state = context()
    authorization = effective(
        actor.pk, state, actor.is_staff or actor.is_superuser
    )
    reasons = set()
    if desk_role(actor) not in ("quotation_admin", "quotation_user"):
        reasons.add("permission")
    elif not authorization["plans"]:
        reasons.add("default")
    else:
        for plan in authorization["plans"]:
            reasons.update(_evaluate_plan(actor, quote, items, plan))
    return {
        "requires_approval": bool(reasons),
        "reasons": sorted(reasons),
        "authorization": authorization,
        "revision": state["revision"],
    }


def decision(actor, quote, items):
    """Return reasons for callers that only need the approval decision."""
    return evaluate_quote_authorization(actor, quote, items)["reasons"]


def _number(value):
    """Reject missing or non-finite financial values."""
    number = Decimal(str(value))
    if not number.is_finite() or number < 0:
        raise ValueError("Invalid financial value.")
    return number


def _evaluate_plan(actor, quote, items, policy):
    if policy["unrestricted"]:
        return []
    limits = policy["limits"]
    discount_limit = policy["discount"]
    if not limits and discount_limit is None:
        return ["always"]
    reasons = set()
    limit = limits.get(quote.currency)
    if limits and limit is None:
        reasons.add("currency")
    try:
        if limit is not None and _number(quote.grand_total) > _number(limit):
            reasons.add("amount")
        catalog = UserQuotationCatalog.objects.filter(user=actor).first()
        products = (
            {
                str(p.get("id")): p
                for p in (
                    catalog.products + catalog.services if catalog else []
                )
            }
            if discount_limit is not None
            else {}
        )
        for item in items:
            if item.get("currency", quote.currency) != quote.currency:
                reasons.add("currency")
                continue
            if discount_limit is None:
                continue
            product = products.get(str(item.get("item_id")), {})
            price = (product.get("prices") or {}).get(quote.currency)
            if not price and product.get("currency", "USD") == quote.currency:
                price = product.get("listPrice")
            discount = _number(item["discount_percent"])
            if price and _number(price) > 0:
                base = _number(price)
                discount = max(
                    discount,
                    100
                    - _number(item["list_price"]) * (100 - discount) / base,
                )
            if discount > _number(discount_limit):
                reasons.add("discount")
    except (InvalidOperation, ValueError, TypeError, KeyError):
        # Invalid financial data must not turn an AND rule into direct release.
        reasons.add("invalid_data")
    if (
        policy["trigger_mode"] == ApprovalTrigger.ALL
        and limits
        and discount_limit is not None
        and not reasons.intersection({"currency", "invalid_data"})
        and not {"amount", "discount"}.issubset(reasons)
    ):
        return []
    return sorted(reasons)
