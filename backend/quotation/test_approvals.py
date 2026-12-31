import json
import time
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from hashlib import sha256
from threading import Barrier
from unittest.mock import patch

import httpx
from allauth.account.models import EmailAddress
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import close_old_connections, connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils.translation import override
from rest_framework.test import APIClient

from accounts.models import Role
from invoice.models import Invoice
from quotation.models import (
    ApprovalMappingVersion,
    DocumentAsset,
    ExportJob,
    Quotation,
    QuotationMembership,
    QuoteApproval,
    QuoteApprovalConfig,
    QuoteAuthorizationAssignment,
    QuoteAuthorizationPlan,
    UserQuotationCatalog,
    StorageConnection,
)
from quotation.services.approval_gate import require_release
from quotation.services.approvals import process
from quotation.test_approval_form import provider_definition, widget
from quotation.test_hardening import quote_payload

SETTINGS = "/api/v1/quotation/feishu/approval/settings"
QUOTES = "/api/v1/quotation/quotations"
INVOICES = "/api/v1/invoice/invoices/from-quotation"


class FeishuTransport:
    """Protocol fixture; requests exercise the shipping Feishu client."""

    def __init__(self):
        self.definition = provider_definition()
        self.instances = {}
        self.creates = []
        self.timeout_after_create = False
        self.reject_create = False
        self.requests = []
        self.fail_definition = False
        self.missing_user = False

    def handle(self, request):
        path = request.url.path.removeprefix("/open-apis")
        self.requests.append((request.method, path))
        body = json.loads(request.content) if request.content else {}
        if path == "/auth/v3/tenant_access_token/internal":
            return httpx.Response(
                200, json={"code": 0, "tenant_access_token": "qa-token"}
            )
        assert request.headers["Authorization"] == "Bearer qa-token"
        if path == "/tenant/v2/tenant/query":
            data = {"tenant": {"tenant_key": "tenant-qa"}}
        elif path in {
            "/approval/v4/approvals/demo",
            "/approval/v4/approvals/other",
        }:
            if self.fail_definition:
                raise httpx.ReadTimeout(
                    "definition read failed", request=request
                )
            data = deepcopy(self.definition)
        elif path.endswith("/subscribe"):
            data = {}
        elif path == "/contact/v3/users/ou_manager":
            data = {"user": {"open_id": "ou_manager", "name": "Alex"}}
        elif path == "/contact/v3/users/ou_qa":
            return httpx.Response(403, json={"code": 99991672})
        elif path == "/contact/v3/users/batch_get_id":
            assert request.url.params["user_id_type"] == "open_id"
            if self.missing_user:
                return httpx.Response(
                    200, json={"code": 0, "data": {"user_list": []}}
                )
            data = {
                "user_list": [{"email": body["emails"][0], "user_id": "ou_qa"}]
            }
        elif path == "/approval/v4/instances/cancel":
            identity_type = request.url.params["user_id_type"]
            assert body["user_id"] == {"open_id": "ou_qa", "user_id": "qa"}[
                identity_type
            ]
            for instance in self.instances.values():
                if instance["instance_code"] == body["instance_code"]:
                    instance["status"] = "CANCELED"
            data = {}
        elif path == "/approval/v4/instances" and request.method == "POST":
            self.creates.append(body)
            if self.reject_create:
                return httpx.Response(
                    400, json={"code": 1390001, "msg": "sensitive vendor echo"}
                )
            instance_id = "instance-" + str(len(self.creates))
            self.instances[body["uuid"]] = {
                **body,
                "instance_code": instance_id,
                "status": "PENDING",
                "task_list": [
                    {
                        "node_name": "Finance",
                        "status": "APPROVED",
                        "open_id": "ou_qa",
                    },
                    {
                        "node_name": "Management",
                        "status": "PENDING",
                        "open_id": "ou_manager",
                    },
                ],
                "comment_list": [
                    {"comment": "QA only", "create_time": "1784263400000"}
                ],
            }
            if self.timeout_after_create:
                raise httpx.ReadTimeout("create read failed", request=request)
            data = {"instance_code": instance_id}
        elif path.startswith("/approval/v4/instances/"):
            identifier = path.rsplit("/", 1)[-1]
            data = self.instances.get(identifier) or next(
                (
                    value
                    for value in self.instances.values()
                    if value["instance_code"] == identifier
                ),
                None,
            )
            if not data:
                return httpx.Response(400, json={"code": 1390003})
        else:
            raise AssertionError(path)
        return httpx.Response(200, json={"code": 0, "data": data})


class ApprovalWorkflowTests(TestCase):
    def setUp(self):
        cache.clear()
        self.admin = User.objects.create_superuser(
            "approval-admin", "sales@example.test", "test"
        )
        EmailAddress.objects.create(
            user=self.admin,
            email=self.admin.email,
            verified=True,
            primary=True,
        )
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.feishu = FeishuTransport()
        self.connection = StorageConnection.objects.create(
            display_name="QA Feishu",
            external_tenant_id="tenant-qa",
            app_id="cli_qa",
            app_secret="test-only-secret",
        )
        client = httpx.Client
        patcher = patch(
            "quotation.services.feishu_client.httpx.Client",
            side_effect=lambda **kw: client(
                transport=httpx.MockTransport(self.feishu.handle),
                **kw,
            ),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def settings(self, action, **kw):
        return self.client.post(
            SETTINGS,
            {
                "action": action,
                "connection_id": self.connection.pk,
                "approval_code": "demo",
                **kw,
            },
            format="json",
        )

    def enable(self):
        initial = self.settings("discover")
        self.assertEqual(initial.status_code, 200, initial.data)
        response = self.settings(
            "activate",
            revision=initial.data["revision"],
            fingerprint=initial.data["fingerprint"],
        )
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def submit(self, number="QA-APPROVAL-001", **kw):
        created = self.client.post(
            QUOTES,
            {
                **quote_payload(number),
                "will_generate": True,
                **kw,
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)
        return Quotation.objects.get(pk=created.data["id"])

    def act(self, quotation, action):
        return self.client.post(
            f"{QUOTES}/{quotation.pk}/approval",
            {
                "action": action,
                "revision": quotation.version_current,
            },
            format="json",
        )

    @patch.dict("os.environ", {"FEISHU_APP_ID": "cli_qa"})
    @patch(
        "cloud_billing.services.recharge_approval.list_feishu_users",
        return_value=[{"user_id": "qa", "name": "QA", "email": "qa@example.test"}],
    )
    def test_selected_directory_member_can_submit_and_withdraw(self, _users):
        self.enable()
        quote = self.submit()
        attempt = QuoteApproval.objects.get()
        attempt.status = "unsubmitted"
        attempt.save(update_fields=["status"])
        path = f"{QUOTES}/{quote.pk}/approval"
        data = {"revision": quote.version_current, "action": "submit"}
        denied = self.client.post(
            path, {**data, "submitter_user_id": "unknown"}, format="json"
        )
        self.assertEqual(denied.status_code, 409, denied.data)
        response = self.client.post(
            path, {**data, "submitter_user_id": "qa"}, format="json"
        )
        self.assertEqual(response.status_code, 202, response.data)
        process(attempt.pk)
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, "pending", attempt.issue)
        self.assertEqual(attempt.actor_id, self.admin.pk)
        self.assertEqual(self.feishu.creates[0]["user_id"], "qa")
        self.assertNotIn("open_id", self.feishu.creates[0])
        self.assertNotIn(
            ("POST", "/contact/v3/users/batch_get_id"), self.feishu.requests
        )
        withdrawn = self.act(quote, "withdraw")
        self.assertEqual(withdrawn.status_code, 202, withdrawn.data)
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, "canceled", attempt.issue)

    def test_legacy_admin_uses_own_feishu_identity(self):
        self.enable()
        EmailAddress.objects.filter(user=self.admin).delete()
        self.submit()
        attempt = QuoteApproval.objects.get()
        process(attempt.pk)
        self.assertEqual(attempt.submitter_email, self.admin.email)
        self.assertEqual(self.feishu.creates[0]["open_id"], "ou_qa")
        self.assertFalse(EmailAddress.objects.filter(user=self.admin).exists())

    def test_managed_writer_uses_own_feishu_identity(self):
        self.enable()
        writer = User.objects.create_user("sales", "writer@example.test")
        role = Role.objects.create(
            name="Sales", visible_features=["quotation_management"]
        )
        role.users.add(writer)
        self.client.force_authenticate(writer)
        self.submit()
        attempt = QuoteApproval.objects.get()
        self.assertEqual(attempt.submitter_email, writer.email)
        process(attempt.pk)
        self.assertEqual(self.feishu.creates[0]["open_id"], "ou_qa")

    def test_legacy_email_boundaries(self):
        from quotation.services.approvals import _has_submitter_email

        addresses = EmailAddress.objects.filter(user=self.admin)
        addresses.update(verified=False)
        self.assertFalse(_has_submitter_email(self.admin))
        addresses.delete()
        other = User.objects.create_user("other", "other@example.test")
        self.assertTrue(_has_submitter_email(other))
        self.assertTrue(_has_submitter_email(self.admin))
        for value in ("", "invalid", other.email.upper()):
            self.admin.email = value
            self.assertFalse(_has_submitter_email(self.admin))
        self.admin.refresh_from_db()
        EmailAddress.objects.create(
            user=other, email=self.admin.email.upper(), verified=True
        )
        self.assertFalse(_has_submitter_email(self.admin))

    def test_missing_feishu_user_blocks_managed_account(self):
        self.enable()
        EmailAddress.objects.filter(user=self.admin).delete()
        self.submit()
        attempt = QuoteApproval.objects.get()
        self.feishu.missing_user = True
        process(attempt.pk)
        attempt.refresh_from_db()
        self.assertEqual(attempt.issue["code"], "identity_missing")
        self.assertFalse(self.feishu.creates)

    def test_legacy_admin_email_change_blocks_submission(self):
        self.enable()
        EmailAddress.objects.filter(user=self.admin).delete()
        self.submit()
        attempt = QuoteApproval.objects.get()
        self.admin.email = "changed@example.test"
        self.admin.save(update_fields=["email"])
        process(attempt.pk)
        attempt.refresh_from_db()
        self.assertEqual(attempt.issue["code"], "identity_missing")
        self.assertFalse(self.feishu.creates)

    @override_settings(QUOTATION_APPROVAL_INSPECTION_ONLY=True)
    def test_inspection_allows_other_definitions_without_writes(self):
        found = self.settings("discover", approval_code="other")
        self.assertEqual(found.status_code, 200)
        self.assertTrue(found.data["inspection_only"])
        args = {
            "approval_code": "other",
            "revision": found.data["revision"],
            "fingerprint": found.data["fingerprint"],
        }
        self.assertTrue(self.settings("preview", **args).data["preview"])
        for action in ("activate", "draft", "disable", "subscribe", "sync"):
            result = self.settings(action, **args)
            self.assertEqual(result.status_code, 409)
            self.assertEqual(result.data["issue"]["code"], "inspection_only")
        self.assertFalse(ApprovalMappingVersion.objects.exists())
        self.assertFalse(self.feishu.creates)

    def test_settings_preview_draft_reopen_and_compare_and_swap(self):
        fields = json.loads(self.feishu.definition["form"])
        fields[2].update(custom_id="", name="Customer name")
        self.feishu.definition["form"] = json.dumps(fields)
        found = self.settings("discover")
        self.assertEqual(found.status_code, 200, found.data)
        self.assertIn(
            "required_mapping", {row["code"] for row in found.data["issues"]}
        )
        stamp = dict(
            revision=found.data["revision"],
            fingerprint=found.data["fingerprint"],
        )
        choice = [
            {"path": "/widget_customer_name", "business_key": "customer_name"}
        ]
        preview = self.settings("preview", **stamp, selections=choice)
        self.assertEqual(preview.status_code, 200)
        self.assertIn("ABC Technology", json.dumps(preview.data["preview"]))
        saved = self.settings("draft", **stamp, selections=choice)
        self.assertEqual(saved.status_code, 200)
        self.assertFalse(QuoteApprovalConfig.objects.get().enabled)
        self.assertEqual(
            self.settings("activate", **stamp, selections=choice).status_code,
            409,
        )
        refetched = self.settings("discover")
        self.assertEqual(
            refetched.data["mapping"][2]["business_key"], "customer_name"
        )
        self.assertEqual(
            self.settings(
                "activate",
                revision=refetched.data["revision"],
                fingerprint=refetched.data["fingerprint"],
                selections=choice,
            ).status_code,
            200,
        )
        self.assertEqual(
            self.settings("discover").data["mapping"][2]["source"], "manual"
        )
        other = self.settings("discover", approval_code="other")
        self.assertIsNone(other.data["mapping"][2]["business_key"])
        self.assertNotIn(
            "test-only-secret", str(self.client.get(SETTINGS).data)
        )
        self.assertEqual(self.feishu.creates, [])

    def test_catalog_discount_and_limits_are_frozen_before_dispatch(self):
        """Price changes after submission must not change the decision."""
        fields = json.loads(self.feishu.definition["form"])
        fields.extend([
            widget("max_discount", "number"),
            widget("approval_reasons", "textarea"),
        ])
        self.feishu.definition["form"] = json.dumps(fields)
        self.enable()
        plan = QuoteAuthorizationPlan.objects.create(
            name="Limit", limits={"USD": "700"}, discount=15
        )
        QuoteAuthorizationAssignment.objects.create(user=self.admin, plan=plan)
        catalog = UserQuotationCatalog.objects.create(
            user=self.admin, products=[{"id": "p", "prices": {"USD": 1000}}]
        )
        item = quote_payload()["items"][0]
        item.update(item_id="p", list_price="800", discount_percent="0")
        self.client.credentials(HTTP_ACCEPT_LANGUAGE="en-US")
        quote = self.submit(items=[item])
        attempt = QuoteApproval.objects.get()
        self.assertEqual(attempt.authorization["reasons"], ["amount", "discount"])
        catalog.delete()
        plan.discount = 30
        plan.save()
        with self.captureOnCommitCallbacks() as callbacks:
            repeat = self.client.post(
                f"{QUOTES}/{quote.pk}/generate", {}, format="json"
            )
        self.assertEqual(repeat.status_code, 200)
        self.assertFalse(callbacks)
        self.assertEqual(QuoteApproval.objects.get().pk, attempt.pk)
        self.assertEqual(quote.versions.count(), 1)
        with override("zh-hans"):
            process(attempt.pk)
        attempt.refresh_from_db()
        form = {
            row["id"]: row["value"]
            for row in json.loads(attempt.payload["form"])
        }
        self.assertEqual(form["widget_max_discount"], 20)
        reason = form["widget_approval_reasons"]
        self.assertIn("effective discount (20%) exceeds the 15% limit", reason)
        self.assertIn("exceeds the USD 700.00 approval limit", reason)
        self.assertEqual(len(self.feishu.creates), 1)

    def test_deferred_note_is_version_bound_and_submission_is_idempotent(self):
        rows = json.loads(self.feishu.definition["form"])
        rows.append(widget("approval_note", "textarea", required=False))
        self.feishu.definition["form"] = json.dumps(rows)
        self.enable()
        quote = self.submit(defer_approval=True)
        attempt = QuoteApproval.objects.get()
        self.assertEqual(attempt.status, "unsubmitted")
        process(attempt.pk, force=True)
        self.assertFalse(self.feishu.creates)
        path = f"{QUOTES}/{quote.pk}/approval"
        payload = {"revision": quote.version_current, "approval_note": "Special pricing"}
        saved = self.client.post(path, {**payload, "action": "save_note"}, format="json")
        self.assertEqual(saved.status_code, 202, saved.data)
        self.assertTrue(saved.data["can_submit"])
        listing = self.client.get(QUOTES).data["items"][0]
        self.assertEqual(listing["approval_note"], "Special pricing")
        self.assertTrue(listing["can_submit"])
        self.assertFalse(self.feishu.creates)
        for _ in range(2):
            response = self.client.post(path, {**payload, "action": "submit"}, format="json")
            self.assertEqual(response.status_code, 202, response.data)
        self.assertEqual(QuoteApproval.objects.count(), 1)
        process(attempt.pk)
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, "pending")
        self.assertEqual(len(self.feishu.creates), 1)
        form = {item["id"]: item["value"] for item in json.loads(attempt.payload["form"])}
        self.assertEqual(form["widget_approval_note"], "Special pricing")
        change = self.client.post(path, {**payload, "action": "save_note", "approval_note": "Changed"}, format="json")
        self.assertEqual(change.status_code, 409)
        attempt.refresh_from_db()
        self.assertEqual(attempt.approval_note, "Special pricing")

    def test_disabled_integration_never_releases_default_approval(
        self,
    ):
        draft = self.client.post(QUOTES, quote_payload(), format="json")
        self.assertEqual(draft.data["approval_status"], "draft")
        self.assertFalse(QuoteApproval.objects.exists())
        self.assertEqual(
            self.client.post(
                f"{QUOTES}/{draft.data['id']}/exports",
                {"formats": ["xlsx"]},
                format="json",
            ).status_code,
            409,
        )
        quote = self.submit()
        self.assertEqual(quote.versions.get().approval_status, "queued")
        attempt = QuoteApproval.objects.get()
        self.assertEqual(attempt.authorization["reasons"], ["default"])
        process(attempt.pk)
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, "config_error")
        self.assertEqual(
            self.client.post(
                INVOICES,
                {
                    "quotation_id": quote.pk,
                    "revision": quote.version_current,
                },
                format="json",
            ).status_code,
            405,
        )
        self.assertFalse(ExportJob.objects.exists())
        self.assertFalse(self.feishu.creates)

    def test_submitter_display_name_follows_remote_identity(self):
        self.enable()
        quote = self.submit()
        attempt = QuoteApproval.objects.get()
        process(attempt.pk)
        instance = self.feishu.instances[str(attempt.pk)]
        # The requester does not have to be an approver on the workflow.
        instance["task_list"] = [instance["task_list"][1]]
        with patch(
            "quotation.services.feishu_approval.ApprovalAPI.approver_name",
            side_effect=lambda oid: {"ou_qa": "Requester QA", "ou_manager": "Alex"}[oid],
        ):
            process(attempt.pk, force=True)
        details = self.client.get(f"{QUOTES}/{quote.pk}/approval")
        self.assertEqual(details.data["submitter"], "Requester QA")
        self.assertEqual(details.data["progress"]["tasks"][0]["approver_name"], "Alex")
        self.assertNotIn("ou_qa", str(details.data["progress"]))

    def test_timeout_multilevel_approval_and_revision_isolation(
        self,
    ):
        self.enable()
        quote = self.submit()
        attempt = QuoteApproval.objects.get()
        self.feishu.timeout_after_create = True
        process(attempt.pk)
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, "review")
        self.assertIsNone(attempt.instance_code)
        self.assertEqual(attempt.payload["uuid"], str(attempt.pk))
        self.assertEqual(attempt.payload["approval_code"], "demo")
        self.assertFalse(attempt.payload["allow_resubmit"])
        self.assertEqual(len(self.feishu.creates), 1)
        form = {
            row["id"]: row["value"]
            for row in json.loads(attempt.payload["form"])
        }
        self.assertEqual(
            form["widget_grand_total"],
            float(attempt.version.snapshot_json["grand_total"]),
        )
        process(attempt.pk, force=True)
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, "pending")
        self.assertEqual(attempt.progress["tasks"][0]["status"], "APPROVED")
        page = self.client.get(QUOTES)
        self.assertEqual(
            page.data["items"][0]["approval_step"], "Management · Alex"
        )
        self.assertTrue(attempt.progress["tasks"][0]["is_submitter"])
        self.assertNotIn("ou_manager", str(attempt.progress))
        self.assertTrue(page.data["items"][0]["can_withdraw"])
        self.assertEqual(
            self.client.post(f"{QUOTES}/{quote.pk}/copy").status_code, 409
        )
        self.assertIn("synced_at", attempt.progress)
        self.assertEqual(
            self.client.put(
                f"{QUOTES}/{quote.pk}",
                {
                    "project_name": "Changed while pending",
                },
                format="json",
            ).status_code,
            409,
        )
        self.assertEqual(
            self.client.post(
                f"{QUOTES}/{quote.pk}/exports",
                {
                    "formats": ["pdf"],
                    "quotation_version": 1,
                    "preview": True,
                },
                format="json",
            ).status_code,
            409,
        )
        self.feishu.instances[str(attempt.pk)]["status"] = "APPROVED"
        with patch("quotation.services.approvals.archive_released") as archive:
            with self.captureOnCommitCallbacks(execute=True):
                process(attempt.pk, force=True)
            archive.assert_called_once_with(attempt.pk)
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, "approved")
        self.assertEqual(attempt.instance_code, "instance-1")
        first_invoice = self.client.post(
            INVOICES,
            {
                "quotation_id": quote.pk,
                "revision": 1,
            },
            format="json",
        )
        self.assertEqual(first_invoice.status_code, 405, first_invoice.data)
        self.assertFalse(Invoice.objects.exists())
        revised = self.client.put(
            f"{QUOTES}/{quote.pk}",
            {"project_name": "Revision two"},
            format="json",
        )
        self.assertEqual(revised.status_code, 200, revised.data)
        self.assertEqual(revised.data["approval_status"], "queued")
        process(attempt.pk, force=True)
        self.assertEqual(
            quote.versions.get(version_no=2).approval_status, "queued"
        )
        self.assertEqual(
            self.client.post(
                INVOICES,
                {
                    "quotation_id": quote.pk,
                    "revision": 2,
                },
                format="json",
            ).status_code,
            405,
        )
        old_pdf_job = self.client.post(
            f"{QUOTES}/{quote.pk}/exports",
            {
                "formats": ["pdf"],
                "quotation_version": 1,
            },
            format="json",
        )
        self.assertEqual(old_pdf_job.status_code, 202, old_pdf_job.data)
        self.assertEqual(len(self.feishu.creates), 1)

    def test_live_template_changed_and_repair_uses_original_quote_and_rule(
        self,
    ):
        enabled = self.enable()
        quote = self.submit()
        attempt = QuoteApproval.objects.get()
        old_auth = attempt.authorization
        rows = json.loads(self.feishu.definition["form"])
        rows += [widget("unknown", stable=False)]
        self.feishu.definition["form"] = json.dumps(rows)
        process(attempt.pk)
        self.assertEqual(quote.versions.get().approval_status, "config_error")
        self.assertFalse(self.feishu.creates)
        rows.pop()
        rows.reverse()
        self.feishu.definition["form"] = json.dumps(rows)
        self.feishu.definition["node_list"] += [
            {"name": "Added manager", "node_type": "OR"}
        ]
        self.assertEqual(self.act(quote, "retry").status_code, 202)
        retry = QuoteApproval.objects.get(round=2)
        process(retry.pk)
        retry.refresh_from_db()
        self.assertEqual(retry.status, "pending")
        self.assertNotEqual(retry.mapping_id, enabled["active"]["version"])
        self.assertEqual(retry.version_id, attempt.version_id)
        self.assertEqual(retry.authorization, old_auth)
        self.assertEqual(len(self.feishu.creates), 1)
        self.assertEqual(ApprovalMappingVersion.objects.count(), 2)

    def test_withdraw_and_resubmit_uses_new_round(self):
        self.enable()
        quote = self.submit()
        first = QuoteApproval.objects.get()
        process(first.pk)
        result = self.act(quote, "withdraw")
        self.assertEqual(result.status_code, 202, result.data)
        self.assertEqual(result.data["status"], "canceled")
        row = self.client.get(QUOTES).data["items"][0]
        self.assertFalse(row["can_withdraw"])
        self.assertEqual(self.act(quote, "retry").status_code, 202)
        second = QuoteApproval.objects.get(round=2)
        self.assertNotEqual(first.pk, second.pk)
        self.feishu.instances[str(first.pk)]["status"] = "APPROVED"
        process(first.pk, force=True)
        self.assertEqual(quote.versions.get().approval_status, "queued")
        process(second.pk)
        second.refresh_from_db()
        self.assertEqual(second.status, "pending")

    def test_withdraw_reconciles_decision_before_cancel(self):
        self.enable()
        for remote_status, expected in [("REJECTED", "rejected"), ("APPROVED", "approved")]:
            quote = self.submit(number=f"QA-WITHDRAW-{remote_status}")
            attempt = QuoteApproval.objects.get(version__quotation=quote)
            process(attempt.pk)
            self.feishu.instances[str(attempt.pk)]["status"] = remote_status
            before = self.feishu.requests.count(("POST", "/approval/v4/instances/cancel"))
            result = self.act(quote, "withdraw")
            self.assertEqual(result.status_code, 202, result.data)
            self.assertEqual(result.data["status"], expected)
            self.assertFalse(result.data["can_withdraw"])
            self.assertEqual(self.feishu.requests.count(("POST", "/approval/v4/instances/cancel")), before)

    def test_withdraw_error_reconciles_concurrent_rejection(self):
        self.enable()
        quote = self.submit()
        attempt = QuoteApproval.objects.get()
        process(attempt.pk)
        def reject_cancel(*args):
            from quotation.services.feishu_approval import ApprovalRemoteError
            self.feishu.instances[str(attempt.pk)]["status"] = "REJECTED"
            raise ApprovalRemoteError(1390001)
        with patch("quotation.services.feishu_approval.ApprovalAPI.cancel", side_effect=reject_cancel):
            result = self.act(quote, "withdraw")
        self.assertEqual(result.status_code, 202, result.data)
        self.assertEqual(result.data["status"], "rejected")
        self.assertFalse(result.data["can_withdraw"])

    def test_queued_withdrawal_prevents_a_late_worker_from_sending(self):
        self.enable()
        quote = self.submit()
        attempt = QuoteApproval.objects.get()
        result = self.act(quote, "withdraw")
        self.assertEqual(result.data["status"], "canceled")
        process(attempt.pk, force=True)
        self.assertFalse(self.feishu.creates)

    def test_exemption_and_grandfathering_do_not_depend_on_feishu(self):
        plan = QuoteAuthorizationPlan.objects.create(
            name="QA exempt", unrestricted=True
        )
        QuoteAuthorizationAssignment.objects.create(
            user=self.admin,
            plan=plan,
        )
        quote = self.submit()
        self.assertEqual(quote.versions.get().approval_status, "exempt")
        require_release(quote)
        historic = Quotation.objects.create(
            status="generated", legacy_release=True
        )
        require_release(historic)
        self.assertFalse(self.feishu.requests)

    def test_document_access_and_read_only_config_permission(self):
        quote = self.submit()
        asset = DocumentAsset.objects.create(
            quotation=quote,
            quotation_version=quote.versions.get(),
            doc_type="pdf",
            storage_key="missing",
            file_name="Blocked.pdf",
            mime_type="application/pdf",
        )
        self.assertEqual(
            self.client.get(
                f"/api/v1/quotation/documents/{asset.pk}/download"
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                f"/api/v1/quotation/feishu/documents/{asset.pk}/content"
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                "/api/v1/quotation/feishu/files/access/batch",
                {
                    "items": [{"document_id": asset.pk}],
                },
                format="json",
            ).status_code,
            403,
        )
        reader = User.objects.create_user(
            "approval-reader", email="read@example.test"
        )
        role = Role.objects.create(
            name="Quote reader", visible_features=["quotation_management"]
        )
        role.users.add(reader)
        QuotationMembership.objects.create(
            user=reader, role="quotation_viewer"
        )
        self.client.force_authenticate(reader)
        self.assertEqual(self.client.get(SETTINGS).status_code, 403)
        self.assertEqual(
            self.client.post(
                QUOTES,
                {**quote_payload(), "will_generate": True},
                format="json",
            ).status_code,
            403,
        )

    @override_settings(
        QUOTATION_APPROVAL_WEBHOOKS={
            "cli_qa": {
                "encrypt_key": "test-only-encrypt",
                "verification_token": "test-token",
            },
        }
    )
    def test_signed_events_deduplicate_and_never_use_event_status(self):
        self.enable()
        quote = self.submit()
        attempt = QuoteApproval.objects.get()
        process(attempt.pk)
        body = {
            "type": "event_callback",
            "token": "test-token",
            "uuid": "event-id",
            "event": {
                "type": "approval_instance",
                "app_id": "cli_qa",
                "tenant_key": "tenant-qa",
                "approval_code": "demo",
                "instance_code": "instance-1",
                "uuid": str(attempt.pk),
                "status": "APPROVED",
            },
        }
        stamp = str(int(time.time()))
        url = f"/api/v1/quotation/feishu/approval/events/{self.connection.pk}"

        def send(message, valid=True):
            raw = json.dumps(message).encode()
            signature = sha256(
                (stamp + "nonce" + "test-only-encrypt").encode() + raw
            ).hexdigest()
            return self.client.post(
                url,
                raw,
                content_type="application/json",
                HTTP_X_LARK_REQUEST_TIMESTAMP=stamp,
                HTTP_X_LARK_REQUEST_NONCE="nonce",
                HTTP_X_LARK_SIGNATURE=signature if valid else "invalid",
            )

        self.assertEqual(send(body, valid=False).status_code, 403)
        foreign = deepcopy(body)
        foreign["event"]["tenant_key"] = "other-tenant"
        self.assertEqual(send(foreign).status_code, 403)
        with patch(
            "quotation.services.approval_events.queue_check"
        ) as dispatch:
            self.assertEqual(send(body).status_code, 200)
            self.assertEqual(send(body).status_code, 200)
            dispatch.assert_called_once_with(attempt.pk, force=True)
        process(attempt.pk, force=True)
        self.assertEqual(quote.versions.get().approval_status, "pending")
        iv = bytes(range(16))
        key = sha256(b"test-only-encrypt").digest()
        cipher = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
        pad = padding.PKCS7(128).padder()
        body["uuid"] = "second-event"
        raw = pad.update(json.dumps(body).encode()) + pad.finalize()
        encrypted = b64encode(iv + cipher.update(raw) + cipher.finalize())
        with patch(
            "quotation.services.approval_events.queue_check"
        ) as dispatch:
            self.assertEqual(
                send({"encrypt": encrypted.decode()}).status_code, 200
            )
            dispatch.assert_called_once_with(attempt.pk, force=True)


class ApprovalConcurrencyTests(TransactionTestCase):
    def test_two_users_of_same_draft_cannot_create_two_attempts(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires real row locks")
        actor = User.objects.create_superuser(
            "approval-concurrent", "qa@example.test", "test"
        )
        client = APIClient()
        client.force_authenticate(actor)
        created = client.post(QUOTES, quote_payload(), format="json")
        self.assertEqual(created.status_code, 201, created.data)
        barrier = Barrier(2)

        def submit():
            try:
                local = APIClient()
                local.force_authenticate(User.objects.get(pk=actor.pk))
                barrier.wait(timeout=5)
                return local.post(
                    f"{QUOTES}/{created.data['id']}/generate",
                    {},
                    format="json",
                ).status_code
            finally:
                close_old_connections()

        with patch(
            "quotation.tasks.process_quote_approval.apply_async"
        ) as enqueue:
            with ThreadPoolExecutor(max_workers=2) as pool:
                self.assertEqual(
                    list(pool.map(lambda _: submit(), range(2))), [200, 200]
                )
            self.assertEqual(QuoteApproval.objects.count(), 1)
            enqueue.assert_called_once()
