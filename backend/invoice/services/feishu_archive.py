"""Archive one immutable Invoice PDF, then move its linked older copies."""

from __future__ import annotations

import json
import re
from hashlib import sha256

import httpx
from billiard.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, models, transaction

from invoice.models import (
    Invoice,
    InvoiceArchiveStatus,
    InvoiceDocument,
    InvoiceDocumentPurpose,
    InvoiceDocumentStatus,
    InvoiceDocumentType,
    InvoiceSourceType,
    InvoiceStatus,
)
from invoice.permissions import (
    InvoiceCapability,
    has_invoice_capability,
    has_invoice_upload_access,
    invoice_visibility_filter,
)
from invoice.services.documents import invoice_storage
from quotation.models import StorageConnectionStatus, StorageMount
from quotation.serializers import build_feishu_file_url
from quotation.services.feishu_client import (
    FeishuAPIError,
    FeishuUploadUnconfirmed,
)
from quotation.services.release_archive import (
    RELEASE_INVOICE_ISSUERS,
    is_release_archive_mount,
)
from quotation.services.storage_control import (
    StorageRouter,
    preserve_remote_file_reference,
)


UPLOAD_UNCONFIRMED = "archive_upload_unconfirmed"
ARCHIVE_ERRORS = (
    FeishuAPIError, httpx.TransportError, IntegrityError, OSError,
    SoftTimeLimitExceeded, ValueError,
)


class ArchiveFailure(ValueError):
    """A safe, actionable failure for the Invoice archive status."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _issuer_for_seller(seller):
    try:
        mapping = json.loads(settings.INVOICE_FEISHU_ISSUERS)
    except (TypeError, ValueError):
        mapping = None
    normalized = seller.strip().casefold()
    if isinstance(mapping, dict) and normalized:
        matches = [
            issuer for name, issuer in mapping.items()
            if name.strip().casefold() == normalized
        ]
        if not matches and settings.FEISHU_RELEASE_ARCHIVE_ENABLED:
            default_issuer = RELEASE_INVOICE_ISSUERS.get(normalized)
            if default_issuer:
                return default_issuer
        if len(matches) == 1 and isinstance(matches[0], str):
            if re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,39}", matches[0]):
                return matches[0]
    raise ArchiveFailure(
        "archive_issuer_missing",
        "No archive issuer matches this PDF's seller.",
    )


def _route(issuer, folder, actor):
    try:
        route = StorageRouter().resolve(
            scope_key=f"invoice:{issuer}:{folder}",
            document_type=InvoiceDocumentType.PDF,
            exact=True,
        )
    except LookupError as exc:
        raise ArchiveFailure(
            "archive_destination_missing",
            f"The issuer's {folder} folder is not configured.",
        ) from exc
    if not (
        is_release_archive_mount(route.mount)
        and has_invoice_capability(actor, InvoiceCapability.ISSUE)
    ) and not has_invoice_upload_access(actor, route.mount.root_folder_token):
        raise ArchiveFailure(
            "archive_forbidden", f"Access to the {folder} folder is required.",
        )
    return route


def preview_archive_destination(seller, actor):
    try:
        issuer = _issuer_for_seller(seller)
        _route(issuer, "latest", actor)
    except ArchiveFailure as exc:
        return {"issuer": None, "error_code": exc.code}
    return {"issuer": issuer, "error_code": ""}


def retain_legacy_archive_link(invoice):
    """Bind an identifiable, already uploaded local PDF before revising it."""
    if invoice.source_type != InvoiceSourceType.MANUAL:
        return
    active = invoice.documents.filter(
        purpose=InvoiceDocumentPurpose.ISSUED,
        status=InvoiceDocumentStatus.ACTIVE,
        archive_revision_no__isnull=True,
        feishu_file_owned=True,
    ).exclude(feishu_file_token="").exclude(feishu_folder_token="")
    try:
        previous = active.get()
        issuer = _issuer_for_seller(invoice.seller_name)
        mount = StorageMount.objects.get(
            scope_key=f"invoice:{issuer}:latest",
            document_type=InvoiceDocumentType.PDF,
            connection__status=StorageConnectionStatus.ACTIVE,
            enabled=True,
        )
    except (
        InvoiceDocument.DoesNotExist, InvoiceDocument.MultipleObjectsReturned,
        ArchiveFailure, StorageMount.DoesNotExist,
        StorageMount.MultipleObjectsReturned,
    ):
        return
    if (
        previous.feishu_owner_connection_id != str(mount.connection_id)
        or previous.feishu_folder_token != mount.root_folder_token
    ):
        return
    active.filter(pk=previous.pk).update(
        archive_revision_no=invoice.revision_no,
        archive_seller=invoice.seller_name,
        archive_issuer=issuer,
        archive_connection_id=str(mount.connection_id),
        archive_folder_token=previous.feishu_folder_token,
        archive_status=InvoiceArchiveStatus.COMPLETED,
    )


def _current_document(document_id):
    """Recheck the current PDF under the Invoice revision lock."""
    invoice_id = InvoiceDocument.objects.filter(
        pk=document_id, archive_revision_no__isnull=False,
    ).values_list("invoice_id", flat=True).first()
    if not invoice_id:
        return None, None
    invoice = Invoice.objects.select_for_update().filter(
        pk=invoice_id, source_type=InvoiceSourceType.MANUAL,
        status__in=(InvoiceStatus.ISSUED, InvoiceStatus.PAID),
    ).first()
    if invoice is None:
        return None, None
    document = invoice.documents.filter(
        pk=document_id,
        purpose=InvoiceDocumentPurpose.ISSUED,
        document_type=InvoiceDocumentType.PDF,
        archive_revision_no=invoice.revision_no,
        status=InvoiceDocumentStatus.ACTIVE,
    ).first()
    if document is None:
        invoice.documents.filter(
            pk=document_id, feishu_file_token="",
        ).exclude(archive_error_code=UPLOAD_UNCONFIRMED).update(
            archive_status=InvoiceArchiveStatus.SUPERSEDED,
        )
    return invoice, document


def _archive_actor(invoice, actor_id):
    actor = get_user_model().objects.filter(
        pk=actor_id, is_active=True,
    ).first()
    if (
        not has_invoice_capability(actor, InvoiceCapability.ISSUE)
        or not Invoice.objects.filter(
            invoice_visibility_filter(actor), pk=invoice.pk,
        ).exists()
    ):
        raise ArchiveFailure(
            "archive_forbidden", "The user cannot archive this Invoice.",
        )
    return actor


def _failure(document, error, *, history=False):
    code = "archive_move_failed" if history else "archive_upload_failed"
    message = (
        "The latest PDF is in Feishu; an older PDF could not be moved."
        if history else "The Invoice PDF could not be uploaded to Feishu."
    )
    if isinstance(error, ArchiveFailure):
        code, message = error.code, str(error)
    elif isinstance(error, FeishuUploadUnconfirmed):
        code = UPLOAD_UNCONFIRMED
        message = "The previous PDF upload could not be confirmed."
    elif isinstance(error, FeishuAPIError) and isinstance(error.code, int):
        code = f"feishu_{error.code}"
        message = f"{message} (Feishu code {error.code})"
    document.archive_status = (
        InvoiceArchiveStatus.HISTORY_FAILED
        if history else InvoiceArchiveStatus.UPLOAD_FAILED
    )
    if document.archive_error_code != UPLOAD_UNCONFIRMED:
        document.archive_error_code = code
    document.archive_error = message
    document.save(update_fields=[
        "archive_issuer", "archive_connection_id", "archive_folder_token",
        "archive_status", "archive_error_code", "archive_error", "updated_at",
    ])


def _verified_pdf_content(document):
    content = invoice_storage().resolve(document.storage_key).read_bytes()
    if sha256(content).hexdigest() != document.content_hash:
        raise ArchiveFailure(
            "archive_pdf_changed", "The original Invoice PDF has changed.",
        )
    return content


@transaction.atomic
def _upload_current(document_id, actor_id):
    invoice, document = _current_document(document_id)
    if not document or (
        document.archive_status == InvoiceArchiveStatus.COMPLETED
    ):
        return False
    try:
        actor = _archive_actor(invoice, actor_id)
        if document.feishu_file_token:
            return True
        issuer = document.archive_issuer or _issuer_for_seller(
            document.archive_seller,
        )
        route = _route(issuer, "latest", actor)
        connection_id = str(route.connection.pk)
        folder = route.mount.root_folder_token
        reconcile = document.archive_error_code == UPLOAD_UNCONFIRMED
        if reconcile and (
            document.archive_connection_id != connection_id
            or document.archive_folder_token != folder
        ):
            raise FeishuUploadUnconfirmed("Original destination changed.")
        document.archive_issuer = issuer
        document.archive_connection_id = connection_id
        document.archive_folder_token = folder
        uploaded = route.provider.upload(
            route.mount,
            file_name=document.file_name,
            content=_verified_pdf_content(document),
            folder_token=folder,
            exact_name=True,
            reconcile_only=reconcile,
        )
        token = str(uploaded.get("file_token") or uploaded.get("token") or "")
        if not token:
            raise FeishuUploadUnconfirmed("No file token was returned.")
        owned = not bool(uploaded.get("reused"))
        try:
            with transaction.atomic():
                preserve_remote_file_reference(
                    token, connection=route.connection, owned=owned,
                )
                document.feishu_file_token = token
                document.feishu_folder_token = folder
                document.feishu_url = build_feishu_file_url(token)
                document.feishu_file_owned = owned
                document.feishu_owner_connection_id = (
                    connection_id if owned else ""
                )
                document.archive_status = InvoiceArchiveStatus.QUEUED
                document.archive_error_code = ""
                document.archive_error = ""
                document.save()
        except IntegrityError as exc:
            raise FeishuUploadUnconfirmed(
                "The remote file could not be linked."
            ) from exc
    except ARCHIVE_ERRORS as exc:
        _failure(document, exc)
        return False
    return True


def _has_file(route, access_token, file_token):
    files = route.provider._folder_files(
        access_token=access_token,
        folder_token=route.mount.root_folder_token,
    )
    return any(item.get("token") == file_token for item in files)


def _reconcile_older_pdf(older, actor):
    """Recover the lost receipt without uploading another historical copy."""
    route = _route(older.archive_issuer, "latest", actor)
    folder = route.mount.root_folder_token
    if (
        str(route.connection.pk) != older.archive_connection_id
        or folder != older.archive_folder_token
    ):
        raise ArchiveFailure(
            "archive_history_mismatch",
            "The linked PDF's original archive route no longer matches.",
        )

    try:
        result = route.provider.upload(
            route.mount,
            file_name=older.file_name,
            content=_verified_pdf_content(older),
            folder_token=folder,
            exact_name=True,
            reconcile_only=True,
        )
    except FeishuUploadUnconfirmed as exc:
        raise ArchiveFailure(
            "archive_previous_unconfirmed",
            "An older PDF upload still needs confirmation.",
        ) from exc

    token = str(result.get("file_token") or result.get("token") or "")
    if (
        not token
        or not result.get("reused")
        or InvoiceDocument.objects.filter(feishu_file_token=token)
        .exclude(pk=older.pk).exists()
    ):
        raise ArchiveFailure(
            "archive_previous_unconfirmed",
            "An older PDF could not be uniquely linked to the original upload.",
        )

    with transaction.atomic():
        preserve_remote_file_reference(
            token, connection=route.connection, owned=False,
        )
        older.feishu_file_token = token
        older.feishu_folder_token = folder
        older.feishu_url = build_feishu_file_url(token)
        older.archive_status = InvoiceArchiveStatus.COMPLETED
        older.archive_error_code = ""
        older.archive_error = ""
        older.save(update_fields=[
            "feishu_file_token", "feishu_folder_token", "feishu_url",
            "archive_status", "archive_error_code", "archive_error", "updated_at",
        ])


def _move_one(older, actor):
    latest = _route(older.archive_issuer, "latest", actor)
    history = _route(older.archive_issuer, "history", actor)
    target = history.mount.root_folder_token
    if (
        str(latest.connection.pk) != older.archive_connection_id
        or latest.connection.pk != history.connection.pk
        or latest.mount.root_folder_token != older.archive_folder_token
        or target == older.archive_folder_token
    ):
        raise ArchiveFailure(
            "archive_history_mismatch",
            "The linked PDF's original archive route no longer matches.",
        )
    token = older.feishu_file_token
    access_token = history.provider.access_token()
    if not _has_file(history, access_token, token):
        if not _has_file(latest, access_token, token):
            raise ArchiveFailure(
                "archive_history_source_missing",
                "The linked PDF was not found in either managed folder.",
            )
        history.provider.client.move_file(
            access_token, file_token=token, folder_token=target,
        )
        if not _has_file(history, access_token, token):
            raise ArchiveFailure(
                "archive_history_pending",
                "Feishu has not confirmed the history move yet.",
            )
    older.feishu_folder_token = target
    older.save(update_fields=["feishu_folder_token", "updated_at"])


@transaction.atomic
def _move_history(document_id, actor_id):
    invoice, current = _current_document(document_id)
    if not current or current.archive_status == InvoiceArchiveStatus.COMPLETED:
        return
    try:
        actor = _archive_actor(invoice, actor_id)
        route = _route(current.archive_issuer, "latest", actor)
        if (
            not current.feishu_file_token
            or str(route.connection.pk) != current.archive_connection_id
            or route.mount.root_folder_token != current.feishu_folder_token
        ):
            raise ArchiveFailure(
                "archive_latest_unconfirmed",
                "The current PDF is not recorded in the latest folder.",
            )
        earlier = invoice.documents.filter(
            purpose=InvoiceDocumentPurpose.ISSUED,
            document_type=InvoiceDocumentType.PDF,
            archive_revision_no__lt=current.archive_revision_no,
        ).order_by("archive_revision_no")
        unconfirmed = earlier.filter(
            feishu_file_token="", archive_error_code=UPLOAD_UNCONFIRMED,
        )
        linked = earlier.filter(
            feishu_folder_token=models.F("archive_folder_token"),
        ).exclude(feishu_file_token="").exclude(archive_folder_token="")
        if (unconfirmed.exists() or linked.exists()) and not _has_file(
            route, route.provider.access_token(), current.feishu_file_token,
        ):
            raise ArchiveFailure(
                "archive_latest_unconfirmed",
                "The current PDF is not visible in the latest folder.",
            )
        for older in unconfirmed:
            _reconcile_older_pdf(older, actor)
        for older in linked:
            _move_one(older, actor)
    except ARCHIVE_ERRORS as exc:
        _failure(current, exc, history=True)
        return
    current.archive_status = InvoiceArchiveStatus.COMPLETED
    current.archive_error_code = ""
    current.archive_error = ""
    current.save(update_fields=[
        "archive_status", "archive_error_code", "archive_error", "updated_at",
    ])


def archive_invoice_pdf(document_id, actor_id):
    """Durably record the new file before the first history move."""
    if _upload_current(document_id, actor_id):
        _move_history(document_id, actor_id)
