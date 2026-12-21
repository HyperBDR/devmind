from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import Role
from quotation.models import HiddenQuoteDescription


class HiddenQuoteDescriptionTests(TestCase):
    url = "/api/v1/quotation/quotations/hidden-descriptions"

    def setUp(self):
        user_model = get_user_model()
        self.a = user_model.objects.create_user(username="seller-a")
        self.b = user_model.objects.create_user(username="seller-b")
        self.no_access = user_model.objects.create_user(username="guest")
        role = Role.objects.create(
            name="Quote Desk seller",
            visible_features=["quotation_management"],
        )
        role.users.add(self.a, self.b)
        self.client = APIClient()

    def test_seller_can_hide_one_suggestion_idempotently(self):
        self.client.force_authenticate(self.a)
        for value in (" QA Temporary ", "qa temporary"):
            response = self.client.post(
                self.url,
                {
                    "category": "Software",
                    "description": value,
                    "user": self.b.pk,
                },
                format="json",
            )
            self.assertEqual(response.status_code, 204)
        self.assertEqual(HiddenQuoteDescription.objects.count(), 1)

        reloaded = APIClient()
        reloaded.force_authenticate(self.a)
        self.assertEqual(
            reloaded.get(self.url).data,
            [{"category": "Software", "description": "qa temporary"}],
        )
        self.client.force_authenticate(self.b)
        self.assertEqual(self.client.get(self.url).data, [])

    def test_permission_and_validation(self):
        self.client.force_authenticate(self.no_access)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.force_authenticate(self.a)
        for category, description in (("Other", "x"), ("Others", " ")):
            with self.subTest(category=category):
                response = self.client.post(
                    self.url,
                    {"category": category, "description": description},
                    format="json",
                )
                self.assertEqual(response.status_code, 400)
        self.assertEqual(
            self.client.post(
                self.url,
                {"category": "Others", "description": "测试候选"},
                format="json",
            ).status_code,
            204,
        )
        self.assertEqual(
            self.client.get(self.url).data,
            [{"category": "Others", "description": "测试候选"}],
        )
