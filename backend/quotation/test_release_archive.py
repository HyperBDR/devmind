from datetime import date
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings

from invoice.models import InvoiceAccessGrant, InvoiceAccessRole
from invoice.services.feishu_archive import preview_archive_destination
from quotation.access import UploadAuthorizationError, can_upload_to_folder
from quotation.models import Quotation, QuoteStatus, StorageConnection, StorageMount
from quotation.services.export_archive import automatic_quote_route
from quotation.services.release_archive import (
    RELEASE_FOLDERS,
    initialize_release_archive,
)


@override_settings(
    FEISHU_RELEASE_ARCHIVE_ENABLED=True,
    FEISHU_APP_ID="",
    FEISHU_APP_SECRET="",
    QUOTATION_FEISHU_ARCHIVE_FOLDER_TOKEN="",
    QUOTATION_FEISHU_ARCHIVE_FOLDER_URL="",
    FEISHU_TEST_FOLDER_TOKEN="",
    INVOICE_FEISHU_ISSUERS="{}",
)
class ReleaseArchiveTests(TestCase):
    def connection(self, name, **fields):
        return StorageConnection.objects.create(
            display_name=name, app_id=name, app_secret="test-secret",
            **fields,
        )

    def test_runtime_init_reuses_manual_routes_for_non_admin(self):
        quote_connection = self.connection("quote")
        invoice_connection = self.connection("invoice")
        for scope, connection in (
            ("", quote_connection), ("invoice", invoice_connection),
        ):
            StorageMount.objects.create(
                connection=connection,
                scope_key=scope,
                root_folder_token="existing-manual-root",
            )
        with (
            patch(
                "core.management.commands.init_backend.discover_and_register",
            ),
            patch("invoice.tasks.dispatch_invoice_feishu_sync.apply_async"),
        ):
            for _ in range(2):
                err = StringIO()
                call_command(
                    "init_backend", phase="runtime", skip_collectstatic=True,
                    stdout=StringIO(), stderr=err,
                )
                self.assertEqual(err.getvalue(), "")

        routes = StorageMount.objects.filter(document_type="pdf")
        self.assertEqual(routes.count(), 5)
        for scope, (folder, _) in RELEASE_FOLDERS.items():
            route = routes.get(scope_key=scope)
            self.assertEqual(route.root_folder_token, folder)
            self.assertEqual(
                route.connection,
                quote_connection if scope.startswith("quotation:") else
                invoice_connection,
            )
        self.assertEqual(StorageConnection.objects.count(), 2)
        owner = get_user_model().objects.create_user(
            "release-user", email="owner@example.invalid",
        )
        InvoiceAccessGrant.objects.create(
            user=owner, granted_by=owner, role=InvoiceAccessRole.USER,
        )
        quotation = Quotation.objects.create(
            status=QuoteStatus.GENERATED, quote_date=date(2026, 12, 11),
            created_by_email=owner.email, quote_no="RELEASE-1",
        )
        quote_route = automatic_quote_route(quotation, owner)
        self.assertEqual(quote_route.connection, quote_connection)
        self.assertFalse(can_upload_to_folder(
            owner, quote_route.mount.root_folder_token,
        ))
        self.assertEqual(
            preview_archive_destination(" onepro cloud LIMITED ", owner),
            {"issuer": "hk", "error_code": ""},
        )
        self.assertEqual(
            preview_archive_destination(" onepro cloud PTE. LTD. ", owner),
            {"issuer": "sg", "error_code": ""},
        )
        self.assertFalse(
            routes.filter(scope_key__startswith="invoice:my:").exists(),
        )
        self.assertEqual(
            preview_archive_destination("Unknown MY Seller", owner),
            {"issuer": None, "error_code": "archive_issuer_missing"},
        )
        outsider = get_user_model().objects.create_user("outsider")
        with self.assertRaises(UploadAuthorizationError):
            automatic_quote_route(quotation, outsider)
        self.assertEqual(
            preview_archive_destination("OnePro Cloud Limited", outsider),
            {"issuer": None, "error_code": "archive_forbidden"},
        )

    @override_settings(FEISHU_APP_ID="existing-app", FEISHU_APP_SECRET="test")
    def test_fallback_uses_existing_environment_and_preserves_custom_mount(self):
        custom = self.connection("custom")
        latest = StorageMount.objects.create(
            connection=custom, scope_key="invoice:hk:latest",
            document_type="pdf", root_folder_token="custom-latest",
        )
        self.assertEqual(initialize_release_archive(), [])
        self.assertEqual(initialize_release_archive(), [])
        latest.refresh_from_db()
        self.assertEqual(latest.root_folder_token, "custom-latest")
        history = StorageMount.objects.get(scope_key="invoice:hk:history")
        self.assertEqual(history.connection, custom)
        fallback = StorageConnection.objects.get(app_id="existing-app")
        self.assertNotEqual(fallback.app_secret, "test")
        self.assertEqual(fallback.get_app_secret(), "test")
        self.assertEqual(StorageMount.objects.get(
            scope_key="quotation:auto-pdf",
        ).connection, fallback)
        user = get_user_model().objects.create_user("custom-route-user")
        InvoiceAccessGrant.objects.create(
            user=user, granted_by=user, role=InvoiceAccessRole.USER,
        )
        self.assertEqual(
            preview_archive_destination("OnePro Cloud Limited", user),
            {"issuer": None, "error_code": "archive_forbidden"},
        )

    def test_missing_credentials_does_not_create_broken_routes(self):
        StorageConnection.objects.create(
            display_name="Unconfigured", is_default=True,
        )
        self.assertEqual(len(initialize_release_archive()), 3)
        self.assertFalse(StorageMount.objects.exists())
