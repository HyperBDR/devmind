from datetime import date

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import Role
from quotation.models import (
    Quotation,
    QuotationMembership,
    QuotationMembershipRole,
    QuotationVersion,
    QuoteRemarksTemplate,
)


class QuoteRemarksTemplateTests(TestCase):
    url = "/api/v1/quotation/catalog/remarks-templates"

    def setUp(self):
        self.admin = User.objects.create_superuser(
            "template-admin", "admin@example.test", "test"
        )
        self.editor = User.objects.create_user("template-editor")
        self.viewer = User.objects.create_user("template-viewer")
        self.no_access = User.objects.create_user("template-denied")
        self.quote_admin = User.objects.create_user("quote-admin")
        role = Role.objects.create(
            name="Quote users", visible_features=["quotation_management"]
        )
        role.users.add(self.editor, self.viewer, self.quote_admin)
        QuotationMembership.objects.create(
            user=self.viewer, role=QuotationMembershipRole.VIEWER
        )
        QuotationMembership.objects.create(
            user=self.quote_admin, role=QuotationMembershipRole.ADMIN
        )
        self.api = APIClient()
        self.api.force_authenticate(self.admin)

    def create(self, **fields):
        payload = {
            "name": "License terms",
            "body": "First line\n\nSecond line ",
            "enabled": True,
            "is_default": False,
            **fields,
        }
        result = self.api.post(self.url, payload, format="json")
        self.assertEqual(result.status_code, 201, result.data)
        return result.data

    def patch(self, pk, **fields):
        return self.api.patch(f"{self.url}/{pk}", fields, format="json")

    def test_standard_seed_and_default_replacement(self):
        original = QuoteRemarksTemplate.objects.get(is_default=True)
        self.assertIn(
            "This quotation is based on the information", original.body
        )
        self.assertTrue(original.enabled)
        created = self.create()
        result = self.patch(created["id"], is_default=True)
        self.assertEqual(result.status_code, 200, result.data)
        original.refresh_from_db()
        self.assertFalse(original.is_default)
        self.assertEqual(
            QuoteRemarksTemplate.objects.filter(is_default=True).count(), 1
        )
        self.assertEqual(
            self.patch(created["id"], enabled=False).status_code, 400
        )
        self.assertEqual(
            self.patch(created["id"], is_default=False).status_code, 400
        )
        self.assertEqual(
            self.patch(original.pk, enabled=False).status_code, 200
        )
        self.assertEqual(
            self.patch(original.pk, is_default=True).status_code, 400
        )

    def test_permission_and_enabled_list(self):
        created = self.create()
        self.assertEqual(
            self.patch(created["id"], enabled=False).status_code, 200
        )
        self.assertEqual(len(self.api.get(self.url + "?manage=1").data), 2)
        self.api.force_authenticate(self.editor)
        response = self.api.get(self.url + "?manage=1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 1)
        self.assertTrue(response.data[0]["enabled"])
        self.assertEqual(
            self.api.post(
                self.url,
                {"name": "Unauthorized", "body": "text"},
                format="json",
            ).status_code,
            403,
        )
        self.assertEqual(
            self.patch(created["id"], enabled=True).status_code, 403
        )
        for user in (self.viewer, self.no_access):
            self.api.force_authenticate(user)
            self.assertEqual(self.api.get(self.url).status_code, 403)
        self.api.force_authenticate(self.quote_admin)
        self.assertEqual(
            self.patch(created["id"], enabled=True).status_code, 200
        )

    def test_input_validation_and_body_is_unchanged(self):
        created = self.create()
        self.assertEqual(created["body"], "First line\n\nSecond line ")
        for payload in (
            {"name": "Blank", "body": " \n "},
            {"name": "License terms", "body": "duplicate"},
            {
                "name": "Disabled",
                "body": "body",
                "enabled": False,
                "is_default": True,
            },
        ):
            result = self.api.post(self.url, payload, format="json")
            self.assertEqual(result.status_code, 400, result.data)
        self.assertEqual(QuoteRemarksTemplate.objects.count(), 2)

    def test_updates_do_not_mutate_saved_quotes(self):
        created = self.create()
        quote = Quotation.objects.create(
            quote_date=date.today(),
            currency="USD",
            remarks_disclaimer=created["body"],
            created_by_email="previous@example.test",
        )
        version = QuotationVersion.objects.create(
            quotation=quote,
            version_no=1,
            status="generated",
            snapshot_json={"remarks_disclaimer": created["body"]},
        )
        self.assertEqual(
            self.patch(created["id"], body="Later text").status_code, 200
        )
        self.assertEqual(
            self.patch(created["id"], enabled=False).status_code, 200
        )
        quote.refresh_from_db()
        self.assertEqual(quote.remarks_disclaimer, created["body"])
        version.refresh_from_db()
        self.assertEqual(
            version.snapshot_json["remarks_disclaimer"], created["body"]
        )
