from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import httpx
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from invoice.models import Invoice, InvoiceDocument
from invoice.services.documents import invoice_storage
from invoice.tasks import archive_invoice_pdf_task
from quotation.models import StorageConnection, StorageMount
from quotation.services.feishu_client import FeishuAPIError


class InvoiceAutomaticArchiveTests(TestCase):
    def setUp(self):
        self.storage = TemporaryDirectory()
        self.addCleanup(self.storage.cleanup)
        settings = override_settings(INVOICE_STORAGE=self.storage.name)
        settings.enable()
        self.addCleanup(settings.disable)
        self.user = User.objects.create_user("invoice-operator", is_staff=True)
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def create_invoice(self, number, seller, status="issued"):
        response = self.client.post(
            "/api/v1/invoice/invoices",
            {
                "invoice_no": number,
                "invoice_date": "2026-12-10",
                "seller_name": seller,
                "customer_name": "Same Buyer",
                "status": status,
                "items": [{
                    "line_no": 1,
                    "product_name": "License",
                    "quantity": "1",
                    "unit_price": "100",
                }],
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        return response.data["id"]

    @patch("celery.app.task.Task.apply_async")
    def test_issue_and_revise_queue_the_exact_pdf(self, enqueue):
        with self.captureOnCommitCallbacks(execute=True):
            invoice_id = self.create_invoice("ARCH-1", "HK Seller", "draft")
        self.assertFalse(InvoiceDocument.objects.filter(
            invoice_id=invoice_id,
        ).exists())
        enqueue.assert_not_called()

        url = f"/api/v1/invoice/invoices/{invoice_id}"
        with self.captureOnCommitCallbacks(execute=True):
            issued = self.client.patch(
                url, {"status": "issued"}, format="json",
            )
        self.assertEqual(issued.status_code, 200, issued.data)
        first = InvoiceDocument.objects.get(invoice_id=invoice_id)
        self.assertEqual(issued.data["feishu_archive"]["status"], "queued")
        enqueue.assert_called_once_with(
            args=[first.id, self.user.pk], queue="document_archive",
        )

        with self.captureOnCommitCallbacks(execute=True):
            repeated = self.client.patch(
                url, {"status": "issued"}, format="json",
            )
        self.assertEqual(repeated.status_code, 200, repeated.data)
        self.assertEqual(InvoiceDocument.objects.filter(
            invoice_id=invoice_id,
        ).count(), 1)

        with self.captureOnCommitCallbacks(execute=True):
            revised = self.client.patch(
                url, {"seller_name": "MY Seller"}, format="json",
            )
        self.assertEqual(revised.status_code, 200, revised.data)
        new = InvoiceDocument.objects.get(
            invoice_id=invoice_id, status="active",
        )
        self.assertNotEqual(first.id, new.id)
        self.assertEqual(new.archive_revision_no, 1)
        first.refresh_from_db()
        self.assertEqual(first.archive_seller, "HK Seller")
        self.assertEqual(new.archive_seller, "MY Seller")
        enqueue.assert_called_with(
            args=[new.id, self.user.pk], queue="document_archive",
        )
        self.assertEqual(enqueue.call_count, 2)

    @patch("celery.app.task.Task.apply_async")
    def test_direct_issue_queues_archive(self, enqueue):
        with self.captureOnCommitCallbacks(execute=True):
            invoice_id = self.create_invoice("ARCH-2", "MY Seller")
        doc = Invoice.objects.get(pk=invoice_id).documents.get()
        self.assertEqual(doc.archive_revision_no, 0)
        enqueue.assert_called_once_with(
            args=[doc.id, self.user.pk], queue="document_archive",
        )

    @override_settings(INVOICE_FEISHU_ISSUERS='{"HK Seller":"hk","MY Seller":"my"}')
    @patch("quotation.services.archive_verification.FeishuStorageProvider")
    def test_archive_destination_verification_and_empty_delete(self, provider):
        connection = StorageConnection.objects.create(display_name="Feishu")
        self.archive_folder("invoice:hk:latest", "hk-latest", connection)
        endpoint = "/api/v1/invoice/invoices/archive-destination"
        self.assertEqual(self.client.get(endpoint, {"seller": " hk SELLER "}).data,
                         {"issuer": "hk", "error_code": ""})
        self.assertEqual(self.client.get(endpoint, {"seller": "MY Seller"}).data,
                         {"issuer": None, "error_code": "archive_destination_missing"})
        self.assertEqual(self.client.get(endpoint, {"seller": "Other"}).data,
                         {"issuer": None, "error_code": "archive_issuer_missing"})

        invoice_id = self.create_invoice("QA-DELETE-204", "HK Seller")
        InvoiceDocument.objects.filter(invoice_id=invoice_id).update(
            feishu_file_token="invoice-pdf", archive_connection_id=connection.pk,
            archive_status="completed",
        )
        url = f"/api/v1/invoice/invoices/{invoice_id}"
        check_url = f"{url}/feishu/check"
        provider.return_value.client.batch_query_file_meta.side_effect = FeishuAPIError(
            "deleted", code=1061007,
        )
        self.assertEqual(self.client.post(check_url).data["remote_status"], "missing")
        self.assertEqual(self.client.get(url).data["feishu_archive"]["remote_status"], "missing")
        self.assertEqual(self.client.delete(check_url).status_code, 405)
        response = self.client.delete(url)
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b"")
        self.assertFalse(Invoice.objects.filter(pk=invoice_id).exists())
        provider.return_value.delete.assert_not_called()

    def archive_folder(self, scope, token, connection):
        StorageMount.objects.create(
            connection=connection, scope_key=scope,
            document_type="pdf", root_folder_token=token,
        )

    @override_settings(
        INVOICE_FEISHU_ISSUERS='{"HK Seller": "hk", "MY Seller": "my"}'
    )
    @patch("quotation.services.storage_control.FeishuStorageProvider")
    def test_first_issue_routes_by_seller_not_customer(self, provider):
        connection = StorageConnection.objects.create(display_name="Feishu")
        self.archive_folder("invoice:hk:latest", "hk-latest", connection)
        self.archive_folder("invoice:my:latest", "my-latest", connection)
        provider.return_value.upload.side_effect = [
            {"file_token": "hk-pdf"}, {"file_token": "my-pdf"},
        ]

        for seller, token in (("HK Seller", "hk"), ("MY Seller", "my")):
            invoice_id = self.create_invoice(f"ARCH-{token}", seller)
            document = InvoiceDocument.objects.get(invoice_id=invoice_id)
            archive_invoice_pdf_task.run(document.id, self.user.pk)
            document.refresh_from_db()
            self.assertEqual(document.feishu_folder_token, f"{token}-latest")
            self.assertEqual(document.feishu_file_token, f"{token}-pdf")
            self.assertTrue(document.feishu_url.endswith(f"/{token}-pdf"))
            self.assertEqual(document.archive_status, "completed")
        self.assertEqual(provider.return_value.upload.call_count, 2)

    def test_release_defaults_archive_hk_invoice(self):
        self.assert_release_default_archive("OnePro Cloud Limited", "hk")

    def test_release_defaults_archive_sg_invoice(self):
        self.assert_release_default_archive("OnePro Cloud Pte. Ltd.", "sg")

    @override_settings(
        FEISHU_RELEASE_ARCHIVE_ENABLED=True, INVOICE_FEISHU_ISSUERS="{}",
    )
    @patch("quotation.services.storage_control.FeishuStorageProvider")
    def assert_release_default_archive(self, seller, issuer, provider):
        from invoice.models import InvoiceAccessGrant, InvoiceAccessRole
        from quotation.services.release_archive import (
            RELEASE_FOLDERS,
            initialize_release_archive,
        )

        self.user.is_staff = False
        self.user.save(update_fields=["is_staff"])
        InvoiceAccessGrant.objects.create(
            user=self.user, granted_by=self.user, role=InvoiceAccessRole.USER,
        )
        StorageConnection.objects.create(
            display_name="Existing Feishu", app_id="test", app_secret="test",
            is_default=True,
        )
        self.assertEqual(initialize_release_archive(), [])
        latest = RELEASE_FOLDERS[f"invoice:{issuer}:latest"][0]
        history = RELEASE_FOLDERS[f"invoice:{issuer}:history"][0]
        storage = provider.return_value
        files = {latest: set(), history: set()}
        upload_tokens = iter(("release-first", "release-second"))

        def upload(mount, *, folder_token, **kwargs):
            self.assertEqual(mount.scope_key, f"invoice:{issuer}:latest")
            self.assertEqual(folder_token, latest)
            self.assertTrue(kwargs["content"].startswith(b"%PDF"))
            token = next(upload_tokens)
            files[folder_token].add(token)
            return {"file_token": token}

        def list_files(*, access_token, folder_token):
            return [{"token": token} for token in files[folder_token]]

        def move(_access_token, *, file_token, folder_token):
            self.assertEqual(files[latest], {"release-first", "release-second"})
            self.assertEqual(file_token, "release-first")
            self.assertEqual(folder_token, history)
            files[latest].remove(file_token)
            files[folder_token].add(file_token)

        storage.upload.side_effect = upload
        storage._folder_files.side_effect = list_files
        storage.client.move_file.side_effect = move

        def run_queued_archive(*, args, queue):
            self.assertEqual(queue, "document_archive")
            archive_invoice_pdf_task.run(*args)

        with patch.object(
            archive_invoice_pdf_task, "apply_async",
            side_effect=run_queued_archive,
        ) as enqueue:
            with self.captureOnCommitCallbacks(execute=True):
                invoice_id = self.create_invoice("ARCH-RELEASE", seller)
            first = InvoiceDocument.objects.get(invoice_id=invoice_id)
            self.assertEqual(first.archive_issuer, issuer)
            self.assertEqual(first.archive_status, "completed")
            self.assertEqual(first.feishu_folder_token, latest)
            storage.client.move_file.assert_not_called()

            with self.captureOnCommitCallbacks(execute=True):
                revised = self.client.patch(
                    f"/api/v1/invoice/invoices/{invoice_id}",
                    {"customer_name": "Revised buyer"}, format="json",
                )
            self.assertEqual(revised.status_code, 200, revised.data)
            self.assertEqual(enqueue.call_count, 2)

        second = InvoiceDocument.objects.get(
            invoice_id=invoice_id, status="active",
        )
        first.refresh_from_db()
        self.assertEqual(second.archive_issuer, issuer)
        self.assertEqual(second.archive_status, "completed")
        self.assertEqual(second.feishu_folder_token, latest)
        self.assertEqual(first.feishu_folder_token, history)
        self.assertEqual(files[latest], {"release-second"})
        self.assertEqual(files[history], {"release-first"})

    @override_settings(INVOICE_FEISHU_ISSUERS='{"HK Seller": "hk"}')
    @patch("quotation.services.storage_control.FeishuStorageProvider")
    def test_revision_only_retries_the_pending_step(self, provider):
        connection = StorageConnection.objects.create(display_name="Feishu")
        self.archive_folder("invoice:hk:latest", "hk-latest", connection)
        self.archive_folder("invoice:hk:history", "hk-history", connection)
        storage = provider.return_value
        storage.upload.side_effect = [
            {"file_token": "first-pdf"},
            FeishuAPIError("upload not allowed", code=403),
            {"file_token": "second-pdf"},
        ]
        folders = {"hk-latest": {"first-pdf"}, "hk-history": set()}
        storage._folder_files.side_effect = (
            lambda *, access_token, folder_token:
            [{"token": token} for token in folders[folder_token]]
        )
        storage.client.move_file.side_effect = FeishuAPIError(
            "move not allowed", code=403,
        )

        invoice_id = self.create_invoice("ARCH-V", "HK Seller")
        first = InvoiceDocument.objects.get(invoice_id=invoice_id)
        archive_invoice_pdf_task.run(first.id, self.user.pk)
        revised = self.client.patch(
            f"/api/v1/invoice/invoices/{invoice_id}",
            {"customer_name": "Updated buyer"}, format="json",
        )
        self.assertEqual(revised.status_code, 200, revised.data)
        second = InvoiceDocument.objects.get(
            invoice_id=invoice_id, status="active",
        )
        archive_invoice_pdf_task.run(second.id, self.user.pk)
        second.refresh_from_db()
        self.assertEqual(second.archive_status, "upload_failed")
        storage.client.move_file.assert_not_called()
        self.assertIn("first-pdf", folders["hk-latest"])

        folders["hk-latest"].add("second-pdf")
        archive_invoice_pdf_task.run(second.id, self.user.pk)
        second.refresh_from_db()
        self.assertEqual(second.feishu_file_token, "second-pdf")
        self.assertEqual(second.archive_status, "history_failed")
        self.assertIn("first-pdf", folders["hk-latest"])

        def move(_access_token, *, file_token, folder_token):
            folders["hk-latest"].remove(file_token)
            folders[folder_token].add(file_token)
            return {}

        storage.client.move_file.side_effect = move
        with patch(
            "invoice.tasks.archive_invoice_pdf_task.apply_async",
            return_value=Mock(id="retry-archive"),
        ) as enqueue, self.captureOnCommitCallbacks(execute=True):
            retry = self.client.post(
                f"/api/v1/invoice/invoices/{invoice_id}/feishu/retry-archive",
                {"document_id": second.id}, format="json",
            )
        self.assertEqual(retry.status_code, 202, retry.data)
        enqueue.assert_called_with(
            args=[second.id, self.user.pk], queue="document_archive",
        )
        archive_invoice_pdf_task.run(second.id, self.user.pk)
        archive_invoice_pdf_task.run(first.id, self.user.pk)
        second.refresh_from_db()
        first.refresh_from_db()
        self.assertEqual(storage.upload.call_count, 3)
        self.assertEqual(folders["hk-history"], {"first-pdf"})
        self.assertEqual(first.feishu_folder_token, "hk-history")
        self.assertEqual(second.archive_status, "completed")

    @override_settings(
        INVOICE_FEISHU_ISSUERS='{"HK Seller": "hk", "MY Seller": "my"}'
    )
    @patch("quotation.services.storage_control.FeishuStorageProvider")
    def test_changed_seller_moves_old_link_to_original_history(self, provider):
        connection = StorageConnection.objects.create(display_name="Feishu")
        self.archive_folder("invoice:hk:latest", "hk-latest", connection)
        self.archive_folder("invoice:hk:history", "hk-history", connection)
        self.archive_folder("invoice:my:latest", "my-latest", connection)
        self.archive_folder("invoice:my:history", "my-history", connection)
        invoice_id = self.create_invoice("ARCH-LEGACY", "HK Seller")
        old = InvoiceDocument.objects.get(invoice_id=invoice_id)
        InvoiceDocument.objects.filter(pk=old.id).update(
            archive_revision_no=None, archive_seller="", archive_status="",
            feishu_file_token="old-pdf", feishu_folder_token="hk-latest",
            feishu_file_owned=True, feishu_owner_connection_id=connection.id,
        )
        response = self.client.patch(
            f"/api/v1/invoice/invoices/{invoice_id}",
            {"seller_name": "MY Seller"}, format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        current = InvoiceDocument.objects.get(
            invoice_id=invoice_id, status="active",
        )
        storage = provider.return_value
        folders = {
            "hk-latest": {"old-pdf", "unrelated"},
            "hk-history": set(),
            "my-latest": {"new-pdf"},
            "my-history": set(),
        }
        storage.upload.return_value = {"file_token": "new-pdf"}

        def files(*, access_token, folder_token):
            return [{"token": token} for token in folders[folder_token]]

        def move(_access_token, *, file_token, folder_token):
            folders["hk-latest"].remove(file_token)
            folders[folder_token].add(file_token)
            return {}

        storage._folder_files.side_effect = files
        storage.client.move_file.side_effect = move
        archive_invoice_pdf_task.run(current.id, self.user.pk)
        archive_invoice_pdf_task.run(old.id, self.user.pk)
        self.assertEqual(folders["hk-history"], {"old-pdf"})
        self.assertEqual(folders["hk-latest"], {"unrelated"})
        self.assertEqual(folders["my-latest"], {"new-pdf"})
        self.assertEqual(folders["my-history"], set())
        storage.upload.assert_called_once()

    @override_settings(
        INVOICE_FEISHU_ISSUERS='{"HK Seller": "hk", "MY Seller": "my"}'
    )
    @patch(
        "quotation.services.storage_control.FeishuStorageProvider.access_token",
        return_value="test-token",
    )
    @patch("quotation.services.storage_control.FeishuClient")
    def test_revision_recovers_old_upload_receipt_before_moving(self, client, _token):
        connection = StorageConnection.objects.create(display_name="Feishu")
        for issuer in ("hk", "my"):
            for name in ("latest", "history"):
                self.archive_folder(
                    f"invoice:{issuer}:{name}", f"{issuer}-{name}", connection,
                )
        remote = client.return_value
        folders = {
            "hk-latest": {}, "hk-history": {},
            "my-latest": {}, "my-history": {},
        }
        contents = {}

        def upload(_token, *, folder_token, file_name, content):
            if folder_token == "hk-latest":
                folders[folder_token]["old-pdf"] = file_name
                contents["old-pdf"] = bytes(len(content))
                raise httpx.ReadTimeout("simulated lost Feishu receipt")
            self.assertEqual(folder_token, "my-latest")
            folders[folder_token]["new-pdf"] = file_name
            contents["new-pdf"] = content
            return {"file_token": "new-pdf"}

        def list_files(_token, folder, **_kwargs):
            return {"files": [
                {"token": token, "name": name, "type": "file"}
                for token, name in folders[folder].items()
            ]}

        def download(_token, token, **_kwargs):
            return contents[token], "application/pdf"

        def move(_token, *, file_token, folder_token):
            self.assertEqual(file_token, "old-pdf")
            self.assertEqual(folder_token, "hk-history")
            folders[folder_token][file_token] = folders["hk-latest"].pop(file_token)

        remote.upload_file.side_effect = upload
        remote.list_folder_files.side_effect = list_files
        remote.download_file.side_effect = download

        invoice_id = self.create_invoice("ARCH-RECEIPT", "HK Seller")
        old = InvoiceDocument.objects.get(invoice_id=invoice_id)
        archive_invoice_pdf_task.run(old.id, self.user.pk)
        old.refresh_from_db()
        self.assertEqual(old.archive_error_code, "archive_upload_unconfirmed")

        url = f"/api/v1/invoice/invoices/{invoice_id}"
        revised = self.client.patch(
            url, {"seller_name": "MY Seller"}, format="json",
        )
        self.assertEqual(revised.status_code, 200, revised.data)
        current = InvoiceDocument.objects.get(invoice_id=invoice_id, status="active")
        archive_invoice_pdf_task.run(current.id, self.user.pk)
        current.refresh_from_db()
        old.refresh_from_db()
        self.assertEqual(current.archive_error_code, "archive_previous_unconfirmed")
        self.assertEqual(old.feishu_file_token, "")
        remote.move_file.assert_not_called()
        self.assertEqual(remote.upload_file.call_count, 2)

        def retry():
            with patch(
                "invoice.tasks.archive_invoice_pdf_task.apply_async",
                return_value=Mock(id="retry"),
            ) as enqueue, self.captureOnCommitCallbacks(execute=True):
                response = self.client.post(
                    url + "/feishu/retry-archive",
                    {"document_id": current.id}, format="json",
                )
            self.assertEqual(response.status_code, 202, response.data)
            enqueue.assert_called_once_with(
                args=[current.id, self.user.pk], queue="document_archive",
            )
            archive_invoice_pdf_task.run(current.id, self.user.pk)
            current.refresh_from_db()
            old.refresh_from_db()

        contents["old-pdf"] = invoice_storage().resolve(old.storage_key).read_bytes()
        remote.move_file.side_effect = FeishuAPIError("move failed", code=403)
        retry()
        self.assertEqual(current.archive_status, "history_failed")
        self.assertEqual(old.feishu_file_token, "old-pdf")
        self.assertEqual(old.archive_error_code, "")
        self.assertEqual(old.feishu_folder_token, "hk-latest")
        downloads_after_linking = remote.download_file.call_count

        remote.move_file.side_effect = move
        retry()
        self.assertEqual(current.archive_status, "completed")
        self.assertEqual(old.feishu_folder_token, "hk-history")
        self.assertEqual(old.feishu_file_token, "old-pdf")
        self.assertEqual(set(folders["hk-history"]), {"old-pdf"})
        self.assertEqual(set(folders["my-latest"]), {"new-pdf"})
        self.assertEqual(remote.download_file.call_count, downloads_after_linking)
        self.assertEqual(remote.upload_file.call_count, 2)

    @override_settings(INVOICE_FEISHU_ISSUERS='{"HK Seller": "hk"}')
    @patch("quotation.services.storage_control.FeishuStorageProvider")
    def test_obsolete_pdf_is_never_uploaded_as_latest(self, provider):
        connection = StorageConnection.objects.create(display_name="Feishu")
        self.archive_folder("invoice:hk:latest", "hk-latest", connection)
        invoice_id = self.create_invoice("ARCH-DELAY", "HK Seller")
        first = InvoiceDocument.objects.get(invoice_id=invoice_id)
        for customer in ("Buyer for revision 1", "Buyer for revision 2"):
            response = self.client.patch(
                f"/api/v1/invoice/invoices/{invoice_id}",
                {"customer_name": customer}, format="json",
            )
            self.assertEqual(response.status_code, 200, response.data)
        second = InvoiceDocument.objects.get(
            invoice_id=invoice_id, archive_revision_no=1,
        )
        third = InvoiceDocument.objects.get(
            invoice_id=invoice_id, archive_revision_no=2,
        )
        storage = provider.return_value
        storage.upload.return_value = {"file_token": "latest-pdf"}
        for document in (second, third, first, third):
            archive_invoice_pdf_task.run(document.id, self.user.pk)
        storage.upload.assert_called_once()
        self.assertEqual(
            storage.upload.call_args.kwargs["file_name"], third.file_name,
        )
        storage.client.move_file.assert_not_called()
