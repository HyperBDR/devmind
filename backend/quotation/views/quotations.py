from __future__ import annotations

import logging
from datetime import date, datetime
from decimal import Decimal

from django.db import DatabaseError, IntegrityError, transaction
from django.db.models import CharField, Prefetch, Q, Value
from django.db.models.deletion import ProtectedError
from django.db.models.functions import Coalesce
from django.db.models.fields.json import KeyTextTransform
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from quotation.permissions import DeskAccess
from quotation.access import (
    can_access_quotation,
    filter_accessible_quotations,
    forbidden_response,
)
from quotation.audit import (
    record_audit_event,
    quotation_audit_label,
    set_request_audit_change_details,
    set_request_audit_changed_fields,
    set_request_audit_target,
)
from quotation.models import (
    AuditEvent,
    DocumentAsset,
    DocumentLifecycleState,
    DocumentReplica,
    DocumentType,
    ExportJobStatus,
    Quotation,
    QuotationSourceType,
    QuotationVersion,
    QuoteStatus,
    ReplicaSyncStatus,
)
from quotation.permissions import user_display_email
from quotation.serializers import (
    QuotationCreateSerializer,
    QuotationDetailSerializer,
    QuotationFormContextQuerySerializer,
    QuotationFormContextSerializer,
    QuotationGenerateSerializer,
    QuotationLineItemHistorySerializer,
    QuotationListQuerySerializer,
    QuotationListSerializer,
    QuotationSerializer,
    QuotationVersionSerializer,
    QuotationUpdateSerializer,
)
from quotation.services.archive_verification import (
    check_archive,
    quote_archive_receipt_id,
)
from quotation.services.description_prices import remember_description_prices
from quotation.services.form_context import build_line_item_description_history
from quotation.services.quotation_queries import (
    annotate_quotation_list,
    attach_quotation_document_summaries,
    current_preview_pdf_id,
    filter_quotation_list,
    quotation_archive_jobs,
    quotation_archive_receipts,
    quotation_archive_summaries,
    quotation_currency_facets,
    quotation_product_line_facets,
    quotation_salesperson_facets,
)
from quotation.services.quotation_service import (
    FormalQuotationNumberError,
    QuotationNotFoundError,
    build_quotation,
    copy_quotation,
    formalize_quotation,
    get_next_auto_draft_quote_number,
    get_next_auto_quote_number,
    quotation_saver_contact,
    quotation_seller_details,
    update_quotation,
)
from quotation.services.approval_gate import (
    RELEASED,
    annotate_release,
    require_editable,
    require_release,
    require_writer,
)
from quotation.services.storage_control import (
    quotation_delete_has_remote_effect,
)

logger = logging.getLogger(__name__)


def _ensure_access(user, quotation: Quotation) -> Response | None:
    if can_access_quotation(user, quotation):
        return None
    return forbidden_response()


def _attach_current_archive(quotation: Quotation) -> None:
    """Expose the exact saved version's archive in list and detail flows."""
    version = (quotation.pk, quotation.version_current)
    quotation.feishu_archive = quotation_archive_summaries([version]).get(
        version,
    )


QUOTATION_UPDATE_FIELDS = (
    "quote_no",
    "draft_quote_no",
    "numbering_mode",
    "project_name",
    "product_line",
    "product_line_name",
    "currency",
    "payment_term_option",
    "payment_terms",
    "quote_date",
    "expire_date",
    "tax_label",
    "vat_rate",
    "remarks_disclaimer",
    "issuer_company_name",
    "issuer_contact_name",
    "issuer_contact_email",
    "issuer_contact_title",
    "issuer_signature",
    "client_company",
    "contact_person",
    "email",
    "billing_company",
    "billing_contact",
    "billing_email",
    "status",
)
QUOTATION_ITEM_FIELDS = (
    "line_no",
    "type",
    "item_id",
    "name",
    "description",
    "qty",
    "list_price",
    "discount_percent",
    "net_unit_price",
    "extended_price",
)


def _item_audit_snapshot(item) -> tuple:
    """Return a stable comparable representation of one quotation item."""
    values = []
    for field in QUOTATION_ITEM_FIELDS:
        value = (
            item.get(field)
            if isinstance(item, dict)
            else getattr(item, field)
        )
        if field in {"item_id", "name", "description"}:
            value = value or ""
        values.append(value)
    return tuple(values)


def _audit_json_value(value):
    """Return a stable JSON-safe value for audit old/new details."""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {
            str(key): _audit_json_value(raw_value)
            for key, raw_value in value.items()
        }
    if isinstance(value, list):
        return [_audit_json_value(item) for item in value]
    return value


def _item_audit_detail(item) -> dict:
    """Return a JSON-safe quotation item snapshot for audit details."""
    return {
        field: _audit_json_value(
            item.get(field) if isinstance(item, dict) else getattr(item, field)
        )
        for field in QUOTATION_ITEM_FIELDS
    }


def _quotation_changed_fields(quotation: Quotation, data: dict) -> list[str]:
    """Return only fields whose persisted business values will change."""
    fields = [
        field
        for field in QUOTATION_UPDATE_FIELDS
        if field in data and getattr(quotation, field) != data[field]
    ]
    if "items" in data:
        current_items = [
            _item_audit_snapshot(item)
            for item in quotation.items.all()
        ]
        incoming_items = [
            _item_audit_snapshot(item)
            for item in data["items"]
        ]
        if current_items != incoming_items:
            fields.append("items")
    return fields


def _quotation_change_details(quotation: Quotation, data: dict) -> dict:
    """Return JSON-style old/new details for changed quotation fields."""
    changes = {}
    for field in QUOTATION_UPDATE_FIELDS:
        if field not in data:
            continue
        current = getattr(quotation, field)
        incoming = data[field]
        if current != incoming:
            changes[field] = {
                "old": _audit_json_value(current),
                "new": _audit_json_value(incoming),
            }

    if "items" in data:
        current_items = [
            _item_audit_snapshot(item)
            for item in quotation.items.all()
        ]
        incoming_items = [
            _item_audit_snapshot(item)
            for item in data["items"]
        ]
        if current_items != incoming_items:
            changes["items"] = {
                "old": [
                    _item_audit_detail(item)
                    for item in quotation.items.all()
                ],
                "new": [
                    _item_audit_detail(item)
                    for item in data["items"]
                ],
            }
    return changes


class QuotationListCreateView(APIView):
    permission_classes = [DeskAccess]

    def get(self, request):
        query_serializer = QuotationListQuerySerializer(
            data=request.query_params
        )
        if not query_serializer.is_valid():
            pagination_errors = {"page", "page_size"} & set(
                query_serializer.errors
            )
            if pagination_errors:
                return Response(
                    {"detail": "invalid pagination"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            return Response(
                query_serializer.errors,
                status=status.HTTP_400_BAD_REQUEST,
            )
        filters = query_serializer.validated_data
        page = filters["page"]
        page_size = int(filters["page_size"])
        queryset = filter_accessible_quotations(
            request.user,
            Quotation.objects.all(),
        )
        product_lines = quotation_product_line_facets(queryset, filters)
        salespeople = quotation_salesperson_facets(queryset, filters)
        currencies = quotation_currency_facets(queryset)
        queryset = filter_quotation_list(queryset, filters)
        total = queryset.count()
        page_start = (page - 1) * page_size
        items = list(
            annotate_release(
                annotate_quotation_list(queryset), request.user
            ).order_by(
                "-created_at",
                "-id",
            )[page_start : page_start + page_size]
        )
        attach_quotation_document_summaries(items)
        total_pages = (total + page_size - 1) // page_size
        return Response(
            {
                "items": QuotationListSerializer(items, many=True).data,
                "total": total,
                "page": page,
                "page_size": page_size,
                "total_pages": total_pages,
                "facets": {
                    "product_lines": product_lines,
                    "salespeople": list(dict.fromkeys(
                        option["name"] for option in salespeople
                    )),
                    "salesperson_options": salespeople,
                    "currencies": currencies,
                },
            }
        )

    def post(self, request):
        contact = quotation_saver_contact(request.user)
        payload = request.data.copy()
        payload.update(contact)
        payload.pop("created_by_email", None)
        ser = QuotationCreateSerializer(data=payload)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data
        copy_from_id = str(data.pop("copy_from_id", "") or "")
        will_generate = data.pop("will_generate", False)
        defer_approval = data.pop("defer_approval", False)
        if will_generate:
            require_writer(request.user)
        copy_source = None
        if copy_from_id:
            copy_source = (
                filter_accessible_quotations(
                    request.user,
                    Quotation.objects.all(),
                )
                .filter(
                    pk=copy_from_id,
                    source_type=QuotationSourceType.MANUAL,
                )
                .first()
            )
            if copy_source is None:
                return Response(
                    {"copy_from_id": "Quotation cannot be copied."},
                    status=status.HTTP_409_CONFLICT,
                )
            data.update(quotation_seller_details(
                copy_source, data, request.user,
            ))
        data["created_by_email"] = contact["issuer_contact_email"]
        data["issuer_contact_user_id"] = request.user.pk
        numbering_mode = data.pop("numbering_mode", "custom")
        draft_quote_no = data.pop("draft_quote_no", None)
        if draft_quote_no is None:
            draft_quote_no = data.pop("quote_no", "")
        else:
            data.pop("quote_no", None)
        data["quote_no"] = None
        data["numbering_mode"] = numbering_mode
        items = data.pop("items", [])
        for attempt in range(3):
            try:
                with transaction.atomic():
                    if copy_source:
                        require_editable(
                            Quotation.objects.select_for_update().get(
                                pk=copy_source.pk
                            )
                        )
                    if numbering_mode == "auto":
                        draft_quote_no = get_next_auto_draft_quote_number(
                            data["product_line"],
                            data["quote_date"],
                        )
                    data["draft_quote_no"] = draft_quote_no or ""
                    quotation = build_quotation(data=data, items_data=items)
                    remember_description_prices(
                        request.user, items, quotation.currency,
                    )
                    if will_generate:
                        formalize_quotation(
                            quotation, saver=request.user,
                            operator_email=user_display_email(request.user),
                            notes="Submitted quotation",
                            defer_approval=defer_approval,
                        )
                break
            except IntegrityError:
                if attempt == 2:
                    return Response(
                        {"detail": "could not allocate a quotation draft"},
                        status=status.HTTP_409_CONFLICT,
                    )
            except ValueError as exc:
                return Response({"detail": str(exc)}, status=400)
        quotation = Quotation.objects.prefetch_related(
            "items", "documents__replicas", "versions"
        ).get(pk=quotation.pk)
        try:
            if copy_source:
                record_audit_event(
                    request=request,
                    module="quotation",
                    action="copy",
                    result=AuditEvent.RESULT_SUCCEEDED,
                    target_type="quotation",
                    target_id=quotation.id,
                    target_label=quotation_audit_label(quotation),
                    event_name="quotation.copied",
                    metadata={"copy_from_id": copy_source.id},
                )
            else:
                record_audit_event(
                    request=request,
                    module="quotation",
                    action="create",
                    result=AuditEvent.RESULT_SUCCEEDED,
                    target_type="quotation",
                    target_id=quotation.id,
                    target_label=quotation_audit_label(quotation),
                )
        except DatabaseError:
            logger.exception(
                "quotation_creation_audit_failed",
                extra={"quotation_id": str(quotation.id)},
            )
        response = Response(
            QuotationSerializer(quotation).data,
            status=status.HTTP_201_CREATED,
        )
        response._quotation_audit_handled = True
        return response


class QuotationFormContextView(APIView):
    """Return paginated parsed quotation history used by the create form."""

    permission_classes = [DeskAccess]

    def get(self, request):
        query_serializer = QuotationFormContextQuerySerializer(
            data=request.query_params,
        )
        query_serializer.is_valid(raise_exception=True)
        page = query_serializer.validated_data["page"]
        page_size = int(query_serializer.validated_data["page_size"])
        accessible_quotations = filter_accessible_quotations(
            request.user,
            Quotation.objects.all(),
        )
        queryset = accessible_quotations.filter(
            source_type=QuotationSourceType.DOCUMENT_IMPORT,
        ).order_by(
            "-created_at",
            "-id",
        )
        total = queryset.count()
        page_start = (page - 1) * page_size
        page_queryset = queryset[page_start : page_start + page_size]
        items = QuotationFormContextSerializer(
            page_queryset,
            many=True,
        ).data
        line_item_history = QuotationLineItemHistorySerializer(
            build_line_item_description_history(page_queryset),
            many=True,
        ).data
        quote_numbers = []
        number_rows = accessible_quotations.filter(
            Q(
                ~Q(status=QuoteStatus.DRAFT),
                quote_no__isnull=False,
            )
            | Q(
                status=QuoteStatus.DRAFT,
                numbering_mode="auto",
                draft_quote_no__gt="",
            )
        ).values_list(
            "status",
            "quote_no",
            "draft_quote_no",
        )
        for status_value, quote_no, draft_quote_no in number_rows:
            if status_value == QuoteStatus.DRAFT:
                if draft_quote_no:
                    quote_numbers.append(draft_quote_no)
            elif quote_no:
                quote_numbers.append(quote_no)
        return Response(
            {
                "items": items,
                "line_item_history": line_item_history,
                "quote_numbers": quote_numbers,
                "page": page,
                "page_size": page_size,
                "total": total,
                "has_more": page_start + page_size < total,
            }
        )


class QuotationDetailView(APIView):
    permission_classes = [DeskAccess]

    def get_object(self, quotation_id: str) -> Quotation | None:
        return (
            Quotation.objects.prefetch_related(
                "items",
                "documents__replicas",
                "versions",
            )
            .filter(pk=quotation_id)
            .first()
        )

    def get_detail_object(self, quotation_id: str) -> Quotation | None:
        version_queryset = QuotationVersion.objects.only(
            "id",
            "quotation_id",
            "version_no",
            "status",
            "approval_status",
            "notes",
            "operator_email",
            "created_at",
        ).annotate(
            snapshot_currency=Coalesce(
                KeyTextTransform("currency", "snapshot_json"),
                KeyTextTransform("currency_code", "snapshot_json"),
                Value("", output_field=CharField()),
                output_field=CharField(),
            ),
            snapshot_grand_total=Coalesce(
                KeyTextTransform("grand_total", "snapshot_json"),
                KeyTextTransform("grandTotal", "snapshot_json"),
                Value("0", output_field=CharField()),
                output_field=CharField(),
            ),
        )
        replica_queryset = DocumentReplica.objects.filter(
            sync_status=ReplicaSyncStatus.SYNCED,
            revoked_at__isnull=True,
        ).exclude(
            remote_file_token="",
        ).only(
            "id",
            "asset_id",
            "remote_file_token",
            "remote_url",
            "folder_token",
            "version",
            "sync_status",
            "last_synced_at",
            "revoked_at",
            "created_at",
            "updated_at",
        )
        document_queryset = DocumentAsset.objects.only(
            "id",
            "quotation_id",
            "quotation_version_id",
            "doc_type",
            "file_name",
            "source",
            "feishu_file_token",
            "feishu_url",
            "feishu_folder_token",
            "created_at",
        ).prefetch_related(
            Prefetch("replicas", queryset=replica_queryset),
        )
        return (
            Quotation.objects.prefetch_related(
                "items",
                Prefetch("documents", queryset=document_queryset),
                Prefetch("versions", queryset=version_queryset),
            )
            .filter(pk=quotation_id)
            .first()
        )

    def get(self, request, quotation_id: str):
        quotation = self.get_detail_object(quotation_id)
        if not quotation:
            return Response({"detail": "quotation not found"}, status=404)
        denied = _ensure_access(request.user, quotation)
        if denied:
            return denied
        set_request_audit_target(
            request,
            target_label=quotation_audit_label(quotation),
        )
        _attach_current_archive(quotation)
        data = QuotationDetailSerializer(quotation).data
        if request.query_params.get("preview") == "pdf":
            data["preview_pdf_id"] = current_preview_pdf_id(
                quotation, request.user,
            )
        return Response(data)

    def post(self, request, quotation_id: str):
        quotation = (
            Quotation.objects.prefetch_related("items")
            .filter(pk=quotation_id)
            .first()
        )
        if not quotation:
            return Response({"detail": "quotation not found"}, status=404)
        denied = _ensure_access(request.user, quotation)
        if denied:
            return denied
        if quotation.source_type == QuotationSourceType.DOCUMENT_IMPORT:
            return Response(
                {"detail": "document-imported quotations cannot be copied"},
                status=status.HTTP_409_CONFLICT,
            )
        set_request_audit_target(
            request,
            target_label=quotation_audit_label(quotation),
        )
        for attempt in range(3):
            try:
                with transaction.atomic():
                    locked = (
                        Quotation.objects.select_for_update()
                        .prefetch_related("items")
                        .get(pk=quotation_id)
                    )
                    require_editable(locked)
                    copied = copy_quotation(
                        locked,
                        saver=request.user,
                    )
                break
            except IntegrityError:
                if attempt == 2:
                    return Response(
                        {"detail": "could not create quotation draft"},
                        status=status.HTTP_409_CONFLICT,
                    )
        copied = self.get_object(copied.pk)
        set_request_audit_target(
            request,
            target_id=copied.pk,
            target_label=quotation_audit_label(copied),
        )
        return Response(QuotationSerializer(copied).data, status=201)


    def put(self, request, quotation_id: str):
        quotation = self.get_object(quotation_id)
        if not quotation:
            return Response({"detail": "quotation not found"}, status=404)
        denied = _ensure_access(request.user, quotation)
        if denied:
            return denied
        if quotation.source_type == QuotationSourceType.DOCUMENT_IMPORT:
            return Response(
                {"detail": "document-imported quotations are read-only"},
                status=409,
            )
        set_request_audit_target(
            request,
            target_label=quotation_audit_label(quotation),
        )
        payload = request.data.copy()
        for field in ("issuer_contact_name", "issuer_contact_email"):
            payload.pop(field, None)
        ser = QuotationUpdateSerializer(
            data=payload,
            context={"quotation": quotation},
        )
        ser.is_valid(raise_exception=True)
        data = ser.validated_data
        defer_approval = data.pop("defer_approval", False)
        previous = quotation
        for attempt in range(3):
            try:
                quotation, _version, _content_changed = update_quotation(
                    quotation_id,
                    data,
                    operator_email=user_display_email(request.user),
                    notes=data.get("notes") or "Updated quotation",
                    saver=request.user,
                    defer_approval=defer_approval,
                )
                break
            except IntegrityError:
                if attempt == 2:
                    return Response(
                        {"detail": "could not allocate a quotation revision"},
                        status=status.HTTP_409_CONFLICT,
                    )
            except FormalQuotationNumberError as exc:
                return Response(
                    {"detail": str(exc)},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            except QuotationNotFoundError:
                return Response(
                    {"detail": "quotation not found"},
                    status=status.HTTP_404_NOT_FOUND,
                )
        quotation = self.get_object(quotation_id)
        recorded = {
            **data,
            "issuer_contact_name": quotation.issuer_contact_name,
            "issuer_contact_email": quotation.issuer_contact_email,
            "issuer_contact_title": quotation.issuer_contact_title,
            "issuer_signature": quotation.issuer_signature,
        }
        changed_fields = _quotation_changed_fields(previous, recorded)
        change_details = _quotation_change_details(previous, recorded)
        set_request_audit_target(
            request,
            target_label=quotation_audit_label(quotation),
        )
        set_request_audit_changed_fields(request, changed_fields)
        set_request_audit_change_details(request, change_details)
        _attach_current_archive(quotation)
        return Response(QuotationSerializer(quotation).data)

    def delete(self, request, quotation_id: str):
        quotation = self.get_object(quotation_id)
        if not quotation:
            return Response({"detail": "quotation not found"}, status=404)
        denied = _ensure_access(request.user, quotation)
        if denied:
            return denied
        if quotation.source_type == QuotationSourceType.DOCUMENT_IMPORT:
            return Response(
                {"detail": "document-imported quotations cannot be deleted"},
                status=409,
            )
        set_request_audit_target(
            request,
            target_label=quotation_audit_label(quotation),
        )
        try:
            with transaction.atomic():
                locked = Quotation.objects.select_for_update().filter(pk=quotation_id).first()
                if not locked:
                    return Response({"detail": "quotation not found"}, status=404)
                require_editable(locked)
                if (
                    request.query_params.get("deletes_feishu_files") == "false"
                    and quotation_delete_has_remote_effect(locked.pk)
                ):
                    return Response({
                        "detail": "Feishu deletion impact changed. Reopen the confirmation.",
                    }, status=409)
                locked.delete()
        except ProtectedError:
            return Response(
                {"detail": "quotation has active export jobs"},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)


class QuotationVersionDetailView(APIView):
    permission_classes = [DeskAccess]

    def get(self, request, quotation_id: str, version_id: str):
        quotation = Quotation.objects.filter(pk=quotation_id).first()
        if not quotation:
            return Response({"detail": "quotation not found"}, status=404)
        denied = _ensure_access(request.user, quotation)
        if denied:
            return denied
        version = QuotationVersion.objects.filter(
            pk=version_id,
            quotation_id=quotation_id,
        ).first()
        if not version:
            return Response({"detail": "version not found"}, status=404)
        key = (quotation.pk, version.version_no)
        version.feishu_archive = quotation_archive_summaries([key]).get(key)
        version.feishu_pdf_document_id = version.document_assets.filter(
            quotation=quotation,
            doc_type=DocumentType.PDF,
            source="feishu_upload",
            lifecycle_state=DocumentLifecycleState.ACTIVE,
        ).exclude(
            Q(feishu_file_token__isnull=True) | Q(feishu_file_token=""),
        ).order_by("-created_at", "-id").values_list("id", flat=True).first() if (
            version.approval_status in RELEASED
            and quotation.status not in {QuoteStatus.DRAFT, QuoteStatus.CANCELLED}
        ) else None
        return Response(QuotationVersionSerializer(version).data)


class QuotationArchiveCheckView(APIView):
    permission_classes = [DeskAccess]

    def get(self, request, quotation_id):
        quotation = Quotation.objects.filter(pk=quotation_id).first()
        if quotation is None:
            return Response({"detail": "quotation not found"}, status=404)
        denied = _ensure_access(request.user, quotation)
        if denied:
            return denied
        return Response({
            "deletes_feishu_files": quotation_delete_has_remote_effect(quotation.pk),
        })

    def post(self, request, quotation_id):
        quotation = Quotation.objects.filter(pk=quotation_id).first()
        if quotation is None:
            return Response({"detail": "quotation not found"}, status=404)
        denied = _ensure_access(request.user, quotation)
        if denied:
            return denied
        version_no = quotation.version_current
        requested = request.query_params.get("version")
        if requested is not None:
            if not requested.isascii() or not requested.isdecimal() or len(requested) > 9:
                return Response({"detail": "Invalid quotation version"}, status=400)
            version_no = int(requested)
        version = quotation.versions.filter(version_no=version_no).first()
        if requested is not None and version is None:
            return Response({"detail": "version not found"}, status=404)
        require_release(quotation, version)
        job = quotation_archive_jobs([(quotation.pk, version_no)]).first()
        result = {
            "job_id": job.pk if job else None,
            "version_no": version_no,
            "remote_status": None,
        }
        if job and job.status == ExportJobStatus.COMPLETED:
            replica = quotation_archive_receipts([job.pk]).select_related(
                "connection",
            ).first()
            result["remote_status"] = (
                check_archive(
                    "quote",
                    quote_archive_receipt_id(job.pk, replica),
                    replica.connection,
                    replica.remote_file_token,
                )
                if replica else "unknown"
            )
        return Response(result)


class QuotationGenerateView(APIView):
    permission_classes = [DeskAccess]

    def post(self, request, quotation_id: str):
        quotation = (
            Quotation.objects.prefetch_related(
                "items",
                "documents__replicas",
                "versions",
            )
            .filter(pk=quotation_id)
            .first()
        )
        if not quotation:
            return Response({"detail": "quotation not found"}, status=404)
        denied = _ensure_access(request.user, quotation)
        if denied:
            return denied
        set_request_audit_target(
            request,
            target_label=quotation_audit_label(quotation),
        )
        if quotation.source_type == QuotationSourceType.DOCUMENT_IMPORT:
            return Response(
                {"detail": "document-imported quotations are read-only"},
                status=status.HTTP_409_CONFLICT,
            )
        changed_fields = (
            ["status"]
            if quotation.status != QuoteStatus.GENERATED
            else []
        )
        if quotation.status == QuoteStatus.DRAFT or not quotation.quote_no:
            changed_fields.insert(0, "quote_no")
        ser = QuotationGenerateSerializer(data=request.data or {})
        ser.is_valid(raise_exception=True)
        try:
            for attempt in range(5):
                try:
                    result = formalize_quotation(
                        quotation,
                        operator_email=user_display_email(request.user),
                        saver=request.user,
                        notes=ser.validated_data.get("notes")
                        or "Generated quotation",
                        numbering_mode=ser.validated_data.get(
                            "numbering_mode"
                        ),
                        draft_quote_no=ser.validated_data.get(
                            "draft_quote_no"
                        ),
                        defer_approval=ser.validated_data.get("defer_approval", False),
                    )
                    break
                except IntegrityError:
                    if attempt == 4:
                        raise
        except IntegrityError:
            return Response({"detail": "quote_no already exists"}, status=409)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=400)
        quotation = Quotation.objects.prefetch_related(
            "items", "documents__replicas", "versions"
        ).get(pk=quotation_id)
        set_request_audit_target(
            request,
            target_label=quotation_audit_label(quotation),
        )
        set_request_audit_changed_fields(request, changed_fields)
        _attach_current_archive(quotation)
        response = Response(QuotationSerializer(quotation).data)
        if not result.approval_submitted:
            response._quotation_audit_handled = True
        return response
