"""Compatibility with writers still serving v1.55.9 during deployment."""

from datetime import date

from django.db import connection
from django.db.migrations.loader import MigrationLoader
from django.test import TestCase

from invoice.models import Invoice, InvoiceDocument, InvoiceItem
from quotation.models import ExportJob, Quotation, QuotationItem


class ArchiveRolloutTests(TestCase):
    def test_previous_models_can_write_after_schema_upgrade(self):
        """Old ORM inserts omit all new fields, including archive state."""
        previous = MigrationLoader(connection).project_state([
            ("invoice", "0017_invoice_tax_label"),
            ("quotation", "0039_preserve_legacy_vat_subtotal"),
        ]).apps
        invoice = previous.get_model("invoice", "Invoice").objects.create(
            invoice_no="OLD-API", invoice_date=date.today(),
        )
        line = previous.get_model("invoice", "InvoiceItem").objects.create(
            invoice=invoice, line_no=1, product_name="License",
        )
        document = previous.get_model("invoice", "InvoiceDocument")
        pdf = document.objects.create(
            invoice=invoice, file_name="old.pdf", storage_key="old.pdf",
        )
        self.assertEqual(Invoice.objects.get(pk=invoice.pk).input_decimals, {})
        self.assertEqual(
            InvoiceItem.objects.get(pk=line.pk).input_decimals, {},
        )
        self.assertEqual(
            InvoiceDocument.objects.get(pk=pdf.pk).archive_status, "",
        )

        quote = previous.get_model("quotation", "Quotation").objects.create(
            quote_no="OLD-API", quote_date=date.today(),
        )
        item = previous.get_model("quotation", "QuotationItem").objects.create(
            quotation=quote, line_no=1,
        )
        version = previous.get_model("quotation", "QuotationVersion")
        template = previous.get_model("quotation", "QuotationTemplate")
        job = previous.get_model("quotation", "ExportJob").objects.create(
            quotation=quote, quotation_version_no=1, template_version=1,
            quotation_version=version.objects.create(
                quotation=quote, version_no=1, snapshot_json={},
                status="generated",
            ),
            template=template.objects.create(name="legacy", version=1),
            idempotency_key="old-api-export", renderer_version="legacy",
        )
        self.assertEqual(Quotation.objects.get(pk=quote.pk).input_decimals, {})
        self.assertEqual(
            QuotationItem.objects.get(pk=item.pk).input_decimals, {},
        )
        self.assertFalse(ExportJob.objects.get(pk=job.pk).automatic_archive)
