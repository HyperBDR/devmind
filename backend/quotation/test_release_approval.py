import json
from unittest.mock import patch

import httpx
from django.test import TestCase, override_settings
from quotation.models import (
    ApprovalMappingVersion,
    QuoteApprovalConfig,
    StorageConnection,
    StorageMount,
)
from quotation.services.approval_form import FormError, build_form, preview_values
from quotation.services.release_approval import (
    RELEASE_APP_ID,
    RELEASE_APPROVAL_CODE,
    initialize_release_approval,
)

# Captured reviewed form structure only: no customer data, credentials or instances.
FORM = [
    {
        "id": "widget17986874466130001",
        "name": "说明 1",
        "type": "text",
        "required": True,
    },
    {
        "id": "widget17985266362770001",
        "name": "Quote No. / Revision",
        "type": "input",
        "required": True,
    },
    {
        "id": "widget17985266619460001",
        "name": "Customer",
        "type": "input",
        "required": True,
    },
    {
        "id": "widget17985266746400001",
        "name": "Project",
        "type": "input",
        "required": True,
    },
    {
        "id": "widget17986875081220001",
        "name": "Summary Grand Total",
        "type": "input",
        "required": True,
    },
    {
        "id": "widget17986875173570001",
        "name": "Reason for Approval",
        "type": "textarea",
        "required": True,
    },
    {
        "id": "widget17986875297380001",
        "name": "-副本",
        "type": "text",
        "required": True,
    },
    {
        "id": "widget17986875503090001",
        "name": "Date",
        "type": "input",
        "required": True,
    },
    {
        "id": "widget17986875577860001",
        "name": "Quote Valid Till",
        "type": "input",
        "required": True,
    },
    {
        "id": "widget17985267941380001",
        "name": "Ship to",
        "type": "fieldList",
        "required": True,
        "children": [
            {
                "id": "widget17985268105350001",
                "name": "Company",
                "type": "input",
                "required": True,
            },
            {
                "id": "widget17985268282870001",
                "name": "Name",
                "type": "input",
                "required": True,
            },
            {
                "id": "widget17985268632630001",
                "name": "Email",
                "type": "input",
                "required": True,
            },
        ],
    },
    {
        "id": "widget17985268983020001",
        "name": "Bill to",
        "type": "fieldList",
        "required": True,
        "children": [
            {
                "id": "widget17985268983660001",
                "name": "Name",
                "type": "input",
                "required": True,
            },
            {
                "id": "widget17985268983030001",
                "name": "Company",
                "type": "input",
                "required": True,
            },
            {
                "id": "widget17985268984320001",
                "name": "Email",
                "type": "input",
                "required": True,
            },
        ],
    },
    {
        "id": "widget17985272307480001",
        "name": "Payment Terms",
        "type": "input",
        "required": True,
    },
    {
        "id": "widget17985273303800001",
        "name": "Currency",
        "type": "input",
        "required": True,
    },
    {
        "id": "widget17986876131560001",
        "name": "说明 6",
        "type": "text",
        "required": True,
    },
    {
        "id": "widget17985271844530001",
        "name": "Price Basis",
        "type": "input",
        "required": True,
    },
    {
        "id": "widget17376192619340001",
        "name": "Software",
        "type": "fieldList",
        "required": True,
        "children": [
            {
                "id": "widget17985273978180001",
                "name": "Item",
                "type": "input",
                "required": False,
            },
            {
                "id": "widget17985274068120001",
                "name": "Description",
                "type": "input",
                "required": False,
            },
            {
                "id": "widget17986877146010001",
                "name": "Qty",
                "type": "input",
                "required": False,
            },
            {
                "id": "widget17986877278340001",
                "name": "List Price",
                "type": "input",
                "required": False,
            },
            {
                "id": "widget17986877573720001",
                "name": "Discount(%)",
                "type": "number",
                "required": False,
            },
            {
                "id": "widget17986877807290001",
                "name": "Net Unit Price",
                "type": "number",
                "required": False,
            },
            {
                "id": "widget17986877930340001",
                "name": "Extended Price",
                "type": "number",
                "required": False,
            },
        ],
    },
    {
        "id": "widget17985278473920001",
        "name": "Software subscription subtotal",
        "type": "input",
        "required": True,
    },
    {
        "id": "widget17985278802980001",
        "name": "Others",
        "type": "fieldList",
        "required": True,
        "children": [
            {
                "id": "widget17985278802980002",
                "name": "Item",
                "type": "input",
                "required": False,
            },
            {
                "id": "widget17985278803230001",
                "name": "Description",
                "type": "input",
                "required": False,
            },
            {
                "id": "widget17986878268170001",
                "name": "Qty",
                "type": "input",
                "required": False,
            },
            {
                "id": "widget17986878376260001",
                "name": "List Price",
                "type": "input",
                "required": False,
            },
            {
                "id": "widget17985278803970001",
                "name": "Discount(%)",
                "type": "number",
                "required": False,
            },
            {
                "id": "widget17986878660090001",
                "name": "Net Unit Price",
                "type": "number",
                "required": False,
            },
            {
                "id": "widget17986878754420001",
                "name": "Extended Price",
                "type": "number",
                "required": False,
            },
        ],
    },
    {
        "id": "widget17985279000410001",
        "name": "Others Subtotal",
        "type": "input",
        "required": True,
    },
    {
        "id": "widget17986878929950001",
        "name": "说明 7",
        "type": "text",
        "required": True,
    },
    {
        "id": "widget17986879069800001",
        "name": "Subtotal (excl. GST)",
        "type": "input",
        "required": True,
    },
    {
        "id": "widget17986879226480001",
        "name": "Tax Type / Rate",
        "type": "input",
        "required": True,
    },
    {
        "id": "widget17986879452240001",
        "name": "Tax Amount",
        "type": "input",
        "required": True,
    },
    {
        "id": "widget17986879534810001",
        "name": "Deduction",
        "type": "input",
        "required": True,
    },
    {
        "id": "widget17986879663850001",
        "name": "Grand Total (incl. tax)",
        "type": "input",
        "required": True,
    },
    {
        "id": "widget17986879802430001",
        "name": "说明 9",
        "type": "text",
        "required": True,
    },
    {
        "id": "widget17376218296960001",
        "name": "Quotation Notes",
        "type": "input",
        "required": False,
    },
]


@override_settings(FEISHU_APP_ID=RELEASE_APP_ID, FEISHU_APP_SECRET="fixture-secret")
class ReleaseApprovalTests(TestCase):
    def setUp(self):
        self.form = json.loads(json.dumps(FORM))
        self.paths = []
        self.tenant = "tenant-fixture"
        self.failure = None
        self.legacy = StorageConnection.objects.create(
            display_name="Existing archive",
            external_tenant_id="legacy-default",
            app_id=RELEASE_APP_ID,
            app_secret="fixture-secret",
            is_default=True,
        )
        self.mount = StorageMount.objects.create(
            connection=self.legacy,
            root_folder_token="fixture-archive-root",
        )

    def handle(self, request):
        path = request.url.path
        self.paths.append((request.method, path))
        if path.endswith("/tenant_access_token/internal"):
            self.assertEqual(request.method, "POST")
            return httpx.Response(
                200, json={"code": 0, "tenant_access_token": "test-token"}
            )
        self.assertEqual(request.method, "GET")
        self.assertEqual(request.headers["Authorization"], "Bearer test-token")
        if path.endswith("/tenant/v2/tenant/query"):
            data = {"tenant": {"tenant_key": self.tenant}}
        elif path.endswith("/approval/v4/approvals/" + RELEASE_APPROVAL_CODE):
            self.assertEqual(request.url.params["nested_mutable_group"], "true")
            data = {
                "approval_name": "Overseas - Quotation Request",
                "status": "ACTIVE",
                "form_widget_relation": '{"groups":[]}',
                "node_list": [{"need_approver": False}],
                "form": json.dumps(self.form),
            }
        else:
            self.fail("Unexpected remote write or request")
        if self.failure and path.endswith(self.failure):
            return httpx.Response(
                403, json={"code": 99991672, "msg": "private response"}
            )
        return httpx.Response(200, json={"code": 0, "data": data})

    def run_bootstrap(self):
        real_client = httpx.Client
        with patch(
            "quotation.services.feishu_client.httpx.Client",
            side_effect=lambda **kwargs: real_client(
                transport=httpx.MockTransport(self.handle), **kwargs
            ),
        ):
            return initialize_release_approval()

    def assert_unchanged(self):
        self.legacy.refresh_from_db()
        self.mount.refresh_from_db()
        self.assertEqual(self.legacy.external_tenant_id, "legacy-default")
        self.assertTrue(self.legacy.is_default)
        self.assertEqual(self.mount.connection_id, self.legacy.pk)
        self.assertEqual(self.mount.root_folder_token, "fixture-archive-root")

    def test_initial_binding_and_repeat_with_three_product_cases(self):
        self.assertEqual(self.run_bootstrap(), "activated")
        config = QuoteApprovalConfig.objects.get(pk=1)
        self.assertTrue(config.enabled)
        active = config.active
        self.assertEqual(active.approval_code, RELEASE_APPROVAL_CODE)
        self.assertEqual(active.tenant_key, self.tenant)
        self.assertEqual(active.connection.app_id, RELEASE_APP_ID)
        self.assertFalse(active.connection.is_default)
        self.assertIsNone(active.confirmed_by)
        self.assertEqual(sum(bool(row["business_key"]) for row in active.mapping), 42)
        self.assertEqual(StorageConnection.objects.count(), 2)
        self.assert_unchanged()
        self.assertEqual(len(self.paths), 3)
        for indexes, expected in (([0, 1], (1, 1)), ([0], (1, 0)), ([1], (0, 1))):
            with self.subTest(indexes=indexes):
                values = preview_values()
                values["items"] = [values["items"][i] for i in indexes]
                values["approval_note"] = "Fixture internal note"
                form = build_form(active.definition, active.mapping, values, "ou_demo")
                by_id = {row["id"]: row["value"] for row in form}
                self.assertEqual(
                    (
                        len(by_id["widget17376192619340001"]),
                        len(by_id["widget17985278802980001"]),
                    ),
                    expected,
                )
                self.assertIn("Fixture internal note", by_id["widget17986875173570001"])
                self.assertEqual(
                    by_id["widget17986875081220001"], by_id["widget17986879663850001"]
                )
        self.assertIn("skipped", self.run_bootstrap())
        self.assertEqual(len(self.paths), 3)
        self.assertEqual(ApprovalMappingVersion.objects.count(), 1)
        config.refresh_from_db()
        self.assertEqual(config.revision, 1)
        config.enabled = False
        config.save(update_fields=["enabled"])
        self.assertIn("skipped", self.run_bootstrap())
        config.refresh_from_db()
        self.assertFalse(config.enabled)

    def test_manual_draft_and_disabled_revision_are_not_overwritten(self):
        config = QuoteApprovalConfig.objects.create(pk=1, draft={"operator": "draft"})
        self.assertIn("skipped", self.run_bootstrap())
        self.assertFalse(self.paths)
        config.draft = {}
        config.revision = 4
        config.save()
        self.assertIn("skipped", self.run_bootstrap())
        self.assertFalse(self.paths)
        config.refresh_from_db()
        self.assertEqual(config.revision, 4)

    def test_permission_errors_do_not_bind_or_create_connection(self):
        for failure in (
            "/tenant/v2/tenant/query",
            "/approvals/" + RELEASE_APPROVAL_CODE,
        ):
            with self.subTest(failure=failure):
                self.failure = failure
                with self.assertRaises(FormError) as exc:
                    self.run_bootstrap()
                self.assertEqual(exc.exception.issue["code"], "feishu_unavailable")
                self.assertFalse(QuoteApprovalConfig.objects.exists())
                self.assertEqual(StorageConnection.objects.count(), 1)
                self.assert_unchanged()

    def test_changed_field_requires_review_without_writes(self):
        self.form[1]["name"] = "Unreviewed field"
        with self.assertRaises(FormError) as exc:
            self.run_bootstrap()
        self.assertEqual(exc.exception.issue["code"], "release_template_changed")
        self.assertFalse(QuoteApprovalConfig.objects.exists())
        self.assertEqual(StorageConnection.objects.count(), 1)

    def test_unknown_required_field_blocks_activation(self):
        self.form.append(
            {"id": "new_field", "name": "Unknown", "type": "input", "required": True}
        )
        with self.assertRaises(FormError) as exc:
            self.run_bootstrap()
        self.assertEqual(exc.exception.issue["code"], "mapping_incomplete")
        self.assertFalse(QuoteApprovalConfig.objects.exists())

    def test_conflicting_true_tenant_connection_not_overwritten(self):
        other = StorageConnection.objects.create(
            display_name="Other application",
            external_tenant_id=self.tenant,
            app_id="another-app",
            app_secret="another-secret",
        )
        with self.assertRaises(FormError) as exc:
            self.run_bootstrap()
        self.assertEqual(exc.exception.issue["code"], "connection_unavailable")
        other.refresh_from_db()
        self.assertEqual(other.app_id, "another-app")
        self.assertFalse(QuoteApprovalConfig.objects.exists())
        self.assertEqual(StorageConnection.objects.count(), 2)
        self.assert_unchanged()

    def test_existing_verified_tenant_connection_is_reused(self):
        existing = StorageConnection.objects.create(
            display_name="Existing approval",
            external_tenant_id=self.tenant,
            app_id=RELEASE_APP_ID,
            app_secret="fixture-secret",
        )
        self.assertEqual(self.run_bootstrap(), "activated")
        config = QuoteApprovalConfig.objects.get(pk=1)
        self.assertEqual(config.active.connection_id, existing.pk)
        self.assertEqual(StorageConnection.objects.count(), 2)

    @override_settings(FEISHU_APP_ID="another-app")
    def test_other_deployment_never_queries_or_creates_anything(self):
        self.assertIn("skipped", self.run_bootstrap())
        self.assertFalse(self.paths)
        self.assertFalse(QuoteApprovalConfig.objects.exists())

    def test_conditional_field_is_not_activated(self):
        self.form[1]["display_condition"] = {"unsupported": True}
        with self.assertRaises(FormError) as exc:
            self.run_bootstrap()
        self.assertEqual(exc.exception.issue["code"], "mapping_incomplete")
        self.assertFalse(QuoteApprovalConfig.objects.exists())
        self.assertEqual(StorageConnection.objects.count(), 1)

    def test_multiline_notes_and_description_survive_compatible_type_upgrade(self):
        # The real template currently has input controls. Multiline data must
        # not be silently truncated. An in-place textarea upgrade is compatible.
        from quotation.services.approval_form import normalize_definition
        from quotation.services.release_approval import _release_mapping

        from importlib import import_module

        standard_notes = import_module(
            "quotation.migrations.0046_quote_remarks_template"
        ).STANDARD_BODY
        definition = normalize_definition(
            {"status": "ACTIVE", "form": json.dumps(self.form)}
        )
        mapping = _release_mapping(definition)["mapping"]
        for field in ("Quotation Notes", "Description"):
            values = preview_values()
            if field == "Quotation Notes":
                values["remarks_disclaimer"] = standard_notes
            else:
                values["items"][0]["description"] = "First line\nSecond line"
            with self.subTest(field=field), self.assertRaises(FormError) as exc:
                build_form(definition, mapping, values, "ou_demo")
            self.assertEqual(exc.exception.issue["code"], "invalid_value")
            self.assertEqual(exc.exception.issue["field"], field)

        values = preview_values()
        values["remarks_disclaimer"] = standard_notes
        values["items"][0]["description"] = "First line\nSecond line"

        for field in self.form:
            if field["name"] == "Quotation Notes":
                field["type"] = "textarea"
            for child in field.get("children", []):
                if child["name"] == "Description":
                    child["type"] = "textarea"
        self.assertEqual(self.run_bootstrap(), "activated")
        active = QuoteApprovalConfig.objects.get(pk=1).active
        result = {
            row["id"]: row["value"]
            for row in build_form(active.definition, active.mapping, values, "ou_demo")
        }
        self.assertEqual(
            result["widget17376218296960001"], values["remarks_disclaimer"]
        )
        software = {
            row["id"]: row["value"] for row in result["widget17376192619340001"][0]
        }
        self.assertEqual(
            software["widget17985274068120001"], values["items"][0]["description"]
        )
