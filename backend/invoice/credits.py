"""Credit notes scoped to the original invoice."""

from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from invoice.models import (
    CreditNote,
    CreditSequence,
    Invoice,
    InvoiceDocumentKind,
    InvoiceStatus,
)
from invoice.permissions import (
    HasInvoiceCreditAccess,
    InvoiceCapability,
    has_invoice_capability,
    invoice_visibility_filter,
)
from invoice.services.credit_pdf import render_credit_pdf
from invoice.services.pdf_renderer import (
    InvoicePdfRenderError,
    validate_signature_data_url,
)
from quotation.audit import record_audit_event
from quotation.models import AuditEvent

CENT = Decimal("0.01")
ELIGIBLE_STATES = (InvoiceStatus.ISSUED, InvoiceStatus.PAID)


EDITABLE = frozenset("""
seller_name seller_address seller_tax_id seller_email seller_website
customer_name customer_address customer_tax_id customer_contact_person
customer_contact_phone customer_contact_email contact_person contact_email
contract_number purchase_order_no remarks bank_account_name bank_name bank_address
bank_account_number bank_code bank_branch_code bank_swift_code
remittance_instruction
""".split())


class CreditLine(serializers.Serializer):
    product_name = serializers.CharField(max_length=255, allow_blank=True)
    description = serializers.CharField(max_length=4000, allow_blank=True)
    quantity = serializers.DecimalField(
        max_digits=18, decimal_places=4, min_value=Decimal("0.0001")
    )
    unit_price = serializers.DecimalField(
        max_digits=18, decimal_places=4, min_value=Decimal(0)
    )

    def validate(self, attrs):
        if not (attrs["product_name"] or attrs["description"]):
            raise serializers.ValidationError(
                "Enter a product or description."
            )
        return attrs


class Adjustment(serializers.Serializer):
    fields_override = serializers.DictField(
        child=serializers.CharField(allow_blank=True, max_length=4000),
        required=False,
    )
    lines = CreditLine(many=True, required=False, max_length=200)

    def validate_fields_override(self, fields):
        if fields.get("invoice_date"):
            fields["invoice_date"] = (
                serializers.DateField()
                .run_validation(fields["invoice_date"])
                .isoformat()
            )
        if fields.keys() - EDITABLE - {"invoice_date"}:
            raise serializers.ValidationError("Invalid credit note field.")
        return fields

    amount = serializers.DecimalField(
        max_digits=18,
        decimal_places=2,
        min_value=CENT,
        required=False,
    )
    reason = serializers.CharField(max_length=500, required=False)
    description = serializers.CharField(
        max_length=500,
        allow_blank=True,
        default="",
    )
    terms = serializers.CharField(
        max_length=2000,
        allow_blank=True,
        default="",
    )
    issue_date = serializers.DateField(default=timezone.localdate)
    expected_total = serializers.DecimalField(
        max_digits=18, decimal_places=2, required=False
    )
    draft_id = serializers.UUIDField(required=False)
    request_key = serializers.UUIDField(required=False)
    action = serializers.ChoiceField(
        choices=["draft", "issue", "delete"],
        default="issue",
    )
    full = serializers.BooleanField(default=False)
    language = serializers.ChoiceField(choices=["en", "zh-CN"], default="en")
    signatory_name = serializers.CharField(
        max_length=120, required=False, allow_blank=True
    )
    signatory_title = serializers.CharField(
        max_length=120, required=False, allow_blank=True
    )
    issuer_signature = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=settings.INVOICE_MAX_SIGNATURE_LENGTH,
    )

    def validate_issuer_signature(self, value):
        try:
            return validate_signature_data_url(value)
        except InvoicePdfRenderError as exc:
            raise serializers.ValidationError(str(exc)) from exc


def original(invoice, *, document=True):
    source = dict(
        id=str(invoice.pk),
        invoice_no=invoice.invoice_no,
        revision_no=invoice.revision_no,
        customer_name=invoice.customer_name,
        customer_address=invoice.customer_address,
        customer_tax_id=invoice.customer_tax_id,
        seller_name=invoice.seller_name,
        seller_address=invoice.seller_address,
        seller_tax_id=invoice.seller_tax_id,
        invoice_date=str(invoice.invoice_date or ""),
        currency=invoice.currency,
        tax_label=invoice.tax_label,
        tax_rate=str(invoice.tax_rate),
        total=str(invoice.total_amount),
    )
    if document:
        source.update(
            seller_website=invoice.seller_website,
            seller_email=invoice.seller_email,
            customer_contact_person=invoice.customer_contact_person,
            customer_contact_email=invoice.customer_contact_email,
            customer_contact_phone=invoice.customer_contact_phone,
            contact_person=invoice.contact_person,
            contact_email=invoice.contact_email,
            purchase_order_no=invoice.purchase_order_no,
            remarks=invoice.remarks,
            bank_account_name=invoice.bank_account_name,
            bank_name=invoice.bank_name,
            bank_address=invoice.bank_address,
            bank_account_number=invoice.bank_account_number,
            bank_code=invoice.bank_code,
            bank_branch_code=invoice.bank_branch_code,
            bank_swift_code=invoice.bank_swift_code,
            remittance_instruction=invoice.remittance_instruction,
            signatory_name=invoice.signatory_name,
            signatory_title=invoice.signatory_title,
        )
    return source


def entry(row, *, include_signature=True):
    source = (
        row.invoice_snapshot if row.invoice_snapshot else original(row.invoice)
    )
    result = dict(
        id=str(row.pk),
        number=row.number or "",
        date=str(row.issue_date or row.created_at.date()),
        invoice=source,
        currency=source["currency"],
        amount=str(row.amount),
        base=str(row.amount - row.tax),
        tax=str(row.tax),
        reason=row.reason,
        description=row.description,
        terms=row.terms,
        full=row.full,
        language=row.language,
        state="draft" if row.draft else "void" if row.voided_at else "issued",
        voided=row.voided_at,
        void_reason=row.void_reason,
        pdf_available=not row.draft,
        signatory_name=row.signatory_name,
        signatory_title=row.signatory_title,
    )
    if include_signature:
        result["issuer_signature"] = row.issuer_signature
    if hasattr(row, "has_signature"):
        result["has_signature"] = row.has_signature
    return result


def used_credit(invoice):
    return invoice.credits.filter(
        draft=False, voided_at__isnull=True
    ).aggregate(total=Sum("amount"))["total"] or Decimal(0)


def summary(invoice):
    credited = used_credit(invoice)
    remaining = invoice.total_amount - credited
    return dict(
        invoice=original(invoice),
        items=[
            dict(
                product_name=item.product_name,
                description=item.description,
                quantity=str(item.quantity),
                unit_price=str(item.unit_price),
            )
            for item in invoice.items.order_by("line_no")
        ],
        total=str(invoice.total_amount),
        credited=str(credited),
        remaining=str(remaining),
        currency=invoice.currency,
        notes=[
            entry(r, include_signature=False)
            for r in invoice.credits.defer(
                "issued_pdf", "issuer_signature"
            ).order_by("-created_at")
        ],
    )


def eligible(invoice):
    return (
        invoice.status in ELIGIBLE_STATES
        and invoice.document_kind == InvoiceDocumentKind.INVOICE
    )


def credit_list_summaries(invoices):
    """Aggregate effective credits for one already-authorized page."""
    originals = [invoice for invoice in invoices if eligible(invoice)]
    if not originals:
        return {}
    totals = {
        row["invoice_id"]: row["credited"]
        for row in CreditNote.objects.filter(
            invoice_id__in=[invoice.pk for invoice in originals],
            draft=False,
            voided_at__isnull=True,
        )
        .values("invoice_id")
        .annotate(credited=Sum("amount"))
    }
    summaries = {}
    for invoice in originals:
        credited = totals.get(invoice.pk, Decimal(0))
        summaries[str(invoice.pk)] = {
            "credited": str(credited),
            "remaining": str(invoice.total_amount - credited),
        }
    return summaries


def save_note(invoice, user, data):
    """Issue or save a draft while the caller holds the invoice lock."""
    action = data["action"]
    row = None
    if data.get("draft_id"):
        row = get_object_or_404(invoice.credits, pk=data["draft_id"])
    elif data.get("request_key"):
        row = invoice.credits.filter(
            request_key=data["request_key"],
        ).first()
    elif action != "delete":
        raise serializers.ValidationError({"request_key": "Required."})

    if row and not row.draft:
        if action == "issue" and not row.voided_at:
            return row, False
        raise serializers.ValidationError("A formal credit cannot be edited.")
    expected = data.get("expected_total")
    if expected is not None:
        if not row or not row.draft or row.amount != expected:
            raise serializers.ValidationError("Refresh the draft.")
        if action == "issue":
            # Issue the stored draft without replacing its lines or signature.
            data = dict(
                amount=row.amount - row.tax,
                full=row.full,
                reason=row.reason,
                description=row.description,
                terms=row.terms,
                issue_date=row.issue_date or timezone.localdate(),
            )
    if action == "delete":
        if not row:
            raise serializers.ValidationError("Select a draft.")
        return row, True
    if not eligible(invoice):
        raise serializers.ValidationError("Select an issued invoice.")
    if row is None:
        row = CreditNote(
            invoice=invoice,
            creator=user,
            request_key=data["request_key"],
        )
    left = invoice.total_amount - used_credit(invoice)
    rate = invoice.tax_rate / 100
    if data["full"]:
        base = (left / (1 + rate)).quantize(CENT, ROUND_HALF_UP)
        total = left
    else:
        base = data.get("amount", Decimal(0))
        total = base + (base * rate).quantize(CENT, ROUND_HALF_UP)
    if expected is not None and total != expected:
        raise serializers.ValidationError("Review the changed balance.")
    if total <= 0 or base <= 0 or total > left or not data.get("reason"):
        raise serializers.ValidationError("Invalid credit amount or reason.")
    snapshot = original(invoice)
    previous = row.invoice_snapshot or {}
    snapshot.update(
        {key: previous[key] for key in EDITABLE if key in previous}
    )
    changes = data.get("fields_override", {}).copy()
    if invoice.invoice_date:
        changes.pop("invoice_date", None)
    elif "invoice_date" in previous:
        snapshot["invoice_date"] = previous["invoice_date"]
    snapshot.update(changes)
    if "lines" in data:
        lines = []
        for item in data["lines"]:
            quantity = item["quantity"]
            price = item["unit_price"]
            if quantity * price >= Decimal("1e16"):
                raise serializers.ValidationError("Line total too large.")
            extended = (quantity * price).quantize(CENT, ROUND_HALF_UP)
            lines.append(
                dict(
                    product_name=item["product_name"],
                    description=item["description"],
                    quantity=format(quantity.normalize(), "f"),
                    unit_price=str(price),
                    extended=str(extended),
                )
            )
    else:
        lines = previous.get("lines", [])
    if lines and sum(Decimal(item["extended"]) for item in lines) != base:
        raise serializers.ValidationError(
            "Line totals must match the credit amount."
        )
    snapshot["lines"] = lines
    row.invoice_snapshot = snapshot
    row.amount = total
    row.tax = total - base
    row.reason = data["reason"]
    row.description = data["description"]
    row.terms = data["terms"]
    row.issue_date = data["issue_date"]
    row.full = data["full"]
    row.language = "en"
    for field in ("signatory_name", "signatory_title", "issuer_signature"):
        if field in data:
            setattr(row, field, data[field])
        elif field != "issuer_signature" and not previous:
            setattr(row, field, getattr(invoice, field))
    snapshot.update(
        signatory_name=row.signatory_name, signatory_title=row.signatory_title
    )
    row.draft = action == "draft"
    if not row.draft:
        missing = {
            field: "Required to issue a credit note."
            for field in (
                "signatory_name",
                "signatory_title",
                "issuer_signature",
            )
            if not getattr(row, field, "").strip()
        }
        if missing:
            raise serializers.ValidationError(missing)
        month = row.issue_date.strftime("%Y%m")
        seq, _ = CreditSequence.objects.select_for_update().get_or_create(
            month=month,
        )
        seq.last += 1
        seq.save(update_fields=["last"])
        # Serialize all issues in the month, including across invoices.
        prefix = row.issue_date.strftime("CN_%d%m%y")
        existing = set(
            CreditNote.objects.filter(number__startswith=prefix).values_list(
                "number", flat=True
            )
        )
        number = prefix
        suffix = 2
        while number in existing:
            number = f"{prefix}_{suffix:02d}"
            suffix += 1
        row.number = number
    row.save()
    if not row.draft:
        row.issued_pdf = render_credit_pdf(entry(row))
        row.save(update_fields=["issued_pdf"])
    return row, True


class CreditView(APIView):
    permission_classes = [HasInvoiceCreditAccess]

    def visible(self, request):
        return Invoice.objects.filter(invoice_visibility_filter(request.user))

    def get(self, request, invoice_id=None, note_id=None):
        invoices = self.visible(request)
        if invoice_id:
            return Response(
                summary(get_object_or_404(invoices, pk=invoice_id))
            )
        notes = (
            CreditNote.objects.filter(invoice__in=invoices)
            .select_related(
                "invoice",
            )
            .defer("issued_pdf")
        )
        if note_id:
            return Response(entry(get_object_or_404(notes, pk=note_id)))
        params = request.query_params
        if params.get("sources"):
            sources = invoices.filter(
                status__in=ELIGIBLE_STATES,
                document_kind=InvoiceDocumentKind.INVOICE,
            ).order_by("-invoice_date", "invoice_no")
            return Response([original(i, document=False) for i in sources])
        q = params.get("q", "").strip()
        if q:
            notes = notes.filter(
                Q(invoice__invoice_no__icontains=q)
                | Q(invoice__customer_name__icontains=q)
                | Q(invoice_snapshot__invoice_no__icontains=q)
                | Q(invoice_snapshot__customer_name__icontains=q)
                | Q(number__icontains=q)
            )
        if params.get("currency"):
            notes = notes.filter(
                Q(draft=True, invoice__currency=params["currency"])
                | Q(draft=False, invoice_snapshot__currency=params["currency"])
            )
        if params.get("date"):
            date = serializers.DateField().run_validation(params["date"])
            notes = notes.filter(
                Q(issue_date=date) | Q(issue_date=None, created_at__date=date)
            )
        state = params.get("state")
        if state:
            if state not in {"draft", "issued", "void"}:
                raise serializers.ValidationError({"state": "Invalid state."})
            notes = notes.filter(
                draft=state == "draft",
                voided_at__isnull=state != "void",
            )
        page = Paginator(
            notes.defer("issuer_signature")
            .annotate(has_signature=~Q(issuer_signature=""))
            .order_by("-created_at", "pk"),
            25,
        ).get_page(
            params.get("page"),
        )
        return Response(
            dict(
                page=page.number,
                pages=page.paginator.num_pages,
                count=page.paginator.count,
                items=[entry(r, include_signature=False) for r in page],
            )
        )

    @transaction.atomic
    def post(self, request, invoice_id=None, note_id=None):
        if not invoice_id:
            return Response(status=405)
        invoice = get_object_or_404(
            self.visible(request).select_for_update(),
            pk=invoice_id,
        )
        serializer = Adjustment(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        action = "void" if note_id else data["action"]
        if action in {"issue", "void"} and not has_invoice_capability(
            request.user,
            InvoiceCapability.ISSUE,
        ):
            raise PermissionDenied()
        changed = True
        if note_id:
            row = get_object_or_404(invoice.credits, pk=note_id, draft=False)
            if row.voided_at:
                changed = False
            else:
                if not data.get("reason"):
                    raise serializers.ValidationError("Void reason required.")
                row.voided_at = timezone.now()
                row.voided_by = request.user
                row.void_reason = data["reason"]
                row.save(
                    update_fields=[
                        "voided_at",
                        "voided_by",
                        "void_reason",
                    ]
                )
        else:
            row, changed = save_note(invoice, request.user, data)
        if changed:
            record_audit_event(
                request=request,
                module="invoice",
                action=action,
                result=AuditEvent.RESULT_SUCCEEDED,
                target_type="credit_note",
                target_id=str(row.pk),
                target_label=row.number or invoice.invoice_no,
                summary=row.void_reason or row.reason,
                after_summary={
                    "amount": str(row.amount),
                    "currency": invoice.currency,
                },
            )
        note = entry(row)
        if action == "delete":
            row.delete()
            note = None
        return Response(dict(summary(invoice), note=note))


class CreditPdfView(CreditView):
    @transaction.atomic
    def get(self, request, note_id):
        invoice_ids = self.visible(request).values("pk")
        row = get_object_or_404(
            CreditNote.objects.select_for_update().filter(
                invoice_id__in=invoice_ids,
                draft=False,
            ),
            pk=note_id,
        )
        if row.issued_pdf is None:
            # Legacy notes were frozen by the additive migration.
            row.issued_pdf = render_credit_pdf(entry(row))
            row.save(update_fields=["issued_pdf"])
        response = HttpResponse(
            bytes(row.issued_pdf),
            content_type="application/pdf",
        )
        response["Content-Disposition"] = (
            f'attachment; filename="{row.number}.pdf"'
        )
        return response
