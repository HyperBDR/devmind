"""Formal-release checks shared by page, API, MCP and background jobs."""

from django.db.models import F, OuterRef, Q, Subquery
from rest_framework.exceptions import APIException, PermissionDenied

from quotation.models import (
    QuotationMembershipRole,
    QuotationSourceType,
    QuotationVersion,
)
from quotation.models import QuoteApprovalStatus as Approval
from quotation.models import (
    QuoteApproval,
    QuoteStatus,
)
from quotation.permissions import desk_role

RELEASED = {Approval.LEGACY, Approval.EXEMPT, Approval.APPROVED}
LOCKED = {Approval.QUEUED, Approval.SENDING, Approval.REVIEW, Approval.PENDING}
NON_FORMAL = {QuoteStatus.DRAFT, QuoteStatus.CANCELLED}


class ApprovalBlocked(APIException):
    status_code = 409
    default_detail = "This quotation revision has not been released."
    default_code = "quotation_approval_required"

    def __init__(self, code=None):
        super().__init__(
            {"code": code or self.default_code, "detail": self.default_detail}
        )


def require_writer(actor):
    """Use the authorization center's actual write roles for submissions."""
    if actor is None or desk_role(actor) not in {
        QuotationMembershipRole.ADMIN,
        QuotationMembershipRole.USER,
    }:
        raise PermissionDenied("Quotation write permission is required.")


def current_version(quote):
    versions = getattr(quote, "_prefetched_objects_cache", {}).get("versions")
    if versions is not None:
        return next(
            (v for v in versions if v.version_no == quote.version_current),
            None,
        )
    if quote.version_current:
        return quote.versions.filter(version_no=quote.version_current).first()
    return None


def approval_state(quote, version=None):
    """Only explicit grandfathering can release a versionless manual quote."""
    if quote.status == QuoteStatus.DRAFT:
        return "draft"
    if quote.source_type == QuotationSourceType.DOCUMENT_IMPORT:
        return Approval.LEGACY
    if version is not None:
        return version.approval_status
    if not quote.version_current and quote.legacy_release:
        return Approval.LEGACY
    return Approval.UNSUBMITTED


def require_release(quote, version=None):
    if version is None:
        version = current_version(quote)
    if (
        quote.status in NON_FORMAL
        or version is not None
        and (version.quotation_id != quote.pk or version.status in NON_FORMAL)
        or approval_state(quote, version) not in RELEASED
    ):
        raise ApprovalBlocked()


def require_editable(quote):
    if approval_state(quote, current_version(quote)) in LOCKED:
        raise ApprovalBlocked("quotation_approval_locked")


def require_legacy_upload(quote, version=None):
    """Managed revisions can only be archived from their pinned renderer."""
    version = version or current_version(quote)
    require_release(quote, version)
    if approval_state(quote, version) != Approval.LEGACY:
        raise ApprovalBlocked("approval_requires_rendered_document")


def annotate_release(queryset, actor):
    """Read current release in one database projection."""
    latest = QuoteApproval.objects.filter(
        version__quotation_id=OuterRef("pk"),
        version__version_no=OuterRef("version_current"),
    ).order_by("-round")
    eligible = Q(actor_id=actor.pk) & (
        Q(status=Approval.QUEUED, payload={})
        | (Q(status=Approval.PENDING, instance_code__isnull=False)
           & ~Q(instance_code=""))
    )
    return queryset.annotate(
        approval_tasks=Subquery(latest.values("progress__tasks")[:1]),
        approval_note=Subquery(latest.values("approval_note")[:1]),
        can_submit=Subquery(
            latest.annotate(allowed=Q(actor_id=actor.pk, status=Approval.UNSUBMITTED))
            .values("allowed")[:1]
        ),
        can_withdraw=Subquery(
            latest.annotate(eligible=eligible).values("eligible")[:1]
        ),
        current_release=Subquery(
            QuotationVersion.objects.filter(
                quotation_id=OuterRef("pk"),
                version_no=OuterRef("version_current"),
            ).values("approval_status")[:1]
        )
    )


def released_assets(queryset):
    """Apply release before serving metadata, cached bytes or search text."""
    current = (
        QuotationVersion.objects.filter(
            quotation_id=OuterRef("quotation_id"),
            version_no=OuterRef("quotation__version_current"),
        )
        .exclude(status__in=NON_FORMAL)
        .values("approval_status")[:1]
    )
    return queryset.alias(asset_quote_release=Subquery(current)).filter(
        Q(quotation__isnull=True, quotation_version__isnull=True)
        | Q(
            quotation__source_type=QuotationSourceType.DOCUMENT_IMPORT,
            quotation_version__isnull=True,
            export_job__isnull=True,
        )
        | (
            ~Q(quotation__status__in=NON_FORMAL)
            & (
                Q(quotation__source_type=QuotationSourceType.DOCUMENT_IMPORT)
                | (
                    Q(
                        quotation_version__isnull=False,
                        quotation_version__quotation_id=F("quotation_id"),
                        quotation_version__approval_status__in=RELEASED,
                    )
                    & ~Q(quotation_version__status__in=NON_FORMAL)
                )
                | Q(
                    quotation_version__isnull=True,
                    asset_quote_release__in=RELEASED,
                )
                | Q(
                    quotation_version__isnull=True,
                    quotation__version_current=0,
                    quotation__legacy_release=True,
                )
            )
        )
    )
