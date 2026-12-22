"""Private exact entered prices keyed by stable description candidates."""
import re
from hashlib import sha256

from quotation.models import ItemType, QuoteDescriptionPrice
from quotation.services.line_item_text import strip_description_label

_VM_SUFFIX = re.compile(
    r"\s+VM Quantity:\s*(?:[<>]=?\s*)?\d+(?:\s*[-–]\s*\d+)?"
    r"\.\s*Cost:\s*(?:[\d,]+(?:\.\d+)?|Contact Sales)\.?\s*$",
    re.IGNORECASE,
)


def _normalized(value):
    return str(value or "").strip().lower()


def candidate_key(item):
    """Resolve a catalog ID or the full history selection, including tiers."""
    def get(field, default=""):
        return item.get(field, default) if isinstance(item, dict) else getattr(
            item, field, default,
        )
    explicit = get("price_candidate_key")
    item_id = str(get("item_id") or "")
    text = _normalized(
        strip_description_label(get("description") or get("name")),
    )
    if item_id:
        return "catalog:" + item_id
    if (explicit or "").startswith("history:"):
        full = _normalized(explicit[8:])
        if full and _normalized(_VM_SUFFIX.sub("", full)) == text:
            return "history:" + full
    return "history:" + text if text else ""


def _category(item_type):
    return "Software" if item_type == ItemType.SOFTWARE else "Others"


def remember_description_prices(user, items, currency, previous=()):
    """Update private prices only inside a successful explicit quote save."""
    if user is None:
        return
    prior = {
        (row.line_no, _category(row.type), row.currency, candidate_key(row)):
            (row.input_decimals or {}).get("list_price", str(row.list_price))
        for row in previous
    }
    updates = {}
    for item in sorted(items, key=lambda row: row["line_no"]):
        if not item.get("remember_list_price"):
            continue
        key = candidate_key(item)
        raw = item.get("input_decimals", {}).get("list_price")
        if not key or raw is None or item["list_price"] <= 0:
            continue
        category = _category(item["type"])
        effective_currency = item.get("currency") or currency
        if prior.get((
            item["line_no"], category, effective_currency, key,
        )) == raw:
            continue
        text = (strip_description_label(
            item.get("description") or item.get("name") or "",
        ) or "").strip()
        if key.startswith("history:"):
            full = key[8:]
            suffix = full[len(_VM_SUFFIX.sub("", full)):]
            if suffix:
                text = _VM_SUFFIX.sub("", text) + suffix
        updates[(category, effective_currency, key)] = (raw, text)

    # Stable lock order and last line wins when the same candidate was edited
    # more than once in a single successful save.
    for (category, effective_currency, key), (raw, text) in sorted(
        updates.items(),
    ):
        QuoteDescriptionPrice.objects.update_or_create(
            user=user,
            category=category,
            currency=effective_currency,
            candidate_digest=sha256(key.encode("utf-8")).hexdigest(),
            defaults={
                "candidate_key": key, "candidate_label": text,
                "entered_price": raw,
            },
        )
