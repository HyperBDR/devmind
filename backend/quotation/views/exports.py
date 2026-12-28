from __future__ import annotations

from django.conf import settings
from django.db import IntegrityError, transaction
from rest_framework import serializers, status
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView

from quotation.permissions import DeskAccess
from quotation.access import (
    UploadAuthorizationError,
    can_access_quotation,
    can_upload_to_folder,
    forbidden_response,
    upload_forbidden_response,
)
from quotation.audit import (
    quotation_audit_label,
    set_request_audit_target,
)
from quotation.models import (
    EXPORT_ARCHIVE_SYNC_STAGE,
    DocumentType,
    ExportJob,
    ExportJobStatus,
    Quotation,
    QuotationSourceType,
    QuotationTemplate,
    QuotationTemplateStatus,
    QuotationVersion,
    QuoteStatus,
    SyncJob,
    SyncJobStatus,
    SyncJobType,
)
from quotation.services.approval_gate import require_release
from quotation.services.export_archive import (
    ARCHIVE_UPLOAD_UNCONFIRMED,
    automatic_quote_route,
)
from quotation.services.export_jobs import (
    export_worker_failed,
    ExportRequestError,
    create_export_job,
)
from quotation.services.export_renderer import (
    TemplateValidationError,
    register_template_version,
)
from quotation.views.feishu import common as feishu_common


class QuotationTemplateUploadSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    version = serializers.IntegerField(min_value=1)
    status = serializers.ChoiceField(
        choices=QuotationTemplateStatus.choices,
        default=QuotationTemplateStatus.DRAFT,
    )
    file = serializers.FileField()

    def validate_file(self, upload):
        if upload.size > settings.QUOTATION_MAX_TEMPLATE_BYTES:
            raise serializers.ValidationError(
                "quotation template exceeds the size limit"
            )
        return upload


def quotation_template_data(template: QuotationTemplate) -> dict:
    return {
        "id": template.id,
        "name": template.name,
        "version": template.version,
        "content_hash": template.content_hash,
        "status": template.status,
        "created_by": template.created_by_id,
        "created_at": template.created_at,
    }


class QuotationTemplateListCreateView(APIView):
    """List and upload immutable XLSX template versions."""

    permission_classes = [IsAdminUser]
    parser_classes = [MultiPartParser]

    def get(self, request):
        templates = QuotationTemplate.objects.select_related(
            "created_by"
        ).all()
        return Response(
            [quotation_template_data(template) for template in templates]
        )

    def post(self, request):
        serializer = QuotationTemplateUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        upload = serializer.validated_data["file"]
        try:
            template = register_template_version(
                name=serializer.validated_data["name"],
                version=serializer.validated_data["version"],
                content=upload.read(),
                status=serializer.validated_data["status"],
                created_by=request.user,
            )
        except TemplateValidationError as exc:
            return Response(
                {"detail": str(exc), "error_code": exc.code},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except IntegrityError:
            return Response(
                {"detail": "template name and version already exist"},
                status=status.HTTP_409_CONFLICT,
            )
        set_request_audit_target(
            request,
            target_id=template.id,
            target_label=f"{template.name} v{template.version}",
        )
        return Response(
            quotation_template_data(template),
            status=status.HTTP_201_CREATED,
        )


class ExportCreateSerializer(serializers.Serializer):
    formats = serializers.ListField(
        child=serializers.ChoiceField(choices=("xlsx", "pdf")),
        allow_empty=False,
    )
    quotation_version = serializers.IntegerField(
        min_value=1,
        required=False,
    )
    preview = serializers.BooleanField(default=False)
    template_id = serializers.CharField(required=False, allow_blank=False)
    archive_to_feishu = serializers.BooleanField(
        required=False,
        default=False,
    )
    archive_folder_token = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
    )
    attachment_selection = serializers.ListField(
        child=serializers.CharField(max_length=36),
        required=False,
        default=list,
    )

    def validate(self, attrs):
        if attrs["preview"] and (
            attrs["formats"] != ["pdf"]
            or not attrs.get("quotation_version")
            or attrs["archive_to_feishu"]
            or attrs["archive_folder_token"]
            or attrs["attachment_selection"]
        ):
            raise serializers.ValidationError(
                {"preview": "Select one saved revision for PDF preview."}
            )
        return attrs


def export_job_data(job: ExportJob) -> dict:
    assets = [
        {
            "id": asset.id,
            "format": (
                "xlsx"
                if asset.doc_type == DocumentType.EXCEL
                else asset.doc_type
            ),
            "file_name": asset.file_name,
            "mime_type": asset.mime_type,
            "size_bytes": asset.size_bytes,
            "content_hash": asset.content_hash,
            "download_url": (
                f"/api/v1/quotation/documents/{asset.id}/download"
            ),
        }
        for asset in job.assets.all()
    ]
    return {
        "job_id": job.id,
        "status": job.status,
        "quotation_id": job.quotation_id,
        "quotation_version": job.quotation_version_no,
        "client_company": (
            job.quotation_version.snapshot_json.get("client_company") or ""
        ),
        "template_id": job.template_id,
        "template_version": job.template_version,
        "renderer_version": job.renderer_version,
        "formats": job.formats,
        "archive_to_feishu": job.archive_to_feishu,
        "archive_folder_token": job.archive_folder_token or None,
        "error_code": job.error_code or None,
        "error_message": job.error_message or None,
        "assets": assets,
        "created_at": job.created_at,
        "updated_at": job.updated_at,
        "finished_at": job.finished_at,
    }


class QuotationExportCreateView(APIView):
    permission_classes = [DeskAccess]

    def post(self, request, quotation_id: str):
        quotation = (
            Quotation.objects.prefetch_related("versions")
            .filter(pk=quotation_id)
            .first()
        )
        if quotation is None:
            return Response({"detail": "quotation not found"}, status=404)
        if not can_access_quotation(request.user, quotation):
            return forbidden_response()
        serializer = ExportCreateSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        archive_folder_token = serializer.validated_data.get(
            "archive_folder_token",
            "",
        )
        if serializer.validated_data["archive_to_feishu"]:
            try:
                client, access_token, root_folder_token = (
                    feishu_common._system_drive_context()
                )
                archive_folder_token = feishu_common._managed_folder_token(
                    client=client,
                    access_token=access_token,
                    requested_token=archive_folder_token or root_folder_token,
                )
                if not can_upload_to_folder(
                    request.user,
                    archive_folder_token,
                ):
                    return upload_forbidden_response()
            except PermissionError as exc:
                raise serializers.ValidationError(
                    {"archive_folder_token": str(exc)}
                ) from exc
            except Exception as exc:
                raise serializers.ValidationError(
                    {
                        "archive_folder_token": (
                            "Unable to validate upload folder"
                        )
                    }
                ) from exc
        set_request_audit_target(
            request,
            target_id=quotation.id,
            target_label=quotation_audit_label(quotation),
        )
        try:
            job, _ = create_export_job(
                quotation=quotation,
                formats=serializer.validated_data["formats"],
                actor=request.user,
                quotation_version_no=serializer.validated_data.get(
                    "quotation_version"
                ),
                template_id=serializer.validated_data.get("template_id"),
                archive_to_feishu=serializer.validated_data[
                    "archive_to_feishu"
                ],
                archive_folder_token=archive_folder_token,
                attachment_selection=serializer.validated_data.get(
                    "attachment_selection", []
                ),
                preview=serializer.validated_data["preview"],
                request=request,
            )
        except ExportRequestError as exc:
            return Response({"detail": str(exc)}, status=400)
        return Response(
            {"job_id": job.id, "status": job.status},
            status=status.HTTP_202_ACCEPTED,
        )


class ExportJobDetailView(APIView):
    permission_classes = [DeskAccess]

    def get(self, request, job_id: str):
        job = (
            ExportJob.objects.select_related(
                "quotation",
                "quotation_version",
                "template",
            )
            .prefetch_related("assets")
            .filter(pk=job_id)
            .first()
        )
        if job is None:
            return Response({"detail": "export job not found"}, status=404)
        if not can_access_quotation(request.user, job.quotation):
            return forbidden_response()
        require_release(job.quotation, job.quotation_version)
        set_request_audit_target(
            request,
            target_id=job.quotation_id,
            target_label=quotation_audit_label(job.quotation),
        )
        data = export_job_data(job)
        if export_worker_failed(job):
            data.update(
                status=ExportJobStatus.RENDER_FAILED,
                error_code="export_worker_failed",
                error_message="The export worker could not complete this job.",
            )
        return Response(data)


class ExportJobRetryUploadView(APIView):
    """Recover an authorized archive by job or by formal quotation version."""

    permission_classes = [DeskAccess]

    def post(self, request, job_id=None, quotation_id=None, version_no=None):
        from quotation.services.export_pipeline import queue_replica_uploads

        if job_id is not None:
            quotation_id = (
                ExportJob.objects.filter(pk=job_id)
                .values_list("quotation_id", flat=True)
                .first()
            )

        with transaction.atomic():
            quotation = (
                Quotation.objects.select_for_update()
                .filter(pk=quotation_id)
                .first()
            )
            if quotation is None:
                detail = (
                    "export job not found" if job_id else "quotation not found"
                )
                return Response(
                    {"detail": detail}, status=404,
                )
            if not can_access_quotation(request.user, quotation):
                return forbidden_response()
            set_request_audit_target(
                request, target_id=quotation.pk,
                target_label=quotation_audit_label(quotation),
            )
            jobs = (
                ExportJob.objects.select_for_update()
                .filter(quotation=quotation)
                .prefetch_related("assets")
            )
            if version_no is None:
                job = jobs.filter(pk=job_id).first()
                if job is None:
                    return Response({"detail": "export job not found"}, 404)
                require_release(quotation, job.quotation_version)
            else:
                version = QuotationVersion.objects.filter(
                    quotation=quotation, version_no=version_no,
                ).first()
                if version is None:
                    return Response({"detail": "version not found"}, 404)
                require_release(quotation, version)
                if (
                    quotation.source_type != QuotationSourceType.MANUAL
                    or version.status in {
                        QuoteStatus.DRAFT, QuoteStatus.CANCELLED,
                    }
                ):
                    return Response(
                        {"detail": "Only formal system quotes can be archived"},
                        status=409,
                    )
                job = jobs.filter(
                    quotation_version=version, automatic_archive=True,
                ).first()
            if job is None or job.automatic_archive:
                try:
                    automatic_quote_route(quotation, request.user)
                except UploadAuthorizationError:
                    return upload_forbidden_response()
                except LookupError:
                    return Response(
                        {"detail": "The quotation archive folder is missing."},
                        status=409,
                    )
            elif not can_upload_to_folder(
                request.user, job.archive_folder_token,
            ):
                return upload_forbidden_response()

            if version_no is not None and (
                job is None
                or job.status == ExportJobStatus.RENDER_FAILED
                or export_worker_failed(job)
            ):
                job, _ = create_export_job(
                    quotation=quotation,
                    quotation_version_no=version_no,
                    actor=request.user,
                    formats=["pdf"],
                    archive_to_feishu=True,
                    automatic_archive=True,
                    request=request,
                )
                return Response(
                    {"job_id": job.id, "status": job.status}, status=202,
                )
            if job.status != ExportJobStatus.UPLOAD_FAILED:
                if version_no is not None:
                    return Response(
                        {"job_id": job.id, "status": job.status}, status=202,
                    )
                return Response(
                    {"detail": "only failed uploads can be retried"}, 409,
                )
            active_uploads = SyncJob.objects.filter(
                asset__export_job=job,
                job_type=SyncJobType.UPLOAD,
                stage=EXPORT_ARCHIVE_SYNC_STAGE,
                status__in={
                    SyncJobStatus.QUEUED,
                    SyncJobStatus.RUNNING,
                    SyncJobStatus.RETRYING,
                },
            )
            if active_uploads.exists():
                return Response(
                    {"detail": "archive uploads are still active"},
                    status=409,
                )
            assets = list(job.assets.all())
            if not assets:
                return Response(
                    {"detail": "rendered assets are unavailable"},
                    status=409,
                )
            job.status = ExportJobStatus.UPLOAD_QUEUED
            if job.error_code != ARCHIVE_UPLOAD_UNCONFIRMED:
                job.error_code = ""
            if job.automatic_archive:
                job.requested_by = request.user
            job.error_message = ""
            job.finished_at = None
            job.save(
                update_fields=[
                    "status",
                    "error_code",
                    "error_message",
                    "finished_at",
                    "requested_by",
                    "updated_at",
                ]
            )
            transaction.on_commit(lambda: queue_replica_uploads(job, assets))
        job.refresh_from_db(fields=["status"])
        return Response(
            {"job_id": job.id, "status": job.status},
            status=status.HTTP_202_ACCEPTED,
        )
