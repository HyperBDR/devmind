"""Map Feishu's current form to an allowlist of quote snapshot fields."""

import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal, localcontext
from difflib import SequenceMatcher
from hashlib import sha256
from zoneinfo import ZoneInfo

from django.conf import settings


class FormError(ValueError):
    """Stable diagnostics, without form values or credentials."""

    def __init__(self, code, field="", **extra):
        super().__init__(code)
        self.issue = {"code": code, "field": field, **extra}


@dataclass(frozen=True)
class Field:
    zh: str
    en: str
    source: str
    kind: str = "text"
    aliases: tuple = ()
    required: bool = False
    nullable: bool = False
    send: bool = True


FIELDS = {
    "quote_revision": Field(
        "报价单编号及版本", "Quotation number and revision", "quote_no"
    ),
    "validity_period": Field(
        "报价日期及有效期", "Quotation validity period", "quote_date",
        "date_range",
    ),
    "price_summary": Field(
        "原价、折扣及折后税前小计", "List prices, discounts and subtotal",
        "items", "multiline",
    ),
    "tax_summary": Field(
        "税费与扣减明细（税种、税率、加减、金额）", "Tax and deductions",
        "vat_amount", "multiline",
    ),
    "terms_notes": Field(
        "付款条件及补充说明", "Payment terms and notes",
        "payment_terms", "multiline",
    ),
    "quote_no": Field(
        "报价单编号",
        "Quotation number",
        "quote_no",
        aliases=("报价编号", "Quote No"),
        required=True,
    ),
    "revision": Field(
        "报价版本",
        "Quotation revision",
        "version_no",
        "number",
        ("版本号", "Quote version"),
        True,
    ),
    "quote_date": Field("报价日期", "Quotation date", "quote_date", "date"),
    "validity": Field(
        "有效期截止日",
        "Valid until",
        "expire_date",
        "date",
        ("有效期", "Expiry date"),
    ),
    "creator": Field(
        "创建人", "Created by", "created_by_email", nullable=True
    ),
    "submitter": Field(
        "审批提交人",
        "Approval submitter",
        "submitter_email",
        "person",
        ("提交人", "Requester"),
    ),
    "customer_name": Field(
        "客户名称",
        "Customer name",
        "client_company",
        aliases=("客户公司", "Client company"),
        required=True,
    ),
    "customer_contact": Field(
        "客户联系人", "Customer contact", "contact_person", nullable=True
    ),
    "customer_email": Field(
        "客户邮箱", "Customer email", "email", nullable=True
    ),
    "product_line": Field("产品线", "Product line", "product_line", "enum"),
    "currency": Field(
        "报价币种",
        "Quotation currency",
        "currency",
        "enum",
        ("币种", "Currency"),
        True,
    ),
    "original_total": Field(
        "原始标价总额", "Original list total", "", "money", send=False
    ),
    "software_subtotal": Field(
        "软件小计", "Software subtotal", "software_subtotal", "money"
    ),
    "other_subtotal": Field(
        "其他费用小计", "Other charges subtotal", "others_subtotal", "money"
    ),
    "subtotal": Field(
        "税前金额",
        "Subtotal before tax",
        "subtotal_before_vat",
        "money",
        ("不含税小计", "Subtotal (excl. VAT)"),
    ),
    "max_discount": Field(
        "最大录入折扣",
        "Maximum entered discount",
        "max_discount",
        "percent",
        ("最大单项折扣",),
    ),
    "tax_label": Field("税款名称", "Tax label", "tax_label"),
    "tax_rate": Field(
        "税率", "Tax rate", "vat_rate", "percent", ("VAT rate",)
    ),
    "tax_mode": Field(
        "计税方向",
        "Tax calculation mode",
        "tax_calculation_mode",
        "enum",
        ("税款计算方式",),
    ),
    "tax_amount": Field(
        "税额", "Tax amount", "vat_amount", "money", ("VAT amount",)
    ),
    "deduction_amount": Field(
        "扣减金额", "Deduction", "deduction_amount", "money"
    ),
    "grand_total": Field(
        "含税总金额",
        "Grand total including tax",
        "grand_total",
        "money",
        ("报价总金额", "含税总额", "Grand total"),
        True,
    ),
    "items": Field(
        "产品明细",
        "Quotation items",
        "items",
        "table",
        ("产品清单", "Line items"),
        True,
    ),
    "payment_terms": Field(
        "付款条件", "Payment terms", "payment_terms", nullable=True
    ),
    "special_terms": Field("特殊条款", "Special terms", "", send=False),
    "additional_notes": Field(
        "补充说明",
        "Additional notes",
        "remarks_disclaimer",
        "multiline",
        nullable=True,
    ),
    "preview_url": Field(
        "内部报价预览", "Internal quote preview", "preview_url"
    ),
    "approval_reasons": Field(
        "触发审批原因", "Approval reasons", "approval_reasons", "multiline"
    ),
}
ITEMS = {
    "product_name": Field(
        "产品名称",
        "Product name",
        "name",
        aliases=("Name", "名称"),
        required=True,
    ),
    "description": Field(
        "产品描述", "Description", "description", "multiline", nullable=True
    ),
    "quantity": Field("数量", "Quantity", "qty", "number", ("Qty",), True),
    "list_price": Field(
        "标价", "List price", "list_price", "money", required=True
    ),
    "discount_percent": Field(
        "单项折扣",
        "Discount percentage",
        "discount_percent",
        "percent",
        ("折扣比例", "Discount"),
        True,
    ),
    "net_price": Field(
        "净单价",
        "Net unit price",
        "net_unit_price",
        "money",
        ("净价", "Unit price"),
        True,
    ),
    "line_total": Field(
        "行小计",
        "Line total",
        "extended_price",
        "money",
        ("小计", "Line subtotal"),
        True,
    ),
    "item_currency": Field("明细币种", "Line currency", "currency", "enum"),
    "item_type": Field("费用类别", "Line category", "type", "enum"),
}
TYPES = {
    "text": {"input", "textarea"},
    "person": {"input", "textarea", "contact"},
    "multiline": {"textarea"},
    "enum": {"input", "textarea", "radio", "radioV2"},
    "date_range": {"dateInterval"},
    "date": {"date", "input", "textarea"},
    "number": {"number", "input", "textarea"},
    "percent": {"number", "input", "textarea"},
    "money": {"amount", "number", "input", "textarea"},
    "table": {"fieldList", "textarea"},
}
NON_INPUTS = {"text", "serialNumber", "formula"}
ID = re.compile(r"[\w-]{1,128}", re.ASCII)


def _normal(value):
    return re.sub(
        r"[\W_]+",
        "",
        unicodedata.normalize(
            "NFKC",
            value,
        ).casefold(),
    )


def fingerprint(value):
    """Fingerprint canonical JSON for reproducible definition comparisons."""
    return sha256(
        json.dumps(
            value,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


def normalize_definition(data):
    """Keep raw constraints and preserve Feishu's current wire order."""
    fields = []
    ids = set()
    custom_ids = set()

    def visit(raw_fields, parent="", depth=0):
        if not isinstance(raw_fields, list) or depth > 4:
            raise FormError("definition_invalid")
        for raw in raw_fields:
            if not isinstance(raw, dict):
                raise FormError("definition_invalid")
            widget = raw.get("id")
            custom = raw.get("custom_id") or ""
            name = raw.get("name") or widget
            kind = raw.get("type")
            if not (
                isinstance(widget, str)
                and ID.fullmatch(widget)
                and isinstance(custom, str)
                and isinstance(name, str)
                and isinstance(kind, str)
                and len(fields) < 500
            ):
                raise FormError("definition_invalid")
            if widget in ids or (custom and custom in custom_ids):
                raise FormError("duplicate_identity", name)
            ids.add(widget)
            custom_ids.add(custom)
            path = f"{parent}/{widget}"
            fields.append(
                {
                    "path": path,
                    "parent": parent,
                    "depth": depth,
                    "id": widget,
                    "custom": custom,
                    "name": name,
                    "type": kind,
                    "required": raw.get("required") is not False,
                    "constraints": {
                        k: v
                        for k, v in raw.items()
                        if k
                        not in {
                            "id",
                            "custom_id",
                            "name",
                            "type",
                            "children",
                        }
                        and not (k == "value" and kind == "fieldList")
                    },
                }
            )
            if kind == "fieldList":
                visit(raw.get("children", raw.get("value")), path, depth + 1)

    try:
        if not isinstance(data, dict) or not isinstance(data["form"], str):
            raise FormError("definition_invalid")
        visit(json.loads(data["form"]))
        nodes = data.get("node_list", [])
        if not isinstance(nodes, list) or not all(
            isinstance(node, dict) for node in nodes
        ):
            raise FormError("definition_invalid")
        return {
            "name": str(data.get("approval_name") or ""),
            "status": data.get("status"),
            "fields": fields,
            "nodes": nodes,
            "relations": data.get("form_widget_relation"),
        }
    except (KeyError, ValueError, RecursionError) as exc:
        if isinstance(exc, FormError):
            raise
        raise FormError("definition_invalid") from None


def _catalog(row):
    return FIELDS if row["depth"] == 0 else ITEMS if row["depth"] == 1 else {}


def _compatible(row, key):
    field = _catalog(row).get(key)
    return bool(field and field.send and row["type"] in TYPES[field.kind])


def _suggest(row, compatible_only=True):
    """Rank names, aliases and similarities without authorizing any of them."""
    name = _normal(row["name"])
    hits = []
    for key, field in _catalog(row).items():
        if not field.send or (compatible_only and not _compatible(row, key)):
            continue
        names = {_normal(field.zh), _normal(field.en)}
        aliases = {_normal(v) for v in field.aliases}
        similarity = max(
            SequenceMatcher(None, name, n).ratio() for n in names | aliases
        )
        score = 3 if name in names else 2 if name in aliases else similarity
        if score >= 0.75:
            hits.append((score, key))
    return sorted(hits, key=lambda hit: (-hit[0], hit[1]))


def _same_id(old, row):
    """Relate rebuilt controls only by unique stable custom ID."""
    return old["id"] == row["id"] or bool(
        row["custom"] and row["custom"] == old["custom"]
    )


def _template_issues(definition):
    if definition["status"] != "ACTIVE":
        yield FormError("definition_inactive").issue
    relations = definition["relations"]
    if isinstance(relations, str) and relations:
        try:
            relations = json.loads(relations)
        except (ValueError, RecursionError):
            pass
    if relations not in (None, "", [], {}, {"groups": []}):
        yield FormError("linked_fields").issue
    for node in definition["nodes"]:
        if node.get("need_approver") is True:
            yield FormError("select_people", str(node.get("name", ""))).issue


def map_form(definition, previous=None, selections=None):
    """Evaluate mappings; only stable IDs and explicit choices can be sent."""
    previous = previous or {}
    selections = selections or {}
    old_rows = previous.get("definition", {}).get("fields", [])
    old_fields = {row["path"]: row for row in old_rows}
    old_map = {row["path"]: row for row in previous.get("mapping", [])}
    fields = {row["path"]: row for row in definition["fields"]}
    if set(selections) - fields.keys():
        raise FormError("stale_configuration")
    issues = list(_template_issues(definition))
    mapping = []
    resolved = {}
    seen = set()
    reused = set()

    for row in fields.values():
        path = row["path"]
        kind = row["type"]
        name = row["name"]
        choices = [key for key in _catalog(row) if _compatible(row, key)]
        stable = row["custom"] if row["custom"] in _catalog(row) else None
        suggestions = _suggest(row)
        highest = suggestions[0][0] if suggestions else 0
        candidates = [key for score, key in suggestions if score == highest]
        semantic = {key for score, key in _suggest(row, False) if score >= 2}
        # A child of a different table is never the same approved field.
        old = next((r for r in old_rows if _same_id(r, row)), None)
        prior = old_map.get(old["path"], {}) if old else {}
        key = None
        source = "suggested" if suggestions else "unmatched"
        issue = None
        if kind in NON_INPUTS:
            source = "computed"
        elif path in selections:
            key = selections[path] or None
            source = "manual" if key else "ignored"
        elif prior.get("source") in (
            "manual",
            "ignored",
            "confirmed",
        ) or prior.get("business_key"):
            key = prior.get("business_key")
            source = prior["source"]
            moved = bool(old["parent"]) != bool(row["parent"]) or (
                old["parent"]
                and not _same_id(
                    old_fields[old["parent"]],
                    fields[row["parent"]],
                )
            )
            if moved or (old["custom"] and old["custom"] != row["custom"]):
                issue = "identity_changed"
            elif stable and key and stable != key:
                issue = "identity_conflict"
            else:
                reused.add(old["path"])
                source = "reused" if key and source != "manual" else source
        elif stable:
            key, source = stable, "automatic"

        if key and stable and stable != key:
            issue = "identity_conflict"
        if key and key not in choices:
            issue = issue or "incompatible_type"
        if key == "items" and kind == "textarea" and source == "automatic":
            key, source, candidates = None, "suggested", ["items"]
        if (
            key
            and semantic
            and key not in semantic
            and (
                (
                    path not in selections
                    and prior.get("business_key")
                    and old["name"] != row["name"]
                )
                or stable
            )
        ):
            issue = "semantic_conflict"
        parent_key = resolved.get(row["parent"])
        usable_parent = not row["parent"] or parent_key == "items"
        # Conditional visibility and linked/default values cannot be treated
        # as unconditional business data, even for otherwise optional fields.
        constraints = row["constraints"]
        conditional = constraints.get("display_condition") not in (
            None,
            "",
            "{}",
            "[]",
            "null",
            {},
            [],
        )
        if (
            kind not in NON_INPUTS
            and usable_parent
            and (
                (key or row["required"])
                and (conditional or constraints.get("visible") is False)
                or not key
                and constraints.get("enable_default_value") is True
            )
        ):
            issue = "unsupported_condition"
        if key and usable_parent and (row["depth"], key) in seen:
            issue = "duplicate_business_field"
        if (
            not key
            and usable_parent
            and row["required"]
            and kind not in NON_INPUTS
        ):
            issue = issue or "required_mapping"
        if issue:
            issues.append(FormError(issue, name, path=path).issue)
            source, key = "conflict", None
        if key and usable_parent:
            seen.add((row["depth"], key))
        resolved[path] = key if usable_parent else None
        mapping.append(
            {
                "path": path,
                "business_key": key if usable_parent else None,
                "source": source,
                "choices": choices,
                "suggestions": candidates,
                "changed": bool(old is None or row != old or issue),
            }
        )

    for old_path, row in old_map.items():
        key = row.get("business_key")
        if not key or old_path in reused or old_path in selections:
            continue
        for current in mapping:
            if (
                key in current["suggestions"]
                and not current["business_key"]
                and current["source"] != "ignored"
            ):
                widget = fields[current["path"]]
                if widget["depth"] == old_fields[old_path]["depth"]:
                    issues.append(
                        FormError(
                            "identity_changed",
                            widget["name"],
                            path=current["path"],
                        ).issue
                    )
    for depth, catalog in enumerate((FIELDS, ITEMS)):
        for key, field in catalog.items():
            if not field.required or (depth, key) in seen:
                continue
            if (
                depth == 0
                and key in {"quote_no", "revision"}
                and (0, "quote_revision") in seen
            ):
                continue
            if depth == 1 and any(
                r["business_key"] == "items"
                and fields[r["path"]]["type"] == "textarea"
                for r in mapping
            ):
                continue
            issues.append(
                FormError("missing_business_field", business=key).issue
            )
    return mapping, issues


def _options(row):
    options = row["constraints"].get("option")
    return options if isinstance(options, list) else []


def _date_range(row, values):
    """Use inclusive local calendar days, independent of elapsed hours."""
    if row["constraints"].get("value") != "YYYY-MM-DD":
        raise ValueError
    zone = ZoneInfo(settings.QUOTATION_APPROVAL_TIME_ZONE)
    start, end = [
        datetime.combine(date.fromisoformat(values[key]), time.min, zone)
        for key in ("quote_date", "expire_date")
    ]
    if end < start:
        raise ValueError
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "interval": (end.date() - start.date()).days + 1,
        "timezoneOffset": -int(start.utcoffset().total_seconds() / 60),
    }


def _price_summary(values):
    """Show list amounts per currency and the saved pre-tax subtotal."""
    with localcontext() as context:
        # Both quantity and unit price have 20 significant digits.
        context.prec = 40 + len(str(len(values["items"])))
        return _price_lines(values)


def _price_lines(values):
    """Keep line numbers in sync with the adjacent item summary."""
    lines = []
    totals = {}
    for index, item in enumerate(values["items"], 1):
        unit = item["currency"]
        price = Decimal(str(item["list_price"]))
        amount = price * Decimal(str(item["qty"]))
        if not amount.is_finite():
            raise ValueError
        totals[unit] = totals.get(unit, Decimal(0)) + amount
        lines.append(
            f"{index}. 原单价 {unit} {price} × {item['qty']} | "
            f"折扣 {item['discount_percent']}% | "
            f"折后单价 {unit} {item['net_unit_price']}"
        )
    for unit, total in totals.items():
        lines.append(f"原价合计（单价×数量）：{unit} {total:f}")
    lines.append(
        f"折后税前小计：{values['currency']} {values['subtotal_before_vat']}"
    )
    return "\n".join(lines)


def _convert(row, key, values, currency, open_id):
    field = _catalog(row)[key]
    value = values.get(field.source)
    kind = row["type"]
    if value in (None, ""):
        if row["required"] or field.required or not field.nullable:
            raise FormError("missing_value", row["name"], path=row["path"])
        return None
    result = {"id": row["id"], "type": kind}
    try:
        if key == "quote_revision":
            version = int(values["version_no"])
            if version < 1:
                raise ValueError
            value = f"{value} V{version}"
        elif key == "price_summary":
            value = _price_summary(values)
        elif key == "tax_summary":
            sign = {"add": "+", "subtract": "-"}[
                values["tax_calculation_mode"]
            ]
            value = (
                f"{values['tax_label']} {values['vat_rate']}%："
                f"{sign}{currency} {value}\n"
                f"扣减：-{currency} {values['deduction_amount']}"
            )
        elif key == "terms_notes":
            notes = values.get("remarks_disclaimer") or ""
            value = f"付款条件：{value}"
            if notes:
                value += f"\n补充说明：{notes}"
        if kind == "dateInterval":
            value = _date_range(row, values)
        elif kind in {"radio", "radioV2"}:
            options = [
                option
                for option in _options(row)
                if isinstance(option, dict)
                and value
                in (
                    option.get("value"),
                    option.get("text"),
                )
            ]
            if len(options) != 1 or not isinstance(
                options[0].get("value"), str
            ):
                raise ValueError
            value = options[0]["value"]
        elif kind in {"amount", "number"}:
            number = Decimal(str(value))
            value = (
                int(number)
                if number == number.to_integral()
                else float(number)
            )
            if not number.is_finite() or Decimal(str(value)) != number:
                raise ValueError
            # Both Feishu controls accept floating-point numbers.
            if abs(number) > 2**53 - 1:
                raise ValueError
            if kind == "amount":
                option = row["constraints"].get("option")
                allowed = (
                    option.get("currencyRange")
                    if isinstance(option, dict)
                    else None
                )
                if not allowed:
                    allowed = [row["constraints"].get("value")]
                if not isinstance(allowed, list) or currency not in allowed:
                    raise ValueError
                result["currency"] = currency
        elif kind == "date":
            if row["constraints"].get("value") not in (None, "", "YYYY-MM-DD"):
                raise ValueError
            value = datetime.combine(
                date.fromisoformat(value),
                time.min,
                ZoneInfo(settings.QUOTATION_APPROVAL_TIME_ZONE),
            ).isoformat()
        elif kind == "contact":
            if not open_id:
                raise ValueError
            result["open_ids"] = [open_id]
            value = []
        elif field.kind == "table":
            value = _text_items(value)
        else:
            value = str(value)
            if field.kind == "money":
                value = f"{currency} {value}"
            if field.kind == "percent":
                value += "%"
            if kind == "input" and ("\n" in value or "\r" in value):
                raise ValueError
    except (ArithmeticError, ValueError, TypeError, KeyError) as exc:
        raise FormError(
            "invalid_value", row["name"], path=row["path"]
        ) from exc
    return {**result, "value": value}


def _text_items(items):
    """Explicit, lossless text alternative, never a fallback from a table."""

    def text_value(value):
        return "" if value is None else str(value)

    return "\n\n".join(
        "\n".join(
            f"{field.zh} / {field.en}: "
            f"{text_value(item.get(field.source))}"
            f"{'%' if field.kind == 'percent' else ''}"
            for field in ITEMS.values()
        )
        for item in map(_item_values, items)
    )


def _item_values(item):
    # Free-form Quote Desk lines have no separate catalog name.
    return {**item, "name": item.get("name") or item.get("description")}


def build_form(definition, mapping, snapshot, open_id):
    """Convert all rows using only the selected quotation snapshot."""
    keys = {row["path"]: row["business_key"] for row in mapping}
    if (
        snapshot.get("tax_calculation_mode") == "subtract"
        and Decimal(snapshot.get("vat_amount") or 0)
        and "tax_amount" in keys.values()
        and "tax_mode" not in keys.values()
        and "tax_summary" not in keys.values()
    ):
        raise FormError("tax_mode_required")
    fields = definition["fields"]
    result = []
    for row in fields:
        key = keys.get(row["path"])
        if row["depth"] or not key:
            continue
        if key != "items" or row["type"] != "fieldList":
            converted = _convert(
                row, key, snapshot, snapshot["currency"], open_id
            )
            if converted is not None:
                result.append(converted)
            continue
        children = [
            field
            for field in fields
            if field["parent"] == row["path"] and keys.get(field["path"])
        ]
        rows = []
        for item in map(_item_values, snapshot["items"]):
            if item["currency"] != snapshot["currency"] and not any(
                keys[c["path"]] == "item_currency" for c in children
            ):
                raise FormError("line_currency_required", row["name"])
            converted = [
                _convert(
                    child,
                    keys[child["path"]],
                    item,
                    item["currency"],
                    open_id,
                )
                for child in children
            ]
            rows.append([value for value in converted if value is not None])
        if not rows:
            raise FormError("missing_value", row["name"])
        result.append({"id": row["id"], "type": "fieldList", "value": rows})
    return result


def preview_values():
    """Bilingual synthetic data; preview never reads customer records."""
    values = {
        field.source: field.en for field in FIELDS.values() if field.send
    }
    values.update(
        quote_no="QT-DEMO-R2",
        version_no=2,
        client_company="ABC Technology",
        quote_date="2026-12-01",
        expire_date="2026-12-31",
        currency="USD",
        product_line="BDR",
        vat_rate="8.00",
        vat_amount="8.10",
        tax_label="VAT",
        grand_total="109.35",
        subtotal_before_vat="101.25",
        software_subtotal="100.00",
        others_subtotal="1.25",
        max_discount="20.00",
        tax_calculation_mode="add",
        deduction_amount="0",
        preview_url="https://example.invalid/quote/demo?revision=2",
        items=[
            {
                "name": "Cloud migration",
                "description": "Demo licence",
                "qty": "2",
                "list_price": "62.5000",
                "net_unit_price": "50.0000",
                "discount_percent": "20.00",
                "extended_price": "100.00",
                "currency": "USD",
                "type": "Software",
            },
            {
                "name": "Support",
                "description": "",
                "qty": "1",
                "list_price": "1.2500",
                "net_unit_price": "1.2500",
                "discount_percent": "0",
                "extended_price": "1.25",
                "currency": "USD",
                "type": "Other",
            },
        ],
    )
    return values
