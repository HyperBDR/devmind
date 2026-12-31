from __future__ import annotations

from django.core.cache import cache
from django.db.models import (
    Case,
    CharField,
    Count,
    Exists,
    F,
    OuterRef,
    Q,
    QuerySet,
    Value,
    When,
)

from quotation.models import (
    DocumentAsset,
    DocumentLifecycleState,
    DocumentParseResult,
    DocumentParseStatus,
    DocumentReplica,
    DocumentType,
    ExportJob,
    ExportJobStatus,
    Quotation,
    QuotationSourceType,
    QuotationTemplate,
    QuotationTemplateStatus,
    QuotationVersion,
    QuoteStatus,
    ReplicaSyncStatus,
)
from quotation.services.approval_gate import RELEASED, released_assets
from quotation.services.archive_verification import (
    archive_check_key,
    quote_archive_receipt_id,
)


from quotation.services.salesperson_identity import (
    filter_salesperson,
    salesperson_options,
)


SEARCH_FIELDS = (
    "quote_no",
    "draft_quote_no",
    "source_quote_no",
    "project_name",
    "client_company",
    "contact_person",
)
PRODUCT_LINE_FACET_LIMIT = 100


def normalize_salesperson_name(value) -> str:
    """Normalize full sales names without partial or fuzzy matching."""
    return str(value or "").replace(".", " ").strip().casefold()


def filter_quotation_salesperson(queryset, name):
    """Filter authorized quotations independently of ownership."""
    return filter_salesperson(queryset, name)


def quotation_currency_facets(
    queryset: QuerySet[Quotation],
) -> list[str]:
    """Return all non-empty currencies from accessible quotations."""
    return list(
        queryset.exclude(currency="")
        .values_list("currency", flat=True)
        .order_by("currency")
        .distinct()
    )


def filter_quotation_list(
    queryset: QuerySet[Quotation],
    filters: dict,
) -> QuerySet[Quotation]:
    """Apply index-friendly quotation list filters."""
    salesperson = filters.get("salesperson")
    if salesperson:
        queryset = filter_quotation_salesperson(queryset, salesperson)

    search = filters.get("search", "")
    if search:
        search_query = Q()
        for field in SEARCH_FIELDS:
            search_query |= Q(**{f"{field}__icontains": search})
        queryset = queryset.filter(search_query)

    for field in ("status", "product_line", "source_type", "currency"):
        value = filters.get(field)
        if value:
            queryset = queryset.filter(**{field: value})

    product_line_name = filters.get("product_line_name")
    if product_line_name:
        queryset = queryset.filter(
            Q(product_line_name=product_line_name)
            | Q(
                product_line_name="",
                product_line=product_line_name,
            )
        )

    created_from = filters.get("created_from")
    if created_from:
        queryset = queryset.filter(quote_date__gte=created_from)

    created_to = filters.get("created_to")
    if created_to:
        queryset = queryset.filter(quote_date__lte=created_to)

    return queryset


def quotation_product_line_facets(
    queryset: QuerySet[Quotation],
    filters: dict,
) -> list[str]:
    """Return bounded business product lines from accessible matches."""
    facet_filters = {
        key: value
        for key, value in filters.items()
        if key != "product_line_name"
    }
    queryset = filter_quotation_list(queryset, facet_filters)
    product_line = Case(
        When(product_line_name="", then=F("product_line")),
        default=F("product_line_name"),
        output_field=CharField(),
    )
    return list(
        queryset.annotate(facet_product_line=product_line)
        .exclude(facet_product_line="")
        .values_list("facet_product_line", flat=True)
        .order_by("facet_product_line")
        .distinct()[:PRODUCT_LINE_FACET_LIMIT]
    )


def quotation_salesperson_facets(
    queryset: QuerySet[Quotation],
    filters: dict,
) -> list[dict[str, str]]:
    """Return salesperson options from accessible rows and other filters."""
    facet_filters = {
        key: value
        for key, value in filters.items()
        if key != "salesperson"
    }
    return salesperson_options(
        filter_quotation_list(queryset, facet_filters),
    )


def annotate_quotation_list(
    queryset: QuerySet[Quotation],
) -> QuerySet[Quotation]:
    """Add the item count without loading quotation line items."""
    return queryset.annotate(item_count=Count("items", distinct=True))


def quotation_archive_jobs(versions):
    """Select automatic jobs for explicit (quotation ID, version no) pairs."""
    selected = Q()
    for quotation_id, version_no in versions:
        selected |= Q(
            quotation_id=quotation_id,
            quotation_version__quotation_id=quotation_id,
            quotation_version__version_no=version_no,
        )
    jobs = ExportJob.objects.filter(
        automatic_archive=True, quotation_version__approval_status__in=RELEASED,
    )
    if not selected:
        return jobs.none()
    return jobs.filter(selected).annotate(
        archive_version_no=F("quotation_version__version_no"),
    ).order_by("-created_at", "-id")


def quotation_archive_receipts(job_ids):
    """Select active PDF receipts pinned to the requested version jobs."""
    return DocumentReplica.objects.filter(
        asset__export_job_id__in=job_ids,
        asset__doc_type=DocumentType.PDF,
        asset__lifecycle_state=DocumentLifecycleState.ACTIVE,
        asset__quotation_id=F("asset__export_job__quotation_id"),
        asset__quotation_version_id=F(
            "asset__export_job__quotation_version_id",
        ),
        sync_status=ReplicaSyncStatus.SYNCED,
        revoked_at__isnull=True,
    ).exclude(remote_file_token="").annotate(
        archive_job_id=F("asset__export_job_id"),
    ).order_by("-version", "-last_synced_at", "-created_at", "-id")


def current_preview_pdf_id(quote, user):
    """Return the saved PDF only for an accessible current revision."""
    from quotation.access import DocumentAction, get_accessible_document
    from quotation.services.export_renderer import _is_legacy_managed_template

    archive = quote.feishu_archive or {}
    document_id = archive.get("document_id")
    if (
        not document_id
        or archive["version_no"] != quote.version_current
        or quote.status in {QuoteStatus.DRAFT, QuoteStatus.CANCELLED}
    ):
        return None
    asset, denied = get_accessible_document(
        user, document_id, DocumentAction.DOWNLOAD,
    )
    if denied or not asset or asset.export_job_id != archive["job_id"]:
        return None

    # Match the default export template without creating or upgrading it.
    template = QuotationTemplate.objects.filter(
        status=QuotationTemplateStatus.ACTIVE,
    ).order_by("-version", "id").first()
    if not template or _is_legacy_managed_template(template):
        return None
    if not ExportJob.objects.filter(
        pk=archive["job_id"], template=template,
        template_version=template.version, automatic_archive=True,
        status=ExportJobStatus.COMPLETED,
    ).exists():
        return None
    return document_id


def quotation_archive_summaries(versions):
    """Read per-version jobs and verification without calling Feishu."""
    jobs = {}
    for job in quotation_archive_jobs(versions).only(
        "id", "quotation_id", "status", "error_code", "error_message",
    ):
        jobs.setdefault((job.quotation_id, job.archive_version_no), job)

    receipts = {}
    for replica in quotation_archive_receipts([
        job.pk for job in jobs.values()
        if job.status == ExportJobStatus.COMPLETED
    ]).only("id", "asset_id", "connection_id", "remote_file_token"):
        receipts.setdefault(replica.archive_job_id, replica)
    check_keys = {
        job_id: archive_check_key(
            "quote", quote_archive_receipt_id(job_id, replica),
        )
        for job_id, replica in receipts.items()
    }
    checks = cache.get_many(check_keys.values())
    return {
        version: {
            "job_id": job.pk,
            "version_no": job.archive_version_no,
            "status": job.status,
            "error_code": job.error_code,
            "error_message": job.error_message,
            "document_id": (
                receipts[job.pk].asset_id if job.pk in receipts else None
            ),
            "remote_status": (
                checks.get(check_keys[job.pk]) if job.pk in check_keys
                else "unknown" if job.status == ExportJobStatus.COMPLETED
                else None
            ),
        }
        for version, job in jobs.items()
    }


def attach_quotation_document_summaries(
    quotations: list[Quotation],
) -> None:
    """Attach document and automatic archive summaries in batches."""
    for quotation in quotations:
        quotation.latest_excel_document_id = None
        quotation.latest_pdf_document_id = None
        quotation.source_document_type = None
        quotation.source_document = None
        quotation.available_versions = []
    if not quotations:
        return

    quotation_ids = [quote.pk for quote in quotations]
    active_replica = DocumentReplica.objects.filter(
        asset_id=OuterRef("pk"),
        sync_status=ReplicaSyncStatus.SYNCED,
        revoked_at__isnull=True,
    ).exclude(remote_file_token="")
    linked_parse = DocumentParseResult.objects.filter(
        asset_id=OuterRef("pk"),
        quotation_id=OuterRef("quotation_id"),
        status__in=(
            DocumentParseStatus.CONFIRMED,
            DocumentParseStatus.REVIEW_REQUIRED,
        ),
    )
    documents = (
        released_assets(DocumentAsset.objects.filter(
            quotation_id__in=quotation_ids,
            doc_type__in=("excel", "pdf"),
        ))
        .annotate(
            has_active_replica=Exists(active_replica),
            has_confirmed_parse=Exists(linked_parse),
            document_version_no=F("quotation_version__version_no"),
        )
        .only(
            "id",
            "quotation_id",
            "doc_type",
            "file_name",
            "source",
            "feishu_file_token",
            "created_at",
        )
        .order_by("quotation_id", "-created_at", "-id")
    )
    quotations_by_id = {quote.pk: quote for quote in quotations}
    archives = quotation_archive_summaries(
        (quote.pk, quote.version_current) for quote in quotations
    )
    for quote in quotations:
        quote.feishu_archive = archives.get((quote.pk, quote.version_current))

    for document in documents:
        quotation = quotations_by_id[document.quotation_id]
        if (
            quotation.source_type == QuotationSourceType.DOCUMENT_IMPORT
            and quotation.source_document is None
            and document.source in {"feishu", "local"}
            and document.has_confirmed_parse
        ):
            quotation.source_document_type = document.doc_type
            quotation.source_document = {
                "id": document.pk,
                "doc_type": document.doc_type,
                "file_name": document.file_name,
            }
        if (
            quotation.source_type == QuotationSourceType.MANUAL
            and document.document_version_no != quotation.version_current
            and (
                document.document_version_no is not None
                or quotation.version_current > 1
            )
        ):
            continue
        field = f"latest_{document.doc_type}_document_id"
        if getattr(quotation, field) is not None:
            continue
        if document.has_active_replica or document.feishu_file_token:
            setattr(quotation, field, document.pk)

    imported_ids = [
        quotation.pk
        for quotation in quotations
        if quotation.source_type == QuotationSourceType.DOCUMENT_IMPORT
    ]
    versions = QuotationVersion.objects.filter(
        quotation_id__in=imported_ids,
    ).values(
        "quotation_id",
        "version_no",
        "status",
        "created_at",
    ).order_by("quotation_id", "-version_no")
    for version in versions:
        quotations_by_id[version["quotation_id"]].available_versions.append(
            {
                "version_no": version["version_no"],
                "status": version["status"],
                "created_at": version["created_at"],
            }
        )
    for quotation in quotations_by_id.values():
        if quotation.source_document and quotation.available_versions:
            quotation.source_document["version_no"] = min(
                version["version_no"]
                for version in quotation.available_versions
            )
