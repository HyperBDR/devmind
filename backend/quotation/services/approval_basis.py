"""Freeze the pricing basis used for authorization and Feishu display."""

from decimal import Decimal, InvalidOperation, ROUND_CEILING

from django.utils.translation import get_language

from quotation.models import ApprovalTrigger, UserQuotationCatalog

EN_LABELS = {
    "always": "All quotes under this policy require approval.",
    "default": "No approval policy is assigned. Approval is required.",
    "permission": "This user needs approval to issue a quote.",
    "currency": "The currency is outside the policy or varies by line item.",
    "invalid_data": "The quote contains invalid pricing data.",
    "amount": "The quote total exceeds the approval limit.",
    "discount": "The discount exceeds the permitted limit.",
}

LABELS = {
    "always": "按授权规则，每笔报价均须审批",
    "default": "未配置免审批授权，按默认规则审批",
    "permission": "当前账号没有免审批权限",
    "currency": "报价币种未获授权或明细币种不一致",
    "invalid_data": "报价数据异常，需人工核实",
    "amount": "报价金额超过授权上限",
    "discount": "折扣超过授权上限",
}


def _number(value):
    """Reject invalid inputs instead of interpreting them as zero."""
    number = Decimal(str(value))
    if not number.is_finite() or number < 0:
        raise ValueError
    return number


def _discount(products, currency, item):
    """Use the higher of entered and catalog-relative discounts."""
    entered = _number(item["discount_percent"])
    product = products.get(str(item.get("item_id")), {})
    price = (product.get("prices") or {}).get(currency)
    if not price and product.get("currency", "USD") == currency:
        price = product.get("listPrice")
    if not price or not _number(price):
        return entered
    net = _number(item["list_price"]) * (100 - entered)
    return max(entered, 100 - net / _number(price))


def _matched(plan, quote, maximum, issues):
    """Apply combined thresholds before recording any breached limits."""
    if plan["unrestricted"]:
        return {}
    limits = plan["limits"]
    cap = plan["discount"]
    if not limits and cap is None:
        return {"always": None}
    matches = dict.fromkeys(issues)
    limit = limits.get(quote.currency)
    if limits and limit is None:
        matches["currency"] = None
    try:
        if limit is not None and _number(quote.grand_total) > _number(limit):
            matches["amount"] = str(limit)
        if cap is not None and maximum > _number(cap):
            matches["discount"] = str(cap)
    except (InvalidOperation, ValueError, TypeError):
        matches["invalid_data"] = None
    if (
        plan["trigger_mode"] == ApprovalTrigger.ALL
        and limits
        and cap is not None
        and not {"currency", "invalid_data"}.intersection(matches)
        and not {"amount", "discount"}.issubset(matches)
    ):
        return {}
    return matches


def evaluate_basis(actor, quote, items, plans, *, permitted=True):
    """Read the catalog once and persist only decision evidence."""
    catalog = UserQuotationCatalog.objects.filter(user=actor).first()
    products = {
        str(p["id"]): p
        for p in (catalog.products + catalog.services if catalog else [])
        if p.get("id") is not None
    }
    maximum = Decimal(0)
    issues = set()
    for item in items:
        if item.get("currency", quote.currency) != quote.currency:
            issues.add("currency")
            continue
        try:
            maximum = max(maximum, _discount(products, quote.currency, item))
        except (InvalidOperation, ValueError, TypeError, KeyError):
            issues.add("invalid_data")

    reasons = set()
    thresholds = {}
    if not permitted:
        reasons.add("permission")
    elif not plans:
        reasons.add("default")
    else:
        for plan in plans:
            matched = _matched(plan, quote, maximum, issues)
            reasons.update(matched)
            for key, value in matched.items():
                if value is not None:
                    thresholds.setdefault(key, []).append(value)
    # Keep full precision for decisions, round only for numeric form widgets.
    display = maximum.quantize(Decimal("0.000001"), rounding=ROUND_CEILING)
    return {
        "language": "zh" if (get_language() or "").startswith("zh") else "en",
        "reasons": sorted(reasons),
        "max_discount": format(display.normalize(), "f"),
        "matched_limits": thresholds,
    }


def describe_basis(basis, currency, total):
    """Render only triggered limits; never query live rules on retry."""
    english = basis.get("language") == "en"
    labels = EN_LABELS if english else LABELS
    fallback = "Manual review required." if english else "需人工审批"
    lines = []
    for reason in basis["reasons"]:
        limits = basis.get("matched_limits", {}).get(reason, [])
        if not limits:
            lines.append(labels.get(reason, fallback))
            continue
        for cap in sorted(set(map(Decimal, limits))):
            if english and reason == "amount":
                lines.append(
                    f"The quote total of {currency} {Decimal(str(total)):,.2f} "
                    f"exceeds the {currency} {cap:,.2f} approval limit."
                )
            elif english and reason == "discount":
                lines.append(
                    f"The highest effective discount ({basis['max_discount']}%) "
                    f"exceeds the {cap.normalize():f}% limit."
                )
            elif reason == "amount":
                lines.append(
                    f"报价金额 {currency} {Decimal(str(total)):,.2f}"
                    f" 超过授权上限 {currency} {cap:,.2f}"
                )
            elif reason == "discount":
                lines.append(
                    f"最高核定折扣 {basis['max_discount']}%"
                    f" 超过授权上限 {cap.normalize():f}%"
                )
    return (" " if english else "；").join(lines)
