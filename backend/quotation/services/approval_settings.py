"""Administrator mapping revisions and automatic compatible upgrades."""

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from quotation.models import ApprovalMappingVersion, QuoteApprovalConfig
from quotation.services.approval_form import (
    CONTACTS,
    FIELDS,
    ITEMS,
    FormError,
    build_form,
    fingerprint,
    map_form,
    normalize_definition,
    preview_values,
)
from quotation.services.feishu_approval import ApprovalAPI, ApprovalRemoteError


def config_for_desk():
    """Quote Desk is a singleton workspace, not a tenant selector."""
    return QuoteApprovalConfig.objects.get_or_create(pk=1)[0]


def binding_scope(connection, code):
    return {
        "connection_id": connection.pk,
        "app_id": connection.app_id,
        "tenant_key": connection.external_tenant_id,
        "approval_code": code,
    }


def same_scope(mapping, scope):
    return mapping and all(getattr(mapping, k) == v for k, v in scope.items())


def read_definition(api, code):
    definition = normalize_definition(api.definition(code))
    return definition, fingerprint(definition)


def _previous(active, scope):
    if same_scope(active, scope):
        return {"definition": active.definition, "mapping": active.mapping}
    return None


def _draft_selections(draft, scope, definition, stamp):
    if draft.get("scope") != scope:
        return {}
    if draft["fingerprint"] == stamp:
        return draft["selections"]
    return {
        row["path"]: draft["selections"][row["path"]]
        for row in definition["fields"]
        if row["path"] in draft["selections"] and row in draft["fields"]
    }


def _describe_changes(previous, current):
    """Show observable changes without claiming to see Feishu routing rules."""
    if not previous:
        return []
    before = previous["definition"]
    old = {field["path"]: field for field in before["fields"]}
    new = {field["path"]: field for field in current["fields"]}
    changes = []
    for path, field in old.items():
        if path not in new:
            changes.append({"kind": "structure", "before": field["name"]})
    for path, field in new.items():
        earlier = old.get(path)
        if not earlier:
            changes.append({"kind": "structure", "after": field["name"]})
            continue
        if (earlier["type"], earlier["custom"]) != (
            field["type"],
            field["custom"],
        ):
            changes.append(
                {
                    "kind": "structure",
                    "before": earlier["name"],
                    "after": field["name"],
                }
            )
        if earlier["name"] != field["name"]:
            changes.append(
                {
                    "kind": "display",
                    "before": earlier["name"],
                    "after": field["name"],
                }
            )
        if (earlier["required"], earlier["constraints"]) != (
            field["required"],
            field["constraints"],
        ):
            changes.append({"kind": "constraints", "after": field["name"]})
    if old.keys() == new.keys() and list(old) != list(new):
        changes.append({"kind": "order"})
    if before["nodes"] != current["nodes"]:
        changes.append({"kind": "workflow"})
    return changes


def inspect_mapping(config, connection, code, *, selections=None, api=None):
    """Fetch the approved app's latest form and assemble admin diagnostics."""
    api = api or ApprovalAPI(connection, verify=True)
    definition, stamp = read_definition(api, code)
    scope = binding_scope(connection, code)
    previous = _previous(config.active, scope)
    selections = {
        **_draft_selections(config.draft, scope, definition, stamp),
        **(selections or {}),
    }
    mapping, issues = map_form(definition, previous, selections)
    catalogs = (FIELDS, ITEMS, CONTACTS)
    return {
        "scope": scope,
        "fingerprint": stamp,
        "definition": definition,
        "changes": _describe_changes(previous, definition),
        "mapping": mapping,
        "issues": issues,
        "selections": selections,
        "registry": [
            {"key": key, "zh": field.zh, "en": field.en, "kind": field.kind}
            for catalog in catalogs
            for key, field in catalog.items()
            if field.send
        ],
    }


def preview_mapping(result, currency=None):
    """Preview synthetic business values through the production mapper."""
    if result["issues"]:
        return []
    values = preview_values()
    if currency:
        values["currency"] = currency
        for item in values["items"]:
            item["currency"] = currency
    try:
        return build_form(
            result["definition"],
            result["mapping"],
            values,
            "ou_preview_only",
        )
    except FormError as exc:
        result["issues"].append(exc.issue)
        return []


def _persist(scope, result, actor):
    return ApprovalMappingVersion.objects.create(
        **scope,
        definition=result["definition"],
        fingerprint=result["fingerprint"],
        mapping=result["mapping"],
        confirmed_by=actor,
    )


def _check_revision(config, revision):
    if config.revision != revision:
        raise FormError("stale_configuration")


@transaction.atomic
def save_mapping(result, revision, *, activate, actor):
    """CAS the administrator change; network I/O happened before locking."""
    config = QuoteApprovalConfig.objects.select_for_update().get(pk=1)
    _check_revision(config, revision)
    scope = result["scope"]
    if activate:
        if result["issues"]:
            raise FormError("mapping_incomplete")
        for row in result["mapping"]:
            if row["business_key"] and row["source"] == "automatic":
                row["source"] = "confirmed"
        config.active = _persist(scope, result, actor)
        config.enabled = True
        config.draft = {}
        config.last_sync_at = timezone.now()
        config.sync_issues = []
    else:
        config.draft = {
            "scope": scope,
            "fingerprint": result["fingerprint"],
            "selections": result["selections"],
            "fields": result["definition"]["fields"],
        }
    config.revision += 1
    config.save()
    return config


@transaction.atomic
def disable_mapping(revision):
    config = QuoteApprovalConfig.objects.select_for_update().get(pk=1)
    _check_revision(config, revision)
    config.enabled = False
    config.revision += 1
    config.save(update_fields=["enabled", "revision"])
    return config


def sync_active(config, api=None):
    """Observe a fresh definition and only promote compatible changes."""
    active = config.active
    if not config.enabled or not active:
        raise FormError("integration_disabled")
    scope = binding_scope(active.connection, active.approval_code)
    if not same_scope(active, scope):
        raise FormError("tenant_mismatch")
    error = None
    try:
        api = api or ApprovalAPI(active.connection)
        definition, stamp = read_definition(api, active.approval_code)
        mapping, issues = map_form(definition, _previous(active, scope))
    except (ApprovalRemoteError, FormError) as exc:
        error = exc
        issues = [
            (
                exc.issue
                if isinstance(exc, FormError)
                else {
                    "code": "feishu_unavailable",
                    "provider_code": exc.code,
                }
            )
        ]
    with transaction.atomic():
        locked = QuoteApprovalConfig.objects.select_for_update().get(pk=1)
        if not issues and locked.enabled and same_scope(locked.active, scope):
            if (
                locked.active.fingerprint == stamp
                and locked.active_id != active.pk
            ):
                return locked.active
        _check_revision(locked, config.revision)
        if locked.active_id != active.pk or not locked.enabled:
            raise FormError("stale_configuration")
        locked.last_sync_at = timezone.now()
        locked.sync_issues = issues
        if not issues and stamp != active.fingerprint:
            locked.active = _persist(
                scope,
                {
                    "definition": definition,
                    "fingerprint": stamp,
                    "mapping": mapping,
                },
                active.confirmed_by,
            )
            locked.revision += 1
        locked.save(
            update_fields=[
                "active",
                "revision",
                "last_sync_at",
                "sync_issues",
            ]
        )
    if error:
        raise error
    if issues:
        raise FormError("mapping_incomplete", issues=issues)
    return locked.active


def subscribe_events(mapping):
    """Subscription is optional to delivery; polling stays authoritative."""
    if (
        mapping.app_id not in settings.QUOTATION_APPROVAL_WEBHOOKS
        or not same_scope(
            mapping, binding_scope(mapping.connection, mapping.approval_code)
        )
    ):
        return False
    try:
        ApprovalAPI(mapping.connection).subscribe(mapping.approval_code)
    except (ApprovalRemoteError, FormError):
        return False
    return True
