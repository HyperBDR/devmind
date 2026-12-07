from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from django.conf import settings
from openpyxl import load_workbook

try:
    from python_calamine import CalamineWorkbook
except ImportError:
    CalamineWorkbook = None

from quotation.services.document_parsing.business_fields import (
    EXPIRE_DATE_LABELS,
    PRODUCT_LINE_LABELS,
    QUOTE_DATE_LABELS,
    QUOTE_NO_LABELS,
    REMARKS_LABELS,
    explicit_product_line,
    known_product_line,
    normalize_currency_code,
    normalize_contact_email,
    normalize_contact_name,
    parse_quote_date,
    repair_issuer_email,
    section_type,
    strip_repeated_field_label,
)
from quotation.services.document_parsing.schemas import (
    ParsedDocumentData,
    ParsedQuotation,
    ParsedQuotationItem,
)

PARSER_NAME = "devmind_standard_excel"
PARSER_VERSION = "2.21.0"
MONEY_TOLERANCE = Decimal("0.05")


class QuotationExcelParseError(ValueError):
    """Raised when an Excel file cannot be interpreted safely."""


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (int, float, Decimal)):
        return str(value)
    if not isinstance(value, str) and hasattr(value, "__iter__"):
        parts = []
        for item in value:
            parts.append(str(getattr(item, "text", item)))
        return "".join(parts).strip()
    return str(value).strip()


def _normalized(value: Any) -> str:
    return (
        re.sub(r"\s+", " ", _text(value)).strip().lower().rstrip(":").strip()
    )


def _compact(value: Any) -> str:
    """Normalize labels that may contain spaces between every letter."""
    return re.sub(r"\s+", "", _normalized(value))


def _label_matches(value: Any, *labels: str) -> bool:
    normalized = _normalized(value)
    compact = _compact(value)
    return normalized in labels or compact in {
        re.sub(r"\s+", "", label.lower().rstrip(":").strip())
        for label in labels
    }


def _decimal(value: Any) -> Decimal:
    if value in (None, ""):
        return Decimal("0")
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    raw = _text(value).strip()
    if raw in {"-", "–", "—"}:
        return Decimal("0")
    negative = raw.startswith("(") and raw.endswith(")")
    raw = raw.strip("()").replace(",", "").replace("%", "")
    if not re.fullmatch(r"-?\d+(?:\.\d+)?", raw):
        match = re.search(r"-?\d[\d,]*(?:\.\d+)?", raw)
        if match:
            raw = match.group(0).replace(",", "")
    raw = re.sub(r"[^0-9.\-]", "", raw)
    if not raw:
        return Decimal("0")
    try:
        parsed = Decimal(raw)
    except InvalidOperation as exc:
        raise QuotationExcelParseError(
            f"Invalid numeric value: {_text(value)}"
        ) from exc
    return -parsed if negative else parsed


def _decimal_string(value: Any) -> str:
    return format(_decimal(value).normalize(), "f")


def _money(value: Any) -> Decimal:
    return _decimal(value).quantize(Decimal("0.01"))


def _date(value: Any) -> date | None:
    if isinstance(value, (date, datetime)):
        return parse_quote_date(value)
    return parse_quote_date(_text(value))


def _rows_openpyxl(path: Path) -> list[list[Any]]:
    try:
        workbook = load_workbook(
            path,
            read_only=True,
            data_only=True,
            rich_text=True,
        )
    except Exception as exc:
        raise QuotationExcelParseError(
            f"Unable to open Excel workbook: {type(exc).__name__}: {exc}"
        ) from exc
    try:
        sheet = workbook["Quotation"] if "Quotation" in workbook else None
        if sheet is None:
            sheet = workbook.worksheets[0] if workbook.worksheets else None
        if sheet is None:
            raise QuotationExcelParseError("Excel workbook has no worksheets")
        if (
            sheet.max_row > settings.QUOTATION_XLSX_MAX_ROWS
            or sheet.max_column > settings.QUOTATION_XLSX_MAX_COLUMNS
        ):
            raise QuotationExcelParseError("Excel worksheet is too large")
        return [
            [cell.value for cell in row]
            for row in sheet.iter_rows(
                min_row=1,
                max_row=sheet.max_row,
                max_col=min(
                    sheet.max_column,
                    settings.QUOTATION_XLSX_PARSED_COLUMNS,
                ),
            )
        ]
    finally:
        workbook.close()


def _rows_calamine(path: Path) -> list[list[Any]]:
    if CalamineWorkbook is None:
        raise QuotationExcelParseError("python-calamine is not installed")
    try:
        workbook = CalamineWorkbook.from_path(str(path))
        names = workbook.sheet_names
        if not names:
            raise QuotationExcelParseError("Excel workbook has no worksheets")
        sheet_name = "Quotation" if "Quotation" in names else names[0]
        rows = workbook.get_sheet_by_name(sheet_name).to_python(
            skip_empty_area=False
        )
    except QuotationExcelParseError:
        raise
    except Exception as exc:
        raise QuotationExcelParseError(
            f"Unable to stream Excel workbook: {type(exc).__name__}: {exc}"
        ) from exc
    if len(rows) > settings.QUOTATION_XLSX_MAX_ROWS or any(
        len(row) > settings.QUOTATION_XLSX_MAX_COLUMNS for row in rows
    ):
        raise QuotationExcelParseError("Excel worksheet is too large")
    return [
        list(row[: settings.QUOTATION_XLSX_PARSED_COLUMNS]) for row in rows
    ]


def _rows(path: Path) -> list[list[Any]]:
    """Read using calamine when available, with openpyxl compatibility."""
    if CalamineWorkbook is not None:
        try:
            return _rows_calamine(path)
        except QuotationExcelParseError:
            pass
    return _rows_openpyxl(path)


def _starts_with_value(value: Any, label: str) -> str:
    raw = re.sub(r"\s+", " ", _text(value)).strip()
    match = re.match(
        rf"^{re.escape(label)}\s*:\s*(.*)$",
        raw,
        flags=re.IGNORECASE,
    )
    return match.group(1).strip() if match else ""


def _label_value(rows: list[list[Any]], label: str) -> str:
    target = label.lower().rstrip(":")
    for row_index, row in enumerate(rows):
        for index, value in enumerate(row):
            inline = _starts_with_value(value, label.rstrip(":"))
            if inline:
                return inline
            if _normalized(value) == target:
                for candidate in row[index + 1 :]:
                    text = _text(candidate)
                    if text:
                        return text
                for following in rows[row_index + 1 : row_index + 4]:
                    for candidate in following:
                        text = _text(candidate)
                        if text:
                            return text
    return ""


def _label_value_aliases(
    rows: list[list[Any]], labels: tuple[str, ...]
) -> str:
    for label in labels:
        value = _label_value(rows, label)
        if value:
            return value
    return ""


def _remarks_value(rows: list[list[Any]]) -> str:
    """Keep multiline notes instead of dropping everything after row one."""
    targets = {_compact(label) for label in REMARKS_LABELS}
    for row_index, row in enumerate(rows):
        for column, value in enumerate(row):
            if _compact(value) not in targets:
                continue
            values = [
                _text(item)
                for item in row[column + 1 :]
                if _text(item)
            ]
            started = bool(values)
            for following in rows[row_index + 1 : row_index + 32]:
                following_values = [
                    _text(item) for item in following if _text(item)
                ]
                if not following_values:
                    if started:
                        break
                    continue
                following_text = " ".join(following_values).casefold()
                if (
                    following_text == "t"
                    or following_text.startswith(
                        (
                            "to indicate customer acceptance",
                            "onepro cloud confidential",
                            "prepared by",
                            "signature",
                        )
                    )
                ):
                    break
                started = True
                values.extend(following_values)
            return "\n".join(values).strip()
    return _label_value_aliases(rows, REMARKS_LABELS)


def _product_line(
    rows: list[list[Any]],
    items: list[ParsedQuotationItem],
) -> tuple[str, str]:
    explicit = _label_value_aliases(rows, PRODUCT_LINE_LABELS)
    if explicit:
        return explicit_product_line(explicit)
    for item in items:
        name, prefix = known_product_line(item.name or item.description or "")
        if name:
            return name, prefix
    for row in rows:
        for value in row:
            name, prefix = known_product_line(_text(value))
            if name:
                return name, prefix
    return "", ""


def _section_fields(
    rows: list[list[Any]], section_label: str
) -> dict[str, str]:
    start = None
    for index, row in enumerate(rows):
        if any(_label_matches(value, section_label) for value in row):
            start = index + 1
            break
    if start is None:
        return {}
    result = {}
    for row in rows[start : start + 8]:
        if any(
            _label_matches(value, "ship to", "bill to") for value in row
        ):
            break
        for value in row:
            for key, label in (
                ("company", "Company"),
                ("name", "Name"),
                ("name", "Contact"),
                ("email", "Email"),
            ):
                parsed = _starts_with_value(value, label)
                if parsed and key not in result:
                    result[key] = parsed
        for column, value in enumerate(row):
            for key, label in (
                ("company", "Company"),
                ("name", "Name"),
                ("name", "Contact"),
                ("email", "Email"),
            ):
                if key in result or not _label_matches(value, label):
                    continue
                for candidate in row[column + 1 :]:
                    parsed = _text(candidate)
                    if parsed:
                        result[key] = parsed
                        break
    return result


def _project_fields(rows: list[list[Any]]) -> dict[str, str]:
    headers = {
        "contactperson": "issuer_contact_name",
        "salesperson": "issuer_contact_name",
        "salesrepresentative": "issuer_contact_name",
        "preparedby": "issuer_contact_name",
        "accountmanager": "issuer_contact_name",
        "email": "issuer_contact_email",
        "jobtitle": "issuer_contact_title",
        "position": "issuer_contact_title",
        "title": "issuer_contact_title",
        "project": "project_name",
        "paymentterms": "payment_terms",
        "currency": "currency",
    }
    issuer_headers = {
        "accountmanager",
        "contactperson",
        "preparedby",
        "salesperson",
        "salesrepresentative",
    }
    for row_index, row in enumerate(rows[:-1]):
        normalized = [_compact(value) for value in row]
        if "project" not in normalized or not (
            issuer_headers.intersection(normalized) or "email" in normalized
        ):
            continue
        values = rows[row_index + 1]
        result = {}
        for column, header in enumerate(normalized):
            key = headers.get(header)
            if key and column < len(values):
                result[key] = _text(values[column])
        email = result.get("issuer_contact_email", "")
        repaired = repair_issuer_email(email)
        if repaired:
            result["issuer_contact_email"] = repaired
        return result
    return {}


def _line_items(
    rows: list[list[Any]], section: str, item_type: str
) -> list[ParsedQuotationItem]:
    section_rows = [
        index
        for index, row in enumerate(rows)
        if any(section_type(value) == section for value in row)
    ]
    all_section_rows = [
        index
        for index, row in enumerate(rows)
        if any(section_type(value) for value in row)
    ]
    items = []
    for section_row in section_rows:
        header_row = None
        for index in range(section_row + 1, min(section_row + 5, len(rows))):
            normalized = [_compact(value) for value in rows[index]]
            if "description" in normalized and any(
                value == "qty"
                or value.startswith("qty")
                or value.startswith("quantity")
                for value in normalized
            ):
                header_row = index
                break
        if header_row is None:
            continue
        headers = [_compact(value) for value in rows[header_row]]

        def column_for(*labels: str) -> int | None:
            for column, header in enumerate(headers):
                if any(
                    header == _compact(label)
                    or header.startswith(_compact(label))
                    for label in labels
                ):
                    return column
            return None

        description_column = column_for("description")
        qty_column = column_for("qty", "quantity")
        list_price_column = column_for("list price")
        discount_column = column_for("discount (%)", "discount")
        net_price_column = column_for("discounted price", "net price")
        extended_column = column_for("extended price", "amount")
        if description_column is None:
            continue

        def row_value(row: list[Any], column: int | None) -> Any:
            if column is None or column >= len(row):
                return None
            return row[column]

        def discount_value(value: Any) -> Decimal:
            parsed = _decimal(value)
            if isinstance(value, (int, float, Decimal)) and Decimal(
                "0"
            ) <= parsed <= Decimal("1"):
                return parsed * Decimal("100")
            return parsed

        next_section = [
            index
            for index in all_section_rows
            if index > section_row
        ]
        stop_at = min(next_section) if next_section else len(rows)
        for row in rows[header_row + 1 : stop_at]:
            normalized = " ".join(_normalized(value) for value in row)
            if "subtotal" in normalized:
                break
            description = _text(row_value(row, description_column))
            if not description or re.fullmatch(r"\d+", description):
                continue
            if any(
                marker in normalized
                for marker in (
                    "grand total",
                    "total amount",
                    "total price",
                    "vat amount",
                    "tax amount",
                )
            ):
                if not _text(row_value(row, list_price_column)):
                    break
                continue
            qty_raw = row_value(row, qty_column)
            qty = _decimal(qty_raw) if _text(qty_raw) else Decimal("1")
            items.append(
                ParsedQuotationItem(
                    line_no=len(items) + 1,
                    type=item_type,
                    description=description,
                    qty=qty,
                    list_price=_money(row_value(row, list_price_column)),
                    discount_percent=discount_value(
                        row_value(row, discount_column)
                    ),
                    net_unit_price=_money(
                        row_value(row, net_price_column)
                    ),
                    extended_price=_money(
                        row_value(row, extended_column)
                    ),
                )
            )
    return items


def _amount_by_label(rows: list[list[Any]], label: str) -> Decimal:
    target = label.lower()
    for row in rows:
        for index, value in enumerate(row):
            if target in _normalized(value):
                for candidate in reversed(row[index + 1 :]):
                    if _text(candidate):
                        return _decimal(candidate)
    return Decimal("0")


def _tax_details(rows: list[list[Any]]) -> tuple[str, Decimal]:
    for row in rows:
        for value in row:
            raw = _text(value)
            match = re.search(
                r"(.+?)\s+Amount\s*\(([0-9.]+)%\)",
                raw,
                flags=re.IGNORECASE,
            )
            if match:
                return match.group(1).strip(), Decimal(match.group(2))
            match = re.search(
                r"(VAT|GST|Tax)\s*([0-9.]+)%",
                raw,
                flags=re.IGNORECASE,
            )
            if match:
                return match.group(1).upper(), Decimal(match.group(2))
    return "VAT", Decimal("0")


def _last_prefixed(rows: list[list[Any]], label: str) -> str:
    for row in reversed(rows):
        for value in reversed(row):
            parsed = _starts_with_value(value, label)
            if parsed:
                return parsed
    return ""


def _payment_term_option(payment_terms: str) -> str:
    normalized = payment_terms.upper()
    for option in ("NET 30", "NET 45", "NET 60", "CIA"):
        if option in normalized:
            return option
    return "Others" if payment_terms else "CIA"


def _issue(field: str, code: str, detail: str) -> dict:
    return {"field": field, "code": code, "detail": detail}


def _validate(
    quotation: ParsedQuotation, source_totals: dict[str, str]
) -> tuple[list[dict], list[dict]]:
    errors = []
    warnings = []
    required = (
        "quote_no",
        "project_name",
        "client_company",
        "contact_person",
        "email",
        "quote_date",
        "expire_date",
        "issuer_contact_name",
        "issuer_contact_email",
    )
    for field in required:
        if not getattr(quotation, field):
            errors.append(
                _issue(field, "required", "Required field was not parsed")
            )
    if not quotation.items:
        errors.append(
            _issue("items", "required", "No quotation line items were parsed")
        )
    if (
        quotation.quote_date
        and quotation.expire_date
        and quotation.expire_date < quotation.quote_date
    ):
        errors.append(
            _issue(
                "expire_date",
                "invalid_date_range",
                "Expiry date is before quotation date",
            )
        )
    extended_total = sum(
        (item.extended_price for item in quotation.items), Decimal("0")
    )
    subtotal = Decimal(source_totals.get("subtotal_before_vat", "0"))
    if abs(extended_total - subtotal) > MONEY_TOLERANCE:
        errors.append(
            _issue(
                "subtotal_before_vat",
                "amount_mismatch",
                "Line item total differs from source subtotal",
            )
        )
    vat_amount = Decimal(source_totals.get("vat_amount", "0"))
    expected_grand = (
        subtotal - vat_amount
        if quotation.tax_calculation_mode == "subtract"
        else subtotal + vat_amount
    ) - quotation.deduction_amount
    source_grand = Decimal(source_totals.get("grand_total", "0"))
    if abs(expected_grand - source_grand) > MONEY_TOLERANCE:
        errors.append(
            _issue(
                "grand_total",
                "amount_mismatch",
                "Source grand total differs from subtotal plus tax",
            )
        )
    return errors, warnings


def _parse_excel_rows(rows: list[list[Any]]) -> ParsedDocumentData:
    quote_no = _label_value_aliases(rows, QUOTE_NO_LABELS)
    ship_to = _section_fields(rows, "ship to")
    bill_to = _section_fields(rows, "bill to")
    project = _project_fields(rows)
    items = _line_items(rows, "Software", "Software")
    items.extend(_line_items(rows, "Others", "Other"))
    for line_no, item in enumerate(items, start=1):
        item.line_no = line_no
    product_line_name, product_line = _product_line(rows, items)

    tax_label, vat_rate = _tax_details(rows)
    total_amount = _amount_by_label(rows, "total amount")
    if not total_amount:
        total_amount = _amount_by_label(rows, "total price vat included")
    if not total_amount:
        total_amount = _amount_by_label(rows, "total price vat not included")
    subtotal_before_vat = (
        _amount_by_label(rows, "subtotal (excl. vat)")
        or _amount_by_label(rows, "subtotal before")
    )
    grand_total = _amount_by_label(rows, "grand total")
    item_total = sum(
        (item.extended_price for item in items),
        Decimal("0"),
    )
    if not subtotal_before_vat:
        subtotal_before_vat = item_total
    if not grand_total:
        grand_total = total_amount or subtotal_before_vat
    if not subtotal_before_vat and not items:
        subtotal_before_vat = total_amount
    source_totals = {
        "software_subtotal": _decimal_string(
            _amount_by_label(rows, "software subscription subtotal")
            or _amount_by_label(rows, "subscription items subtotal")
            or _amount_by_label(rows, "subscriptions items subtotal")
            or sum(
                (
                    item.extended_price
                    for item in items
                    if item.type == "Software"
                ),
                Decimal("0"),
            )
        ),
        "others_subtotal": _decimal_string(
            _amount_by_label(rows, "others subtotal")
            or _amount_by_label(rows, "one-time items subtotal")
            or _amount_by_label(rows, "one time items subtotal")
            or _amount_by_label(rows, "optional items subtotal")
            or sum(
                (
                    item.extended_price
                    for item in items
                    if item.type == "Other"
                ),
                Decimal("0"),
            )
        ),
        "subtotal_before_vat": _decimal_string(subtotal_before_vat),
        "vat_amount": _decimal_string(_amount_by_label(rows, "amount (")),
        "grand_total": _decimal_string(grand_total),
    }
    if not source_totals["vat_amount"]:
        source_vat = grand_total - subtotal_before_vat
        if source_vat > 0:
            source_totals["vat_amount"] = _decimal_string(source_vat)
    payment_terms = project.get("payment_terms", "")
    issuer_company = "OnePro Cloud Limited"
    for index, row in enumerate(rows):
        if any(_normalized(value) == "quotation" for value in row):
            for previous in reversed(rows[:index]):
                values = [_text(value) for value in previous if _text(value)]
                if values:
                    issuer_company = values[0]
                    break
            break
    quotation = ParsedQuotation(
        quote_no=quote_no,
        product_line=product_line,
        product_line_name=product_line_name,
        project_name=project.get("project_name", ""),
        currency=normalize_currency_code(project.get("currency", "")),
        payment_term_option=_payment_term_option(payment_terms),
        payment_terms=payment_terms,
        quote_date=_date(_label_value_aliases(rows, QUOTE_DATE_LABELS)),
        expire_date=_date(_label_value_aliases(rows, EXPIRE_DATE_LABELS)),
        tax_label=tax_label,
        vat_rate=vat_rate,
        remarks_disclaimer=_remarks_value(rows),
        issuer_company_name=issuer_company,
        issuer_contact_name=normalize_contact_name(
            project.get("issuer_contact_name", "")
        ),
        issuer_contact_email=normalize_contact_email(
            project.get("issuer_contact_email", "")
        ),
        issuer_contact_title=(
            strip_repeated_field_label(
                project.get("issuer_contact_title", ""),
                "Job Title",
                "Position",
                "Title",
            )
            or strip_repeated_field_label(
                _last_prefixed(rows, "Job Title"),
                "Job Title",
                "Position",
                "Title",
            )
            or strip_repeated_field_label(
                _last_prefixed(rows, "Position"),
                "Job Title",
                "Position",
                "Title",
            )
            or strip_repeated_field_label(
                _last_prefixed(rows, "Title"),
                "Job Title",
                "Position",
                "Title",
            )
        ),
        client_company=ship_to.get("company", ""),
        contact_person=normalize_contact_name(ship_to.get("name", "")),
        email=normalize_contact_email(ship_to.get("email", "")),
        billing_company=bill_to.get("company", ""),
        billing_contact=normalize_contact_name(
            bill_to.get("name", "")
        ),
        billing_email=normalize_contact_email(
            bill_to.get("email", "")
        ),
        items=items,
    )
    errors, warnings = _validate(quotation, source_totals)
    confidence_fields = (
        "quote_no",
        "project_name",
        "client_company",
        "contact_person",
        "email",
        "quote_date",
        "expire_date",
        "issuer_contact_name",
        "issuer_contact_email",
        "payment_terms",
    )
    field_confidence = {
        field: 1.0 if getattr(quotation, field) else 0.0
        for field in confidence_fields
    }
    field_confidence["items"] = 1.0 if items else 0.0
    confidence = Decimal(
        str((sum(field_confidence.values()) + field_confidence["items"] * 3)
            / (len(field_confidence) + 3))
    ).quantize(Decimal("0.0001"))
    return ParsedDocumentData(
        quotation=quotation,
        source_totals=source_totals,
        field_confidence=field_confidence,
        validation_errors=errors,
        validation_warnings=warnings,
        confidence=confidence,
    )


def parse_standard_quotation_excel(path: Path) -> ParsedDocumentData:
    """Use calamine fast path and preserve openpyxl for accurate fallback."""
    if CalamineWorkbook is not None:
        try:
            fast = _parse_excel_rows(_rows_calamine(path))
            if not fast.validation_errors and not fast.validation_warnings:
                return fast
        except QuotationExcelParseError:
            pass
    return _parse_excel_rows(_rows_openpyxl(path))
