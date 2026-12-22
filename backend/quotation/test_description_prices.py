from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import Role
from quotation.models import Quotation, QuoteDescriptionPrice
from quotation.test_hardening import quote_payload


class PersonalDescriptionPriceTests(TestCase):
    url = "/api/v1/quotation/quotations"
    preferences = url + "/description-prices"

    def setUp(self):
        users = get_user_model()
        self.a = users.objects.create_user(
            username="qa-price-a", email="a@example.test",
        )
        self.b = users.objects.create_user(
            username="qa-price-b", email="b@example.test",
        )
        self.guest = users.objects.create_user(username="qa-price-guest")
        role = Role.objects.create(
            name="Quotation seller", visible_features=["quotation_management"],
        )
        role.users.add(self.a, self.b)
        self.client = APIClient()
        self.client.force_authenticate(self.a)

    def create(self, number, **item_overrides):
        payload = quote_payload(number)
        payload["items"][0].update(
            item_id="product-a",
            description="Annual plan",
            qty="2",
            list_price="55.1234",
            remember_list_price=True,
        )
        payload["items"][0].update(item_overrides)
        reply = self.client.post(self.url, payload, format="json")
        self.assertEqual(reply.status_code, 201, reply.data)
        return reply

    def test_private_price_remembers_only_explicit_successful_save(self):
        saved = self.create("QA-PRICE-1")
        quote_id = saved.data["id"]
        pref = self.client.get(self.preferences)
        self.assertEqual(pref.status_code, 200)
        self.assertEqual(pref.data[0]["entered_price"], "55.1234")
        self.assertEqual(pref.data[0]["candidate_key"], "catalog:product-a")
        self.assertEqual(pref["Cache-Control"], "private, no-store")
        self.assertEqual(
            saved.data["items"][0]["price_candidate_key"], "catalog:product-a",
        )

        self.client.force_authenticate(self.b)
        self.assertEqual(self.client.get(self.preferences).data, [])
        self.client.force_authenticate(self.guest)
        self.assertEqual(self.client.get(self.preferences).status_code, 403)
        self.client.force_authenticate(self.a)

        payload = quote_payload("QA-PRICE-1")
        line = payload["items"][0]
        line.update(item_id="product-a", list_price="66.2300",
                    price_candidate_key="catalog:product-a",
                    remember_list_price=True, qty="2")
        reply = self.client.put(
            self.url + "/" + quote_id, {"items": [line]}, format="json",
        )
        self.assertEqual(reply.status_code, 200, reply.data)
        self.assertEqual(
            self.client.get(self.preferences).data[0]["entered_price"],
            "66.2300",
        )

        line.update(qty="1.5", list_price="77.1234")
        failed = self.client.put(
            self.url + "/" + quote_id, {"items": [line]}, format="json",
        )
        self.assertEqual(failed.status_code, 400)
        self.assertEqual(
            self.client.get(self.preferences).data[0]["entered_price"],
            "66.2300",
        )

        # Loading/copying or saving an older price without a manual edit
        # must not overwrite the user's newest preference.
        line.update(qty="2", list_price="55.1234", remember_list_price=False)
        untouched = self.client.put(
            self.url + "/" + quote_id, {"items": [line]}, format="json",
        )
        self.assertEqual(untouched.status_code, 200, untouched.data)
        self.assertEqual(
            self.client.get(self.preferences).data[0]["entered_price"],
            "66.2300",
        )

    def test_category_currency_and_tier_keys_remain_independent(self):
        def save(no, category, currency, item_id, key, description, price):
            payload = quote_payload(no)
            payload["currency"] = currency
            payload["items"][0].update(
                type=category, currency=currency, item_id=item_id,
                description=description, price_candidate_key=key,
                qty="1", list_price=price, remember_list_price=True,
            )
            response = self.client.post(self.url, payload, format="json")
            self.assertEqual(response.status_code, 201, response.data)

        save("QA-USD1", "Software", "USD", "prod", "", "Annual", "40.1234")
        save("QA-EUR", "Software", "EUR", "prod", "", "Annual", "70.2300")
        save("QA-OTHER", "Other", "USD", "prod", "", "Annual", "90")
        save("QA-USD2", "Software", "USD", "prod2", "", "Annual", "50")
        save(
            "QA-TIER1", "Software", "USD", "",
            "history:annual vm quantity: 1 - 10. cost: 20.",
            "Annual", "20.1234",
        )
        save(
            "QA-TIER2", "Software", "USD", "",
            "history:annual vm quantity: 11 - 20. cost: 30.",
            "Annual", "30.1234",
        )
        rows = self.client.get(self.preferences).data
        self.assertEqual(len(rows), 6)
        self.assertEqual({row["entered_price"] for row in rows},
                         {"40.1234", "70.2300", "90", "50",
                          "20.1234", "30.1234"})
        self.assertFalse(
            QuoteDescriptionPrice.objects.filter(user=self.b).exists(),
        )

    def test_last_edited_line_wins_and_import_is_unchanged(self):
        payload = quote_payload("QA-MULTIPLE")
        first = payload["items"][0]
        first.update(
            item_id="same", qty="1", list_price="12.3400",
            remember_list_price=True,
        )
        second = {**first, "line_no": 2, "list_price": "56.7890"}
        payload["items"] = [second, first]
        response = self.client.post(self.url, payload, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(
            self.client.get(self.preferences).data[0]["entered_price"],
            "56.7890",
        )
        from quotation.serializers import QuotationItemWriteSerializer
        imported = QuotationItemWriteSerializer(
            data={**first, "qty": "1.5000"},
            context={"document_import": True},
        )
        self.assertTrue(imported.is_valid(), imported.errors)
        self.assertEqual(imported.validated_data["qty"], Decimal("1.5000"))
        self.assertEqual(
            imported.validated_data["input_decimals"]["qty"], "1.5000",
        )

    def test_manual_quantity_is_integer_and_legacy_not_rewritten(self):
        for invalid in ("0", "-1", "1.5", "1.0001", ""):
            with self.subTest(invalid=invalid):
                payload = quote_payload("QA-BAD-QTY")
                payload["items"][0]["qty"] = invalid
                response = self.client.post(self.url, payload, format="json")
                self.assertEqual(response.status_code, 400, response.data)

        saved = self.create("QA-LEGACY")
        quote = Quotation.objects.get(pk=saved.data["id"])
        row = quote.items.get()
        row.qty = Decimal("1.5")
        row.input_decimals = {**row.input_decimals, "qty": "1.5000"}
        row.save(update_fields=["qty", "input_decimals"])
        url = self.url + "/" + quote.pk
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.post(url + "/copy", {}).status_code, 400)
        self.assertEqual(
            self.client.post(url + "/generate", {}).status_code, 400,
        )
        row.refresh_from_db()
        self.assertEqual(row.qty, Decimal("1.5"))
        self.assertEqual(row.input_decimals["qty"], "1.5000")
