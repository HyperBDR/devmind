"""Salesperson presentation and filtering, independent of access control."""

import re
from collections import Counter
from uuid import UUID

from django.contrib.auth import get_user_model
from django.db.models import (
    BigIntegerField, Count, F, Min, OuterRef, Q, Subquery,
)
from django.db.models.functions import Coalesce, Lower, Trim

from quotation.models import Quotation

ENGLISH_NAME = re.compile(r"[A-Za-z][A-Za-z.'’\s-]*")
LETTERS = re.compile(r"[A-Za-z]+")
SEPARATORS = re.compile(r"[.\s]+")
FACET_LIMIT = 100


def format_salesperson_name(value: str) -> str:
    """Format English display names; leave other writing systems intact."""
    name = (value or "").strip()
    if not ENGLISH_NAME.fullmatch(name):
        return name
    normalized = " ".join(name.replace(".", " ").split())
    return LETTERS.sub(lambda match: match[0].capitalize(), normalized)


def account_salesperson_name(user) -> str:
    """Resolve the display name from the authenticated account."""
    profile = getattr(user, "profile", None)
    names = (
        getattr(profile, "display_name", ""),
        getattr(profile, "nickname", ""),
        user.get_full_name(),
        user.get_username(),
        user.email,
    )
    name = next((value for value in names if value and value.strip()), "")
    field = Quotation._meta.get_field("issuer_contact_name")
    return format_salesperson_name(name)[:field.max_length]


def _with_identity(queryset):
    """Prefer the saved user; use only unambiguous historical email."""
    candidates = (
        get_user_model().objects.order_by()
        .annotate(contact_key=Lower(Trim("email")))
        .filter(contact_key=OuterRef("_sales_email"), email__contains="@")
        .values("contact_key")
        .annotate(matched_count=Count("pk"), matched_id=Min("pk"))
        .filter(matched_count=1)
        .values("matched_id")[:1]
    )
    return (
        queryset.annotate(_sales_email=Lower(Trim("issuer_contact_email")))
        .annotate(_sales_account=Coalesce(
            F("issuer_contact_user_id"), Subquery(candidates),
            output_field=BigIntegerField(),
        ))
    )


def filter_salesperson(queryset, value):
    """Filter an already authorized queryset; accept legacy name links."""
    scope = _with_identity(queryset)
    if value.startswith("account:"):
        try:
            account_id = int(value.removeprefix("account:"))
        except ValueError:
            return queryset.none()
        if not 0 < account_id < 2**63:
            return queryset.none()
        return scope.filter(_sales_account=account_id)
    if value.startswith("legacy:"):
        try:
            pk = str(UUID(value.removeprefix("legacy:")))
        except ValueError:
            return queryset.none()
        # A legacy filter can only be resolved from a visible row.
        representative = scope.filter(pk=pk).values(
            "issuer_contact_name", "_sales_email", "_sales_account",
        ).first()
        if not representative:
            return queryset.none()
        if representative["_sales_account"]:
            return scope.filter(
                _sales_account=representative["_sales_account"],
            )
        return scope.filter(
            _sales_account__isnull=True,
            issuer_contact_name=representative["issuer_contact_name"],
            _sales_email=representative["_sales_email"],
        )
    words = [word for word in SEPARATORS.split(value.strip()) if word]
    if not words:
        return queryset.none()
    pattern = r"^[.\s]*" + r"[.\s]+".join(map(re.escape, words)) + r"[.\s]*$"
    aliases = scope.filter(issuer_contact_name__iregex=pattern)
    accounts = (
        aliases.exclude(_sales_account__isnull=True)
        .order_by().values("_sales_account").distinct()
    )
    return scope.filter(
        Q(issuer_contact_name__iregex=pattern)
        | Q(_sales_account__in=Subquery(accounts))
    )


def salesperson_options(queryset) -> list[dict[str, str]]:
    """Group authorized rows by real accounts before limiting facets."""
    scope = _with_identity(queryset)
    account_rows = dict(
        scope.exclude(_sales_account__isnull=True)
        .order_by().values("_sales_account")
        .annotate(recorded_name=Min("issuer_contact_name"))
        .values_list("_sales_account", "recorded_name")
    )
    accounts = get_user_model().objects.select_related("profile").in_bulk(
        account_rows,
    )
    options = []
    for account_id, history_name in account_rows.items():
        user = accounts.get(account_id)
        label = (
            account_salesperson_name(user) if user
            else format_salesperson_name(history_name)
        )
        username = user.get_username() if user else ""
        suffix = username if username and "@" not in username else (
            f"#{account_id}"
        )
        if label:
            options.append((f"account:{account_id}", label, suffix))

    legacy = (
        scope.filter(_sales_account__isnull=True)
        .exclude(issuer_contact_name="")
        .order_by().values("issuer_contact_name", "_sales_email")
        .annotate(representative=Min("pk"))
    )
    for row in legacy:
        label = format_salesperson_name(row["issuer_contact_name"])
        if label:
            pk = row["representative"]
            options.append((f"legacy:{pk}", label, f"#{pk[-8:]}"))

    duplicates = Counter(label.casefold() for _, label, _ in options)
    rows = [
        {
            "value": value,
            "name": label,
            "label": (
                f"{label} ({suffix})" if duplicates[label.casefold()] > 1
                else label
            ),
        }
        for value, label, suffix in options
    ]
    return sorted(rows, key=lambda row: (
        row["label"].casefold(), row["value"],
    ))[:FACET_LIMIT]
