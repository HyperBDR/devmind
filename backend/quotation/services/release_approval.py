"""First deployment binding for the approved release quotation template."""

import httpx
from django.conf import settings
from django.db import transaction
from quotation.models import (
    QuoteApprovalConfig,
    StorageAuthMode,
    StorageConnection,
    StorageConnectionStatus,
)
from quotation.services.approval_form import (
    FormError,
    fingerprint,
    map_form,
    normalize_definition,
)
from quotation.services.approval_settings import (
    binding_scope,
    preview_mapping,
    save_mapping,
)
from quotation.services.feishu_client import FeishuAPIError, FeishuClient

# The release template has no custom IDs. Review these exact scoped widget IDs
# before activation; never infer a new business assignment from a similar name.
RELEASE_APP_ID = "cli_a965b6d8fa78dbcb"
RELEASE_APPROVAL_CODE = "FB16C821-D283-4BC8-86CA-EB3785A4935A"
# widget ID, expected name, control type, business key, parent widget ID
RELEASE_FIELDS = (
    ("widget17985266362770001", "Quote No. / Revision", "input", "quote_revision", ""),
    ("widget17985266619460001", "Customer", "input", "customer_name", ""),
    ("widget17985266746400001", "Project", "input", "project_name", ""),
    (
        "widget17986875081220001",
        "Summary Grand Total",
        "input",
        "summary_grand_total",
        "",
    ),
    (
        "widget17986875173570001",
        "Reason for Approval",
        "textarea",
        "approval_reasons",
        "",
    ),
    ("widget17986875503090001", "Date", "input", "quote_date", ""),
    ("widget17986875577860001", "Quote Valid Till", "input", "validity", ""),
    ("widget17985267941380001", "Ship to", "fieldList", "ship_to", ""),
    (
        "widget17985268105350001",
        "Company",
        "input",
        "company_name",
        "widget17985267941380001",
    ),
    (
        "widget17985268282870001",
        "Name",
        "input",
        "contact_name",
        "widget17985267941380001",
    ),
    (
        "widget17985268632630001",
        "Email",
        "input",
        "contact_email",
        "widget17985267941380001",
    ),
    ("widget17985268983020001", "Bill to", "fieldList", "bill_to", ""),
    (
        "widget17985268983660001",
        "Name",
        "input",
        "contact_name",
        "widget17985268983020001",
    ),
    (
        "widget17985268983030001",
        "Company",
        "input",
        "company_name",
        "widget17985268983020001",
    ),
    (
        "widget17985268984320001",
        "Email",
        "input",
        "contact_email",
        "widget17985268983020001",
    ),
    ("widget17985272307480001", "Payment Terms", "input", "payment_terms", ""),
    ("widget17985273303800001", "Currency", "input", "currency", ""),
    ("widget17985271844530001", "Price Basis", "input", "price_basis", ""),
    ("widget17376192619340001", "Software", "fieldList", "software_items", ""),
    ("widget17985273978180001", "Item", "input", "line_no", "widget17376192619340001"),
    (
        "widget17985274068120001",
        "Description",
        "input",
        "description",
        "widget17376192619340001",
    ),
    ("widget17986877146010001", "Qty", "input", "quantity", "widget17376192619340001"),
    (
        "widget17986877278340001",
        "List Price",
        "input",
        "list_price",
        "widget17376192619340001",
    ),
    (
        "widget17986877573720001",
        "Discount(%)",
        "number",
        "discount_percent",
        "widget17376192619340001",
    ),
    (
        "widget17986877807290001",
        "Net Unit Price",
        "number",
        "net_price",
        "widget17376192619340001",
    ),
    (
        "widget17986877930340001",
        "Extended Price",
        "number",
        "line_total",
        "widget17376192619340001",
    ),
    (
        "widget17985278473920001",
        "Software subscription subtotal",
        "input",
        "software_subtotal",
        "",
    ),
    ("widget17985278802980001", "Others", "fieldList", "other_items", ""),
    ("widget17985278802980002", "Item", "input", "line_no", "widget17985278802980001"),
    (
        "widget17985278803230001",
        "Description",
        "input",
        "description",
        "widget17985278802980001",
    ),
    ("widget17986878268170001", "Qty", "input", "quantity", "widget17985278802980001"),
    (
        "widget17986878376260001",
        "List Price",
        "input",
        "list_price",
        "widget17985278802980001",
    ),
    (
        "widget17985278803970001",
        "Discount(%)",
        "number",
        "discount_percent",
        "widget17985278802980001",
    ),
    (
        "widget17986878660090001",
        "Net Unit Price",
        "number",
        "net_price",
        "widget17985278802980001",
    ),
    (
        "widget17986878754420001",
        "Extended Price",
        "number",
        "line_total",
        "widget17985278802980001",
    ),
    ("widget17985279000410001", "Others Subtotal", "input", "other_subtotal", ""),
    ("widget17986879069800001", "Subtotal (excl. GST)", "input", "subtotal", ""),
    ("widget17986879226480001", "Tax Type / Rate", "input", "tax_type_rate", ""),
    ("widget17986879452240001", "Tax Amount", "input", "tax_amount", ""),
    ("widget17986879534810001", "Deduction", "input", "deduction_amount", ""),
    ("widget17986879663850001", "Grand Total (incl. tax)", "input", "grand_total", ""),
    ("widget17376218296960001", "Quotation Notes", "input", "additional_notes", ""),
)


def _already_configured(config):
    # A disabled, drafted, or previously configured desk is an operator decision.
    return bool(
        config
        and (config.revision or config.active_id or config.draft or config.enabled)
    )


def _fetch_definition():
    """Read tenant and form using the same verified environment app token."""
    client = FeishuClient()
    try:
        token = client.get_tenant_access_token()
        tenant_response = client._request(
            "GET", "/open-apis/tenant/v2/tenant/query", token=token, timeout=8.0
        )
        tenant_key = tenant_response["data"]["tenant"]["tenant_key"]
        if (
            tenant_response.get("code") != 0
            or not isinstance(tenant_key, str)
            or not tenant_key.strip()
            or len(tenant_key) > 255
            or tenant_key in {"legacy-default", "release-auto-archive"}
        ):
            raise FormError("tenant_mismatch")
        approval_response = client._request(
            "GET",
            f"/open-apis/approval/v4/approvals/{RELEASE_APPROVAL_CODE}",
            token=token,
            params={"nested_mutable_group": "true"},
            timeout=8.0,
        )
        if approval_response.get("code") != 0:
            raise FormError("feishu_unavailable")
        return tenant_key, normalize_definition(approval_response["data"])
    except (FeishuAPIError, httpx.HTTPError) as exc:
        raise FormError(
            "feishu_unavailable", provider_code=getattr(exc, "code", None)
        ) from None
    except (KeyError, TypeError, AttributeError) as exc:
        raise FormError("definition_invalid") from exc


def _release_mapping(definition):
    fields = {row["path"]: row for row in definition["fields"]}
    selections = {}
    for widget, name, kind, key, parent in RELEASE_FIELDS:
        path = f"/{parent}/{widget}" if parent else f"/{widget}"
        row = fields.get(path)
        allowed_types = {kind}
        # The approved single-line controls may be upgraded in place to the
        # compatible multiline control, preserving data and the scoped widget ID.
        if kind == "input" and key in {"description", "additional_notes"}:
            allowed_types.add("textarea")
        if not row or row["name"] != name or row["type"] not in allowed_types:
            raise FormError("release_template_changed", name)
        selections[path] = key
    mapping, issues = map_form(definition, selections=selections)
    result = {
        "definition": definition,
        "fingerprint": fingerprint(definition),
        "mapping": mapping,
        "issues": issues,
    }
    if issues or not preview_mapping(result) or result["issues"]:
        # Do not persist incomplete assignments or activate an unusable template.
        issue = result["issues"][0] if result["issues"] else {}
        raise FormError(
            "mapping_incomplete",
            issue.get("field", ""),
            mapping_code=issue.get("code", "preview_failed"),
        )
    return result


def initialize_release_approval():
    """Bind once; no write, instance creation, or subscription before validation."""
    if settings.FEISHU_APP_ID != RELEASE_APP_ID:
        return "skipped (not the release app)"
    if _already_configured(QuoteApprovalConfig.objects.filter(pk=1).first()):
        return "skipped (existing approval configuration)"
    if not settings.FEISHU_APP_SECRET:
        raise FormError("connection_unavailable")

    tenant_key, definition = _fetch_definition()
    result = _release_mapping(definition)

    with transaction.atomic():
        config, _ = QuoteApprovalConfig.objects.get_or_create(pk=1)
        config = QuoteApprovalConfig.objects.select_for_update().get(pk=config.pk)
        if _already_configured(config):
            return "skipped (existing approval configuration)"
        # Legacy archive connections deliberately have placeholder tenant keys.
        # Do not repurpose or mutate their mounts/credentials.
        connection, _ = StorageConnection.objects.get_or_create(
            provider="feishu",
            external_tenant_id=tenant_key,
            defaults={
                "display_name": "DevMind release approval",
                "app_id": RELEASE_APP_ID,
                "app_secret": settings.FEISHU_APP_SECRET,
                "auth_mode": StorageAuthMode.TENANT_APP,
                "status": StorageConnectionStatus.ACTIVE,
                "is_default": False,
            },
        )
        if not (
            connection.app_id == RELEASE_APP_ID
            and connection.auth_mode == StorageAuthMode.TENANT_APP
            and connection.status == StorageConnectionStatus.ACTIVE
            and connection.get_app_secret() == settings.FEISHU_APP_SECRET
        ):
            raise FormError("connection_unavailable")
        result["scope"] = binding_scope(connection, RELEASE_APPROVAL_CODE)
        save_mapping(result, config.revision, activate=True, actor=None)
    return "activated"
