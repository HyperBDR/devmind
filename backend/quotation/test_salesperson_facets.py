from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from quotation.models import Quotation
from quotation.services.quotation_service import create_version_snapshot


class QuotationSalespersonFacetTests(TestCase):
    url = "/api/v1/quotation/quotations"

    def setUp(self):
        self.viewer = User.objects.create_user(
            "quote-viewer", email="viewer@example.com",
        )
        self.natalie = User.objects.create_user(
            "natalie.chan", email="natalie@example.com",
        )
        self.api = APIClient()
        self.api.force_authenticate(self.viewer)

    def quote(self, name, email, *, visible=True):
        return Quotation.objects.create(
            project_name="Salesperson facet test",
            issuer_contact_name=name,
            issuer_contact_email=email,
            created_by_email=(
                self.viewer.email if visible else "unrelated@example.com"
            ),
            grand_total=Decimal("12.50"),
        )

    def list(self, **params):
        result = self.api.get(self.url, params)
        self.assertEqual(result.status_code, 200, result.data)
        return result.data

    def test_one_account_has_one_facet_and_keeps_all_rows(self):
        names = ("natalie.chan", "Natalie Chan", "NATALIE  CHAN")
        quotes = [
            self.quote(names[i % len(names)],
                       f" {self.natalie.email.upper()} ")
            for i in range(12)
        ]
        self.quote("Private Person", "private@example.com", visible=False)
        result = self.list()
        self.assertEqual(result["facets"]["salespeople"], ["Natalie Chan"])
        options = result["facets"]["salesperson_options"]
        self.assertEqual(len(options), 1)
        self.assertEqual(options[0]["label"], "Natalie Chan")

        by_key = self.list(salesperson=options[0]["value"], page=2)
        self.assertEqual(by_key["total"], 12)
        self.assertEqual(by_key["total_pages"], 2)
        self.assertEqual(len(by_key["items"]), 2)
        by_old_link = self.list(salesperson="natalie.chan", page_size=20)
        self.assertEqual(
            {q["id"] for q in by_old_link["items"]},
            {q.pk for q in quotes},
        )
        self.assertEqual(sum(
            Decimal(q["grand_total"]) for q in by_old_link["items"]
        ), Decimal("150"))
        quotes[0].refresh_from_db()
        self.assertEqual(quotes[0].issuer_contact_name, "natalie.chan")

    def test_two_accounts_with_same_name_get_separate_filters(self):
        other = User.objects.create_user(
            "natalie-second", first_name="Natalie", last_name="Chan",
            email="other-natalie@example.com",
        )
        first_quote = self.quote("natalie.chan", self.natalie.email)
        second_quote = self.quote("Natalie Chan", other.email)
        options = self.list()["facets"]["salesperson_options"]
        self.assertEqual(len(options), 2)
        self.assertEqual(len({o["label"] for o in options}), 2)
        matches = {
            tuple(q["id"] for q in self.list(
                salesperson=option["value"],
            )["items"])
            for option in options
        }
        self.assertEqual(matches, {(first_quote.pk,), (second_quote.pk,)})

    def test_duplicate_account_emails_do_not_merge_legacy_aliases(self):
        User.objects.create_user("duplicate", email=self.natalie.email)
        self.quote("natalie.chan", self.natalie.email)
        self.quote("Natalie Chan", self.natalie.email)
        result = self.list()["facets"]["salesperson_options"]
        self.assertEqual(len(result), 2)
        self.assertTrue(all(x["value"].startswith("legacy:") for x in result))

    def test_new_quotation_persists_canonical_contact_and_real_account(self):
        self.api.force_authenticate(self.natalie)
        result = self.api.post(self.url, {
            "quote_no": "QA-465",
            "project_name": "Natalie.chan demo",
            "payment_terms": "CIA",
            "quote_date": "2026-12-18",
            "expire_date": "2027-01-17",
            "client_company": "Customer Company",
            "contact_person": "natalie.chan",
            "email": "customer@example.com",
        }, format="json")
        self.assertEqual(result.status_code, 201, result.data)
        self.assertEqual(result.data["issuer_contact_name"], "Natalie Chan")
        self.assertEqual(result.data["contact_person"], "natalie.chan")
        self.assertEqual(result.data["project_name"], "Natalie.chan demo")
        saved = Quotation.objects.get(pk=result.data["id"])
        self.assertEqual(saved.issuer_contact_user_id, self.natalie.pk)
        self.natalie.email = "changed@example.com"
        self.natalie.save(update_fields=["email"])
        # The original ownership rule remains based on the saved email.
        self.viewer.is_staff = True
        self.api.force_authenticate(self.viewer)
        options = self.list()["facets"]["salesperson_options"]
        self.assertEqual(
            options[0]["value"], f"account:{self.natalie.pk}",
        )

    def test_deleted_seller_keeps_identity_after_email_reuse(self):
        saved = self.quote("Natalie Chan", self.natalie.email)
        former_id = self.natalie.pk
        saved.issuer_contact_user_id = former_id
        saved.save(update_fields=["issuer_contact_user_id"])
        old_email = self.natalie.email
        self.natalie.delete()
        successor = User.objects.create_user(
            "next-account", email=old_email,
        )
        self.quote("Next Account", old_email)
        by_former = self.list(salesperson=f"account:{former_id}")
        self.assertEqual([q["id"] for q in by_former["items"]], [saved.pk])
        by_successor = self.list(salesperson=f"account:{successor.pk}")
        self.assertNotIn(saved.pk, [q["id"] for q in by_successor["items"]])

    def test_facet_limit_is_applied_after_account_deduplication(self):
        self.quote("Another Person", "external@example.com")
        Quotation.objects.bulk_create([
            Quotation(
                project_name="Facet limit",
                issuer_contact_name=f"Natalie{' ' * count}Chan",
                issuer_contact_email=self.natalie.email,
                created_by_email=self.viewer.email,
            )
            for count in range(1, 106)
        ])
        labels = self.list()["facets"]["salespeople"]
        self.assertEqual(labels, ["Another Person", "Natalie Chan"])

    def test_new_account_key_cannot_select_an_inaccessible_quote(self):
        private = User.objects.create_user(
            "private.seller", email="private@example.com",
        )
        quote = self.quote("Private Seller", private.email, visible=False)
        quote.issuer_contact_user_id = private.pk
        quote.save(update_fields=["issuer_contact_user_id"])
        result = self.list(salesperson=f"account:{private.pk}")
        self.assertEqual(result["facets"]["salesperson_options"], [])
        self.assertEqual(result["total"], 0)

    def test_revised_quote_formats_saver_without_rewriting_original(self):
        original = self.quote("natalie.chan", self.natalie.email)
        original.status = "generated"
        original.quote_no = "QA465-REVISION"
        original.save(update_fields=["status", "quote_no"])
        first = create_version_snapshot(
            original, operator_email=self.viewer.email, notes="Original",
        )
        editor = User.objects.create_user(
            "evelyn.chee", email="evelyn@example.com", is_staff=True,
        )
        self.api.force_authenticate(editor)
        result = self.api.put(f"{self.url}/{original.pk}", {
            "project_name": "Changed project",
        }, format="json")
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.data["issuer_contact_name"], "Evelyn Chee")
        original.refresh_from_db()
        self.assertEqual(original.issuer_contact_user_id, editor.pk)
        self.assertEqual(original.created_by_email, self.viewer.email)
        first.refresh_from_db()
        self.assertEqual(first.snapshot_json["issuer_contact_name"],
                         "natalie.chan")
        self.assertEqual(
            original.versions.get(version_no=2)
            .snapshot_json["issuer_contact_name"],
            "Evelyn Chee",
        )
