"""Convert a released quote snapshot without recalculating the quotation."""

from decimal import Decimal

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from invoice.models import Invoice, InvoiceStatus
from invoice.permissions import (
    InvoiceCapability,
    has_invoice_capability,
    invoice_visibility_filter,
)
from invoice.serializers import InvoiceSerializer
from quotation.access import can_access_quotation
from quotation.models import Quotation
from quotation.services.approval_gate import (
    ApprovalBlocked,
    current_version,
    require_release,
    require_writer,
)


@transaction.atomic
def convert_quotation(request, quote_id, revision):
    """Create or return the invoice draft linked to this exact version."""
    actor = request.user
    require_writer(actor)
    if not has_invoice_capability(actor, InvoiceCapability.EDIT):
        raise PermissionDenied("Invoice edit permission is required.")
    quote = get_object_or_404(
        Quotation.objects.select_for_update(), pk=quote_id
    )
    if not can_access_quotation(actor, quote):
        raise PermissionDenied()
    version = current_version(quote)
    if not version or version.version_no != revision:
        raise ApprovalBlocked("stale_quotation_revision")
    require_release(quote, version)
    existing = Invoice.objects.filter(approved_quote_revision=version).first()
    if existing:
        if not Invoice.objects.filter(
            invoice_visibility_filter(actor),
            pk=existing.pk,
        ).exists():
            raise PermissionDenied()
        return existing, False
    quote_data = version.snapshot_json
    items = quote_data.get("items") or []
    if (
        not items
        or Decimal(quote_data.get("deduction_amount") or "0") != 0
        or quote_data.get("tax_calculation_mode") == "subtract"
        and Decimal(quote_data["vat_amount"]) != 0
        or any(item["currency"] != quote_data["currency"] for item in items)
    ):
        raise ApprovalBlocked("invoice_conversion_unsupported_totals")
    serializer = InvoiceSerializer(
        data={
            "invoice_date": timezone.localdate(),
            "status": InvoiceStatus.DRAFT,
            "product_line": quote_data["product_line"],
            "currency": quote_data["currency"],
            "customer_name": quote_data.get("billing_company")
            or quote_data["client_company"],
            "customer_contact_person": quote_data.get("billing_contact")
            or quote_data["contact_person"],
            "customer_contact_email": quote_data.get("billing_email")
            or quote_data["email"],
            "seller_name": quote_data["issuer_company_name"],
            "seller_email": quote_data["issuer_contact_email"],
            "payment_terms": quote_data["payment_terms"],
            "tax_label": quote_data["tax_label"],
            "tax_rate": quote_data["vat_rate"],
            "items": [
                {
                    "line_no": item["line_no"],
                    "product_name": item["name"] or item["description"],
                    "description": item["description"] or "",
                    "quantity": item["qty"],
                    "unit_price": item["net_unit_price"],
                }
                for item in items
            ],
        },
        context={"request": request},
    )
    serializer.is_valid(raise_exception=True)
    invoice = serializer.save(approved_quote_revision=version)
    if any(
        getattr(invoice, dest) != Decimal(quote_data[source])
        for dest, source in (
            ("subtotal_amount", "subtotal_before_vat"),
            ("tax_amount", "vat_amount"),
            ("total_amount", "grand_total"),
        )
    ) or any(
        line.net_amount != Decimal(item["extended_price"])
        for line, item in zip(
            invoice.items.order_by("line_no"),
            sorted(items, key=lambda item: item["line_no"]),
        )
    ):
        raise ApprovalBlocked("invoice_conversion_unsupported_totals")
    return invoice, True
