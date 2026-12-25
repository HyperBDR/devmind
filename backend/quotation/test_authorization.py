from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import Role
from quotation.models import (
    DeskPolicy,
    Quotation,
    QuotationMembership,
    QuoteAuthorizationAssignment,
    QuoteAuthorizationPlan,
)
from quotation.services.authorization import decision


class AuthorizationTests(TestCase):
    url = "/api/v1/quotation/desk/authorizations"

    def setUp(self):
        self.admin = User.objects.create_superuser(
            "administrator", "admin@example.test", "test"
        )
        self.sales = User.objects.create_user(
            "sales", email="sales@example.test"
        )
        self.other = User.objects.create_user(
            "other", email="other@example.test"
        )
        self.unauthorized = User.objects.create_user("no-access")
        role = Role.objects.create(
            name="Sales", visible_features=["quotation_management"]
        )
        role.users.add(self.sales, self.other)
        self.api = APIClient()
        self.api.force_authenticate(self.admin)
        self.quote = Quotation.objects.create(
            currency="USD",
            quote_date=date.today(),
            created_by_email=self.sales.email,
        )

    def action(self, operation, payload, confirm=True):
        if operation == "save_rule":
            payload["revision"] = self.api.get(self.url).data["revision"]
        data = dict(operation=operation, payload=payload)
        res = self.api.post(self.url, data, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        if not confirm:
            return res.data
        data["confirm"] = res.data["token"]
        res = self.api.post(self.url, data, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        return res.data

    def plan(self, name, **kw):
        rule = dict(name=name, limits={"USD": "100.00"}, discount="20")
        rule.update(kw)
        self.action("create", dict(rule=rule))
        return QuoteAuthorizationPlan.objects.get(name=name)

    def evaluate(self, amount, discount, user=None, currency="USD"):
        self.quote.grand_total = Decimal(amount)
        self.quote.currency = currency
        return decision(
            user or self.sales,
            self.quote,
            [dict(discount_percent=str(discount), list_price="100")],
        )

    def assign(self, plan, users=None, groups=None):
        return self.action(
            "assign",
            dict(
                plan_id=plan.pk if plan else None,
                user_ids=users or [],
                group_ids=groups or [],
            ),
        )

    def test_rule_center_saves_members_atomically(self):
        payload = {
            "kind": "conditional",
            "plan_id": None,
            "rule": {"name": "New sales", "limits": {"USD": "100"}},
            "user_ids": [self.sales.pk, self.other.pk],
        }
        preview = self.action("save_rule", payload, confirm=False)
        self.assertFalse(QuoteAuthorizationPlan.objects.exists())
        self.assertFalse(QuoteAuthorizationAssignment.objects.exists())
        result = self.api.post(
            self.url,
            {
                "operation": "save_rule",
                "payload": payload,
                "confirm": preview["token"],
            },
            format="json",
        )
        self.assertEqual(result.status_code, 200, result.data)
        plan = QuoteAuthorizationPlan.objects.get(name="New sales")
        self.assertEqual(
            set(
                QuoteAuthorizationAssignment.objects.values_list(
                    "user_id", flat=True
                )
            ),
            {self.sales.pk, self.other.pk},
        )
        self.assertEqual(self.evaluate("101", 0), ["amount"])
        payload.update(plan_id=plan.pk, user_ids=[self.sales.pk])
        self.action("save_rule", payload)
        self.assertEqual(self.evaluate("101", 0), ["amount"])
        self.assertEqual(self.evaluate("1", 0, self.other), ["default"])

    def test_rule_center_exemption_moves_and_removes_members(self):
        plan = self.plan("Existing")
        self.assign(plan, [self.sales.pk, self.other.pk])
        self.action(
            "save_rule",
            {
                "kind": "exempt",
                "user_ids": [self.sales.pk],
            },
        )
        self.assertEqual(self.evaluate("1000", 99), [])
        self.assertEqual(self.evaluate("101", 0, self.other), ["amount"])
        self.action("save_rule", {"kind": "exempt", "user_ids": []})
        self.assertEqual(self.evaluate("1", 0), ["default"])
        self.assertEqual(self.evaluate("101", 0, self.other), ["amount"])

    def test_rule_center_removal_never_restores_group_authority(self):
        exempt = self.plan(
            "Inherited", limits={}, discount=None, unrestricted=True
        )
        self.action(
            "group",
            {
                "name": "Old group",
                "plan_id": exempt.pk,
                "user_ids": [self.sales.pk],
            },
        )
        self.assertEqual(self.evaluate("1000", 99), [])
        self.action("save_rule", {"kind": "exempt", "user_ids": []})
        self.assertEqual(self.evaluate("1", 0), ["always"])

    def test_rule_center_invalid_target_rolls_back_entire_rule(self):
        result = self.api.post(
            self.url,
            {
                "operation": "save_rule",
                "payload": {
                    "kind": "conditional",
                    "plan_id": None,
                    "revision": self.api.get(self.url).data["revision"],
                    "rule": {"name": "Rejected", "limits": {"USD": "100"}},
                    "user_ids": [self.unauthorized.pk],
                },
            },
            format="json",
        )
        self.assertEqual(result.status_code, 400)
        self.assertFalse(QuoteAuthorizationPlan.objects.exists())

    def test_rule_center_rejects_stale_editor_and_confirmation(self):
        payload = {
            "kind": "conditional",
            "plan_id": None,
            "rule": {"name": "Stale rule", "limits": {"USD": "100"}},
            "user_ids": [self.sales.pk],
            "revision": self.api.get(self.url).data["revision"],
        }
        preview = self.action("save_rule", payload, confirm=False)
        existing = self.plan("Concurrent change")
        self.assign(existing, [self.sales.pk])
        response = self.api.post(
            self.url,
            {
                "operation": "save_rule",
                "payload": payload,
                "confirm": preview["token"],
            },
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        response = self.api.post(
            self.url,
            {
                "operation": "save_rule",
                "payload": payload,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(
            QuoteAuthorizationPlan.objects.filter(name="Stale rule").exists()
        )
        self.assertEqual(
            QuoteAuthorizationAssignment.objects.get(user=self.sales).plan_id,
            existing.pk,
        )

    def test_rule_center_rejects_missing_members_and_builtin_name(self):
        revision = self.api.get(self.url).data["revision"]
        for payload in (
            {"kind": "exempt", "revision": revision},
            {
                "kind": "conditional",
                "revision": revision,
                "rule": {"name": "免审批", "limits": {"USD": "100"}},
                "user_ids": [self.sales.pk],
            },
            {
                "kind": "conditional",
                "revision": revision,
                "rule": {
                    "name": "No approval required",
                    "limits": {"USD": "100"},
                },
                "user_ids": [self.sales.pk],
            },
        ):
            response = self.api.post(
                self.url,
                {
                    "operation": "save_rule",
                    "payload": payload,
                },
                format="json",
            )
            self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(QuoteAuthorizationPlan.objects.exists())

    def test_rule_center_preserves_module_access_and_unselected_users(self):
        from invoice.models import InvoiceAccessGrant
        from quotation.services.authorization import for_actor

        QuotationMembership.objects.create(
            user=self.sales,
            role="quotation_user",
        )
        policy = DeskPolicy.objects.create(
            user=self.sales,
            quote_all=True,
            invoice_all=False,
            credit_enabled=False,
        )
        grant = InvoiceAccessGrant.objects.create(
            user=self.sales,
            role="invoice_user",
            granted_by=self.admin,
        )
        self.action(
            "save_rule",
            {
                "kind": "conditional",
                "plan_id": None,
                "rule": {
                    "name": "Cross currency",
                    "limits": {"USD": "100", "MYR": "250"},
                    "discount": "20",
                    "trigger_mode": "all",
                },
                "user_ids": [self.sales.pk],
            },
        )
        self.assertEqual(self.evaluate("100", 20), [])
        self.assertEqual(self.evaluate("101", 20), [])
        self.assertEqual(self.evaluate("101", 21), ["amount", "discount"])
        self.assertEqual(self.evaluate("1", 0, currency="CNY"), ["currency"])
        self.assertEqual(self.evaluate("1", 0, self.other), ["default"])
        policy.refresh_from_db()
        grant.refresh_from_db()
        self.assertTrue(policy.quote_all)
        self.assertFalse(policy.invoice_all)
        self.assertFalse(policy.credit_enabled)
        self.assertTrue(grant.is_active)
        self.assertEqual(for_actor(self.sales)["source"], "personal")

    def test_combined_member_edit(self):
        plan = self.plan("Sales")
        url = f"/api/v1/quotation/desk/members/{self.sales.pk}"
        payload = dict(
            quote="quotation_user",
            invoice="invoice_user",
            quote_all=True,
            invoice_all=False,
            credit_enabled=False,
        )

        def save(source, **fields):
            payload["revision"] = self.api.get(self.url).data["revision"]
            payload["authorization"] = dict(source=source, **fields)
            return self.api.put(url, payload, format="json")

        result = save("plan", plan_id=plan.pk)
        self.assertEqual(result.status_code, 200, result.data)
        self.assertFalse(result.data["credit_enabled"])
        self.assertEqual(self.evaluate("101", 0), ["amount"])
        payload["quote_all"] = False
        stale = self.api.put(url, payload, format="json")
        self.assertEqual(stale.status_code, 400)
        self.assertEqual(save("plan", plan_id=-1).status_code, 400)
        self.assertTrue(DeskPolicy.objects.get(user=self.sales).quote_all)
        self.assertEqual(self.evaluate("101", 0), ["amount"])
        rule = dict(name="Personal", limits={"USD": "200"})
        self.assertEqual(save("custom", rule=rule).status_code, 200)
        self.assertEqual(self.evaluate("200", 99), [])
        self.assertEqual(self.evaluate("201", 0), ["amount"])
        rule.update(discount="30", trigger_mode="all")
        self.assertEqual(save("custom", rule=rule).status_code, 200)
        self.assertEqual(self.evaluate("201", 0), [])
        self.assertEqual(self.evaluate("201", 31), ["amount", "discount"])
        self.assertEqual(save("inherit").status_code, 200)
        self.assertEqual(self.evaluate("201", 31), ["default"])
        plan.refresh_from_db()
        self.assertEqual(plan.limits, {"USD": "100.00"})

    def test_single_rules_exact_limit_and_unknown_currency(self):
        self.assertEqual(self.evaluate("1", 0), ["default"])
        p = self.plan("Amount", discount=None)
        self.assign(p, [self.sales.pk])
        self.assertEqual(self.evaluate("100", 90), [])
        self.assertEqual(self.evaluate("100.01", 0), ["amount"])
        self.assertEqual(self.evaluate("1", 0, currency="EUR"), ["currency"])
        p = self.plan("Discount", limits={})
        self.assign(p, [self.sales.pk])
        self.assertEqual(self.evaluate("100000", 20, currency="EUR"), [])
        self.assertEqual(self.evaluate("1", 20.01), ["discount"])

    def test_group_conflict_and_personal_override(self):
        a = self.plan("Sales", discount=None)
        b = self.plan("Manager", limits={})
        for name, plan in (("A", a), ("B", b)):
            self.action(
                "group",
                dict(name=name, plan_id=plan.pk, user_ids=[self.sales.pk]),
            )
        self.assertEqual(self.evaluate("101", 10), ["amount"])
        self.assertEqual(self.evaluate("50", 21), ["discount"])
        self.assertEqual(self.evaluate("100", 20), [])
        ctx = self.api.get(self.url).data
        self.assertTrue(ctx["members"][self.sales.pk]["conflict"])
        exempt = self.plan(
            "Unlimited", limits={}, discount=None, unrestricted=True
        )
        self.assign(exempt, [self.sales.pk])
        self.assertEqual(self.evaluate("101", 21), [])
        self.assign(None, [self.sales.pk])
        self.assertEqual(self.evaluate("101", 21), ["amount", "discount"])

    def test_default_and_group_membership_updates(self):
        a = self.plan("Default")
        b = self.plan("Group", trigger_mode="all")
        self.action("default", dict(plan_id=a.pk))
        self.assertEqual(self.evaluate("101", 20), ["amount"])
        self.action(
            "group", dict(name="Team", plan_id=b.pk, user_ids=[self.sales.pk])
        )
        self.assertEqual(self.evaluate("101", 20), [])
        self.assertEqual(self.evaluate("101", 21), ["amount", "discount"])
        group = self.api.get(self.url).data["groups"][0]
        self.action(
            "group",
            dict(
                group_id=group["id"],
                name="Team",
                plan_id=b.pk,
                user_ids=[self.other.pk],
            ),
        )
        self.assertEqual(self.evaluate("101", 20), ["amount"])
        self.assertEqual(self.evaluate("101", 20, self.other), [])

    def test_preview_is_read_only_and_stale_rejected(self):
        a = self.plan("A")
        b = self.plan("B", discount="30")
        payload = dict(plan_id=a.pk, user_ids=[self.sales.pk], group_ids=[])
        initial = self.action("assign", payload, confirm=False)
        self.assertFalse(QuoteAuthorizationAssignment.objects.exists())
        self.assign(b, [self.sales.pk])
        res = self.api.post(
            self.url,
            dict(
                operation="assign", payload=payload, confirm=initial["token"]
            ),
            format="json",
        )
        self.assertEqual(res.status_code, 400)
        self.assertEqual(self.evaluate("100", 25), [])

    def test_explicit_unlimited_and_empty_rule_safe(self):
        a = self.plan("No authorization", limits={}, discount=None)
        self.assign(a, [self.sales.pk])
        self.assertEqual(self.evaluate("0", 0), ["always"])
        rv = self.api.post(
            self.url,
            dict(
                operation="create",
                payload={
                    "rule": {
                        "name": "Invalid",
                        "unrestricted": True,
                        "limits": {"USD": "100"},
                    }
                },
            ),
            format="json",
        )
        self.assertEqual(rv.status_code, 400)

    def test_deactivation_requires_replacement_and_preserves_roles(self):
        a = self.plan("A")
        b = self.plan("B", discount="30")
        self.assign(a, [self.sales.pk, self.other.pk, self.sales.pk])
        rv = self.api.post(
            self.url,
            dict(operation="disable", payload={"plan_id": a.pk}),
            format="json",
        )
        self.assertEqual(rv.status_code, 400)
        self.action("disable", dict(plan_id=a.pk, replacement_id=b.pk))
        a.refresh_from_db()
        self.assertFalse(a.active)
        self.assertEqual(self.evaluate("100", 25), [])
        self.assertEqual(QuoteAuthorizationAssignment.objects.count(), 2)
        self.assertFalse(DeskPolicy.objects.filter(user=self.sales).exists())

    def test_forbidden_and_no_role_expansion(self):
        p = self.plan("A")
        rv = self.api.post(
            self.url,
            dict(
                operation="assign",
                payload={"plan_id": p.pk, "user_ids": [self.unauthorized.pk]},
            ),
            format="json",
        )
        self.assertEqual(rv.status_code, 400)
        self.api.force_authenticate(self.sales)
        self.assertEqual(self.api.get(self.url).status_code, 403)
        self.assertEqual(
            self.api.post(self.url, {}, format="json").status_code, 403
        )

    def test_scope_controls_do_not_change_existing_unconfigured_access(self):
        from quotation.access import filter_accessible_quotations
        from quotation.models import Quotation

        QuotationMembership.objects.create(
            user=self.sales,
            role="quotation_user",
        )
        another = Quotation.objects.create(
            currency="USD",
            quote_date=date.today(),
            created_by_email=self.other.email,
        )

        def visible():
            return set(
                filter_accessible_quotations(
                    self.sales, Quotation.objects.all()
                ).values_list("pk", flat=True)
            )

        before = visible()
        self.action(
            "save_rule",
            {
                "kind": "conditional",
                "plan_id": None,
                "rule": {"name": "Pure rule", "limits": {"USD": "100"}},
                "user_ids": [self.sales.pk],
            },
        )
        self.assertEqual(visible(), before)
        DeskPolicy.objects.create(user=self.sales, quote_all=None)
        self.sales.refresh_from_db()
        self.assertEqual(visible(), before)
        DeskPolicy.objects.filter(user=self.sales).update(quote_all=False)
        self.sales.refresh_from_db()
        self.assertIn(self.quote.pk, visible())
        self.assertNotIn(another.pk, visible())
        DeskPolicy.objects.filter(user=self.sales).update(quote_all=True)
        self.sales.refresh_from_db()
        self.assertIn(another.pk, visible())

    def test_viewer_cannot_modify_or_export_quote(self):
        QuotationMembership.objects.create(
            user=self.sales,
            role="quotation_viewer",
        )
        self.api.force_authenticate(self.sales)
        base = f"/api/v1/quotation/quotations/{self.quote.pk}"
        self.assertEqual(self.api.get(base).status_code, 200)
        self.assertEqual(
            self.api.patch(base, {}, format="json").status_code, 403
        )
        self.assertEqual(
            self.api.post(base + "/exports", {}, format="json").status_code,
            403,
        )
        self.assertEqual(self.evaluate("0", 0), ["permission"])
        self.assertEqual(
            self.api.get("/api/v1/quotation/exports/viewer-test").status_code,
            403,
        )

    def test_member_save_keeps_expiry_and_credit_restriction(self):
        from datetime import timedelta

        from django.utils import timezone

        from invoice.models import InvoiceAccessGrant
        from invoice.permissions import has_invoice_credit_access

        QuotationMembership.objects.create(
            user=self.sales,
            role="quotation_user",
        )
        expiry = timezone.now() + timedelta(days=7)
        InvoiceAccessGrant.objects.create(
            user=self.sales,
            role="invoice_user",
            granted_by=self.admin,
            expires_at=expiry,
        )
        result = self.api.put(
            f"/api/v1/quotation/desk/members/{self.sales.pk}",
            {
                "quote": "quotation_user",
                "invoice": "invoice_admin",
                "quote_all": None,
                "invoice_all": True,
                "credit_enabled": False,
                "revision": self.api.get(self.url).data["revision"],
            },
            format="json",
        )
        self.assertEqual(result.status_code, 200, result.data)
        grant = InvoiceAccessGrant.objects.get(user=self.sales, is_active=True)
        self.assertEqual(grant.expires_at, expiry)
        self.sales.refresh_from_db()
        self.assertFalse(has_invoice_credit_access(self.sales))
        self.assertTrue(DeskPolicy.objects.get(user=self.sales).invoice_all)

    def test_decision_snapshot_has_no_external_workflow_dependency(self):
        from quotation.services.authorization import (
            evaluate_quote_authorization,
        )

        self.quote.grand_total = Decimal("150")
        original = evaluate_quote_authorization(self.sales, self.quote, [])
        self.assertTrue(original["requires_approval"])
        self.assertEqual(original["reasons"], ["default"])
        self.action(
            "save_rule",
            {
                "kind": "conditional",
                "plan_id": None,
                "rule": {"name": "Limit", "limits": {"USD": "200"}},
                "user_ids": [self.sales.pk],
            },
        )
        new = evaluate_quote_authorization(self.sales, self.quote, [])
        self.assertFalse(new["requires_approval"])
        self.assertGreater(new["revision"], original["revision"])
        self.assertEqual(original["reasons"], ["default"])
        self.assertEqual(new["authorization"]["source"], "personal")

    def test_invalid_financial_data_never_bypasses_conditional_rule(self):
        plan = self.plan("Strict", trigger_mode="all")
        self.assign(plan, [self.sales.pk])
        self.quote.grand_total = Decimal("10")
        self.assertIn(
            "invalid_data",
            decision(self.sales, self.quote, [{"discount_percent": "NaN"}]),
        )
        self.assertIn(
            "currency",
            decision(
                self.sales,
                self.quote,
                [
                    {"currency": "EUR", "discount_percent": "0"},
                ],
            ),
        )
