from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal
from typing import Any, Iterable

from django.core.exceptions import (
    ValidationError as DjangoValidationError,
)
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from quotation.services.financials import (
    calculate_document_totals,
    round_money,
)
from quotation.models import (
    ItemType,
    Quotation,
    QuotationItem,
    QuotationNumberingMode,
    QuotationSourceType,
    QuotationVersion,
    QuoteApprovalStatus,
    QuoteStatus,
)
from quotation.services.approval_gate import (
    ApprovalBlocked,
    current_version,
    require_editable,
    require_release,
    require_writer,
)
from quotation.services.description_prices import (
    candidate_key,
    remember_description_prices,
)
from quotation.services.line_item_text import strip_description_label
from quotation.services.quotation_quantities import (
    canonical_quantity_inputs,
    validate_manual_items,
)
from quotation.services.salesperson_identity import account_salesperson_name


QUOTATION_BUSINESS_FIELDS = (
    "product_line",
    "product_line_name",
    "project_name",
    "currency",
    "payment_term_option",
    "payment_terms",
    "quote_date",
    "expire_date",
    "tax_label",
    "tax_calculation_mode",
    "vat_rate",
    "input_decimals",
    "deduction_amount",
    "custom_total_label",
    "custom_total_amount",
    "custom_total_currency",
    "remarks_disclaimer",
    "issuer_company_name",
    "issuer_contact_name",
    "issuer_contact_email",
    "issuer_contact_title",
    "issuer_signature",
    "client_company",
    "contact_person",
    "email",
    "billing_company",
    "billing_contact",
    "billing_email",
)
QUOTATION_ITEM_BUSINESS_FIELDS = (
    "line_no",
    "type",
    "item_id",
    "currency",
    "name",
    "description",
    "qty",
    "list_price",
    "discount_percent",
    "input_decimals",
    "net_unit_price",
    "extended_price",
)
QUOTATION_DECIMAL_FIELDS = {
    "vat_rate",
    "deduction_amount",
    "custom_total_amount",
    "qty",
    "list_price",
    "discount_percent",
    "net_unit_price",
    "extended_price",
}
REVISION_SUFFIX_PATTERN = re.compile(r"_R\d+$", re.IGNORECASE)


class FormalQuotationNumberError(ValueError):
    """Raised when a formal quotation number cannot be changed by a client."""


class QuotationNotFoundError(ValueError):
    """Raised when a locked quotation disappears during an operation."""


def quotation_saver_contact(user) -> dict[str, str]:
    """Resolve the contact for the saved manual quotation version."""
    email = (user.email or "").strip()
    try:
        validate_email(email)
        if len(email) > 255:
            raise DjangoValidationError("Email is too long.")
    except DjangoValidationError as exc:
        raise ValidationError({
            "code": "quotation_profile_email",
            "detail": "Add a valid email address to your account profile.",
        }) from exc
    return {
        "issuer_contact_email": email,
        "issuer_contact_name": account_salesperson_name(user),
    }


def quotation_seller_details(quotation, proposed, saver) -> dict:
    """Allow matching job titles without carrying over another signature."""
    same_seller = (
        quotation.issuer_contact_user_id in (None, saver.pk)
        and quotation.issuer_contact_email.strip().casefold()
        == saver.email.strip().casefold()
    )
    default_title = quotation.issuer_contact_title if same_seller else ""
    signature = proposed.get("issuer_signature", quotation.issuer_signature)
    if not same_seller and signature == quotation.issuer_signature:
        signature = ""
    return {
        "issuer_contact_title": proposed.get(
            "issuer_contact_title", default_title,
        ),
        "issuer_signature": signature,
    }


def _decimal_str(value: Any) -> str:
    return str(Decimal(str(value or 0)))


def _date_iso(value: Any) -> str | None:
    if not value:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def calculate_totals(
    items: Iterable[Any],
    vat_rate: Decimal,
    tax_mode: str = "add",
    deduction_amount: Decimal = Decimal("0"),
) -> dict[str, Decimal]:
    return calculate_document_totals(
        items,
        vat_rate,
        software_type=ItemType.SOFTWARE,
        tax_mode=tax_mode,
        deduction_amount=deduction_amount,
    )


def coerce_item_type(raw_type: str) -> str:
    normalized = (raw_type or "").strip()
    for candidate in ItemType:
        if (
            normalized == candidate.value
            or normalized.lower() == candidate.name.lower()
        ):
            return candidate.value
    return ItemType.OTHER


def is_formal_quotation(status: str) -> bool:
    """Return whether a quotation has crossed the formal boundary."""
    return status != QuoteStatus.DRAFT


def _normalized_business_value(field: str, value: Any) -> str:
    if field == "input_decimals":
        # Zero tax/deduction are not rendered. Persist their typed scale, but
        # don't turn legacy API round-trips of these hidden fields into revisions.
        return repr(sorted(
            (key, raw) for key, raw in (value or {}).items()
            if key not in {"vat_rate", "deduction_amount"} or Decimal(raw)
        ))
    if field in QUOTATION_DECIMAL_FIELDS:
        return format(Decimal(str(value or 0)).normalize(), "f")
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value or "")


def quotation_business_signature(
    quotation: Quotation,
    items: list[QuotationItem] | list[dict[str, Any]] | None = None,
) -> tuple:
    """Return the persisted business content in a stable comparable form."""
    fields = tuple(
        _normalized_business_value(field, getattr(quotation, field))
        for field in QUOTATION_BUSINESS_FIELDS
    )
    line_items = items
    if line_items is None:
        line_items = list(quotation.items.order_by("line_no", "id"))
    item_signatures = []
    for item in line_items:
        values = []
        for field in QUOTATION_ITEM_BUSINESS_FIELDS:
            value = (
                item.get(field)
                if isinstance(item, dict)
                else getattr(item, field)
            )
            if field == "type":
                value = coerce_item_type(str(value or ""))
            elif field == "description":
                value = strip_description_label(value)
            values.append(_normalized_business_value(field, value))
        item_signatures.append(tuple(values))
    return fields, tuple(item_signatures)


def _quotation_number_root(quote_no: str) -> str:
    return REVISION_SUFFIX_PATTERN.sub("", (quote_no or "").strip())


def get_next_revision_quote_number(
    current_quote_no: str,
    quotation: Quotation | None = None,
) -> str:
    """Return the next monotonic revision number for a formal quote."""
    root = _quotation_number_root(current_quote_no)
    pattern = rf"^{re.escape(root)}_R[0-9]+$"
    existing = Quotation.objects.select_for_update().filter(
        quote_no__iregex=pattern,
    ).values_list("quote_no", flat=True)
    used = set()
    for quote_no in existing:
        match = re.search(r"_R(\d+)$", quote_no, re.IGNORECASE)
        if match:
            used.add(int(match.group(1)))
    if quotation is not None:
        for version in quotation.versions.all():
            snapshot = version.snapshot_json
            if not isinstance(snapshot, dict):
                continue
            match = re.search(
                r"_R(\d+)$",
                str(snapshot.get("quote_no") or ""),
                re.IGNORECASE,
            )
            if match:
                used.add(int(match.group(1)))
    revision = max(used, default=0) + 1
    candidate = f"{root}_R{revision}"
    if len(candidate) > Quotation._meta.get_field("quote_no").max_length:
        raise FormalQuotationNumberError(
            "formal quotation number is too long for a revision"
        )
    return candidate


def _formal_quote_number_is_known(
    quotation: Quotation,
    requested_quote_no: str,
) -> bool:
    """Allow stale formal numbers from a concurrent client update."""
    requested = (requested_quote_no or "").strip()
    current = (quotation.quote_no or "").strip()
    if requested == current:
        return True
    if requested == _quotation_number_root(current):
        return True
    return any(
        isinstance(version.snapshot_json, dict)
        and version.snapshot_json.get("quote_no") == requested
        for version in quotation.versions.all()
    )


def _clear_prefetched(quotation: Quotation, related: str) -> None:
    cache = getattr(quotation, "_prefetched_objects_cache", None)
    if cache is not None:
        cache.pop(related, None)


def build_quotation_snapshot(
    quotation: Quotation,
    items: list[QuotationItem] | None = None,
    version_no: int | None = None,
) -> dict[str, Any]:
    """Full quote snapshot for version history UI."""
    line_items = items if items is not None else list(quotation.items.all())
    snapshot = {
        "id": quotation.id,
        "quote_no": quotation.quote_no,
        "source_quote_no": quotation.source_quote_no,
        "status": quotation.status,
        "source_type": quotation.source_type,
        "product_line": quotation.product_line,
        "product_line_name": quotation.product_line_name,
        "project_name": quotation.project_name,
        "currency": quotation.currency,
        "payment_term_option": quotation.payment_term_option,
        "payment_terms": quotation.payment_terms,
        "quote_date": _date_iso(quotation.quote_date),
        "expire_date": _date_iso(quotation.expire_date),
        "tax_label": quotation.tax_label,
        "tax_calculation_mode": quotation.tax_calculation_mode,
        "vat_rate": _decimal_str(quotation.vat_rate),
        **({"input_decimals": quotation.input_decimals} if quotation.input_decimals else {}),
        "hide_zero_vat_subtotal": quotation.hide_zero_vat_subtotal,
        "deduction_amount": _decimal_str(quotation.deduction_amount),
        "custom_total_label": quotation.custom_total_label,
        "custom_total_amount": _decimal_str(quotation.custom_total_amount),
        "custom_total_currency": quotation.custom_total_currency,
        "vat_amount": _decimal_str(quotation.vat_amount),
        "software_subtotal": _decimal_str(quotation.software_subtotal),
        "others_subtotal": _decimal_str(quotation.others_subtotal),
        "subtotal_before_vat": _decimal_str(quotation.subtotal_before_vat),
        "grand_total": _decimal_str(quotation.grand_total),
        "remarks_disclaimer": quotation.remarks_disclaimer or "",
        "issuer_company_name": quotation.issuer_company_name,
        "issuer_contact_name": quotation.issuer_contact_name,
        "issuer_contact_email": quotation.issuer_contact_email,
        "issuer_contact_title": quotation.issuer_contact_title or "",
        "issuer_signature": quotation.issuer_signature or "",
        "client_company": quotation.client_company,
        "contact_person": quotation.contact_person,
        "email": quotation.email,
        "billing_company": quotation.billing_company or "",
        "billing_contact": quotation.billing_contact or "",
        "billing_email": quotation.billing_email or "",
        "created_by_email": quotation.created_by_email,
        "items": [
            {
                "id": item.id,
                "line_no": item.line_no,
                "type": item.type,
                "item_id": item.item_id,
                "currency": item.currency or quotation.currency or "USD",
                "name": item.name,
                "description": item.description,
                "qty": _decimal_str(item.qty),
                "list_price": _decimal_str(item.list_price),
                "discount_percent": _decimal_str(item.discount_percent),
                **({"input_decimals": item.input_decimals} if item.input_decimals else {}),
                "net_unit_price": _decimal_str(item.net_unit_price),
                "extended_price": _decimal_str(item.extended_price),
            }
            for item in line_items
        ],
    }
    if version_no is not None:
        snapshot["version_no"] = version_no
    return snapshot


def build_quotation(
    *, data: dict[str, Any], items_data: list[dict[str, Any]]
) -> Quotation:
    totals = calculate_totals(
        [type("I", (), item)() for item in items_data],
        Decimal(str(data.get("vat_rate", 0))),
        tax_mode=data.get("tax_calculation_mode") or "add",
        deduction_amount=Decimal(str(data.get("deduction_amount", 0))),
    )
    source_totals = data.get("_source_totals") or {}
    for field in ("subtotal_before_vat", "vat_amount", "grand_total"):
        if source_totals.get(field) not in (None, ""):
            totals[field] = round_money(Decimal(str(source_totals[field])))
    quotation = Quotation(
        quote_no=data.get("quote_no") or None,
        draft_quote_no=data.get("draft_quote_no") or "",
        numbering_mode=(
            data.get("numbering_mode")
            or (
                QuotationNumberingMode.CUSTOM
                if data.get("quote_no")
                else QuotationNumberingMode.AUTO
            )
        ),
        source_quote_no=data.get("source_quote_no") or "",
        status=QuoteStatus.DRAFT,
        product_line=data.get("product_line", "BDR"),
        product_line_name=data.get("product_line_name") or "",
        project_name=data["project_name"],
        currency=data.get("currency") or "USD",
        payment_term_option=data.get("payment_term_option") or "CIA",
        payment_terms=data.get("payment_terms") or "",
        quote_date=data["quote_date"],
        expire_date=data["expire_date"],
        tax_label=data.get("tax_label") or "VAT",
        tax_calculation_mode=data.get("tax_calculation_mode") or "add",
        vat_rate=data.get("vat_rate") or 0,
        input_decimals=data.get("input_decimals") or {},
        hide_zero_vat_subtotal=(data.get("source_type") or "manual") == "manual",
        custom_total_label=data.get("custom_total_label") or "",
        custom_total_amount=data.get("custom_total_amount") or 0,
        custom_total_currency=data.get("custom_total_currency") or "USD",
        remarks_disclaimer=data.get("remarks_disclaimer") or "",
        issuer_company_name=data.get("issuer_company_name")
        or "OnePro Cloud Limited",
        issuer_contact_name=data["issuer_contact_name"],
        issuer_contact_email=data["issuer_contact_email"],
        issuer_contact_user_id=data.get("issuer_contact_user_id"),
        issuer_contact_title=data.get("issuer_contact_title") or "",
        issuer_signature=data.get("issuer_signature") or "",
        client_company=data["client_company"],
        contact_person=data["contact_person"],
        email=data["email"],
        billing_company=data.get("billing_company") or data["client_company"],
        billing_contact=data.get("billing_contact") or data["contact_person"],
        billing_email=data.get("billing_email") or data["email"],
        created_by_email=data.get("created_by_email"),
        source_type=data.get("source_type") or "manual",
        version_current=0,
        **totals,
    )
    quotation.save()
    for item in items_data:
        QuotationItem.objects.create(
            quotation=quotation,
            line_no=item["line_no"],
            type=coerce_item_type(item.get("type", "")),
            item_id=item.get("item_id"),
            currency=item.get("currency") or data.get("currency") or "USD",
            name=item.get("name"),
            description=strip_description_label(item.get("description")),
            price_candidate_key=candidate_key(item),
            qty=item.get("qty") or 0,
            list_price=item.get("list_price") or 0,
            discount_percent=item.get("discount_percent") or 0,
            input_decimals=item.get("input_decimals") or {},
            net_unit_price=item.get("net_unit_price") or 0,
            extended_price=item.get("extended_price") or 0,
        )
    return quotation


def _get_next_auto_quote_number(
    product_line: str,
    quote_date,
    *,
    include_drafts: bool,
) -> str:
    """Return the next number in one product-line and date sequence."""
    base = (
        f"{str(product_line or 'BDR').strip()}"
        f"{quote_date.day:02d}{quote_date.month:02d}"
        f"{quote_date.year % 100:02d}"
    )
    number_pattern = re.compile(
        rf"^{re.escape(base)}(?:\.(\d+))?(?:_R\d+)?$",
        re.IGNORECASE,
    )
    used_sequences = set()

    current_numbers = Quotation.objects.filter(
        quote_no__isnull=False,
        quote_no__gt="",
    ).exclude(status=QuoteStatus.DRAFT).values_list("quote_no", flat=True)
    draft_numbers = []
    if include_drafts:
        draft_numbers = Quotation.objects.filter(
            status=QuoteStatus.DRAFT,
            numbering_mode=QuotationNumberingMode.AUTO,
        ).exclude(draft_quote_no="").values_list(
            "draft_quote_no",
            flat=True,
        )
    historical_snapshots = QuotationVersion.objects.values_list(
        "snapshot_json",
        flat=True,
    )
    for quote_no in current_numbers:
        match = number_pattern.match(str(quote_no))
        if match:
            used_sequences.add(int(match.group(1) or 0))
    for draft_quote_no in draft_numbers:
        match = number_pattern.match(str(draft_quote_no))
        if match:
            used_sequences.add(int(match.group(1) or 0))
    for snapshot in historical_snapshots:
        if not isinstance(snapshot, dict):
            continue
        match = number_pattern.match(str(snapshot.get("quote_no") or ""))
        if match:
            used_sequences.add(int(match.group(1) or 0))

    if not used_sequences:
        return base
    suffix = 1
    while suffix in used_sequences:
        suffix += 1
    return f"{base}.{suffix}"


def get_next_auto_quote_number(product_line: str, quote_date) -> str:
    """Return the next formal number for a product line and date."""
    return _get_next_auto_quote_number(
        product_line,
        quote_date,
        include_drafts=False,
    )


def get_next_auto_draft_quote_number(product_line: str, quote_date) -> str:
    """Return the next preview number, including existing auto drafts."""
    return _get_next_auto_quote_number(
        product_line,
        quote_date,
        include_drafts=True,
    )


def formalize_quotation(
    quotation: Quotation,
    *,
    operator_email: str | None,
    notes: str,
    status: str = QuoteStatus.GENERATED,
    numbering_mode: str | None = None,
    draft_quote_no: str | None = None,
    saver=None,
    defer_approval=False,
) -> Quotation:
    """Assign a formal number and create the first formal version."""
    from quotation.services.approvals import submit_version

    require_writer(saver)
    with transaction.atomic():
        locked = (
            Quotation.objects.select_for_update()
            .filter(pk=quotation.pk)
            .first()
        )
        if locked is None:
            raise QuotationNotFoundError("quotation not found")
        if locked.status != QuoteStatus.DRAFT and locked.quote_no and locked.version_current:
            version = current_version(locked)
            if version and version.approval_status == QuoteApprovalStatus.UNSUBMITTED:
                submit_version(locked, version, saver, defer=defer_approval)
                locked.approval_submitted = True
            else:
                locked.approval_submitted = False
            return locked
        contact = {}
        if saver is not None:
            contact = quotation_saver_contact(saver)
            contact.update(quotation_seller_details(locked, {}, saver))
            locked.issuer_contact_user_id = saver.pk
            for field, value in contact.items():
                setattr(locked, field, value)
        mode = numbering_mode or locked.numbering_mode
        candidate = (
            locked.draft_quote_no or locked.quote_no
            if draft_quote_no is None
            else draft_quote_no
        )
        candidate = str(candidate or "").strip()
        if mode not in QuotationNumberingMode.values:
            raise ValueError("invalid numbering mode")
        if status not in QuoteStatus.values or status == QuoteStatus.DRAFT:
            raise ValueError("invalid formal quotation status")

        was_draft = locked.status == QuoteStatus.DRAFT
        if locked.source_type == QuotationSourceType.MANUAL and (
            was_draft or not locked.version_current
        ):
            validate_manual_items(locked.items.all())
        if was_draft or not locked.quote_no:
            if mode == QuotationNumberingMode.AUTO:
                quote_no = get_next_auto_quote_number(
                    locked.product_line,
                    locked.quote_date,
                )
            elif candidate:
                quote_no = candidate
            else:
                raise ValueError("quote_no is required for custom numbering")
            locked.quote_no = quote_no

        locked.draft_quote_no = ""
        locked.numbering_mode = mode
        locked.status = status
        locked.save(
            update_fields=[
                "quote_no",
                "draft_quote_no",
                "numbering_mode",
                "status",
                *contact.keys(),
                *(["issuer_contact_user_id"] if saver is not None else []),
                "updated_at",
            ]
        )
        version = create_version_snapshot(
            locked,
            operator_email=operator_email,
            notes=notes,
        )
        submit_version(locked, version, saver, defer=defer_approval)
        quotation.refresh_from_db()
        quotation.approval_submitted = True
        return quotation


def copy_quotation(
    quotation: Quotation,
    *,
    saver,
) -> Quotation:
    """Create an editable draft copy without historical artifacts."""
    contact = quotation_saver_contact(saver)
    details = quotation_seller_details(quotation, {}, saver)
    copy_date = timezone.localdate()
    quote_no = get_next_auto_draft_quote_number(
        quotation.product_line,
        copy_date,
    )
    validate_manual_items(quotation.items.all())
    copied = Quotation.objects.create(
        quote_no=None,
        draft_quote_no=quote_no,
        numbering_mode=QuotationNumberingMode.AUTO,
        status=QuoteStatus.DRAFT,
        source_type="manual",
        product_line=quotation.product_line,
        product_line_name=quotation.product_line_name,
        project_name=quotation.project_name,
        currency=quotation.currency,
        payment_term_option=quotation.payment_term_option,
        payment_terms=quotation.payment_terms,
        quote_date=copy_date,
        expire_date=copy_date + timedelta(days=30),
        tax_label=quotation.tax_label,
        tax_calculation_mode=quotation.tax_calculation_mode,
        vat_rate=quotation.vat_rate,
        input_decimals=quotation.input_decimals,
        hide_zero_vat_subtotal=True,
        deduction_amount=quotation.deduction_amount,
        vat_amount=quotation.vat_amount,
        software_subtotal=quotation.software_subtotal,
        others_subtotal=quotation.others_subtotal,
        subtotal_before_vat=quotation.subtotal_before_vat,
        grand_total=quotation.grand_total,
        custom_total_label=quotation.custom_total_label,
        custom_total_amount=quotation.custom_total_amount,
        custom_total_currency=quotation.custom_total_currency,
        remarks_disclaimer=quotation.remarks_disclaimer,
        issuer_company_name=quotation.issuer_company_name,
        issuer_contact_name=contact["issuer_contact_name"],
        issuer_contact_email=contact["issuer_contact_email"],
        issuer_contact_user_id=saver.pk,
        issuer_contact_title=details["issuer_contact_title"],
        issuer_signature=details["issuer_signature"],
        client_company=quotation.client_company,
        contact_person=quotation.contact_person,
        email=quotation.email,
        billing_company=quotation.billing_company,
        billing_contact=quotation.billing_contact,
        billing_email=quotation.billing_email,
        created_by_email=contact["issuer_contact_email"],
        version_current=0,
    )
    QuotationItem.objects.bulk_create(
        [
            QuotationItem(
                quotation=copied,
                line_no=item.line_no,
                type=item.type,
                item_id=item.item_id,
                currency=item.currency or quotation.currency or "USD",
                name=item.name,
                description=item.description,
                price_candidate_key=candidate_key(item),
                qty=item.qty,
                list_price=item.list_price,
                discount_percent=item.discount_percent,
                input_decimals=canonical_quantity_inputs(item),
                net_unit_price=item.net_unit_price,
                extended_price=item.extended_price,
            )
            for item in quotation.items.all()
        ]
    )
    return copied


def replace_items(
    quotation: Quotation, items_data: list[dict[str, Any]]
) -> None:
    quotation.items.all().delete()
    for item in items_data:
        QuotationItem.objects.create(
            quotation=quotation,
            line_no=item["line_no"],
            type=coerce_item_type(item.get("type", "")),
            item_id=item.get("item_id"),
            currency=item.get("currency") or quotation.currency or "USD",
            name=item.get("name"),
            description=strip_description_label(item.get("description")),
            price_candidate_key=candidate_key(item),
            qty=item.get("qty") or 0,
            list_price=item.get("list_price") or 0,
            discount_percent=item.get("discount_percent") or 0,
            input_decimals=item.get("input_decimals") or {},
            net_unit_price=item.get("net_unit_price") or 0,
            extended_price=item.get("extended_price") or 0,
        )


def update_quotation(
    quotation_id: str,
    data: dict[str, Any],
    *,
    operator_email: str | None,
    notes: str,
    saver=None,
    defer_approval=False,
) -> tuple[Quotation, QuotationVersion | None, bool]:
    """Apply a quotation update and atomically record formal changes."""
    from quotation.services.approvals import submit_version

    with transaction.atomic():
        locked = (
            Quotation.objects.select_for_update()
            .filter(pk=quotation_id)
            .first()
        )
        if locked is None:
            raise QuotationNotFoundError("quotation not found")
        require_editable(locked)

        requested_quote_no = data.get("quote_no")
        if (
            is_formal_quotation(locked.status)
            and requested_quote_no
            and not _formal_quote_number_is_known(
                locked,
                requested_quote_no,
            )
        ):
            raise FormalQuotationNumberError(
                "formal quotation number cannot be replaced"
            )

        previous_status = locked.status
        previous_content = quotation_business_signature(locked)
        previous_formal = is_formal_quotation(previous_status)
        target_status = data.get("status", previous_status)
        if target_status != previous_status:
            if previous_formal and target_status != QuoteStatus.CANCELLED:
                require_release(locked)
            if (previous_formal and target_status == QuoteStatus.DRAFT
                or not previous_formal and target_status not in {
                    QuoteStatus.DRAFT, QuoteStatus.GENERATED,
                }):
                raise ApprovalBlocked()
        numbering_mode = data.get(
            "numbering_mode",
            locked.numbering_mode,
        )
        if numbering_mode not in QuotationNumberingMode.values:
            raise ValueError("invalid numbering mode")

        draft_scope_changed = (
            data.get("product_line", locked.product_line)
            != locked.product_line
            or data.get("quote_date", locked.quote_date)
            != locked.quote_date
        )
        switched_to_auto = (
            numbering_mode == QuotationNumberingMode.AUTO
            and locked.numbering_mode != QuotationNumberingMode.AUTO
        )

        previous_draft_no = locked.draft_quote_no
        previous_numbering_mode = locked.numbering_mode
        seller_details = (
            quotation_seller_details(locked, data, saver)
            if saver is not None
            else {}
        )
        for field in QUOTATION_BUSINESS_FIELDS:
            if field in data:
                setattr(locked, field, data[field])
        locked.status = target_status

        draft_candidate = data.get("draft_quote_no")
        if draft_candidate is None:
            draft_candidate = requested_quote_no
        if draft_candidate is None:
            draft_candidate = locked.draft_quote_no or locked.quote_no
        draft_candidate = str(draft_candidate or "").strip()

        if target_status == QuoteStatus.DRAFT:
            if numbering_mode == QuotationNumberingMode.AUTO and (
                not locked.draft_quote_no
                or draft_scope_changed
                or switched_to_auto
            ):
                draft_candidate = get_next_auto_draft_quote_number(
                    data.get("product_line", locked.product_line),
                    data.get("quote_date", locked.quote_date),
                )
            locked.quote_no = None
            locked.draft_quote_no = draft_candidate
            locked.numbering_mode = numbering_mode
        elif not previous_formal:
            if numbering_mode == QuotationNumberingMode.AUTO:
                locked.quote_no = get_next_auto_quote_number(
                    locked.product_line,
                    locked.quote_date,
                )
            elif draft_candidate:
                locked.quote_no = draft_candidate
            else:
                raise ValueError("quote_no is required for custom numbering")
            locked.draft_quote_no = ""
            locked.numbering_mode = numbering_mode

        incoming_items = data.get("items")
        previous_items = []
        if incoming_items is not None:
            previous_items = list(locked.items.all())
            if locked.source_type == QuotationSourceType.MANUAL:
                validate_manual_items(incoming_items)
            replace_items(locked, incoming_items)
            current_items = list(locked.items.order_by("line_no", "id"))
        else:
            current_items = list(locked.items.order_by("line_no", "id"))

        if (
            "items" in data
            or "vat_rate" in data
            or "tax_calculation_mode" in data
            or "deduction_amount" in data
        ):
            total_items = [
                item
                if not isinstance(item, dict)
                else type("Item", (), item)()
                for item in current_items
            ]
            totals = calculate_totals(
                total_items,
                Decimal(str(locked.vat_rate)),
                tax_mode=locked.tax_calculation_mode,
                deduction_amount=Decimal(
                    str(locked.deduction_amount or 0)
                ),
            )
            for field, value in totals.items():
                setattr(locked, field, value)

        current_content = quotation_business_signature(
            locked,
            items=current_items,
        )
        content_changed = previous_content != current_content
        current_formal = is_formal_quotation(target_status)
        became_formal = not previous_formal and current_formal

        draft_number_changed = target_status == QuoteStatus.DRAFT and (
            previous_draft_no != locked.draft_quote_no
            or previous_numbering_mode != locked.numbering_mode
        )
        if saver is not None and (
            content_changed or draft_number_changed
            or (became_formal and target_status == QuoteStatus.GENERATED)
        ):
            contact = quotation_saver_contact(saver)
            locked.issuer_contact_user_id = saver.pk
            for field, value in {**contact, **seller_details}.items():
                setattr(locked, field, value)

        if previous_formal and current_formal and content_changed:
            locked.quote_no = get_next_revision_quote_number(
                locked.quote_no,
                quotation=locked,
            )

        locked.save()
        version = None
        if current_formal and (became_formal or content_changed):
            require_writer(saver)
            if locked.source_type == QuotationSourceType.MANUAL:
                validate_manual_items(current_items)
            previous_version_no = locked.version_current
            version = create_version_snapshot(
                locked,
                operator_email=operator_email,
                notes=notes,
            )
            if (version.version_no != previous_version_no
                and target_status != QuoteStatus.CANCELLED):
                submit_version(locked, version, saver, defer=defer_approval)
        if (
            incoming_items is not None
            and locked.source_type == QuotationSourceType.MANUAL
        ):
            remember_description_prices(
                saver, incoming_items, locked.currency, previous_items,
            )
        return locked, version, content_changed


def _snapshots_match(left: Any, right: Any) -> bool:
    """Compare snapshots while accepting pre-contract historical rows."""
    if not isinstance(left, dict) or not isinstance(right, dict):
        return left == right
    left_without_version = dict(left)
    right_without_version = dict(right)
    left_without_version.pop("version_no", None)
    right_without_version.pop("version_no", None)
    for snapshot in (left_without_version, right_without_version):
        if snapshot.get("hide_zero_vat_subtotal") is False:
            snapshot.pop("hide_zero_vat_subtotal")
        items = snapshot.get("items")
        if isinstance(items, list):
            snapshot["items"] = [
                {
                    key: value
                    for key, value in item.items()
                    if key != "id"
                }
                if isinstance(item, dict)
                else item
                for item in items
            ]
    return left_without_version == right_without_version


def create_version_snapshot(
    quotation: Quotation,
    operator_email: str | None,
    notes: str,
    source_totals: dict[str, Any] | None = None,
    preserve_legacy=False,
) -> QuotationVersion:
    """Persist a full quote snapshot as the next version row."""
    with transaction.atomic():
        locked = Quotation.objects.select_for_update().get(pk=quotation.pk)
        line_items = list(locked.items.all())
        totals = calculate_totals(
            line_items,
            Decimal(str(locked.vat_rate or 0)),
            tax_mode=locked.tax_calculation_mode,
            deduction_amount=Decimal(
                str(locked.deduction_amount or 0)
            ),
        )
        for field in ("subtotal_before_vat", "vat_amount", "grand_total"):
            if source_totals and source_totals.get(field) not in (None, ""):
                totals[field] = round_money(
                    Decimal(str(source_totals[field]))
                )
        for key, value in totals.items():
            setattr(locked, key, value)
        locked.save(update_fields=[*totals.keys(), "updated_at"])

        latest = (
            QuotationVersion.objects.filter(quotation=locked)
            .order_by("-version_no")
            .first()
        )
        snapshot = build_quotation_snapshot(locked, items=line_items)
        if (
            latest
            and latest.status == locked.status
            and _snapshots_match(latest.snapshot_json, snapshot)
        ):
            locked.version_current = latest.version_no
            locked.save(update_fields=["version_current", "updated_at"])
            version = latest
        else:
            next_version_no = (latest.version_no + 1) if latest else 1
            snapshot["version_no"] = next_version_no
            version = QuotationVersion.objects.create(
                quotation=locked,
                version_no=next_version_no,
                status=locked.status,
                approval_status=(
                    QuoteApprovalStatus.LEGACY
                    if locked.source_type == QuotationSourceType.DOCUMENT_IMPORT
                    or (preserve_legacy and locked.legacy_release
                        and not locked.version_current)
                    else QuoteApprovalStatus.UNSUBMITTED
                ),
                notes=(notes or "")[:2000],
                snapshot_json=snapshot,
                operator_email=operator_email,
            )
            locked.version_current = next_version_no
            locked.save(update_fields=["version_current", "updated_at"])

        quotation.version_current = locked.version_current
        for key, value in totals.items():
            setattr(quotation, key, value)
        return version
