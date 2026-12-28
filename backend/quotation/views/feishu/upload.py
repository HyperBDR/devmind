from __future__ import annotations

from hashlib import sha256
from uuid import uuid4

from django.conf import settings
from django.db import transaction
from djangorestframework_camel_case.parser import (
    CamelCaseFormParser,
    CamelCaseJSONParser,
    CamelCaseMultiPartParser,
)
from quotation.permissions import DeskAccess
from rest_framework.response import Response
from rest_framework.views import APIView

from quotation.access import (
    DocumentAction,
    can_upload_to_folder,
    filter_accessible_documents,
    get_accessible_quotation,
    upload_forbidden_response,
)
from quotation.audit import (
    quotation_audit_label,
    set_request_audit_target,
)
from quotation.models import (
    DocumentAsset,
    DocumentType,
    Quotation,
    QuotationSourceType,
    QuoteStatus,
)
from quotation.permissions import user_display_email
from quotation.serializers import build_feishu_file_url
from quotation.services.approval_gate import (
    ApprovalBlocked,
    current_version,
    require_legacy_upload,
)
from quotation.services.feishu_client import FeishuAPIError, FeishuDownloadTooLargeError
from quotation.services.quotation_service import create_version_snapshot
from quotation.services.storage import (
    delete_document,
    document_storage_key,
    write_document_stream,
)
from quotation.services.storage_control import (
    StorageRouter,
    preserve_remote_file_reference,
    register_uploaded_replica,
)
from quotation.services.upload_validation import validate_quotation_upload

from . import common


class FeishuUploadView(APIView):
    permission_classes = [DeskAccess]
    parser_classes = [
        CamelCaseMultiPartParser,
        CamelCaseFormParser,
        CamelCaseJSONParser,
    ]

    def post(self, request):
        upload = request.FILES.get("file")
        if not upload:
            return Response({"detail": "file required"}, status=400)
        try:
            validate_quotation_upload(upload)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=400)
        upload_size = int(upload.size)

        file_name = upload.name or f"upload-{uuid4().hex}.bin"
        set_request_audit_target(request, target_label=file_name)
        conflict_action = (
            str(request.data.get("conflict_action") or "").strip().lower()
        )
        if conflict_action not in {"", "reuse", "rename"}:
            return Response(
                {"detail": "conflict_action must be reuse or rename"},
                status=400,
            )

        quotation_id = request.data.get("quotation_id") or None
        doc_type = common._guess_doc_type(file_name, upload.content_type)
        requested_version = request.data.get("quotation_version")
        if requested_version is not None and (
            not quotation_id or doc_type != DocumentType.PDF
        ):
            return Response(
                {"detail": "A quotation version requires a quotation PDF"},
                status=400,
            )

        quotation = None
        version = None
        if quotation_id:
            quotation, denied = get_accessible_quotation(
                request.user, quotation_id, DocumentAction.UPLOAD
            )
            if denied:
                return denied
            if quotation.source_type == QuotationSourceType.DOCUMENT_IMPORT:
                return Response(
                    {
                        "detail": (
                            "document-imported quotations cannot be uploaded"
                        )
                    },
                    status=409,
                )
            if doc_type == DocumentType.PDF and (
                requested_version is not None or quotation.version_current
            ):
                raw_version = str(
                    quotation.version_current if requested_version is None
                    else requested_version
                )
                if (
                    not raw_version.isascii() or not raw_version.isdecimal()
                    or len(raw_version) > 9 or int(raw_version) < 1
                ):
                    return Response(
                        {"detail": "Invalid quotation version"}, status=400,
                    )
                version = quotation.versions.filter(
                    version_no=int(raw_version),
                ).first()
                if version is None:
                    return Response({"detail": "version not found"}, status=404)
                if (
                    version.status in {QuoteStatus.DRAFT, QuoteStatus.CANCELLED}
                    or quotation.status in {QuoteStatus.DRAFT, QuoteStatus.CANCELLED}
                ):
                    return Response(
                        {"detail": "Only formal quotation PDFs can be linked to a version"},
                        status=409,
                    )
            version = version or current_version(quotation)
            require_legacy_upload(quotation, version)
            set_request_audit_target(
                request,
                target_label=quotation_audit_label(quotation),
            )

        try:
            (
                client,
                access_token,
                root_folder_token,
                storage_connection,
                _storage_mount,
            ) = common._system_drive_context_details()
            requested_folder = request.data.get(
                "folder_token"
            ) or request.data.get("folder")
            folder_token = common._managed_folder_token(
                client=client,
                access_token=access_token,
                requested_token=requested_folder or root_folder_token,
            )
            if not can_upload_to_folder(request.user, folder_token):
                return upload_forbidden_response()
            existing = common._find_existing_file_in_folder(
                client=client,
                access_token=access_token,
                folder_token=folder_token,
                file_name=file_name,
            )
            reused_existing = False
            renamed_from = None

            if existing is not None and not conflict_action:
                existing_names = common._list_folder_file_names(
                    client=client,
                    access_token=access_token,
                    folder_token=folder_token,
                )
                return Response(
                    {
                        "detail": "same file name already exists in folder",
                        "code": "feishu_name_conflict",
                        "folder_token": folder_token,
                        "file_name": file_name,
                        "size_bytes": upload_size,
                        "existing": {
                            "file_token": existing.get("token"),
                            "file_name": existing.get("name") or file_name,
                            "size_bytes": common._item_size_bytes(existing),
                            "url": existing.get("url"),
                        },
                        "suggested_file_name": (
                            common._suggest_unique_file_name(
                                file_name, existing_names
                            )
                        ),
                        "actions": ["reuse", "rename", "cancel"],
                    },
                    status=409,
                )

            if existing is not None and conflict_action == "reuse":
                if version is not None:
                    # A same-name file is not proof that it belongs to this revision.
                    try:
                        remote, _ = client.download_file(
                            access_token, str(existing.get("token") or ""),
                            max_bytes=upload_size,
                        )
                    except FeishuDownloadTooLargeError:
                        return Response(
                            {"detail": "The existing PDF differs; upload with a new name."},
                            status=409,
                        )
                    digest = sha256()
                    for chunk in upload.chunks():
                        digest.update(chunk)
                    upload.seek(0)
                    if digest.digest() != sha256(remote).digest():
                        return Response(
                            {"detail": "The existing PDF differs; upload with a new name."},
                            status=409,
                        )
                reused_existing = True
                data = {
                    "file_token": existing.get("token"),
                    "token": existing.get("token"),
                    "url": existing.get("url"),
                }
            else:
                upload_name = file_name
                if existing is not None and conflict_action == "rename":
                    existing_names = common._list_folder_file_names(
                        client=client,
                        access_token=access_token,
                        folder_token=folder_token,
                    )
                    upload_name = common._suggest_unique_file_name(
                        file_name, existing_names
                    )
                    renamed_from = file_name
                    file_name = upload_name

                data = client.upload_file(
                    access_token,
                    folder_token=folder_token,
                    file_name=file_name,
                    content=upload,
                )
                uploaded_token = str(
                    data.get("file_token") or data.get("token") or ""
                )
                if uploaded_token and not data.get("url"):
                    uploaded_meta = (
                        common._find_file_by_token_or_name_in_folder(
                            client=client,
                            access_token=access_token,
                            folder_token=folder_token,
                            file_token=uploaded_token,
                            file_name=file_name,
                        )
                    )
                    if uploaded_meta and uploaded_meta.get("url"):
                        data["url"] = uploaded_meta.get("url")
        except PermissionError:
            return Response({"detail": "Forbidden"}, status=403)
        except FeishuAPIError as exc:
            return common._feishu_error_response(exc, operation="upload")
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=400)

        file_token = str(data.get("file_token") or data.get("token") or "")
        if not file_token:
            return Response(
                {"detail": f"upload succeeded but file_token missing: {data}"},
                status=400,
            )

        feishu_url = data.get("url") or build_feishu_file_url(file_token)
        local_storage_key = None
        recorded_asset_id = None
        try:
            with transaction.atomic():
                if quotation_id:
                    quotation = Quotation.objects.select_for_update().get(
                        pk=quotation_id
                    )
                    if version is not None:
                        version.refresh_from_db()
                    require_legacy_upload(quotation, version)
                preserve_remote_file_reference(
                    file_token,
                    connection=storage_connection,
                    owned=not reused_existing,
                )
                if reused_existing:
                    matching_assets = filter_accessible_documents(
                        request.user,
                        DocumentAsset.objects.filter(
                            quotation_id=quotation_id,
                            doc_type=doc_type,
                            source="feishu_upload",
                            feishu_file_token=file_token,
                            quotation_version_id=version.pk if version else None,
                        ).select_related("quotation"),
                    )
                    existing_asset = matching_assets.order_by(
                        "-created_at"
                    ).first()
                    if existing_asset:
                        recorded_asset_id = existing_asset.id
                        for duplicate in matching_assets.exclude(
                            pk=existing_asset.pk
                        ):
                            delete_document(duplicate.storage_key)
                            duplicate.delete()
                        local_storage_key = document_storage_key(
                            existing_asset.id,
                            quotation_id,
                        )
                        write_document_stream(upload, local_storage_key)
                        document_values = {
                            "file_name": file_name,
                            "mime_type": upload.content_type
                            or "application/octet-stream",
                            "storage_key": local_storage_key,
                            "size_bytes": upload_size,
                            "feishu_url": feishu_url,
                            "created_by_email": user_display_email(
                                request.user
                            ),
                        }
                        for field, value in document_values.items():
                            setattr(existing_asset, field, value)
                        existing_asset.save(
                            update_fields=[*document_values.keys()]
                        )
                    else:
                        asset_id = str(uuid4())
                        recorded_asset_id = asset_id
                        local_storage_key = document_storage_key(
                            asset_id, quotation_id
                        )
                        write_document_stream(upload, local_storage_key)
                        DocumentAsset.objects.create(
                            id=asset_id,
                            quotation_id=quotation_id,
                            quotation_version=version,
                            doc_type=doc_type,
                            source="feishu_upload",
                            feishu_file_token=file_token,
                            file_name=file_name,
                            mime_type=upload.content_type
                            or "application/octet-stream",
                            storage_key=local_storage_key,
                            size_bytes=upload_size,
                            feishu_url=feishu_url,
                            created_by_email=user_display_email(request.user),
                        )
                else:
                    asset_id = str(uuid4())
                    recorded_asset_id = asset_id
                    local_storage_key = document_storage_key(
                        asset_id, quotation_id
                    )
                    write_document_stream(upload, local_storage_key)
                    DocumentAsset.objects.create(
                        id=asset_id,
                        quotation_id=quotation_id,
                        quotation_version=version,
                        doc_type=doc_type,
                        source="feishu_upload",
                        feishu_file_token=file_token,
                        file_name=file_name,
                        mime_type=upload.content_type
                        or "application/octet-stream",
                        storage_key=local_storage_key,
                        size_bytes=upload_size,
                        feishu_url=feishu_url,
                        created_by_email=user_display_email(request.user),
                    )
                if quotation and (
                    version is None or (
                        quotation.version_current == version.version_no
                        and quotation.status == QuoteStatus.GENERATED
                    )
                ):
                    if quotation.status != QuoteStatus.UPLOADED:
                        quotation.status = QuoteStatus.UPLOADED
                        quotation.save(update_fields=["status", "updated_at"])
                    if version is None:
                        # Keep the legacy unversioned upload workflow intact.
                        create_version_snapshot(
                            quotation,
                            operator_email=user_display_email(request.user),
                            notes="Uploaded to Feishu",
                            preserve_legacy=True,
                        )
        except Exception as exc:  # noqa: BLE001
            if local_storage_key:
                delete_document(local_storage_key)
            if not reused_existing:
                try:
                    client.delete_file(access_token, file_token)
                except Exception:  # noqa: BLE001
                    pass
            if isinstance(exc, ApprovalBlocked):
                raise
            return Response(
                {
                    "detail": (
                        "Upload could not be recorded; "
                        "no quotation changes were saved"
                    )
                },
                status=500,
            )

        payload = {
            "document_id": recorded_asset_id,
            "quotation_version": version.version_no if version else None,
            "file_name": file_name,
            "folder_token": folder_token,
            "file_token": file_token,
            "url": feishu_url,
            "size_bytes": upload_size,
            "reused_existing": reused_existing,
            "direct_access_allowed": True,
        }
        if renamed_from:
            payload["renamed_from"] = renamed_from
        if settings.QUOTATION_DOCUMENT_REPLICA_ENABLED and recorded_asset_id:
            try:
                asset = DocumentAsset.objects.select_related("quotation").get(
                    pk=recorded_asset_id
                )
                route = StorageRouter().resolve(document_type=doc_type)
                replica = register_uploaded_replica(
                    request=request,
                    asset=asset,
                    route=route,
                    remote_file_token=file_token,
                    remote_url=feishu_url,
                    folder_token=folder_token,
                    remote_file_owned=not reused_existing,
                    remote_file_owner_connection=storage_connection,
                )
                payload["replica_id"] = replica.id
                payload["storage_connection_id"] = replica.connection_id
            except (LookupError, ValueError):
                payload["replica_pending"] = True
        return Response(payload)
