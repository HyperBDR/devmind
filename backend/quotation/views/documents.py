from __future__ import annotations

from uuid import uuid4

from django.db import IntegrityError
from django.http import FileResponse
from rest_framework.response import Response
from rest_framework.views import APIView

from quotation.permissions import DeskAccess
from quotation.access import (
    DocumentAction,
    can_delete_document,
    filter_accessible_documents,
    get_accessible_document,
    get_accessible_quotation,
)
from quotation.audit import (
    quotation_audit_label,
    set_request_audit_target,
)
from quotation.models import (
    DocumentAsset,
    DocumentParseResult,
    DocumentType,
)
from quotation.permissions import user_display_email
from quotation.serializers import (
    DocumentAssetSerializer,
    DocumentParseResultSerializer,
    QuotationCreateSerializer,
    QuotationSerializer,
)
from quotation.services.document_parsing.excel_parser import (
    QuotationExcelParseError,
)
from quotation.services.document_parsing.pdf_parser import (
    QuotationPdfParseError,
)
from quotation.services.document_parsing.service import (
    QuotationDocumentParseError,
    confirm_document_parse_result,
    parse_and_create_quotation,
)
from quotation.services.approval_gate import (
    current_version,
    require_legacy_upload,
)
from quotation.services.document_lifecycle import (
    DocumentLifecycleConflict,
    archive_document,
    restore_document,
)
from quotation.services.storage import (
    delete_document,
    document_storage_key,
    resolve_document_path,
    write_document_stream,
)
from quotation.services.upload_validation import validate_quotation_upload


class DocumentListView(APIView):
    permission_classes = [DeskAccess]

    def get(self, request):
        source = request.query_params.get("source")
        lifecycle = request.query_params.get("lifecycle", "active")
        if lifecycle not in {"active", "archived", "all"}:
            return Response({"detail": "invalid lifecycle"}, status=400)

        def apply_lifecycle(queryset):
            if lifecycle == "all":
                return queryset
            return queryset.filter(lifecycle_state=lifecycle)

        if source == "feishu":
            raw_limit = request.query_params.get("limit", "5000")
            try:
                limit = max(1, min(int(raw_limit), 5000))
            except (TypeError, ValueError):
                return Response({"detail": "invalid limit"}, status=400)
            qs = filter_accessible_documents(
                request.user,
                apply_lifecycle(
                    DocumentAsset.objects.filter(source="feishu")
                ),
            )
            qs = (
                qs.select_related("quotation")
                .prefetch_related("parse_results")
                .order_by("-created_at")[:limit]
            )
            documents = []
            seen_tokens = set()
            for document in qs:
                token = document.feishu_file_token or document.id
                if token in seen_tokens:
                    continue
                seen_tokens.add(token)
                documents.append(document)
            return Response(
                DocumentAssetSerializer(
                    documents,
                    many=True,
                    context={"request": request},
                ).data
            )

        qs = filter_accessible_documents(
            request.user,
            apply_lifecycle(
                DocumentAsset.objects.select_related(
                    "quotation"
                ).prefetch_related("parse_results")
            ),
        )
        if source == "feishu_upload":
            qs = qs.filter(source=source)
        elif source:
            qs = qs.filter(source=source)
        qs = qs.order_by("-created_at")[:200]
        return Response(
            DocumentAssetSerializer(
                qs,
                many=True,
                context={"request": request},
            ).data
        )


class DocumentDetailView(APIView):
    permission_classes = [DeskAccess]

    def delete(self, request, document_id: str):
        asset, denied = get_accessible_document(
            request.user,
            document_id,
            DocumentAction.DELETE,
        )
        if denied:
            return denied
        if not can_delete_document(request.user, asset):
            return Response({"detail": "Forbidden"}, status=403)
        set_request_audit_target(
            request,
            target_id=asset.id,
            target_label=asset.file_name,
        )
        reason = ""
        if isinstance(request.data, dict):
            reason = str(request.data.get("reason") or "")
        try:
            archived, impact = archive_document(
                asset.id,
                actor=request.user,
                reason=reason,
            )
        except DocumentLifecycleConflict as exc:
            return Response(
                {"detail": exc.detail, "code": exc.code},
                status=409,
            )
        return Response(
            {
                "document": DocumentAssetSerializer(
                    archived,
                    context={"request": request},
                ).data,
                "impact": impact.as_dict(),
            }
        )


class DocumentRestoreView(APIView):
    permission_classes = [DeskAccess]

    def post(self, request, document_id: str):
        asset, denied = get_accessible_document(
            request.user,
            document_id,
            DocumentAction.DELETE,
        )
        if denied:
            return denied
        if not can_delete_document(request.user, asset):
            return Response({"detail": "Forbidden"}, status=403)
        set_request_audit_target(
            request,
            target_id=asset.id,
            target_label=asset.file_name,
        )
        try:
            restored, impact = restore_document(
                asset.id,
                actor=request.user,
            )
        except DocumentLifecycleConflict as exc:
            return Response(
                {"detail": exc.detail, "code": exc.code},
                status=409,
            )
        return Response(
            {
                "document": DocumentAssetSerializer(
                    restored,
                    context={"request": request},
                ).data,
                "impact": impact.as_dict(),
            }
        )


class QuotationDocumentListCreateView(APIView):
    permission_classes = [DeskAccess]

    def get(self, request, quotation_id: str):
        quotation, denied = get_accessible_quotation(
            request.user,
            quotation_id,
        )
        if denied:
            return denied
        set_request_audit_target(
            request,
            target_label=quotation_audit_label(quotation),
        )
        qs = DocumentAsset.objects.filter(quotation_id=quotation_id).order_by(
            "-created_at"
        )
        return Response(
            DocumentAssetSerializer(
                filter_accessible_documents(request.user, qs),
                many=True,
                context={"request": request},
            ).data
        )

    def post(self, request, quotation_id: str):
        quotation, denied = get_accessible_quotation(
            request.user, quotation_id, DocumentAction.UPLOAD
        )
        if denied:
            return denied
        version = current_version(quotation)
        require_legacy_upload(quotation, version)
        set_request_audit_target(
            request,
            target_label=quotation_audit_label(quotation),
        )
        upload = request.FILES.get("file")
        if not upload:
            return Response({"detail": "file required"}, status=400)
        try:
            validate_quotation_upload(upload)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=400)
        doc_type = (
            request.query_params.get("doc_type")
            or request.data.get("doc_type")
            or "excel"
        )
        if doc_type not in DocumentType.values:
            return Response({"detail": "invalid doc_type"}, status=400)
        asset_id = str(uuid4())
        storage_key = document_storage_key(asset_id, quotation_id)
        _, size_bytes = write_document_stream(upload, storage_key)
        try:
            asset = DocumentAsset.objects.create(
                id=asset_id,
                quotation=quotation,
                quotation_version=version,
                doc_type=doc_type,
                file_name=upload.name,
                mime_type=upload.content_type or "application/octet-stream",
                storage_key=storage_key,
                size_bytes=size_bytes,
                source="local",
                created_by_email=user_display_email(request.user),
            )
        except Exception:
            delete_document(storage_key)
            raise
        return Response(
            DocumentAssetSerializer(
                asset,
                context={"request": request},
            ).data,
            status=201,
        )


class DocumentDownloadView(APIView):
    permission_classes = [DeskAccess]

    def get(self, request, document_id: str):
        asset, denied = get_accessible_document(
            request.user, document_id, DocumentAction.DOWNLOAD
        )
        if denied:
            return denied
        set_request_audit_target(
            request,
            target_label=(
                quotation_audit_label(asset.quotation)
                if asset.quotation_id
                else asset.file_name
            ),
        )
        path = resolve_document_path(asset.storage_key)
        if not path.is_file():
            return Response({"detail": "file missing on disk"}, status=404)
        return FileResponse(
            path.open("rb"), as_attachment=True, filename=asset.file_name
        )


class DocumentParseView(APIView):
    """Create or retrieve the latest reviewable parse result."""

    permission_classes = [DeskAccess]

    def get_asset(self, request, document_id: str):
        return get_accessible_document(
            request.user,
            document_id,
            DocumentAction.PARSE,
        )

    def get(self, request, document_id: str):
        asset, denied = self.get_asset(request, document_id)
        if denied:
            return denied
        result = asset.parse_results.order_by("-created_at", "-id").first()
        if result is None:
            return Response({"detail": "parse result not found"}, status=404)
        set_request_audit_target(request, target_label=asset.file_name)
        return Response(DocumentParseResultSerializer(result).data)

    def post(self, request, document_id: str):
        asset, denied = self.get_asset(request, document_id)
        if denied:
            return denied
        set_request_audit_target(request, target_label=asset.file_name)
        try:
            result, reused = parse_and_create_quotation(
                asset,
                actor=request.user,
            )
        except (
            QuotationDocumentParseError,
            QuotationExcelParseError,
            QuotationPdfParseError,
        ) as exc:
            return Response({"detail": str(exc)}, status=422)
        data = DocumentParseResultSerializer(result).data
        data["reused"] = reused
        data["version_created"] = bool(
            getattr(result, "_quotation_version_created", False)
        )
        return Response(data, status=200 if reused else 201)


class DocumentParseConfirmView(APIView):
    """Confirm a reviewed parse result and create a generated quotation."""

    permission_classes = [DeskAccess]

    def post(self, request, parse_result_id: str):
        result = (
            DocumentParseResult.objects.select_related(
                "asset",
                "quotation",
            )
            .filter(pk=parse_result_id)
            .first()
        )
        if result is None:
            return Response({"detail": "parse result not found"}, status=404)
        _, denied = get_accessible_document(
            request.user,
            result.asset_id,
            DocumentAction.PARSE,
        )
        if denied:
            return denied
        set_request_audit_target(request, target_label=result.asset.file_name)
        if result.quotation_id:
            quotation = result.quotation
            reused = True
        else:
            candidate = request.data.get("quotation")
            if candidate is None:
                candidate = result.normalized_json
            serializer = QuotationCreateSerializer(
                data=candidate,
                context={"document_import": True},
            )
            serializer.is_valid(raise_exception=True)
            try:
                quotation, reused = confirm_document_parse_result(
                    result,
                    validated_data=serializer.validated_data,
                    actor=request.user,
                )
            except IntegrityError:
                return Response(
                    {"detail": "quote_no already exists"},
                    status=409,
                )
            except ValueError as exc:
                return Response({"detail": str(exc)}, status=409)
        quotation = quotation.__class__.objects.prefetch_related(
            "items",
            "documents",
            "versions",
        ).get(pk=quotation.pk)
        result.refresh_from_db()
        return Response(
            {
                "quotation": QuotationSerializer(quotation).data,
                "parse_result": DocumentParseResultSerializer(result).data,
                "reused": reused,
            },
            status=200 if reused else 201,
        )
