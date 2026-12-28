from unittest.mock import Mock, patch

import httpx
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile

from quotation.models import (
    DocumentAsset,
    DocumentReplica,
    ExportJobStatus,
    Quotation,
    QuotationUploadPermission,
    QuoteStatus,
    StorageConnection,
    StorageMount,
)
from quotation.services.archive_verification import (
    archive_check_key,
    quote_archive_receipt_id,
)
from quotation.services.export_archive import ARCHIVE_UPLOAD_UNCONFIRMED
from quotation.services.export_jobs import create_export_job
from quotation.services.export_pipeline import _persist_assets, render_export_job
from quotation.services.export_renderer import render_quotation_xlsx
from quotation.services.feishu_client import FeishuAPIError
from quotation.services.quotation_service import update_quotation
from quotation.services.storage import resolve_document_path
from quotation.tasks import sync_document_replica_task
from quotation.test_exports import QuotationExportFixture


class QuotationRevisionArchiveTests(QuotationExportFixture):
    def setUp(self):
        super().setUp()
        self.quotation.status = QuoteStatus.GENERATED
        self.quotation.save(update_fields=["status"])
        self.url = f"/api/v1/quotation/quotations/{self.quotation.pk}"
        self.connection = StorageConnection.objects.create(display_name="QA")
        self.mount = StorageMount.objects.create(
            connection=self.connection, scope_key="quotation:auto-pdf",
            document_type="pdf", root_folder_token="qa-quotation-archive",
        )

    def grant_archive_upload(self):
        QuotationUploadPermission.objects.create(
            user=self.user, granted_by=self.user,
            folder_token=self.mount.root_folder_token,
        )

    def save_legacy_revision(self, project_name="Previously saved R1"):
        """Persist a formal revision under the fixture exemption."""
        _, version, _ = update_quotation(
            self.quotation.pk, {"project_name": project_name},
            operator_email=self.user.email, notes="Exempt revision", saver=self.user,
        )
        return version

    def test_revisions_archive_their_own_pdf_when_delivered_out_of_order(self):
        self.grant_archive_upload()
        quote = Quotation.objects.create(
            draft_quote_no="REVISION-Q",
            numbering_mode="custom",
            created_by_email=self.user.email,
        )
        url = f"/api/v1/quotation/quotations/{quote.pk}"
        with (
            patch("quotation.tasks.render_quotation_export_task.apply_async")
                as render_queue,
            patch("quotation.tasks.sync_document_replica_task.apply_async")
                as upload_queue,
            patch(
                "quotation.services.export_pipeline.render_quotation_xlsx",
                wraps=render_quotation_xlsx,
            ) as render,
            patch(
                "quotation.services.export_pipeline.convert_xlsx_to_pdf",
                side_effect=lambda content, job_id: f"%PDF-{job_id}".encode(),
            ),
            patch(
                "quotation.services.storage_control."
                "FeishuStorageProvider.upload",
                side_effect=lambda mount, **kwargs: {
                    "file_token": kwargs["file_name"],
                },
            ) as upload,
        ):
            render_queue.return_value.id = "render-task"
            upload_queue.return_value.id = "upload-task"
            for price in ("100", "125", "150", "150"):
                with self.captureOnCommitCallbacks(execute=True):
                    result = self.client.put(url, {
                        "status": "generated",
                        "items": [{
                            "line_no": 1, "type": "Software",
                            "name": "License",
                            "qty": "1", "list_price": price,
                        }],
                    }, format="json")
                self.assertEqual(result.status_code, 200, result.data)

            jobs = list(quote.export_jobs.order_by("quotation_version_no"))
            self.assertEqual([job.quotation_version_no for job in jobs],
                             [1, 2, 3])
            self.assertEqual(render_queue.call_count, 3)
            self.assertTrue(all(
                call.kwargs["queue"] == "document_archive"
                for call in render_queue.call_args_list
            ))
            # A second delivery for a completed version is a no-op.
            for job in (jobs[2], jobs[0], jobs[1], jobs[1]):
                with self.captureOnCommitCallbacks(execute=True):
                    render_export_job(job.pk)
                asset = job.assets.get()
                result = sync_document_replica_task.run(job.pk, asset.pk)
                self.assertEqual(result["status"], "completed")
            self.assertEqual(upload_queue.call_count, 3)
            self.assertEqual([
                (call.args[1]["quote_no"], call.args[1]["grand_total"])
                for call in render.call_args_list
            ], [
                ("REVISION-Q_R2", "150.00"),
                ("REVISION-Q", "100.00"),
                ("REVISION-Q_R1", "125.00"),
            ])
            self.assertEqual([
                (call.kwargs["file_name"], call.kwargs["folder_token"])
                for call in upload.call_args_list
            ], [
                ("REVISION-Q_R2.pdf", self.mount.root_folder_token),
                ("REVISION-Q.pdf", self.mount.root_folder_token),
                ("REVISION-Q_R1.pdf", self.mount.root_folder_token),
            ])
            for preview in (True, False):
                with self.captureOnCommitCallbacks(execute=True):
                    result = self.client.post(f"{url}/exports", {
                        "formats": ["pdf"], "quotation_version": 3,
                        "preview": preview,
                    }, format="json")
                self.assertEqual(result.data["job_id"], jobs[2].pk)
            with self.captureOnCommitCallbacks(execute=True):
                sent = self.client.put(url, {"status": "sent"}, format="json")
                download = self.client.post(
                    f"{url}/exports", {"formats": ["pdf"]}, format="json",
                )
            self.assertEqual(sent.status_code, 200)
            self.assertEqual(download.data["job_id"], jobs[2].pk)
            self.assertEqual(quote.versions.count(), 3)
            self.assertEqual(render_queue.call_count, 3)

        detail = self.client.get(url).data
        self.assertNotIn("preview_pdf_id", detail)
        preview = self.client.get(url, {"preview": "pdf"}).data
        self.assertEqual(preview["preview_pdf_id"], jobs[2].assets.get().pk)
        with patch("quotation.access.can_access_document", return_value=False):
            denied = self.client.get(url, {"preview": "pdf"})
            self.assertEqual(denied.status_code, 200)
            self.assertIsNone(denied.data["preview_pdf_id"])
        rows = self.client.get("/api/v1/quotation/quotations").data["items"]
        row = next(row for row in rows if row["id"] == quote.pk)
        self.assertEqual(detail["feishu_archive"], row["feishu_archive"])
        self.assertEqual(row["feishu_archive"]["job_id"], jobs[2].pk)
        self.assertIsNone(row["feishu_archive"]["remote_status"])
        self.assertEqual(row["latest_pdf_document_id"],
                         jobs[2].assets.get().pk)
        jobs[2].template_version += 1
        jobs[2].save(update_fields=["template_version"])
        stale = self.client.get(url, {"preview": "pdf"}).data
        self.assertIsNone(stale["preview_pdf_id"])
        with self.captureOnCommitCallbacks(execute=True):
            cancelled = self.client.put(url, {"status": "cancelled"},
                                        format="json")
        self.assertEqual(cancelled.status_code, 200)
        self.assertEqual(quote.export_jobs.count(), 3)

    def test_archive_filename_keeps_previously_rendered_retry_targets(self):
        job, _ = create_export_job(
            quotation=self.quotation, quotation_version_no=1,
            actor=self.user, formats=["pdf", "xlsx"], archive_to_feishu=True,
            automatic_archive=True,
        )
        pdf, workbook = _persist_assets(job, {"pdf": b"%PDF-old", "excel": b"workbook"})
        self.assertTrue(pdf.file_name.endswith(".pdf"))
        self.assertFalse(pdf.file_name.endswith("-v1.pdf"))
        self.assertTrue(workbook.file_name.endswith("-v1.xlsx"))

        old_filename = pdf.file_name.removesuffix(".pdf") + "-v1.pdf"
        pdf.file_name = old_filename
        pdf.save(update_fields=["file_name"])
        rerendered, = _persist_assets(job, {"pdf": b"%PDF-rerendered"})
        self.assertEqual(rerendered.pk, pdf.pk)
        self.assertEqual(rerendered.file_name, old_filename)

        normal_job, _ = create_export_job(
            quotation=self.quotation, quotation_version_no=1,
            actor=self.user, formats=["pdf"], attachment_selection=[],
        )
        # A normal export may reuse the official PDF. Test its naming rule
        # directly so it always covers a separate, non-archive export.
        from quotation.services.export_pipeline import _asset_file_name
        normal_job.automatic_archive = False
        self.assertTrue(_asset_file_name(normal_job, "pdf", "pdf").endswith("-v1.pdf"))

    def test_unarchived_revision_never_inherits_old_receipt_or_link(self):
        job, _ = create_export_job(
            quotation=self.quotation, quotation_version_no=1,
            actor=self.user, formats=["pdf"], archive_to_feishu=True,
            automatic_archive=True,
        )
        job.status = ExportJobStatus.COMPLETED
        job.save(update_fields=["status"])
        asset = DocumentAsset.objects.create(
            quotation=self.quotation, quotation_version=self.version,
            export_job=job, doc_type="pdf", file_name="original.pdf",
        )
        replica = DocumentReplica.objects.create(
            asset=asset, connection=self.connection, mount=self.mount,
            remote_file_token="original-file", sync_status="synced",
        )
        version = self.save_legacy_revision()
        with patch(
            "quotation.services.archive_verification.FeishuStorageProvider",
        ) as provider:
            for old_status in ("present", "missing", "unknown"):
                with self.subTest(old_status=old_status):
                    cache.set(archive_check_key(
                        "quote", quote_archive_receipt_id(job.pk, replica),
                    ), old_status)
                    detail = self.client.get(self.url).data
                    row = self.client.get(
                        "/api/v1/quotation/quotations",
                    ).data["items"][0]
                    self.assertIsNone(detail["feishu_pdf_document_id"])
                    self.assertIsNone(row["latest_pdf_document_id"])
                    self.assertIsNone(detail["feishu_archive"])
                    self.assertIsNone(row["feishu_archive"])
                    self.assertEqual(self.client.post(
                        f"{self.url}/feishu-archive",
                    ).data, {
                        "job_id": None,
                        "version_no": version.version_no,
                        "remote_status": None,
                    })
            provider.assert_not_called()

        historical = self.client.get(
            f"{self.url}/versions/{self.version.pk}",
        ).data
        self.assertEqual(historical["feishu_archive"]["job_id"], job.pk)

    def test_historical_archive_check_only_verifies_requested_version(self):
        old = create_export_job(
            quotation=self.quotation, quotation_version_no=1,
            actor=self.user, formats=["pdf"], archive_to_feishu=True,
            automatic_archive=True,
        )[0]
        current = self.save_legacy_revision()
        new = create_export_job(
            quotation=self.quotation, quotation_version_no=current.version_no,
            actor=self.user, formats=["pdf"], archive_to_feishu=True,
            automatic_archive=True,
        )[0]
        for job in (old, new):
            job.status = ExportJobStatus.COMPLETED
            job.save(update_fields=["status"])
            asset = DocumentAsset.objects.create(
                quotation=self.quotation, quotation_version=job.quotation_version,
                export_job=job, doc_type="pdf",
                file_name=f"{job.quotation_version_no}.pdf",
            )
            DocumentReplica.objects.create(
                asset=asset, connection=self.connection, mount=self.mount,
                remote_file_token=f"file-{job.quotation_version_no}", sync_status="synced",
            )
        url = f"{self.url}/feishu-archive"
        with patch("quotation.views.quotations.check_archive", return_value="present") as check:
            response = self.client.post(url + "?version=1")
            self.assertEqual(response.data, {
                "job_id": old.pk, "version_no": 1, "remote_status": "present",
            })
            self.assertEqual(check.call_args.args[-1], "file-1")
            self.assertEqual(self.client.post(url + "?version=99").status_code, 404)
            self.assertEqual(self.client.post(url + "?version=0.5").status_code, 400)
            self.client.force_authenticate(self.other_user)
            self.assertEqual(self.client.post(url + "?version=1").status_code, 403)
            check.assert_called_once()
            self.client.force_authenticate(self.user)
            self.assertEqual(self.client.post(url).data["job_id"], new.pk)
            self.assertEqual(check.call_args.args[-1], f"file-{current.version_no}")

    def test_manual_pdf_is_linked_to_one_revision_without_renumbering(self):
        self.grant_archive_upload()
        r1 = self.save_legacy_revision()
        r1.approval_status = "legacy"
        r1.save(update_fields=["approval_status"])
        client = Mock()
        client.upload_file.return_value = {
            "file_token": "manual-r1",
            "url": "https://oneprocloud.feishu.cn/file/manual-r1",
        }

        def upload(version=None, *, content=b"%PDF-R1", conflict_action=""):
            data = {
                "file": SimpleUploadedFile(
                    "manual.pdf", content, content_type="application/pdf",
                ),
                "quotation_id": self.quotation.pk,
                "conflict_action": conflict_action,
            }
            if version is not None:
                data["quotation_version"] = version
            return self.client.post("/api/v1/quotation/feishu/upload", data,
                                    format="multipart")

        with (
            patch("quotation.views.feishu.common._system_drive_context_details",
                  return_value=(client, "qa", self.mount.root_folder_token,
                                self.connection, self.mount)) as drive,
            patch("quotation.views.feishu.common._managed_folder_token",
                  return_value=self.mount.root_folder_token),
            patch("quotation.views.feishu.common._find_existing_file_in_folder",
                  return_value=None) as existing,
        ):
            self.assertEqual(upload(99).status_code, 404)
            self.client.force_authenticate(self.other_user)
            self.assertEqual(upload(r1.version_no).status_code, 403)
            self.client.force_authenticate(self.user)
            drive.assert_not_called()

            # A legacy caller without a version still pins the current version at upload time.
            response = upload()
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(response.data["quotation_version"], r1.version_no)
            asset = DocumentAsset.objects.get(pk=response.data["document_id"])
            self.assertEqual(asset.quotation_version_id, r1.pk)
            self.assertEqual(self.client.get(self.url).data["feishu_pdf_document_id"], asset.pk)
            self.quotation.refresh_from_db()
            self.assertEqual(self.quotation.version_current, r1.version_no)
            self.assertEqual(self.quotation.versions.count(), 2)

            r2 = self.save_legacy_revision("R2 project")
            r2.approval_status = "legacy"
            r2.save(update_fields=["approval_status"])
            historical = self.client.get(f"{self.url}/versions/{r1.pk}").data
            self.assertEqual(historical["feishu_pdf_document_id"], asset.pk)
            self.assertIsNone(self.client.get(self.url).data["feishu_pdf_document_id"])

            existing.return_value = {"token": "manual-r1", "type": "file"}
            client.download_file.return_value = (b"%PDF-R1", "application/pdf")
            response = upload(r2.version_no, content=b"%PDF-R2", conflict_action="reuse")
            self.assertEqual(response.status_code, 409)
            self.assertFalse(r2.document_assets.exists())
            client.upload_file.assert_called_once()

            existing.return_value = None
            client.upload_file.return_value = {
                "file_token": "manual-r1-second",
                "url": "https://oneprocloud.feishu.cn/file/manual-r1-second",
            }
            response = upload(r1.version_no)
            self.assertEqual(response.status_code, 200, response.data)
            self.quotation.refresh_from_db()
            self.assertEqual(self.quotation.version_current, r2.version_no)
            self.assertEqual(self.quotation.versions.count(), 3)
            self.assertIsNone(self.client.get(self.url).data["feishu_pdf_document_id"])
            old_pdf_id = response.data["document_id"]
            self.assertEqual(
                self.client.get(f"{self.url}/versions/{r1.pk}").data[
                    "feishu_pdf_document_id"
                ], old_pdf_id,
            )

        Quotation.objects.filter(pk=self.quotation.pk).update(status=QuoteStatus.UPLOADED)
        path = f"/api/v1/quotation/feishu/documents/{old_pdf_id}/access"
        with patch("quotation.views.feishu.files._drive_context_for_reference",
                   return_value=(client, "qa")):
            client.batch_query_file_meta.side_effect = FeishuAPIError(
                "Permission denied", code=1061004,
            )
            self.assertNotEqual(self.client.get(path).status_code, 200)
            self.assertEqual(
                DocumentAsset.objects.get(pk=old_pdf_id).feishu_file_token,
                "manual-r1-second",
            )
            client.batch_query_file_meta.side_effect = FeishuAPIError(
                "File deleted", code=1061007,
            )
            response = self.client.get(path)
        self.assertFalse(response.data["exists"])
        self.assertTrue(response.data["cleared"])
        self.quotation.refresh_from_db()
        self.assertEqual(self.quotation.status, QuoteStatus.UPLOADED)
        self.assertEqual(self.quotation.version_current, r2.version_no)

    def test_archive_checks_do_not_revoke_receipts_on_ambiguous_errors(self):
        job, _ = create_export_job(
            quotation=self.quotation, quotation_version_no=1,
            actor=self.user, formats=["pdf"], archive_to_feishu=True,
            automatic_archive=True,
        )
        job.status = ExportJobStatus.COMPLETED
        job.save(update_fields=["status"])
        asset = DocumentAsset.objects.create(
            quotation=self.quotation, quotation_version=self.version,
            export_job=job, doc_type="pdf", file_name="original.pdf",
        )
        replica = DocumentReplica.objects.create(
            asset=asset, connection=self.connection, mount=self.mount,
            remote_file_token="original-file", sync_status="synced",
        )
        client = Mock()
        client.batch_query_file_meta.side_effect = FeishuAPIError(
            "Permission denied", code=1061004,
        )
        with patch("quotation.views.feishu.files._drive_context_for_reference",
                   return_value=(client, "qa-token")):
            path = "/api/v1/quotation/feishu"
            link = self.client.get(f"{path}/documents/{asset.pk}/access")
            self.assertEqual(link.status_code, 502)
            batch = self.client.post(f"{path}/files/access/batch", {
                "items": [{"document_id": asset.pk}],
            }, format="json")
            self.assertEqual(batch.status_code, 502)
            self.assertEqual(self.client.get(self.url).data[
                "feishu_archive"
            ]["remote_status"], "unknown")
            client.batch_query_file_meta.side_effect = FeishuAPIError(
                "File deleted", code=1061007,
            )
            link = self.client.get(f"{path}/documents/{asset.pk}/access")
            self.assertEqual(link.data["exists"], False)
            self.assertEqual(self.client.get(self.url).data[
                "feishu_archive"
            ]["remote_status"], "missing")

        replica.refresh_from_db()
        self.assertIsNone(replica.revoked_at)
        replica.remote_file_token = "replacement-receipt"
        replica.save(update_fields=["remote_file_token"])
        self.assertIsNone(self.client.get(self.url).data[
            "feishu_archive"
        ]["remote_status"])

    def test_backfill_reuses_pdf_and_reconciles_without_resending(self):
        version = self.save_legacy_revision()
        latest = self.save_legacy_revision("Latest revision R2")
        path = f"{self.url}/versions/{version.version_no}/feishu-archive"
        self.assertEqual(self.client.post(path).status_code, 403)
        self.grant_archive_upload()
        self.client.force_authenticate(self.other_user)
        self.assertEqual(self.client.post(path).status_code, 403)
        self.client.force_authenticate(self.user)
        self.assertEqual(self.client.post(
            f"{self.url}/versions/99/feishu-archive",
        ).status_code, 404)

        pdf = b"%PDF-existing-R1"
        with (
            patch("quotation.tasks.render_quotation_export_task.apply_async")
                as render_queue,
            patch("quotation.tasks.sync_document_replica_task.apply_async")
                as upload_queue,
            patch(
                "quotation.services.export_pipeline.convert_xlsx_to_pdf",
                return_value=pdf,
            ) as convert,
            patch(
                "quotation.services.storage_control.FeishuStorageProvider"
                ".access_token", return_value="qa-token",
            ),
            patch(
                "quotation.services.feishu_client.FeishuClient"
                ".list_folder_files", return_value={"files": []},
            ) as list_files,
            patch(
                "quotation.services.feishu_client.FeishuClient.upload_file",
                side_effect=httpx.ReadTimeout("response lost"),
            ) as upload,
            patch(
                "quotation.services.feishu_client.FeishuClient.download_file",
                return_value=(pdf, "application/pdf"),
            ),
        ):
            render_queue.return_value.id = "render-task"
            upload_queue.return_value.id = "upload-task"
            local_job, _ = create_export_job(
                quotation=self.quotation,
                quotation_version_no=version.version_no,
                actor=self.user, formats=["pdf"],
            )
            render_export_job(local_job.pk)
            with self.captureOnCommitCallbacks(execute=True):
                requested = self.client.post(path)
                repeated = self.client.post(path)
            self.assertEqual(requested.status_code, 202, requested.data)
            self.assertEqual(requested.data["job_id"], repeated.data["job_id"])
            render_queue.assert_called_once()
            job = version.export_jobs.get(automatic_archive=True)
            with self.captureOnCommitCallbacks(execute=True):
                render_export_job(job.pk)
            asset = job.assets.get()
            convert.assert_called_once()
            self.assertEqual(
                resolve_document_path(asset.storage_key).read_bytes(), pdf,
            )

            for _ in range(2):
                self.assertEqual(sync_document_replica_task.run(
                    job.pk, asset.pk,
                )["status"], "upload_failed")
                job.refresh_from_db()
                self.assertEqual(job.error_code, ARCHIVE_UPLOAD_UNCONFIRMED)
                with self.captureOnCommitCallbacks(execute=True):
                    self.assertEqual(self.client.post(path).status_code, 202)
            downloaded = self.client.get(
                f"/api/v1/quotation/documents/{asset.pk}/download",
            )
            self.assertEqual(downloaded.status_code, 200)
            self.assertEqual(b"".join(downloaded.streaming_content), pdf)
            list_files.return_value = {"files": [{
                "name": asset.file_name, "type": "file", "token": "written-r1",
            }]}
            self.assertEqual(sync_document_replica_task.run(
                job.pk, asset.pk,
            )["status"], "completed")
            result = self.client.post(path)
            self.assertEqual(result.data["status"], "completed")
            upload.assert_called_once()
            self.assertEqual(asset.replicas.get().remote_file_token,
                             "written-r1")

        self.quotation.refresh_from_db()
        self.assertEqual(self.quotation.version_current, latest.version_no)
        self.assertEqual(self.quotation.versions.count(), 3)
        self.assertIsNone(self.client.get(self.url).data["feishu_archive"])

    def test_late_render_does_not_replace_or_requeue_a_published_pdf(self):
        job, _ = create_export_job(
            quotation=self.quotation, quotation_version_no=1,
            actor=self.user, formats=["pdf"], automatic_archive=True,
            archive_to_feishu=True,
        )

        def interleaved_render(content, job_id):
            convert.side_effect = None
            convert.return_value = b"%PDF-winning-render"
            render_export_job(job_id)
            return b"%PDF-late-delivery"

        with (
            patch("quotation.services.export_pipeline.convert_xlsx_to_pdf",
                  side_effect=interleaved_render) as convert,
            patch("quotation.tasks.sync_document_replica_task.apply_async")
                as upload_queue,
            self.captureOnCommitCallbacks(execute=True),
        ):
            upload_queue.return_value.id = "upload-task"
            render_export_job(job.pk)
        upload_queue.assert_called_once()
        asset = job.assets.get()
        self.assertEqual(resolve_document_path(asset.storage_key).read_bytes(),
                         b"%PDF-winning-render")
