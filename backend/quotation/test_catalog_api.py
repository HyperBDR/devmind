from accounts.models import Role
from django.contrib.auth import get_user_model
from django.test import TestCase
from invoice.models import InvoiceAccessGrant, InvoiceAccessRole
from quotation.models import (QuotationMembership, QuotationMembershipRole,
                              UserQuotationCatalog)
from rest_framework.test import APIClient


def catalog_payload(name="Product A"):
    return {
        "version": "onepro-template-may-2026-v1",
        "products": [
            {
                "id": "product-a",
                "name": name,
                "code": "SW-A",
                "listPrice": 100,
                "category": "Software License",
                "description": "Product description",
            }
        ],
        "services": [],
        "discounts": [
            {
                "id": "discount-10",
                "name": "10%",
                "percentage": 10,
            }
        ],
        "productLines": [{"value": "BDR", "label": "HyperBDR"}],
        "paymentTerms": [{"value": "CIA", "label": "CIA (Cash in Advance)"}],
    }


class UserQuotationCatalogApiTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.alice = user_model.objects.create_user(
            username="alice-catalog@example.com",
            email="alice-catalog@example.com",
            password="password",
        )
        self.bob = user_model.objects.create_user(
            username="bob-catalog@example.com",
            email="bob-catalog@example.com",
            password="password",
        )
        role = Role.objects.create(
            name="Quote catalog users",
            visible_features=["quotation_management"],
        )
        role.users.add(self.alice, self.bob)
        self.api = APIClient()
        self.admin_membership = QuotationMembership.objects.create(
            user=self.alice, role=QuotationMembershipRole.ADMIN
        )
        QuotationMembership.objects.create(
            user=self.bob, role=QuotationMembershipRole.USER
        )

    def test_get_returns_empty_catalog_for_new_user(self):
        self.api.force_authenticate(self.alice)

        response = self.api.get("/api/v1/quotation/catalog")

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["initialized"])
        self.assertEqual(response.data["products"], [])
        self.assertEqual(response.data["services"], [])

    def test_put_persists_complete_catalog_for_current_user(self):
        payload = catalog_payload()
        payload["products"][0]["currency"] = "CNY"
        self.api.force_authenticate(self.alice)

        response = self.api.put(
            "/api/v1/quotation/catalog",
            payload,
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["initialized"])
        self.assertEqual(response.data["products"][0]["name"], "Product A")
        catalog = UserQuotationCatalog.objects.get(user=self.alice)
        self.assertEqual(catalog.products[0]["name"], "Product A")
        self.assertEqual(catalog.products[0]["currency"], "CNY")

    def test_put_rejects_new_duplicate_catalog_currency(self):
        payload = catalog_payload()
        payload["products"][0].update(
            currency="USD", prices={"usd": 90, "CNY": 700},
        )
        self.api.force_authenticate(self.alice)
        response = self.api.put(
            "/api/v1/quotation/catalog", payload, format="json",
        )
        self.assertEqual(response.status_code, 400)

    def test_put_preserves_unchanged_legacy_conflict(self):
        payload = catalog_payload()
        payload["products"][0].update(
            currency="USD", prices={"USD": 90, "CNY": 700},
        )
        UserQuotationCatalog.objects.create(
            user=self.alice, products=payload["products"],
        )
        self.api.force_authenticate(self.alice)
        response = self.api.put(
            "/api/v1/quotation/catalog", payload, format="json",
        )
        self.assertEqual(response.status_code, 200)
        actual = response.data["products"][0]
        self.assertEqual(actual["currency"], "USD")
        self.assertEqual(
            actual.get("listPrice", actual.get("list_price")), 100,
        )
        self.assertEqual(
            {k.upper(): v for k, v in actual["prices"].items()},
            {"USD": 90, "CNY": 700},
        )

    def test_empty_descriptions_round_trip_across_locales(self):
        payload = catalog_payload()
        product = payload["products"][0]
        product["description"] = ""
        payload["services"] = [{"id": "service-a", "description": ""}]
        self.api.force_authenticate(self.alice)

        for writer, reader in (("zh-CN", "en"), ("en", "zh-CN")):
            with self.subTest(writer=writer, reader=reader):
                response = self.api.put(
                    "/api/v1/quotation/catalog",
                    payload,
                    format="json",
                    HTTP_ACCEPT_LANGUAGE=writer,
                )
                self.assertEqual(response.status_code, 200)
                catalog = UserQuotationCatalog.objects.get(user=self.alice)
                self.assertEqual(catalog.products[0]["description"], "")
                self.assertEqual(catalog.services[0]["description"], "")
                response = self.api.get(
                    "/api/v1/quotation/catalog", HTTP_ACCEPT_LANGUAGE=reader
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    response.data["products"][0]["description"], ""
                )
                self.assertEqual(
                    response.data["services"][0]["description"], ""
                )

    def test_explicit_catalog_descriptions_are_not_rewritten(self):
        descriptions = (
            "No description",
            "无详细描述内容",
            "真实产品描述",
        )
        for description in descriptions:
            with self.subTest(description=description):
                payload = catalog_payload()
                payload["products"][0]["description"] = description
                self.api.force_authenticate(self.alice)
                response = self.api.put(
                    "/api/v1/quotation/catalog", payload, format="json"
                )
                self.assertEqual(response.status_code, 200)
                catalog = UserQuotationCatalog.objects.get(user=self.alice)
                self.assertEqual(
                    catalog.products[0]["description"], description
                )

    def test_catalog_data_is_isolated_per_user(self):
        UserQuotationCatalog.objects.create(
            user=self.alice,
            initialized=True,
            **{
                "catalog_version": "v1",
                "products": catalog_payload("Alice Product")["products"],
            },
        )
        UserQuotationCatalog.objects.create(
            user=self.bob,
            initialized=True,
            **{
                "catalog_version": "v1",
                "products": catalog_payload("Bob Product")["products"],
            },
        )
        self.api.force_authenticate(self.bob)

        response = self.api.get("/api/v1/quotation/catalog")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["products"][0]["name"], "Bob Product")

    def test_legacy_import_does_not_overwrite_server_catalog(self):
        UserQuotationCatalog.objects.create(
            user=self.alice,
            initialized=True,
            catalog_version="v1",
            products=catalog_payload("Server Product")["products"],
        )
        self.api.force_authenticate(self.alice)

        response = self.api.post(
            "/api/v1/quotation/catalog/import-legacy",
            catalog_payload("Browser Product"),
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["imported"])
        self.assertEqual(
            response.data["catalog"]["products"][0]["name"],
            "Server Product",
        )

    def test_repeated_legacy_import_is_idempotent(self):
        self.api.force_authenticate(self.alice)
        payload = catalog_payload("Browser Product")

        first = self.api.post(
            "/api/v1/quotation/catalog/import-legacy",
            payload,
            format="json",
        )
        second = self.api.post(
            "/api/v1/quotation/catalog/import-legacy",
            payload,
            format="json",
        )

        self.assertEqual(first.status_code, 200)
        self.assertTrue(first.data["imported"])
        self.assertFalse(second.data["imported"])
        self.assertEqual(
            UserQuotationCatalog.objects.filter(user=self.alice).count(), 1
        )

    def test_bootstrap_uses_defaults_only_when_catalog_is_empty(self):
        self.api.force_authenticate(self.alice)

        first = self.api.post(
            "/api/v1/quotation/catalog/bootstrap",
            catalog_payload("Default Product"),
            format="json",
        )
        second = self.api.post(
            "/api/v1/quotation/catalog/bootstrap",
            catalog_payload("Changed Default"),
            format="json",
        )

        self.assertEqual(first.status_code, 200)
        self.assertTrue(first.data["created"])
        self.assertFalse(second.data["created"])
        self.assertEqual(
            second.data["catalog"]["products"][0]["name"],
            "Default Product",
        )

    def test_sales_can_read_own_catalog_but_cannot_maintain_it(self):
        saved = UserQuotationCatalog.objects.create(
            user=self.bob,
            initialized=True,
            products=catalog_payload("Keep this")["products"],
        )
        self.api.force_authenticate(self.bob)
        path = "/api/v1/quotation/catalog"
        self.assertEqual(self.api.get(path).status_code, 200)
        for method, suffix in (
            ("put", ""), ("post", "/import-legacy"), ("post", "/bootstrap")
        ):
            with self.subTest(method=method, suffix=suffix):
                response = getattr(self.api, method)(
                    path + suffix, catalog_payload("Replace this"),
                    format="json",
                )
                self.assertEqual(response.status_code, 403)
        saved.refresh_from_db()
        self.assertEqual(saved.products[0]["name"], "Keep this")

    def test_downgraded_admin_cannot_replace_catalog(self):
        self.api.force_authenticate(self.alice)
        self.admin_membership.role = QuotationMembershipRole.USER
        self.admin_membership.save(update_fields=["role"])
        response = self.api.put(
            "/api/v1/quotation/catalog", catalog_payload(), format="json"
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(
            UserQuotationCatalog.objects.filter(user=self.alice).exists()
        )

    def test_invoice_admin_can_add_only_a_product_line(self):
        user = get_user_model().objects.create_user(username="invoice-only")
        InvoiceAccessGrant.objects.create(
            user=user, role=InvoiceAccessRole.ADMIN, granted_by=self.alice
        )
        saved = UserQuotationCatalog.objects.create(
            user=user,
            initialized=True,
            products=catalog_payload()["products"],
            discounts=catalog_payload()["discounts"],
        )
        self.api.force_authenticate(user)
        path = "/api/v1/quotation/catalog"
        self.assertEqual(self.api.get(path).status_code, 200)
        self.assertEqual(
            self.api.put(path, catalog_payload(), format="json").status_code,
            403,
        )
        response = self.api.post(
            path + "/product-lines",
            {"value": "TestNew", "label": "Test line"},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        saved.refresh_from_db()
        self.assertEqual(
            saved.product_lines, [{"value": "TestNew", "label": "Test line"}]
        )
        self.assertEqual(saved.products, catalog_payload()["products"])
        self.assertEqual(saved.discounts, catalog_payload()["discounts"])

    def test_quote_user_can_add_and_remove_own_custom_product_line(self):
        self.api.force_authenticate(self.bob)
        path = "/api/v1/quotation/catalog/product-lines"
        self.assertEqual(
            self.api.post(path, {"value": "BDR", "label": "Duplicate"},
                          format="json").status_code,
            400,
        )
        self.assertEqual(
            self.api.post(path, {"value": "LocalTest", "label": "Local test"},
                          format="json").status_code,
            200,
        )
        self.assertEqual(
            self.api.delete(path + "/LocalTest").status_code, 200
        )
        saved = UserQuotationCatalog.objects.get(user=self.bob)
        self.assertEqual(saved.product_lines, [])
        self.assertFalse(saved.initialized)
