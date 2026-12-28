from io import BytesIO

from django.contrib.auth.models import User
from django.test import TestCase
from openpyxl import load_workbook
from rest_framework.test import APIClient

from quotation.test_release_fixtures import allow_fixture_writers
from quotation.models import (
    DocumentAsset,
    Quotation,
    QuotationViewPermission,
    QuotationViewPermissionTarget,
)
from quotation.services.export_renderer import render_quotation_xlsx


SIGNATURE = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwC"
    "AAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


class SavedQuotationContactTests(TestCase):
    url = "/api/v1/quotation/quotations"

    def setUp(self):
        self.author = User.objects.create_user(
            "creator", email="creator@example.com", first_name="Creator",
        )
        self.editor = User.objects.create_user(
            "editor", email="editor@example.com", first_name="Second",
            last_name="Seller",
        )
        allow_fixture_writers(self.author, self.editor)
        self.api = APIClient()

    def create_draft(self):
        self.api.force_authenticate(self.author)
        result = self.api.post(self.url, {
            "quote_no": "CONTACT-QA",
            "project_name": "Contact QA",
            "payment_terms": "CIA",
            "quote_date": "2026-12-18",
            "expire_date": "2027-01-17",
            "client_company": "Customer Company",
            "contact_person": "Customer Contact",
            "email": "customer@example.com",
            "billing_email": "billing@example.com",
            "issuer_contact_name": "Creator",
            "issuer_contact_email": self.author.email,
            "issuer_contact_title": "Creator Title",
            "issuer_signature": SIGNATURE,
            "items": [{
                "line_no": 1, "type": "Software", "name": "License",
                "qty": "1", "list_price": "100",
            }],
        }, format="json")
        self.assertEqual(result.status_code, 201, result.data)
        quotation = Quotation.objects.get(pk=result.data["id"])
        return quotation, f"{self.url}/{quotation.pk}"

    def grant(self, quotation, user):
        asset = DocumentAsset.objects.create(
            quotation=quotation, doc_type="pdf", source="local",
            file_name="grant.pdf", storage_key="grant.pdf",
        )
        return QuotationViewPermission.objects.create(
            user=user, document=asset, granted_by=self.author,
            target_type=QuotationViewPermissionTarget.DOCUMENT,
        )

    def test_create_uses_account_contact_without_form_identity(self):
        self.api.force_authenticate(self.author)
        result = self.api.post(self.url, {
            "project_name": "Contact QA",
            "payment_terms": "CIA",
            "quote_date": "2026-12-18",
            "expire_date": "2027-01-17",
            "client_company": "Customer Company",
            "contact_person": "Customer Contact",
            "email": "customer@example.com",
        }, format="json")
        self.assertEqual(result.status_code, 201, result.data)
        self.assertEqual(result.data["issuer_contact_name"], "Creator")
        self.assertEqual(
            result.data["issuer_contact_email"], self.author.email,
        )
        self.assertEqual(result.data["created_by_email"], self.author.email)

    def test_revision_records_saver_and_keeps_creator_and_first_version(self):
        quotation, url = self.create_draft()
        result = self.api.post(f"{url}/generate", {}, format="json")
        self.assertEqual(result.status_code, 200, result.data)
        first = quotation.versions.get(version_no=1).snapshot_json
        self.grant(quotation, self.editor)
        self.api.force_authenticate(self.editor)
        result = self.api.put(url, {
            "issuer_contact_title": "Creator Title",
            "issuer_signature": SIGNATURE,
            "items": [{
                "line_no": 1, "type": "Software", "name": "License",
                "qty": "1", "list_price": "125",
            }],
        }, format="json")
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.data["quote_no"], "CONTACT-QA_R1")
        self.assertEqual(result.data["issuer_contact_name"], "Second Seller")
        self.assertEqual(
            result.data["issuer_contact_email"], self.editor.email,
        )
        self.assertEqual(result.data["issuer_contact_title"], "Creator Title")
        self.assertEqual(result.data["issuer_signature"], "")
        self.assertEqual(result.data["created_by_email"], self.author.email)
        self.assertEqual(result.data["email"], "customer@example.com")
        self.assertEqual(result.data["billing_email"], "billing@example.com")
        self.assertEqual(quotation.versions.get(version_no=1).snapshot_json,
                         first)
        latest = quotation.versions.get(version_no=2)
        self.assertEqual(latest.snapshot_json["issuer_contact_title"],
                         "Creator Title")
        self.assertEqual(latest.snapshot_json["issuer_signature"], "")
        self.assertEqual(latest.operator_email, self.editor.email)
        self.assertEqual(latest.snapshot_json["issuer_contact_email"],
                         self.editor.email)
        retry = self.api.post(f"{url}/generate", {}, format="json")
        self.assertEqual(retry.status_code, 200, retry.data)
        self.assertEqual(quotation.versions.count(), 2)
        self.api.force_authenticate(self.author)
        detail = self.api.get(url)
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.data["quote_no"], "CONTACT-QA_R1")
        self.assertEqual(detail.data["issuer_contact_title"], "Creator Title")
        self.assertEqual(detail.data["issuer_signature"], "")
        self.assertIn(quotation.pk, [
            row["id"] for row in self.api.get(self.url).data["items"]
        ])

    def test_editor_can_set_a_different_title_and_then_clear_it(self):
        quotation, url = self.create_draft()
        self.grant(quotation, self.editor)
        self.api.force_authenticate(self.editor)
        for title in ("Sales Director", ""):
            result = self.api.put(url, {
                "issuer_contact_title": title,
            }, format="json")
            self.assertEqual(result.status_code, 200, result.data)
            self.assertEqual(result.data["issuer_contact_title"], title)
            self.assertEqual(result.data["issuer_signature"], "")

    def test_omitted_details_stay_with_the_same_account_only(self):
        quotation, url = self.create_draft()
        self.grant(quotation, self.editor)
        for user, title, signature in (
            (self.author, "Creator Title", SIGNATURE),
            (self.editor, "", ""),
        ):
            self.api.force_authenticate(user)
            result = self.api.put(url, {
                "project_name": user.username,
            }, format="json")
            self.assertEqual(result.status_code, 200, result.data)
            self.assertEqual(result.data["issuer_contact_title"], title)
            self.assertEqual(result.data["issuer_signature"], signature)

    def test_matching_email_does_not_override_a_different_seller_id(self):
        quotation, url = self.create_draft()
        self.grant(quotation, self.editor)
        self.editor.email = self.author.email
        self.editor.save(update_fields=["email"])
        self.api.force_authenticate(self.editor)
        result = self.api.put(url, {
            "project_name": "Updated project",
            "issuer_signature": SIGNATURE,
        }, format="json")
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.data["issuer_signature"], "")

    def test_editor_can_sign_with_their_own_signature(self):
        quotation, url = self.create_draft()
        self.grant(quotation, self.editor)
        self.api.force_authenticate(self.editor)
        signature = (
            "data:image/png;base64,"
            "iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAEklEQVR4"
            "nGNkYPjPwMDAxAAGAAsfAQMU4wsAAAAAAElFTkSuQmCC"
        )
        result = self.api.put(url, {
            "issuer_contact_title": "Creator Title",
            "issuer_signature": signature,
        }, format="json")
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.data["issuer_contact_title"], "Creator Title")
        self.assertEqual(result.data["issuer_signature"], signature)

    def test_first_generation_by_granted_user_binds_their_contact(self):
        quotation, url = self.create_draft()
        self.grant(quotation, self.editor)
        self.api.force_authenticate(self.editor)
        result = self.api.post(f"{url}/generate", {}, format="json")
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(
            result.data["issuer_contact_email"], self.editor.email,
        )
        self.assertEqual(result.data["issuer_signature"], "")
        self.assertEqual(quotation.versions.get().operator_email,
                         self.editor.email)

    def test_missing_account_email_leaves_saved_quote_untouched(self):
        quotation, url = self.create_draft()
        self.editor.email = ""
        self.editor.save(update_fields=["email"])
        self.grant(quotation, self.editor)
        self.api.force_authenticate(self.editor)
        result = self.api.put(
            url, {"project_name": "Changed"}, format="json",
        )
        self.assertEqual(result.status_code, 400, result.data)
        self.assertEqual(result.data["code"], "quotation_profile_email")
        quotation.refresh_from_db()
        self.assertEqual(quotation.project_name, "Contact QA")
        self.assertEqual(quotation.issuer_contact_email, self.author.email)

    def test_copy_uses_copier_and_leaves_source_unchanged(self):
        quotation, url = self.create_draft()
        self.grant(quotation, self.editor)
        self.api.force_authenticate(self.editor)
        result = self.api.post(f"{url}/copy", {}, format="json")
        self.assertEqual(result.status_code, 201, result.data)
        self.assertEqual(
            result.data["issuer_contact_email"], self.editor.email,
        )
        self.assertEqual(result.data["created_by_email"], self.editor.email)
        self.assertEqual(result.data["issuer_signature"], "")
        quotation.refresh_from_db()
        self.assertEqual(quotation.issuer_contact_email, self.author.email)

    def test_revisions_keep_version_specific_export_contact(self):
        quotation, url = self.create_draft()
        generated = self.api.post(f"{url}/generate", {}, format="json")
        self.assertEqual(generated.status_code, 200, generated.data)

        third = User.objects.create_user(
            "third", email="third@example.com", first_name="Third Seller",
        )
        admin = User.objects.create_superuser(
            "admin", email="admin@example.com", first_name="Quote Admin",
        )
        allow_fixture_writers(third, admin)
        for user in (self.editor, third):
            self.grant(quotation, user)

        for number, user in enumerate((self.editor, third, admin, self.author),
                                      start=1):
            self.api.force_authenticate(user)
            result = self.api.put(url, {
                "project_name": f"Revision {number}",
            }, format="json")
            self.assertEqual(result.status_code, 200, result.data)
            self.assertEqual(result.data["quote_no"], f"CONTACT-QA_R{number}")
            self.assertEqual(
                result.data["created_by_email"], self.author.email,
            )

        people = (self.author, self.editor, third, admin, self.author)
        versions = list(quotation.versions.order_by("version_no"))
        self.assertEqual([v.operator_email for v in versions],
                         [user.email for user in people])
        for version, user in zip(versions, people):
            workbook = load_workbook(BytesIO(
                render_quotation_xlsx(None, version.snapshot_json)
            ), read_only=True)
            try:
                text = "\n".join(
                    str(value) for row in workbook.active.values
                    for value in row if value is not None
                )
            finally:
                workbook.close()
            self.assertIn(user.email, text)
            self.assertIn("customer@example.com", text)
            for other in people:
                if other != user:
                    self.assertNotIn(other.email, text)

    def test_status_only_and_reads_leave_the_saved_seller(self):
        quotation, url = self.create_draft()
        self.api.post(f"{url}/generate", {}, format="json")
        self.grant(quotation, self.editor)
        self.api.force_authenticate(self.editor)
        for response in (
            self.api.get(url),
            self.api.put(url, {"status": "sent"}, format="json"),
            self.api.post(f"{url}/generate", {}, format="json"),
        ):
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(response.data["issuer_contact_email"],
                             self.author.email)
        quotation.refresh_from_db()
        self.assertEqual(quotation.status, "sent")
        self.assertEqual(quotation.versions.count(), 1)

    def test_display_name_does_not_preserve_access_after_grant_removed(self):
        quotation, url = self.create_draft()
        self.api.post(f"{url}/generate", {}, format="json")
        grant = self.grant(quotation, self.editor)
        self.api.force_authenticate(self.editor)
        response = self.api.put(url, {"project_name": "R1"}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        similar_name = User.objects.create_user(
            "Second.Seller", email="unrelated@example.com",
        )
        self.api.force_authenticate(similar_name)
        self.assertEqual(self.api.get(url).status_code, 403)
        self.assertEqual(self.api.put(
            url, {"project_name": "No change"}, format="json",
        ).status_code, 403)
        grant.delete()
        self.api.force_authenticate(self.editor)
        self.assertEqual(self.api.get(url).status_code, 403)
        self.api.force_authenticate(self.author)
        self.assertEqual(self.api.get(url).status_code, 200)
