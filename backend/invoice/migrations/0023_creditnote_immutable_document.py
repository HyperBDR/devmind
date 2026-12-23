from decimal import ROUND_HALF_UP, Decimal

from django.db import migrations, models


def freeze_existing_notes(apps, schema_editor):
    CreditNote = apps.get_model("invoice", "CreditNote")
    fields = (
        "id",
        "invoice_no",
        "revision_no",
        "seller_name",
        "seller_address",
        "seller_tax_id",
        "customer_name",
        "customer_address",
        "customer_tax_id",
        "invoice_date",
        "currency",
        "tax_label",
        "tax_rate",
        "total_amount",
    )
    for note in (
        CreditNote.objects.filter(draft=False)
        .select_related("invoice")
        .iterator()
    ):
        invoice = note.invoice
        snapshot = {}
        for field in fields:
            value = getattr(invoice, field)
            snapshot[field] = str(value) if value is not None else ""
        snapshot["total"] = snapshot.pop("total_amount")
        note.invoice_snapshot = snapshot
        # Preserve the historic displayed number and entered gross amount.
        if not note.number:
            note.number = "CN-" + note.pk.hex[:12].upper()
            # The original UI accepted a gross amount. Derive its tax split
            # without changing the posted credit or original invoice total.
            rate = Decimal(invoice.tax_rate) / 100
            base = (note.amount / (1 + rate)).quantize(
                Decimal("0.01"),
                ROUND_HALF_UP,
            )
            note.tax = note.amount - base
        note.save(update_fields=["invoice_snapshot", "number", "tax"])


class Migration(migrations.Migration):
    dependencies = [
        ("invoice", "0022_creditsequence_creditnote_description_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="creditnote",
            name="invoice_snapshot",
            field=models.JSONField(default=dict, db_default={}),
        ),
        migrations.AddField(
            model_name="creditnote",
            name="request_key",
            field=models.UUIDField(null=True, blank=True),
        ),
        migrations.AddField(
            model_name="creditnote",
            name="full",
            field=models.BooleanField(default=False, db_default=False),
        ),
        migrations.AddField(
            model_name="creditnote",
            name="language",
            field=models.CharField(
                max_length=5, default="en", db_default="en"
            ),
        ),
        migrations.AddField(
            model_name="creditnote",
            name="issued_pdf",
            field=models.BinaryField(null=True, editable=False),
        ),
        migrations.AddConstraint(
            model_name="creditnote",
            constraint=models.UniqueConstraint(
                fields=("invoice", "request_key"),
                name="invoice_credit_request_key_unique",
            ),
        ),
        migrations.RunPython(
            freeze_existing_notes,
            migrations.RunPython.noop,
        ),
    ]
