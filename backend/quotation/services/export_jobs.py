from __future__ import annotations

import logging
from hashlib import sha256

from celery import current_app, states
from django.db import IntegrityError, transaction
from django.utils import timezone
from quotation.audit import AUDIT_CONTEXT
from quotation.models import (
    DocumentType,
    ExportJob,
    ExportJobStatus,
    PublicAttachment,
    Quotation,
    QuotationSourceType,
    QuotationTemplate,
    QuotationTemplateStatus,
    QuotationVersion,
    QuoteStatus,
)
from quotation.permissions import user_display_email
from quotation.services.export_archive import ARCHIVE_UPLOAD_UNCONFIRMED
from quotation.services.export_renderer import (
    CURRENT_RENDERER_VERSION,
    ensure_default_template,
)
from quotation.services.quotation_service import (
    create_version_snapshot,
    formalize_quotation,
)

logger = logging.getLogger(__name__)


class ExportRequestError(ValueError):
    pass


def export_worker_failed(job: ExportJob) -> bool:
    """Detect worker failure before the job's terminal state was saved."""
    if not job.celery_task_id or job.status not in {
        ExportJobStatus.QUEUED,
        ExportJobStatus.RENDERING_EXCEL,
        ExportJobStatus.CONVERTING_PDF,
    }:
        return False
    try:
        result = current_app.AsyncResult(job.celery_task_id)
        return result.state == states.FAILURE
    except Exception:
        logger.debug("Could not read export task result", exc_info=True)
        return False


def renderer_version() -> str:
    return CURRENT_RENDERER_VERSION


def _resolve_version(
    *,
    quotation: Quotation,
    version_no: int | None,
    actor,
) -> QuotationVersion:
    if quotation.status == QuoteStatus.DRAFT:
        for attempt in range(5):
            try:
                formalize_quotation(
                    quotation,
                    operator_email=user_display_email(actor),
                    notes="Generated quotation for document export",
                )
                break
            except IntegrityError:
                if attempt == 4:
                    raise ExportRequestError(
                        "quote_no already exists"
                    ) from None
            except ValueError as exc:
                raise ExportRequestError(str(exc)) from exc
    if version_no is not None:
        version = QuotationVersion.objects.filter(
            quotation=quotation,
            version_no=version_no,
        ).first()
        if version is None:
            raise ExportRequestError("quotation version not found")
        return version
    if (
        quotation.source_type == QuotationSourceType.MANUAL
        and quotation.version_current
    ):
        # A status-only change must not create a new official PDF version.
        version = quotation.versions.filter(
            version_no=quotation.version_current,
        ).first()
        if version is not None:
            return version
    return create_version_snapshot(
        quotation,
        operator_email=user_display_email(actor),
        notes="Snapshot created for document export",
    )


def _resolve_template(
    *,
    template_id: str | None,
    actor,
) -> QuotationTemplate:
    if template_id:
        template = QuotationTemplate.objects.filter(
            pk=template_id,
            status=QuotationTemplateStatus.ACTIVE,
        ).first()
        if template is None:
            raise ExportRequestError("active quotation template not found")
        return template
    return ensure_default_template(created_by=actor)


def _idempotency_key(
    *,
    version: QuotationVersion,
    template: QuotationTemplate,
    formats: list[str],
    archive_folder_token: str = "",
    attachment_selection: list[str] | None = None,
) -> str:
    material = "|".join(
        [
            version.quotation_id,
            str(version.version_no),
            template.id,
            str(template.version),
            renderer_version(),
            ",".join(formats),
            archive_folder_token,
            ",".join(attachment_selection or []),
        ]
    )
    return sha256(material.encode("utf-8")).hexdigest()


def _enqueue_export(job: ExportJob) -> None:
    from quotation.tasks import render_quotation_export_task

    job_id = job.id
    queue = "document_archive" if job.automatic_archive else "quotation_render"
    try:
        result = render_quotation_export_task.apply_async(
            args=[job_id],
            queue=queue,
        )
    except Exception:
        logger.exception(
            "quotation_export_enqueue_failed",
            extra={"export_job_id": job_id},
        )
        ExportJob.objects.filter(pk=job_id).update(
            status=ExportJobStatus.RENDER_FAILED,
            error_code="export_enqueue_failed",
            error_message="Quotation export could not be queued",
            finished_at=timezone.now(),
        )
        from quotation.services.export_pipeline import _record_export_audit

        _record_export_audit(job_id)
        return
    ExportJob.objects.filter(pk=job_id).update(celery_task_id=result.id)


def create_export_job(
    *,
    quotation: Quotation,
    formats: list[str],
    actor,
    quotation_version_no: int | None = None,
    template_id: str | None = None,
    archive_to_feishu: bool = False,
    archive_folder_token: str = "",
    automatic_archive: bool = False,
    attachment_selection: list[str] | None = None,
    preview: bool = False,
    request=None,
) -> tuple[ExportJob, bool]:
    normalized_formats = sorted(set(formats))
    with transaction.atomic():
        quotation = Quotation.objects.select_for_update().get(
            pk=quotation.pk,
        )
        if preview and (
            quotation.status in {QuoteStatus.DRAFT, QuoteStatus.CANCELLED}
            or quotation_version_no is None
        ):
            raise ExportRequestError(
                "Only a saved formal quotation can be previewed."
            )
        if automatic_archive:
            version = QuotationVersion.objects.get(
                quotation=quotation,
                version_no=quotation_version_no,
            )
        else:
            version = _resolve_version(
                quotation=quotation,
                version_no=quotation_version_no,
                actor=actor,
            )
        template = _resolve_template(
            template_id=template_id,
            actor=actor,
        )
        selected_attachments = list(dict.fromkeys(attachment_selection or []))
        if selected_attachments:
            available = set(
                PublicAttachment.objects.filter(
                    id__in=selected_attachments,
                    status="active",
                ).values_list("id", flat=True)
            )
            if len(available) != len(selected_attachments):
                raise ExportRequestError(
                    "one or more selected attachments are unavailable"
                )
        if (
            not automatic_archive and not archive_to_feishu
            and normalized_formats == ["pdf"] and not selected_attachments
            and not archive_folder_token
        ):
            official = ExportJob.objects.filter(
                quotation_version=version, template=template,
                template_version=template.version, automatic_archive=True,
            ).exclude(status=ExportJobStatus.RENDER_FAILED)
            if preview:
                # Preview must not wait for a separate archive queue to run.
                official = official.filter(assets__doc_type=DocumentType.PDF)
            official = official.first()
            if official and not export_worker_failed(official):
                if official.status not in {
                    ExportJobStatus.COMPLETED, ExportJobStatus.UPLOAD_FAILED,
                } or official.assets.filter(doc_type=DocumentType.PDF).exists():
                    return official, False
        context = AUDIT_CONTEXT.get()
        request_id = getattr(request, "audit_request_id", "") or context.get(
            "request_id", ""
        )
        trace_id = getattr(request, "audit_trace_id", "") or context.get(
            "trace_id", ""
        )
        key = _idempotency_key(
            version=version,
            template=template,
            formats=normalized_formats,
            archive_folder_token=archive_folder_token,
            attachment_selection=selected_attachments,
        )
        if automatic_archive:
            key = sha256(f"auto-pdf:{version.id}".encode()).hexdigest()
        job, created = ExportJob.objects.get_or_create(
            idempotency_key=key,
            defaults={
                "quotation": quotation,
                "quotation_version": version,
                "template": template,
                "quotation_version_no": version.version_no,
                "template_version": template.version,
                "renderer_version": renderer_version(),
                "formats": normalized_formats,
                "attachment_selection": selected_attachments,
                "automatic_archive": automatic_archive,
                "archive_to_feishu": archive_to_feishu,
                "archive_folder_token": archive_folder_token,
                "requested_by": actor,
                "request_id": request_id,
                "trace_id": trace_id,
            },
        )
        if not created:
            job = ExportJob.objects.select_for_update().get(pk=job.pk)
            if automatic_archive and (
                job.status == ExportJobStatus.COMPLETED
                or job.error_code == ARCHIVE_UPLOAD_UNCONFIRMED
            ):
                return job, False
        required_doc_types = {
            DocumentType.EXCEL if fmt == "xlsx" else fmt
            for fmt in normalized_formats
        }
        if "pdf" in required_doc_types and selected_attachments:
            required_doc_types.add("merged_pdf")
        missing_assets = (
            not created
            and job.status
            in {
                ExportJobStatus.COMPLETED,
                ExportJobStatus.UPLOAD_FAILED,
            }
            and not required_doc_types.issubset(
                set(job.assets.values_list("doc_type", flat=True))
            )
        )
        archive_upgraded = archive_to_feishu and not job.archive_to_feishu
        if archive_upgraded:
            job.archive_to_feishu = True
            job.save(update_fields=["archive_to_feishu", "updated_at"])
        if created:
            transaction.on_commit(lambda: _enqueue_export(job))
        elif (
            job.status == ExportJobStatus.RENDER_FAILED
            or missing_assets
            or export_worker_failed(job)
        ):
            if automatic_archive:
                job.requested_by = actor
            job.status = ExportJobStatus.QUEUED
            job.error_code = ""
            job.error_message = ""
            job.finished_at = None
            job.celery_task_id = ""
            job.save(
                update_fields=[
                    "status",
                    "error_code",
                    "error_message",
                    "finished_at",
                    "celery_task_id",
                    "requested_by",
                    "updated_at",
                ]
            )
            transaction.on_commit(lambda: _enqueue_export(job))
        elif archive_upgraded and job.assets.exists():
            from quotation.services.export_pipeline import (
                queue_replica_uploads,
            )

            assets = list(job.assets.all())
            job.status = ExportJobStatus.UPLOAD_QUEUED
            job.error_code = ""
            job.error_message = ""
            job.finished_at = None
            job.save(
                update_fields=[
                    "status",
                    "error_code",
                    "error_message",
                    "finished_at",
                    "updated_at",
                ]
            )
            transaction.on_commit(lambda: queue_replica_uploads(job, assets))
    return job, created
