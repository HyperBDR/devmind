"""Verify Credit Note issuance and original invoice history."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4

import pymupdf
from django.contrib.auth.models import User
from django.db import close_old_connections, connection
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from invoice.credits import credit_list_summaries
from invoice.models import (
    CreditNote,
    Invoice,
    InvoiceAccessGrant,
    InvoiceAccessRole,
    InvoiceDocument,
    InvoiceItem,
    InvoiceStatus,
)
from quotation.models import (
    QuotationViewPermission,
    QuotationViewPermissionTarget,
)


SIGNATURE = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwC"
    "AAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
SIGNED = {
    "signatory_name": "Test Signatory",
    "signatory_title": "Manager",
    "issuer_signature": SIGNATURE,
}


class CreditNoteTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser(
            "credit_admin",
            "credit@example.test",
            "unused",
        )
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.invoice = Invoice.objects.create(
            invoice_no="QA-CN-MYR",
            currency="MYR",
            status=InvoiceStatus.ISSUED,
            created_by=self.user,
            seller_name="OnePro Cloud Limited",
            customer_name="测试客户",
            tax_rate=Decimal("6"),
            tax_label="SST",
            subtotal_amount=Decimal("10000"),
            tax_amount=Decimal("600"),
            total_amount=Decimal("10600"),
        )
        InvoiceItem.objects.create(
            invoice=self.invoice,
            line_no=1,
            product_name="Service",
            quantity=Decimal("1"),
            unit_price=Decimal("10000"),
            net_amount=Decimal("10000"),
            tax_rate=Decimal("6"),
            tax_amount=Decimal("600"),
            total_amount=Decimal("10600"),
        )
        self.url = f"/api/v1/invoice/invoices/{self.invoice.pk}/credits"

    def save(self, amount="2000", **kwargs):
        return self.client.post(
            self.url,
            {
                "amount": amount,
                "reason": "Price adjustment",
                "description": "服务退款调整",
                "terms": "Test disclaimer",
                "request_key": str(uuid4()),
                **({} if "draft_id" in kwargs else SIGNED),
                **kwargs,
            },
            format="json",
        )

    def test_issue_requires_all_signature_fields(self):
        for field in SIGNED:
            with self.subTest(field=field):
                result = self.save(**{field: "   "})
                self.assertEqual(result.status_code, 400)
                self.assertIn(field, result.data)
        self.assertFalse(self.invoice.credits.exists())
        draft = self.save(
            action="draft",
            signatory_name="",
            signatory_title="",
            issuer_signature="",
        ).data["note"]
        ledger = self.client.get("/api/v1/invoice/credits")
        item = ledger.data["items"][0]
        self.assertFalse(item["has_signature"])
        self.assertNotIn("issuer_signature", item)
        for kwargs in ({}, {"expected_total": draft["amount"]}):
            result = self.save(draft_id=draft["id"], **kwargs)
            self.assertEqual(result.status_code, 400)
        row = self.invoice.credits.get()
        self.assertTrue(row.draft)
        self.assertFalse(row.number)
        self.assertFalse(row.issued_pdf)
        result = self.save(action="draft", draft_id=draft["id"], **SIGNED)
        self.assertEqual(result.status_code, 200)
        ledger = self.client.get("/api/v1/invoice/credits")
        self.assertTrue(ledger.data["items"][0]["has_signature"])
        result = self.save(
            draft_id=draft["id"], expected_total=draft["amount"]
        )
        self.assertEqual(result.data["note"]["state"], "issued")

    def test_editable_snapshot_and_credit_lines(self):
        source = self.client.get(self.url).data
        self.assertEqual(source["items"][0]["product_name"], "Service")
        lines = [
            dict(
                product_name="Migration",
                description="Stripe receipt",
                quantity="1018",
                unit_price="10.00",
            )
        ]
        fields = {
            "customer_name": "Corrected",
            "bank_name": "New bank",
            "remarks": "Customer reference",
            "invoice_date": "2026-07-18",
        }
        signature = SIGNATURE
        self.assertEqual(self.save("1", lines=lines).status_code, 400)
        self.assertEqual(
            self.save(fields_override={"currency": "EUR"}).status_code, 400
        )
        lines[0]["quantity"] = "90"
        lines.append(
            dict(
                product_name="Support",
                description="",
                quantity="2",
                unit_price="50",
            )
        )
        draft = self.save(
            "1000",
            action="draft",
            fields_override=fields,
            lines=lines,
            signatory_name="Test Operator",
            issuer_signature=signature,
        )
        self.assertEqual(draft.status_code, 200, draft.data)
        saved = draft.data["note"]
        self.assertEqual(saved["invoice"]["customer_name"], "Corrected")
        reopened = self.client.get(
            "/api/v1/invoice/credits/" + saved["id"]
        ).data
        self.assertEqual(reopened["invoice"]["invoice_date"], "2026-07-18")
        self.assertEqual(reopened["issuer_signature"], signature)
        self.assertEqual(len(reopened["invoice"]["lines"]), 2)
        issued = self.save("1000", draft_id=saved["id"]).data["note"]
        self.assertEqual(Decimal(issued["amount"]), Decimal("1060"))
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.customer_name, "测试客户")
        doc = CreditNote.objects.get(pk=saved["id"])
        with pymupdf.open(stream=doc.issued_pdf, filetype="pdf") as pdf:
            text = pdf[0].get_text()
            for word in (
                "Migration",
                "Stripe receipt",
                "Corrected",
                "New bank",
                "Customer reference",
                "Support",
                "Test Operator",
                "18.07.26",
            ):
                self.assertIn(word, text)

    def test_ledger_confirms_stored_draft_and_checks_balance(self):
        draft = self.save(
            action="draft", fields_override={"contract_number": "QA-1"}
        ).data["note"]
        payload = dict(
            action="issue", draft_id=draft["id"], expected_total="2120.00"
        )
        result = self.client.post(self.url, payload, format="json")
        self.assertEqual(result.status_code, 200, result.data)
        issued = result.data["note"]
        self.assertEqual(issued["state"], "issued")
        self.assertEqual(issued["invoice"]["contract_number"], "QA-1")
        self.assertEqual(issued["terms"], draft["terms"])
        self.assertEqual(issued["reason"], draft["reason"])
        self.assertEqual(Decimal(result.data["remaining"]), 8480)
        full = self.save(action="draft", full=True).data["note"]
        self.save("100")
        payload.update(draft_id=full["id"], expected_total=full["amount"])
        result = self.client.post(self.url, payload, format="json")
        self.assertEqual(result.status_code, 400)
        self.assertTrue(CreditNote.objects.get(pk=full["id"]).draft)

    def test_draft_issue_retry_void_and_pdf(self):
        draft = self.save(action="draft")
        self.assertEqual(draft.status_code, 200, draft.data)
        note_id = draft.data["note"]["id"]
        self.assertEqual(draft.data["note"]["state"], "draft")
        self.assertEqual(Decimal(draft.data["remaining"]), 10600)
        self.assertEqual(draft.data["note"]["number"], "")
        result = self.save(action="issue", draft_id=note_id)
        self.assertEqual(result.status_code, 200, result.data)
        note = result.data["note"]
        self.assertEqual(note["id"], note_id)
        self.assertEqual(Decimal(note["base"]), 2000)
        self.assertEqual(Decimal(note["tax"]), 120)
        self.assertEqual(Decimal(note["amount"]), 2120)
        self.assertEqual(Decimal(result.data["remaining"]), 8480)
        self.assertTrue(note["number"].startswith("CN_"))
        again = self.save(action="issue", draft_id=note_id)
        self.assertEqual(again.status_code, 200)
        self.assertEqual(again.data["note"]["number"], note["number"])
        self.assertEqual(CreditNote.objects.count(), 1)
        pdf_url = f"/api/v1/invoice/credits/{note_id}/pdf"
        pdf = self.client.get(pdf_url)
        self.assertEqual(pdf.status_code, 200)
        with pymupdf.open(stream=pdf.content, filetype="pdf") as doc:
            words = " ".join(" ".join(page.get_text().split()) for page in doc)
            for text in (
                "Credit Note",
                "Date",
                "Original Invoice No.",
                "Reason for Credit Note / Additional Notes:",
                "Total Credit Amount",
                "Price adjustment",
                note["number"],
                "QA-CN-MYR",
                "RM 2,120.00",
                "测试客户",
                "Test disclaimer",
            ):
                self.assertIn(text, words)
        self.assertEqual(self.client.get(pdf_url).content, pdf.content)
        rejected = self.save("9000")
        self.assertEqual(rejected.status_code, 400)
        void = self.client.post(
            f"{self.url}/{note_id}/void",
            {"reason": "Incorrect charge"},
            format="json",
        )
        self.assertEqual(void.status_code, 200)
        self.assertEqual(Decimal(void.data["remaining"]), 10600)
        self.assertEqual(void.data["note"]["state"], "void")
        self.assertEqual(self.client.get(pdf_url).content, pdf.content)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.total_amount, 10600)

    def test_credit_continuation_and_footer(self):
        lines = [
            dict(
                product_name=f"Service-{i:03}",
                description="Test",
                quantity="1",
                unit_price="10.00",
            )
            for i in range(40)
        ]
        result = self.save(
            "400",
            lines=lines,
            fields_override={
                "contract_number": "CNTR-2026",
                "purchase_order_no": "PO-456",
                "bank_name": "Example Bank",
                "bank_swift_code": "TESTHKHH",
            },
        )
        self.assertEqual(result.status_code, 200, result.data)
        note = result.data["note"]
        doc = CreditNote.objects.get(pk=note["id"])
        with pymupdf.open(stream=doc.issued_pdf, filetype="pdf") as pdf:
            pages = [page.get_text() for page in pdf]
            self.assertGreater(len(pages), 1)
            self.assertIn("CNTR-2026", pages[0])
            self.assertIn("PO No.: PO-456", pages[0])
            for page in pages:
                if "Service-" in page:
                    self.assertIn("Extended Price", page)
                self.assertIn(note["number"], page)
            for line in lines:
                self.assertEqual(
                    "".join(pages).count(line["product_name"]), 1
                )
            for value in ("Example Bank", "TESTHKHH", "Title:"):
                self.assertIn(value, pages[-1])

    def test_standard_credit_template_and_daily_number(self):
        self.invoice.customer_contact_person = "Test Buyer"
        self.invoice.contact_person = "Test Sales"
        self.invoice.purchase_order_no = "PO-TEST"
        self.invoice.bank_name = "Test Bank"
        self.invoice.signatory_name = "Test Signatory"
        self.invoice.save()
        first = self.save(
            issue_date="2026-08-03", language="zh-CN"
        ).data["note"]
        self.assertEqual(first["language"], "en")
        second = self.save(issue_date="2026-08-03").data["note"]
        third = self.save(issue_date="2026-08-04").data["note"]
        self.assertEqual(first["number"], "CN_030826")
        self.assertEqual(second["number"], "CN_030826_02")
        self.assertEqual(third["number"], "CN_040826")
        self.assertEqual(first["invoice"]["bank_name"], "Test Bank")
        response = self.client.get(
            f"/api/v1/invoice/credits/{first['id']}/pdf"
        )
        with pymupdf.open(stream=response.content, filetype="pdf") as pdf:
            self.assertEqual(len(pdf), 1)
            words = " ".join(pdf[0].get_text().split())
            self.assertNotIn("贷项通知单", words)
            for label in (
                "03.08.26",
                "Bill to:",
                "Test Buyer",
                "Test Sales",
                "PO-TEST",
                "Extended Price",
                "Remarks:",
                "Test Bank",
                "Test Signatory",
                "CN_030826",
            ):
                self.assertIn(label, words)

    def test_long_address_wraps_without_splitting_document_metadata(self):
        self.invoice.seller_address = (
            "UNIT 701A, 7/F, RAILWAY PLAZA, 39 CHATHAM ROAD SOUTH, "
            "TSIM SHA TSUI, HONG KONG"
        )
        self.invoice.save(update_fields=["seller_address"])
        result = self.save()
        self.assertEqual(result.status_code, 200, result.data)
        note = result.data["note"]
        response = self.client.get(f"/api/v1/invoice/credits/{note['id']}/pdf")
        with pymupdf.open(stream=response.content, filetype="pdf") as pdf:
            lines = [
                "".join(span["text"] for span in line["spans"]).strip()
                for block in pdf[0].get_text("dict")["blocks"]
                for line in block.get("lines", [])
            ]
            page = pdf[0]
            for label, value in (
                ("Date:", timezone.localdate().strftime("%d.%m.%y")),
                ("Credit Note No.:", note["number"]),
            ):
                key = page.search_for(label)[0]
                field = page.search_for(value)[0]
                self.assertLess(key.x1, field.x0)
                self.assertAlmostEqual(key.y0, field.y0, delta=2)
            self.assertNotIn(self.invoice.seller_address, lines)
            self.assertTrue(any("UNIT 701A" in line for line in lines))
            self.assertTrue(any("HONG KONG" in line for line in lines))

    def test_invoice_list_reports_only_effective_credit_amounts(self):
        url = "/api/v1/invoice/invoices"
        first = self.save("2000").data["note"]
        self.save("10", action="draft")
        other = self.save("500").data["note"]
        self.client.post(
            f"{self.url}/{other['id']}/void",
            {"reason": "Incorrect charge"},
            format="json",
        )
        with self.assertNumQueries(1):
            result = credit_list_summaries([self.invoice])
        self.assertEqual(
            Decimal(result[str(self.invoice.pk)]["credited"]),
            Decimal("2120.00"),
        )
        row = self.client.get(url).data["items"][0]
        self.assertEqual(Decimal(row["total_amount"]), Decimal("10600"))
        self.assertEqual(
            Decimal(row["credit_summary"]["credited"]), Decimal("2120")
        )
        self.assertEqual(
            Decimal(row["credit_summary"]["remaining"]), Decimal("8480")
        )
        last = self.save("1", full=True).data["note"]
        row = self.client.get(url).data["items"][0]
        self.assertEqual(Decimal(row["credit_summary"]["remaining"]), 0)
        self.client.post(
            f"{self.url}/{last['id']}/void",
            {"reason": "Incorrect charge"},
            format="json",
        )
        row = self.client.get(url).data["items"][0]
        self.assertEqual(
            Decimal(row["credit_summary"]["remaining"]), Decimal("8480")
        )
        self.client.post(
            f"{self.url}/{first['id']}/void",
            {"reason": "Incorrect charge"},
            format="json",
        )
        row = self.client.get(url).data["items"][0]
        self.assertEqual(Decimal(row["credit_summary"]["credited"]), 0)
        self.assertEqual(Decimal(row["total_amount"]), Decimal("10600"))

    def test_custom_credit_reason_saved_and_rendered(self):
        reason = "Credit for overlapping renewal periods"
        draft = self.save(action="draft", reason=reason)
        self.assertEqual(draft.status_code, 200, draft.data)
        self.assertEqual(draft.data["note"]["reason"], reason)
        note_id = draft.data["note"]["id"]
        issued = self.save(action="issue", draft_id=note_id, reason=reason)
        self.assertEqual(issued.status_code, 200, issued.data)
        note = self.client.get(f"/api/v1/invoice/credits/{note_id}")
        self.assertEqual(note.data["reason"], reason)
        response = self.client.get(f"/api/v1/invoice/credits/{note_id}/pdf")
        with pymupdf.open(stream=response.content, filetype="pdf") as pdf:
            text = " ".join(" ".join(p.get_text().split()) for p in pdf)
            self.assertIn(reason, text)

    def test_duplicate_direct_action_and_full_balance(self):
        key = str(uuid4())
        first = self.save(request_key=key)
        repeated = self.save(request_key=key)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(repeated.data["note"]["id"], first.data["note"]["id"])
        final = self.save("1", full=True)
        self.assertEqual(final.status_code, 200, final.data)
        self.assertEqual(Decimal(final.data["remaining"]), 0)
        self.assertEqual(self.save("1").status_code, 400)
        self.assertEqual(CreditNote.objects.count(), 2)

    def test_snapshot_and_revision_protection(self):
        result = self.save()
        note_id = result.data["note"]["id"]
        invoice_url = f"/api/v1/invoice/invoices/{self.invoice.pk}"
        with patch(
            "invoice.views.generate_issued_invoice_pdf", return_value=None
        ):
            rejected = self.client.patch(
                invoice_url, {"currency": "USD"}, format="json"
            )
            self.assertEqual(rejected.status_code, 409, rejected.data)
            ok = self.client.patch(
                invoice_url, {"notes": "Updated memo"}, format="json"
            )
            self.assertEqual(ok.status_code, 200, ok.data)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.currency, "MYR")
        self.assertEqual(self.invoice.revision_no, 1)
        detail = self.client.get(f"/api/v1/invoice/credits/{note_id}")
        self.assertEqual(detail.data["invoice"]["invoice_no"], "QA-CN-MYR")
        self.assertEqual(detail.data["invoice"]["revision_no"], 0)
        self.assertEqual(self.client.delete(invoice_url).status_code, 409)

    def test_draft_delete_and_no_permission(self):
        draft = self.save(action="draft")
        note_id = draft.data["note"]["id"]
        result = self.client.post(
            self.url,
            {"action": "delete", "draft_id": note_id},
            format="json",
        )
        self.assertEqual(result.status_code, 200)
        self.assertEqual(CreditNote.objects.count(), 0)
        note = self.save().data["note"]
        other = User.objects.create_user("no_credit_access")
        self.client.force_authenticate(other)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(
            self.client.get(
                f"/api/v1/invoice/credits/{note['id']}/pdf"
            ).status_code,
            403,
        )

    def test_existing_invoice_roles_and_visibility_are_preserved(self):
        original_note = self.save().data["note"]
        regular = User.objects.create_user("credit_regular")
        other = User.objects.create_user("credit_other")
        finance = User.objects.create_user("credit_finance")
        revoked = User.objects.create_user("credit_revoked")
        expired = User.objects.create_user("credit_expired")
        staff = User.objects.create_user("credit_staff", is_staff=True)
        for member, role in (
            (regular, InvoiceAccessRole.USER),
            (other, InvoiceAccessRole.USER),
            (finance, InvoiceAccessRole.ADMIN),
        ):
            InvoiceAccessGrant.objects.create(
                user=member,
                granted_by=self.user,
                role=role,
            )
        InvoiceAccessGrant.objects.create(
            user=revoked,
            granted_by=self.user,
            role=InvoiceAccessRole.USER,
            is_active=False,
            revoked_at=timezone.now(),
        )
        InvoiceAccessGrant.objects.create(
            user=expired,
            granted_by=self.user,
            role=InvoiceAccessRole.USER,
            expires_at=timezone.now(),
        )
        owned = Invoice.objects.create(
            invoice_no="CN-OWN",
            created_by=regular,
            currency="MYR",
            total_amount=Decimal("100"),
            status=InvoiceStatus.ISSUED,
        )
        responsible = Invoice.objects.create(
            invoice_no="CN-RESPONSIBLE",
            sales_owner=regular.username,
            currency="MYR",
            total_amount=Decimal("100"),
            status=InvoiceStatus.ISSUED,
        )
        shared = Invoice.objects.create(
            invoice_no="CN-SHARED",
            currency="MYR",
            total_amount=Decimal("100"),
            status=InvoiceStatus.ISSUED,
        )
        InvoiceDocument.objects.create(
            invoice=shared,
            file_name="qa.pdf",
            storage_key="documents/credit-qa.pdf",
            feishu_folder_token="credit-qa-folder",
            feishu_file_token="credit-qa-file",
        )
        QuotationViewPermission.objects.create(
            user=regular,
            granted_by=self.user,
            target_type=QuotationViewPermissionTarget.FOLDER,
            folder_token="credit-qa-folder",
        )
        credit_root = "/api/v1/invoice/credits"
        for member in (finance, staff):
            self.client.force_authenticate(member)
            response = self.client.get(credit_root, {"sources": "1"})
            self.assertEqual(response.status_code, 200)
            self.assertIn(
                str(self.invoice.pk), {x["id"] for x in response.data}
            )
        self.client.force_authenticate(regular)
        visible = self.client.get("/api/v1/invoice/invoices").data["items"]
        sources = self.client.get(credit_root, {"sources": "1"}).data
        expected = {str(i.pk) for i in (owned, responsible, shared)}
        self.assertEqual({x["id"] for x in visible}, expected)
        self.assertEqual({x["id"] for x in sources}, expected)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.save().status_code, 404)
        self.assertEqual(
            self.client.get(
                f"{credit_root}/{original_note['id']}"
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                f"{credit_root}/{original_note['id']}/pdf"
            ).status_code,
            404,
        )
        receipt = self.client.post(
            f"/api/v1/invoice/invoices/{owned.pk}/credits",
            {
                **SIGNED,
                "amount": "10",
                "reason": "Test",
                "request_key": str(uuid4()),
            },
            format="json",
        )
        self.assertEqual(receipt.status_code, 200, receipt.data)
        note = receipt.data["note"]["id"]
        self.client.force_authenticate(other)
        self.assertEqual(
            self.client.get(f"{credit_root}/{note}").status_code, 404
        )
        self.assertEqual(
            self.client.get(f"{credit_root}/{note}/pdf").status_code, 404
        )
        self.assertEqual(
            self.client.post(
                f"/api/v1/invoice/invoices/{owned.pk}/credits/{note}/void",
                {"reason": "Not allowed"},
                format="json",
            ).status_code,
            404,
        )
        for member in (
            revoked,
            expired,
            User.objects.create_user("quote_only"),
        ):
            self.client.force_authenticate(member)
            self.assertEqual(self.client.get(credit_root).status_code, 403)
            self.assertEqual(self.client.get(self.url).status_code, 403)
            self.assertEqual(self.save().status_code, 403)


@skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL locking")
class CreditConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.user = User.objects.create_superuser(
            "credit_concurrent",
            "concurrent@example.test",
            "unused",
        )
        self.invoice = Invoice.objects.create(
            invoice_no="QA-CONCURRENT-CN",
            currency="MYR",
            status=InvoiceStatus.ISSUED,
            created_by=self.user,
            total_amount=Decimal("10000"),
        )

    def issue(self, payload, invoice_id=None):
        close_old_connections()
        try:
            api = APIClient()
            api.force_authenticate(User.objects.get(pk=self.user.pk))
            return api.post(
                f"/api/v1/invoice/invoices/"
                f"{invoice_id or self.invoice.pk}/credits",
                {**SIGNED, **payload},
                format="json",
            )
        finally:
            close_old_connections()

    def test_simultaneous_credits_do_not_exceed_limit(self):
        data = {"amount": "6000", "reason": "Price adjustment"}
        payloads = [{**data, "request_key": str(uuid4())} for _ in range(2)]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(self.issue, payloads))
        self.assertEqual(sorted(r.status_code for r in results), [200, 400])
        self.assertEqual(CreditNote.objects.filter(draft=False).count(), 1)

    def test_simultaneous_retry_issues_one_note(self):
        data = {
            "amount": "2000",
            "reason": "Price adjustment",
            "request_key": str(uuid4()),
        }
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(self.issue, [data, data]))
        self.assertEqual([r.status_code for r in results], [200, 200])
        self.assertEqual(
            results[0].data["note"]["id"], results[1].data["note"]["id"]
        )
        self.assertEqual(CreditNote.objects.count(), 1)

    def test_parallel_invoices_get_distinct_formal_numbers(self):
        other = Invoice.objects.create(
            invoice_no="QA-CONCURRENT-OTHER",
            currency="HKD",
            status=InvoiceStatus.ISSUED,
            created_by=self.user,
            total_amount=Decimal("10000"),
        )
        data = {"amount": "1000", "reason": "Adjustment"}
        payloads = [{**data, "request_key": str(uuid4())} for _ in range(2)]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(
                pool.map(
                    self.issue,
                    payloads,
                    [self.invoice.pk, other.pk],
                )
            )
        self.assertEqual([r.status_code for r in results], [200, 200])
        numbers = {r.data["note"]["number"] for r in results}
        self.assertEqual(len(numbers), 2)
