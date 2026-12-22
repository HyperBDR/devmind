from __future__ import annotations

import base64
import binascii
import fcntl
import os
import signal
import subprocess
import textwrap
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from copy import copy
from datetime import datetime
from quotation.decimal_inputs import entered_value

from decimal import ROUND_HALF_UP, Decimal
from hashlib import sha256
from io import BytesIO
from math import ceil, floor
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile, ZipInfo

from django.conf import settings
from django.db import IntegrityError, transaction
from openpyxl import Workbook, load_workbook
from openpyxl.drawing.image import Image as SpreadsheetImage
from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, TwoCellAnchor
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import (
    absolute_coordinate,
    coordinate_to_tuple,
    get_column_letter,
    quote_sheetname,
)
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.cell_range import CellRange
from openpyxl.worksheet.pagebreak import Break
from openpyxl.writer.excel import ExcelWriter
from PIL import Image as PillowImage
from PIL import UnidentifiedImageError
from quotation.models import QuotationTemplate, QuotationTemplateStatus
from quotation.services.storage import (
    delete_document,
    resolve_document_path,
    template_storage_key,
    write_document_atomic,
)

LEGACY_DEFAULT_TEMPLATE_NAME = "DevMind standard quotation"
DEFAULT_TEMPLATE_NAME = "DevMind managed standard quotation"
DEFAULT_TEMPLATE_VERSION = 2
CURRENT_RENDERER_VERSION = "quotation-preview-xlsx-v17"
PRE_UNIFIED_TAX_LABEL_RENDERER_VERSION = "quotation-preview-xlsx-v16"
UNIFIED_TAX_FIXED_RENDERER_VERSION = "quotation-preview-xlsx-v17-fixed"
UNIFIED_TAX_IMPORTED_RENDERER_VERSION = "quotation-preview-xlsx-v17-imported"
MANUAL_ADAPTIVE_RENDERER_VERSION = "quotation-preview-xlsx-v15"
FIXED_SPACING_RENDERER_VERSION = "quotation-preview-xlsx-v14"
PRE_FOOTER_PAGINATION_RENDERER_VERSION = "quotation-preview-xlsx-v13"
PRE_VAT_LABEL_RENDERER_VERSION = "quotation-preview-xlsx-v12"
PREVIOUS_RENDERER_VERSION = "quotation-preview-xlsx-v11"
COMPACT_RENDERER_VERSION = "quotation-preview-xlsx-v10"
LEGACY_RENDERER_VERSION = "quotation-preview-xlsx-v9"
SUPPORTED_RENDERER_VERSIONS = {
    CURRENT_RENDERER_VERSION,
    PRE_UNIFIED_TAX_LABEL_RENDERER_VERSION,
    UNIFIED_TAX_FIXED_RENDERER_VERSION,
    UNIFIED_TAX_IMPORTED_RENDERER_VERSION,
    MANUAL_ADAPTIVE_RENDERER_VERSION,
    FIXED_SPACING_RENDERER_VERSION,
    PRE_FOOTER_PAGINATION_RENDERER_VERSION,
    PRE_VAT_LABEL_RENDERER_VERSION,
    PREVIOUS_RENDERER_VERSION,
    COMPACT_RENDERER_VERSION,
    LEGACY_RENDERER_VERSION,
}
DEFAULT_WORKSHEET = "Quotation"


def estimate_wrapped_lines(value: str, *, width: int) -> int:
    """Estimate rendered lines for wrapped text in a spreadsheet cell."""
    safe_width = max(1, width)
    lines = value.splitlines() or [""]
    return sum(
        max(1, len(textwrap.wrap(line, width=safe_width)) if line else 1)
        for line in lines
    )


def _wrap_disclaimer_line(line: str, *, width: float) -> list[str]:
    """Wrap disclaimer text by approximate glyph width, preserving spaces."""
    wrapped = []
    start = 0
    while start < len(line):
        end = start
        last_space = None
        used_width = 0.0
        while end < len(line):
            char = line[end]
            char_width = (
                2.25
                if unicodedata.east_asian_width(char) in {"F", "W"}
                else 1
            )
            if used_width + char_width > width:
                break
            used_width += char_width
            end += 1
            if char.isspace():
                last_space = end
        if end == len(line):
            wrapped.append(line[start:end])
            break
        end = last_space if last_space and last_space > start else end
        wrapped.append(line[start:end])
        start = end
    return wrapped or [""]


# Arial (Helvetica-compatible) advance widths for printable ASCII, in
# thousandths of an em, starting at the space character.
_ARIAL_ASCII_WIDTHS = (
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333,
    278, 278, 556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278,
    584, 584, 584, 556, 1015, 667, 667, 722, 722, 667, 611, 778, 722, 278,
    500, 667, 556, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944,
    667, 667, 611, 278, 278, 278, 469, 556, 333, 556, 556, 500, 556, 556,
    278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333, 500,
    278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584,
)


def _is_wide_char(char: str) -> bool:
    """Return whether a character renders at full CJK width."""
    return unicodedata.east_asian_width(char) in {"F", "W"}


def _char_em_width(char: str) -> float:
    """Return the approximate advance width of a character in ems."""
    if " " <= char <= "~":
        return _ARIAL_ASCII_WIDTHS[ord(char) - 32] / 1000
    return 1.0 if _is_wide_char(char) else 0.6


def _wrap_text_to_points(
    line: str,
    *,
    width: float,
    font_size: float,
) -> list[str]:
    """Wrap text like a spreadsheet cell using Arial advance widths."""
    wrapped = []
    start = 0
    while start < len(line):
        end = start
        last_break = None
        used_width = 0.0
        while end < len(line):
            char = line[end]
            char_width = _char_em_width(char) * font_size
            if used_width + char_width > width and end > start:
                break
            if _is_wide_char(char) and end > start:
                last_break = end
            used_width += char_width
            end += 1
            if char.isspace() or _is_wide_char(char):
                last_break = end
        if end == len(line):
            wrapped.append(line[start:end])
            break
        if last_break and last_break > start:
            end = last_break
        wrapped.append(line[start:end])
        start = end
    return wrapped or [""]


# Line pitches measured from LibreOffice output for 6.75pt Arial notes.
DEFAULT_DISCLAIMER_FONT_SIZE = 6.75
ADAPTIVE_DISCLAIMER_FONT_SIZE = 7.5
DISCLAIMER_LINE_HEIGHT = 8
DISCLAIMER_WIDE_LINE_HEIGHT = 10
DISCLAIMER_ROW_PADDING = 3
# Rows cannot split across pages and spreadsheet rows cap at 409pt.
DISCLAIMER_MAX_ROW_HEIGHT = 360


def _normalize_disclaimer_spacing(lines: list[str]) -> list[str]:
    """Keep one blank line between paragraphs, without changing their text."""
    visible = []
    paragraph_gap = False
    for line in lines:
        if not line.strip():
            paragraph_gap = bool(visible)
            continue
        if paragraph_gap:
            visible.append("")
        visible.append(line)
        paragraph_gap = False
    return visible or [""]


def _current_disclaimer_rows(
    source_lines: list[str],
    *,
    text_width: float,
    font_size: float,
) -> list[tuple[str, float]]:
    """Group disclaimer paragraphs into rows sized for their soft wraps."""
    rows = []
    line_scale = font_size / DEFAULT_DISCLAIMER_FONT_SIZE
    for source_line in source_lines:
        text = ""
        height = DISCLAIMER_ROW_PADDING
        for wrapped_line in _wrap_text_to_points(
            source_line,
            width=text_width,
            font_size=font_size,
        ):
            line_height = round(line_scale * (
                DISCLAIMER_WIDE_LINE_HEIGHT
                if any(_is_wide_char(char) for char in wrapped_line)
                else DISCLAIMER_LINE_HEIGHT
            ))
            if text and height + line_height > DISCLAIMER_MAX_ROW_HEIGHT:
                rows.append((text, height))
                text = ""
                height = DISCLAIMER_ROW_PADDING
            text += wrapped_line
            height += line_height
        rows.append((text, height))
    return rows


REQUIRED_TEMPLATE_NAMES = {
    "billing_company",
    "billing_contact",
    "billing_email",
    "client_company",
    "contact_person",
    "currency",
    "email",
    "expire_date",
    "grand_total",
    "issuer_company_name",
    "issuer_contact_email",
    "issuer_contact_name",
    "issuer_signature",
    "line_items_start",
    "payment_terms",
    "project_name",
    "quote_date",
    "quote_no",
    "remarks_disclaimer",
    "subtotal_before_vat",
    "vat_amount",
}
OPTIONAL_TEMPLATE_NAMES = {"tax_label", "vat_rate"}


class TemplateValidationError(ValueError):
    def __init__(self, message: str, *, code: str):
        super().__init__(message)
        self.code = code


class PdfConversionError(RuntimeError):
    def __init__(self, message: str, *, code: str, retryable: bool = True):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


class PdfConversionBusyError(PdfConversionError):
    pass


class PdfConversionTimeoutError(PdfConversionError, TimeoutError):
    pass


def _description_row_height(description: str) -> float:
    """Return enough height for wrapped description text."""
    lines = str(description or "").splitlines() or [""]
    line_count = sum(max(1, ceil(len(line) / 24)) for line in lines)
    return min(409, max(24, 6 + line_count * 15))


def _adaptive_description_rows(
    description: str,
    text_width: float,
) -> list[tuple[str, float]]:
    """Keep long items visible without repeating their quantity or prices."""
    lines = [
        line
        for source_line in description.splitlines(keepends=True) or [""]
        for line in _wrap_text_to_points(
            source_line, width=text_width, font_size=10,
        )
    ]
    # Keep each chunk below the spreadsheet row-height limit.
    rows = []
    for start in range(0, len(lines), 24):
        chunk = lines[start : start + 24]
        text = "".join(chunk)
        rows.append((
            text,
            max(_description_row_height(text), 6 + len(chunk) * 15),
        ))
    return rows


def _label_start_column(labels: list[str]) -> int:
    """Return the first label column while preserving the amount column."""
    length = max((len(label) for label in labels), default=0)
    if length > 78:
        return 1
    if length > 58:
        return 2
    if length > 43:
        return 3
    if length > 28:
        return 4
    return 5


@contextmanager
def _libreoffice_conversion_slot() -> Iterator[None]:
    """Acquire one cross-process LibreOffice conversion slot."""
    lock_dir = Path(settings.QUOTATION_RENDER_LOCK_DIR)
    lock_dir.mkdir(parents=True, exist_ok=True)
    for slot in range(settings.QUOTATION_RENDER_CONCURRENCY):
        lock_path = lock_dir / f"slot-{slot}.lock"
        lock_file = lock_path.open("a+b")
        try:
            fcntl.flock(
                lock_file.fileno(),
                fcntl.LOCK_EX | fcntl.LOCK_NB,
            )
        except BlockingIOError:
            lock_file.close()
            continue
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
            lock_file.close()
        return
    raise PdfConversionBusyError(
        "LibreOffice conversion capacity is busy",
        code="libreoffice_busy",
    )


def _save_workbook_deterministic(workbook: Workbook) -> bytes:
    """Serialize an XLSX without wall-clock metadata or ZIP timestamps."""
    stable_modified = (
        workbook.properties.modified
        or workbook.properties.created
        or datetime(2000, 1, 1)
    )
    workbook.properties.modified = stable_modified.replace(microsecond=0)
    raw_output = BytesIO()
    archive = ZipFile(
        raw_output,
        "w",
        ZIP_DEFLATED,
        allowZip64=True,
    )
    ExcelWriter(workbook, archive).save()

    canonical_output = BytesIO()
    with ZipFile(BytesIO(raw_output.getvalue())) as source:
        with ZipFile(
            canonical_output,
            "w",
            ZIP_DEFLATED,
            allowZip64=True,
        ) as target:
            for source_info in source.infolist():
                target_info = ZipInfo(
                    source_info.filename,
                    date_time=(1980, 1, 1, 0, 0, 0),
                )
                target_info.compress_type = source_info.compress_type
                target_info.create_system = source_info.create_system
                target_info.external_attr = source_info.external_attr
                target_info.internal_attr = source_info.internal_attr
                target_info.comment = source_info.comment
                target.writestr(
                    target_info,
                    source.read(source_info.filename),
                )
    return canonical_output.getvalue()


def _add_defined_name(
    workbook: Workbook,
    name: str,
    cell_reference: str,
) -> None:
    workbook.defined_names.add(
        DefinedName(
            name,
            attr_text=f"'{DEFAULT_WORKSHEET}'!${cell_reference}",
        )
    )


def _build_managed_template_bytes(*, version: int) -> bytes:
    """Build one managed template version for creation or identification."""
    if version not in {1, DEFAULT_TEMPLATE_VERSION}:
        raise ValueError("unsupported managed template version")
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = DEFAULT_WORKSHEET
    sheet.sheet_view.showGridLines = False
    sheet.column_dimensions["A"].width = 9
    sheet.column_dimensions["B"].width = 30
    sheet.column_dimensions["C"].width = 10
    sheet.column_dimensions["D"].width = 15
    sheet.column_dimensions["E"].width = 12
    sheet.column_dimensions["F"].width = 16
    sheet.column_dimensions["G"].width = 17

    thin = Side(style="thin", color="94A3B8")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    header_fill = PatternFill("solid", fgColor="E2E8F0")

    sheet.merge_cells("A1:G1")
    sheet["A1"] = "OnePro Cloud Limited"
    sheet["A1"].font = Font(size=18, bold=True)
    sheet["A1"].alignment = Alignment(horizontal="center")
    sheet.merge_cells("A2:G2")
    sheet["A2"] = "Quotation"
    sheet["A2"].font = Font(size=16, bold=True, underline="single")
    sheet["A2"].alignment = Alignment(horizontal="center")

    labels = {
        "A4": "Quote No.",
        "F4": "Date",
        "F5": "Valid Till",
        "A6": "Ship to",
        "C6": "Contact",
        "E6": "Email",
        "A7": "Bill to",
        "C7": "Contact",
        "E7": "Email",
        "A8": "Project",
        "C8": "Payment Terms",
        "F8": "Currency",
    }
    for coordinate, label in labels.items():
        sheet[coordinate] = label
        sheet[coordinate].font = Font(bold=True)

    headers = [
        "Line",
        "Description",
        "Qty",
        "List Price",
        "Discount",
        "Net Unit Price",
        "Extended Price",
    ]
    for column, label in enumerate(headers, 1):
        cell = sheet.cell(row=10, column=column, value=label)
        cell.font = Font(bold=True)
        cell.fill = header_fill
        cell.border = border
        cell.alignment = Alignment(horizontal="center")
        item_cell = sheet.cell(row=11, column=column)
        item_cell.border = border
        item_cell.alignment = Alignment(
            horizontal="left" if column == 2 else "right",
            vertical="top",
            wrap_text=True,
        )

    sheet["F12"] = "Subtotal"
    if version == 1:
        sheet["F13"] = "Tax"
    else:
        sheet["E13"] = "Tax"
        sheet["F13"] = "Rate"
    sheet["F14"] = "Grand Total"
    for row in range(12, 15):
        if version >= DEFAULT_TEMPLATE_VERSION:
            sheet.cell(row=row, column=5).font = Font(bold=True)
            sheet.cell(row=row, column=5).border = border
        sheet.cell(row=row, column=6).font = Font(bold=True)
        sheet.cell(row=row, column=7).font = Font(bold=True)
        sheet.cell(row=row, column=6).border = border
        sheet.cell(row=row, column=7).border = border

    sheet["A16"] = "Remarks"
    sheet["A16"].font = Font(bold=True)
    sheet.merge_cells("B16:G16")
    sheet["B16"].alignment = Alignment(wrap_text=True, vertical="top")
    sheet["A18"] = "Prepared by"
    sheet["A18"].font = Font(bold=True)
    sheet["D18"] = "Email"
    sheet["D18"].font = Font(bold=True)
    sheet["D20"] = "Signature"
    sheet["D20"].font = Font(bold=True)
    sheet.merge_cells("E20:G22")

    names = {
        "issuer_company_name": "A1",
        "quote_no": "B4",
        "quote_date": "G4",
        "expire_date": "G5",
        "client_company": "B6",
        "contact_person": "D6",
        "email": "G6",
        "billing_company": "B7",
        "billing_contact": "D7",
        "billing_email": "G7",
        "project_name": "B8",
        "payment_terms": "D8",
        "currency": "G8",
        "line_items_start": "A11",
        "subtotal_before_vat": "G12",
        "vat_amount": "G13",
        "grand_total": "G14",
        "remarks_disclaimer": "B16",
        "issuer_contact_name": "B18",
        "issuer_contact_email": "E18",
        "issuer_signature": "E20",
    }
    if version >= DEFAULT_TEMPLATE_VERSION:
        names.update(
            {
                "tax_label": "E13",
                "vat_rate": "F13",
            }
        )
    for name, coordinate in names.items():
        _add_defined_name(workbook, name, coordinate)

    sheet.freeze_panes = "A10"
    sheet.print_area = "A1:G22"
    sheet.page_setup.orientation = "portrait"
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True

    stable_timestamp = datetime(2000, 1, 1)
    workbook.properties.created = stable_timestamp
    workbook.properties.modified = stable_timestamp
    return _save_workbook_deterministic(workbook)


def build_default_template_bytes() -> bytes:
    """Build the managed fallback template used on fresh deployments."""
    return _build_managed_template_bytes(version=DEFAULT_TEMPLATE_VERSION)


def _template_fingerprint(content: bytes) -> str:
    """Hash workbook semantics while ignoring generated timestamps."""
    workbook = load_workbook(BytesIO(content), read_only=False)
    try:
        stable_timestamp = datetime(2000, 1, 1)
        workbook.properties.created = stable_timestamp
        workbook.properties.modified = stable_timestamp
        normalized = _save_workbook_deterministic(workbook)
    finally:
        workbook.close()
    return sha256(normalized).hexdigest()


def _is_legacy_managed_template(template: QuotationTemplate) -> bool:
    """Identify the shipped v1 template by immutable workbook content."""
    if template.version != 1 or template.name not in {
        LEGACY_DEFAULT_TEMPLATE_NAME,
        DEFAULT_TEMPLATE_NAME,
    }:
        return False
    try:
        content = template_path(template).read_bytes()
        expected = _build_managed_template_bytes(version=1)
        return _template_fingerprint(content) == _template_fingerprint(expected)
    except (OSError, TemplateValidationError):
        return False


def validate_template_bytes(content: bytes) -> None:
    max_bytes = settings.QUOTATION_MAX_TEMPLATE_BYTES
    if not content.startswith(b"PK\x03\x04"):
        raise TemplateValidationError(
            "Quotation template is not an XLSX file",
            code="template_invalid_signature",
        )
    if len(content) > max_bytes:
        raise TemplateValidationError(
            "Quotation template exceeds the size limit",
            code="template_too_large",
        )
    try:
        with ZipFile(BytesIO(content)) as archive:
            members = archive.infolist()
            member_names = {member.filename for member in members}
    except BadZipFile as exc:
        raise TemplateValidationError(
            "Quotation template is not a valid ZIP container",
            code="template_invalid_zip",
        ) from exc
    expanded_bytes = sum(member.file_size for member in members)
    if expanded_bytes > settings.QUOTATION_MAX_TEMPLATE_EXPANDED_BYTES:
        raise TemplateValidationError(
            "Quotation template expands beyond the size limit",
            code="template_expanded_too_large",
        )
    if "xl/vbaProject.bin" in member_names:
        raise TemplateValidationError(
            "Macro-enabled quotation templates are not allowed",
            code="template_macros_forbidden",
        )
    if any(name.startswith("xl/externalLinks/") for name in member_names):
        raise TemplateValidationError(
            "External workbook links are not allowed",
            code="template_external_links_forbidden",
        )
    if "xl/connections.xml" in member_names:
        raise TemplateValidationError(
            "External workbook connections are not allowed",
            code="template_external_connections_forbidden",
        )
    try:
        workbook = load_workbook(BytesIO(content), read_only=False)
    except Exception as exc:
        raise TemplateValidationError(
            "Quotation template cannot be opened",
            code="template_unreadable",
        ) from exc
    has_worksheet = DEFAULT_WORKSHEET in workbook.sheetnames
    available_names = set(workbook.defined_names)
    workbook.close()
    if not has_worksheet:
        raise TemplateValidationError(
            "Quotation template is missing the Quotation worksheet",
            code="template_worksheet_missing",
        )
    missing = sorted(REQUIRED_TEMPLATE_NAMES - available_names)
    if missing:
        message = "Quotation template is missing named ranges: "
        message += ", ".join(missing)
        raise TemplateValidationError(
            message,
            code="template_named_ranges_missing",
        )


def ensure_default_template(*, created_by=None) -> QuotationTemplate:
    active = (
        QuotationTemplate.objects.filter(status=QuotationTemplateStatus.ACTIVE)
        .order_by("-version", "id")
        .first()
    )
    if active is not None and not _is_legacy_managed_template(active):
        return active

    content = build_default_template_bytes()
    validate_template_bytes(content)
    template = QuotationTemplate(
        name=DEFAULT_TEMPLATE_NAME,
        version=DEFAULT_TEMPLATE_VERSION,
        content_hash=sha256(content).hexdigest(),
        status=QuotationTemplateStatus.ACTIVE,
        created_by=created_by,
    )
    template.storage_key = template_storage_key(template.id)
    write_document_atomic(content, template.storage_key)
    try:
        with transaction.atomic():
            current = (
                QuotationTemplate.objects.select_for_update()
                .filter(status=QuotationTemplateStatus.ACTIVE)
                .order_by("-version", "id")
                .first()
            )
            if current is not None and not _is_legacy_managed_template(current):
                selected = current
            else:
                existing = (
                    QuotationTemplate.objects.select_for_update()
                    .filter(
                        name=DEFAULT_TEMPLATE_NAME,
                        version=DEFAULT_TEMPLATE_VERSION,
                    )
                    .first()
                )
                if (
                    existing is not None
                    and existing.content_hash != template.content_hash
                ):
                    raise TemplateValidationError(
                        "Managed default template version conflicts with "
                        "different content",
                        code="default_template_version_conflict",
                    )
                if current is not None:
                    current.status = QuotationTemplateStatus.ARCHIVED
                    current.save(
                        update_fields=["status", "updated_at"],
                    )
                if existing is not None:
                    existing.status = QuotationTemplateStatus.ACTIVE
                    existing.save(
                        update_fields=["status", "updated_at"],
                    )
                    selected = existing
                else:
                    template.save(force_insert=True)
                    selected = template
    except IntegrityError:
        delete_document(template.storage_key)
        active = (
            QuotationTemplate.objects.filter(
                status=QuotationTemplateStatus.ACTIVE,
            )
            .order_by("-version", "id")
            .first()
        )
        if active is not None:
            return active
        raise
    except Exception:
        delete_document(template.storage_key)
        raise
    if selected.pk != template.pk:
        delete_document(template.storage_key)
    return selected


def register_template_version(
    *,
    name: str,
    version: int,
    content: bytes,
    status: str,
    created_by=None,
) -> QuotationTemplate:
    """Validate and atomically register an immutable XLSX template."""
    validate_template_bytes(content)
    template = QuotationTemplate(
        name=name,
        version=version,
        content_hash=sha256(content).hexdigest(),
        status=status,
        created_by=created_by,
    )
    template.storage_key = template_storage_key(template.id)
    write_document_atomic(content, template.storage_key)
    try:
        with transaction.atomic():
            if status == QuotationTemplateStatus.ACTIVE:
                QuotationTemplate.objects.filter(
                    status=QuotationTemplateStatus.ACTIVE,
                ).update(status=QuotationTemplateStatus.ARCHIVED)
            template.save(force_insert=True)
    except Exception:
        delete_document(template.storage_key)
        raise
    return template


def template_path(template: QuotationTemplate) -> Path:
    path = resolve_document_path(template.storage_key)
    if not path.is_file():
        raise TemplateValidationError(
            "Quotation template file is missing",
            code="template_file_missing",
        )
    content = path.read_bytes()
    validate_template_bytes(content)
    if sha256(content).hexdigest() != template.content_hash:
        raise TemplateValidationError(
            "Quotation template hash does not match its version",
            code="template_hash_mismatch",
        )
    return path


def _defined_cell(workbook, name: str):
    definition = workbook.defined_names.get(name)
    destinations = list(definition.destinations) if definition else []
    if len(destinations) != 1:
        raise TemplateValidationError(
            f"Named range {name} must point to one cell",
            code="template_named_range_invalid",
        )
    sheet_name, coordinate = destinations[0]
    return workbook[sheet_name], coordinate.replace("$", "")


def _copy_row_style(sheet, source_row: int, target_row: int) -> None:
    for column in range(1, sheet.max_column + 1):
        source = sheet.cell(row=source_row, column=column)
        target = sheet.cell(row=target_row, column=column)
        if source.has_style:
            target._style = copy(source._style)
        target.number_format = source.number_format
        target.alignment = copy(source.alignment)
        target.protection = copy(source.protection)
    source_height = sheet.row_dimensions[source_row].height
    sheet.row_dimensions[target_row].height = source_height


def _insert_rows_preserving_layout(
    workbook,
    sheet,
    row: int,
    amount: int,
) -> None:
    """Insert template rows and move layout metadata openpyxl leaves stale."""
    shifted_dimensions = []
    for dimension_row, dimension in list(sheet.row_dimensions.items()):
        if dimension_row < row:
            continue
        shifted = copy(dimension)
        shifted.index = dimension_row + amount
        shifted_dimensions.append((dimension_row, shifted))

    shifted_merges = []
    for merged_range in list(sheet.merged_cells.ranges):
        if merged_range.max_row < row:
            continue
        current = CellRange(str(merged_range))
        sheet.unmerge_cells(str(merged_range))
        if current.min_row >= row:
            current.shift(row_shift=amount)
        else:
            current.max_row += amount
        shifted_merges.append(str(current))

    sheet.insert_rows(row, amount=amount)
    for dimension_row, _dimension in shifted_dimensions:
        del sheet.row_dimensions[dimension_row]
    for _dimension_row, dimension in shifted_dimensions:
        sheet.row_dimensions[dimension.index] = dimension
    for merged_range in shifted_merges:
        sheet.merge_cells(merged_range)

    for drawing in [*sheet._images, *sheet._charts]:
        anchor = drawing.anchor
        if isinstance(anchor, str):
            anchor_row, anchor_column = coordinate_to_tuple(anchor)
            if anchor_row >= row:
                drawing.anchor = (
                    f"{get_column_letter(anchor_column)}" f"{anchor_row + amount}"
                )
            continue
        for marker_name in ("_from", "to"):
            marker = getattr(anchor, marker_name, None)
            if marker is not None and marker.row >= row - 1:
                marker.row += amount

    template_names = REQUIRED_TEMPLATE_NAMES | OPTIONAL_TEMPLATE_NAMES
    for name in template_names:
        definition = workbook.defined_names.get(name)
        destinations = list(definition.destinations) if definition else []
        if len(destinations) != 1:
            continue
        sheet_name, coordinate = destinations[0]
        if sheet_name != sheet.title:
            continue
        target = CellRange(coordinate.replace("$", ""))
        if target.min_row < row:
            continue
        target.shift(row_shift=amount)
        sheet_reference = quote_sheetname(sheet.title)
        cell_reference = absolute_coordinate(str(target))
        definition.attr_text = f"{sheet_reference}!{cell_reference}"


def _signature_image(data_url: str) -> SpreadsheetImage | None:
    if not data_url:
        return None
    try:
        header, encoded = data_url.split(",", 1)
    except ValueError as exc:
        raise TemplateValidationError(
            "Quotation signature is not a data URL",
            code="signature_invalid",
        ) from exc
    allowed_headers = {
        "data:image/jpeg;base64",
        "data:image/jpg;base64",
        "data:image/png;base64",
    }
    if header.lower() not in allowed_headers:
        raise TemplateValidationError(
            "Quotation signature must be a PNG or JPEG data URL",
            code="signature_type_invalid",
        )
    max_encoded_bytes = ((settings.QUOTATION_MAX_SIGNATURE_BYTES + 2) // 3) * 4
    if len(encoded) > max_encoded_bytes:
        raise TemplateValidationError(
            "Quotation signature exceeds the size limit",
            code="signature_too_large",
        )
    try:
        image_bytes = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise TemplateValidationError(
            "Quotation signature contains invalid base64 data",
            code="signature_invalid",
        ) from exc
    if len(image_bytes) > settings.QUOTATION_MAX_SIGNATURE_BYTES:
        raise TemplateValidationError(
            "Quotation signature exceeds the size limit",
            code="signature_too_large",
        )
    try:
        with PillowImage.open(BytesIO(image_bytes)) as image:
            image.verify()
        with PillowImage.open(BytesIO(image_bytes)) as image:
            width, height = image.size
            image_format = image.format
    except (OSError, UnidentifiedImageError) as exc:
        raise TemplateValidationError(
            "Quotation signature image is invalid",
            code="signature_invalid",
        ) from exc
    if image_format not in {"JPEG", "PNG"} or width > 4000 or height > 4000:
        raise TemplateValidationError(
            "Quotation signature image dimensions are invalid",
            code="signature_dimensions_invalid",
        )
    image = SpreadsheetImage(BytesIO(image_bytes))
    scale = min(180 / image.width, 60 / image.height, 1)
    image.width = round(image.width * scale)
    image.height = round(image.height * scale)
    return image


def _image_anchor(
    *,
    row: int,
    column: int,
    width: int,
    height: int,
) -> TwoCellAnchor:
    """Return an image anchor supported by Excel-compatible web viewers."""
    emu_per_pixel = 9525
    return TwoCellAnchor(
        editAs="oneCell",
        _from=AnchorMarker(row=row, col=column),
        to=AnchorMarker(
            row=row,
            col=column,
            rowOff=height * emu_per_pixel,
            colOff=width * emu_per_pixel,
        ),
    )


def render_quotation_xlsx(
    template: QuotationTemplate,
    snapshot: dict,
    *,
    renderer_version: str = CURRENT_RENDERER_VERSION,
) -> bytes:
    """Render the spreadsheet using the live quotation preview layout."""
    del template
    unified_layouts = {
        CURRENT_RENDERER_VERSION: PRE_UNIFIED_TAX_LABEL_RENDERER_VERSION,
        UNIFIED_TAX_FIXED_RENDERER_VERSION: FIXED_SPACING_RENDERER_VERSION,
        UNIFIED_TAX_IMPORTED_RENDERER_VERSION: (
            MANUAL_ADAPTIVE_RENDERER_VERSION
        ),
    }
    unified_tax_labels = renderer_version in unified_layouts
    renderer_version = unified_layouts.get(renderer_version, renderer_version)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = DEFAULT_WORKSHEET
    sheet.sheet_view.showGridLines = False
    items = list(snapshot.get("items") or [])
    completed_items = [
        item
        for item in items
        if item.get("description")
        or item.get("name")
        or Decimal(str(item.get("list_price") or 0)) > 0
    ]
    def section_shows_discount(section_items):
        completed = [
            item
            for item in section_items
            if item.get("description")
            or item.get("name")
            or Decimal(str(item.get("list_price") or 0)) > 0
        ]
        return not completed or any(
            Decimal(str(item.get("discount_percent") or 0)) != 0
            for item in completed
        )

    section_discount_states = [
        section_shows_discount(
            [
                item
                for item in items
                if (item.get("type") == "Software")
                == (section_type == "Software")
            ]
        )
        for section_type in ("Software", "Other")
    ]
    show_discount = any(section_discount_states)
    widths = (
        (12, 24, 8, 12, 10, 17, 17)
        if show_discount
        else (12, 32, 8, 8, 8, 9, 23)
    )
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width

    thin = Side(style="thin", color="CBD5E1")
    dark = Side(style="thin", color="0F172A")
    cell_border = Border(left=thin, right=thin, top=thin, bottom=thin)
    dark_border = Border(left=dark, right=dark, top=dark, bottom=dark)
    bottom_border = Border(bottom=dark)
    header_fill = PatternFill("solid", fgColor="E2E8F0")
    muted_fill = PatternFill("solid", fgColor="F8FAFC")
    no_fill = PatternFill(fill_type=None)
    font = Font(name="Arial", size=10, color="0F172A")
    bold = Font(name="Arial", size=10, bold=True, color="0F172A")

    def style_range(row: int, start: int = 1, end: int = 7, **kwargs):
        for column in range(start, end + 1):
            cell = sheet.cell(row=row, column=column)
            if adaptive_spacing and cell.data_type == "f":
                cell.data_type = "s"
            cell.font = kwargs.get("font", font)
            cell.fill = kwargs.get("fill", no_fill)
            cell.border = kwargs.get("border", Border())
            cell.alignment = kwargs.get(
                "alignment",
                Alignment(vertical="center", wrap_text=True),
            )

    def merged(row: int, start: int, end: int, value="", **kwargs):
        sheet.merge_cells(
            start_row=row,
            start_column=start,
            end_row=row,
            end_column=end,
        )
        cell = sheet.cell(row=row, column=start, value=value)
        style_range(row, start, end, **kwargs)
        cell.font = kwargs.get("font", font)
        cell.alignment = kwargs.get(
            "alignment", Alignment(vertical="center", wrap_text=True)
        )
        return cell

    def fit_row(
        row: int,
        content,
        *,
        width: int,
        minimum: float = 18,
        line_height: float = 12,
    ) -> None:
        height = 6 + estimate_wrapped_lines(str(content), width=width) * (
            line_height
        )
        sheet.row_dimensions[row].height = max(
            sheet.row_dimensions[row].height or minimum,
            minimum,
            height,
        )

    def value(key: str, fallback=""):
        result = snapshot.get(key)
        return fallback if result in (None, "") else result

    is_imported_quotation = snapshot.get("source_type") == "document_import"
    adaptive_spacing = (
        renderer_version == PRE_UNIFIED_TAX_LABEL_RENDERER_VERSION
        or (
            renderer_version == MANUAL_ADAPTIVE_RENDERER_VERSION
            and not is_imported_quotation
        )
    )
    section_gaps = []
    normal_gap = 15

    def spacer(row: int, old_height: float, *, extra=False) -> None:
        merged(row, 1, 7, "")
        dimension = sheet.row_dimensions[row]
        dimension.height = old_height
        if adaptive_spacing:
            if extra:
                dimension.hidden = True
            else:
                dimension.height = normal_gap
                section_gaps.append(row)

    def issuer_value(key: str, fallback=""):
        if is_imported_quotation:
            return value(key)
        return value(key, fallback)

    def number_text(value_):
        if value_ in (None, ""):
            return ""
        return format(Decimal(str(value_)).normalize(), "f")

    def numeric_value(value_, *, decimal_places=2):
        if value_ in (None, ""):
            return None
        rounded = Decimal(str(value_)).quantize(
            Decimal(1).scaleb(-decimal_places),
            rounding=ROUND_HALF_UP,
        )
        if rounded == rounded.to_integral():
            return int(rounded)
        return float(rounded)

    def numeric_format(
        value_,
        *,
        decimal_places=2,
        grouped=False,
        suffix="",
    ):
        rounded = Decimal(str(value_ or 0)).quantize(
            Decimal(1).scaleb(-decimal_places),
            rounding=ROUND_HALF_UP,
        )
        places = max(-rounded.normalize().as_tuple().exponent, 0)
        pattern = "#,##0" if grouped else "0"
        if places:
            pattern += "." + ("0" * places)
        if suffix:
            pattern += f'"{suffix}"'
        return pattern

    def entered_cell(source, field, fallback, *, grouped=False, suffix=""):
        raw = entered_value(source, field, fallback)
        if raw is None:
            return None
        value_ = Decimal(raw)
        digits = max(0, -value_.as_tuple().exponent)
        pattern = ("#,##0" if grouped else "0") + ("." + "0" * digits if digits else "")
        if suffix:
            pattern += f'"{suffix}"'
        if len(value_.as_tuple().digits) > 15:
            return (entered_value(source, field, fallback, grouped=grouped) + suffix, "@")
        return (numeric_value(value_, decimal_places=digits), pattern)

    def money(value_):
        if value_ in (None, "", 0, 0.0):
            return None
        amount = Decimal(str(value_))
        if not amount:
            return None
        return numeric_value(amount)

    for row in range(1, 100):
        sheet.row_dimensions[row].height = 18

    logo_path = Path(__file__).resolve().parent.parent / "assets" / (
        "onepro-logo.png"
    )
    logo = SpreadsheetImage(logo_path)
    logo_ratio = logo.height / logo.width
    logo.width = 132
    logo.height = round(132 * logo_ratio)
    logo.anchor = _image_anchor(
        row=0,
        column=0,
        width=logo.width,
        height=logo.height,
    )
    sheet.add_image(logo)

    sheet.row_dimensions[1].height = 60
    sheet.row_dimensions[2].height = 24
    sheet.row_dimensions[3].height = 28
    merged(1, 1, 7, "")
    merged(
        2,
        1,
        7,
        value("issuer_company_name"),
        font=Font(name="Arial", size=18, bold=True, color="0F172A"),
        alignment=Alignment(
            horizontal="center",
            vertical="center",
            wrap_text=True,
        ),
    )
    fit_row(
        2,
        value("issuer_company_name"),
        width=50,
        minimum=24,
        line_height=24,
    )
    merged(
        3,
        1,
        7,
        "Quotation",
        font=Font(
            name="Arial",
            size=22,
            bold=True,
            underline="single",
            color="0F172A",
        ),
        alignment=Alignment(horizontal="center", vertical="center"),
    )
    spacer(4, 15)
    spacer(5, 18, extra=True)

    right_details = (
        (6, "Date:", value("quote_date")),
        (7, "Quote No.:", value("quote_no")),
        (8, "Quote Valid Till:", value("expire_date")),
    )
    for row, label, content in right_details:
        sheet.cell(row, 6, label)
        sheet.cell(row, 7, content)
        style_range(
            row,
            6,
            6,
            font=bold,
            alignment=Alignment(horizontal="right", vertical="center"),
        )
        fit_row(row, content, width=16)
        style_range(
            row,
            7,
            7,
            border=bottom_border,
            alignment=Alignment(
                horizontal="right",
                vertical="center",
                wrap_text=True,
            ),
        )

    merged(
        7,
        1,
        2,
        "Ship to",
        font=bold,
        fill=header_fill,
        border=dark_border,
        alignment=Alignment(horizontal="center", vertical="center"),
    )
    customer_details = (
        (8, "Company :", value("client_company")),
        (9, "Name :", value("contact_person")),
        (10, "Email :", value("email")),
    )
    for row, label, content in customer_details:
        text = f"{label} {content}"
        merged(
            row,
            1,
            2,
            text,
            border=dark_border,
        )
        fit_row(row, text, width=32)
    spacer(11, 9)
    merged(
        12,
        1,
        2,
        "Bill to:",
        font=bold,
        fill=header_fill,
        border=dark_border,
        alignment=Alignment(horizontal="center", vertical="center"),
    )
    billing_details = (
        (
            13,
            "Company :",
            issuer_value("billing_company", value("client_company")),
        ),
        (
            14,
            "Name :",
            issuer_value("billing_contact", value("contact_person")),
        ),
        (15, "Email :", issuer_value("billing_email", value("email"))),
    )
    for row, label, content in billing_details:
        text = f"{label} {content}"
        merged(
            row,
            1,
            2,
            text,
            border=dark_border,
        )
        fit_row(row, text, width=32)
    spacer(16, 12)
    spacer(17, 12, extra=True)

    meta_headers = (
        "Contact Person",
        "Email",
        "Project",
        "Payment Terms",
        "Currency",
    )
    meta_values = [
        issuer_value("issuer_contact_name", value("contact_person")),
        issuer_value("issuer_contact_email", value("email")),
        issuer_value("project_name", "-"),
        issuer_value("payment_terms", "-"),
        value("currency"),
    ]
    meta_positions = ((1, 1), (2, 2), (3, 5), (6, 6), (7, 7))
    meta_font = Font(name="Arial", size=9, bold=True, color="0F172A")
    for content, (start, end) in zip(meta_headers, meta_positions):
        merged(
            18,
            start,
            end,
            content,
            font=meta_font,
            fill=header_fill,
            border=cell_border,
        )
    sheet.cell(19, 1, meta_values[0])
    sheet.cell(19, 2, meta_values[1])
    merged(19, 3, 5, meta_values[2])
    sheet.cell(19, 6, meta_values[3])
    sheet.cell(19, 7, meta_values[4])
    style_range(19, border=cell_border)
    for cell in sheet[19]:
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    meta_widths = (10, 27, 34, 15, 16)
    for content, width in zip(meta_values, meta_widths):
        fit_row(19, content, width=width)
    spacer(20, 15)

    groups = (
        (
            "Software",
            [item for item in items if item.get("type") == "Software"],
            1,
            snapshot.get("software_subtotal"),
        ),
        (
            "Others",
            [item for item in items if item.get("type") != "Software"],
            1,
            snapshot.get("others_subtotal"),
        ),
    )
    subtotal_labels = (
        "Software subscription subtotal:",
        "Others Subtotal:",
    )
    subtotal_label_start = _label_start_column(list(subtotal_labels))
    if snapshot.get("hide_zero_vat_subtotal") and not show_discount:
        subtotal_label_start = min(subtotal_label_start, 3)
    row = 21
    headers = (
        "Item",
        "Description",
        "Qty",
        "List Price",
        "Discount (%)",
        "Discounted Price",
        "Extended Price",
    )
    description_width = (widths[1] * 8.5 + 5) * 0.75 - 8
    for group_index, (section, section_items, minimum, subtotal) in enumerate(
        groups
    ):
        section_show_discount = section_discount_states[group_index]
        merged(
            row,
            1,
            7,
            section,
            font=Font(name="Arial", size=11, bold=True),
            fill=header_fill,
            border=cell_border,
        )
        row += 1
        for column, header in enumerate(headers, 1):
            sheet.cell(row, column, header)
        if not section_show_discount:
            sheet.merge_cells(start_row=row, start_column=4, end_row=row, end_column=6)
        style_range(
            row,
            font=bold,
            fill=muted_fill,
            border=cell_border,
            alignment=Alignment(
                horizontal="center",
                vertical="center",
                wrap_text=True,
            ),
        )
        row += 1
        rows = section_items + [
            {} for _ in range(max(minimum - len(section_items), 0))
        ]
        for index, item in enumerate(rows, 1):
            description = item.get("description") or item.get("name") or ""
            description_rows = (
                _adaptive_description_rows(str(description), description_width)
                if adaptive_spacing
                else [(description, _description_row_height(description))]
            )
            first_description, height = description_rows[0]
            discount_value = item.get("discount_percent") or 0
            has_item_discount = Decimal(str(discount_value)) != 0
            values = [
                index if description else "",
                first_description,
                numeric_value(item.get("qty")) if description else None,
                money(item.get("list_price")) if description else None,
                (
                    numeric_value(
                        item.get("discount_percent") or 0,
                        decimal_places=4,
                    )
                    if description and section_show_discount and has_item_discount
                    else None
                ),
                numeric_value(item.get("net_unit_price"), decimal_places=4) if description and item.get("net_unit_price") else None,
                money(item.get("extended_price")) if description else None,
            ]
            for column, content in enumerate(values, 1):
                sheet.cell(row, column, content)
            if not section_show_discount:
                sheet.merge_cells(
                    start_row=row,
                    start_column=4,
                    end_row=row,
                    end_column=6,
                )
            style_range(row, border=cell_border)
            sheet.row_dimensions[row].height = height
            for column in (1, 3, 5):
                sheet.cell(row, column).alignment = Alignment(
                    horizontal="center",
                    vertical="center",
                    wrap_text=True,
                )
            sheet.cell(row, 3).number_format = numeric_format(
                item.get("qty"),
            )
            if section_show_discount and has_item_discount:
                sheet.cell(row, 5).number_format = numeric_format(
                    discount_value,
                    decimal_places=4,
                    suffix="%",
                )
            for column in (4, 6, 7):
                sheet.cell(row, column).alignment = Alignment(
                    horizontal="right",
                    vertical="center",
                )
            for column, field in (
                (4, "list_price"),
                (6, "net_unit_price"),
                (7, "extended_price"),
            ):
                sheet.cell(row, column).number_format = numeric_format(
                    item.get(field),
                    decimal_places=4 if field == "net_unit_price" else 2,
                    grouped=True,
                )
            if description:
                for column, field, grouped, suffix in (
                    (3, "qty", False, ""), (4, "list_price", True, ""),
                    (5, "discount_percent", False, "%"),
                ):
                    if column == 5 and not section_show_discount:
                        continue
                    original = entered_cell(item, field, item.get(field), grouped=grouped, suffix=suffix)
                    if original is not None:
                        cell = sheet.cell(row, column)
                        cell.value, cell.number_format = original
            row += 1
            for continuation, height in description_rows[1:]:
                sheet.cell(row, 2, continuation)
                if not section_show_discount:
                    sheet.merge_cells(
                        start_row=row,
                        start_column=4,
                        end_row=row,
                        end_column=6,
                    )
                style_range(row, border=cell_border)
                sheet.row_dimensions[row].height = height
                row += 1
        subtotal_label = (
            "Software subscription subtotal:"
            if section == "Software"
            else "Others Subtotal:"
        )
        for column in range(1, subtotal_label_start):
            sheet.cell(row, column).border = Border()
        sheet.merge_cells(
            start_row=row,
            start_column=subtotal_label_start,
            end_row=row,
            end_column=6,
        )
        sheet.cell(row, subtotal_label_start, subtotal_label)
        sheet.cell(row, 7, money(subtotal))
        sheet.cell(row, 7).number_format = numeric_format(
            subtotal,
            grouped=True,
        )
        style_range(
            row,
            subtotal_label_start,
            7,
            font=bold,
            border=cell_border,
            alignment=Alignment(horizontal="right", vertical="center"),
        )
        row += 1
        spacer(row, 15)
        row += 1

    vat_amount = Decimal(str(snapshot.get("vat_amount") or 0))
    deduction_amount = Decimal(
        str(snapshot.get("deduction_amount") or 0)
    )
    uses_current_layout = renderer_version in {
        PRE_UNIFIED_TAX_LABEL_RENDERER_VERSION,
        MANUAL_ADAPTIVE_RENDERER_VERSION,
        FIXED_SPACING_RENDERER_VERSION,
        PRE_FOOTER_PAGINATION_RENDERER_VERSION,
        PRE_VAT_LABEL_RENDERER_VERSION,
    }
    totals = []
    if (
        not uses_current_layout
        or not snapshot.get("hide_zero_vat_subtotal", False)
        or Decimal(str(snapshot.get("vat_rate") or 0))
    ):
        tax_label = value("tax_label")
        subtotal_label = f"Subtotal before {tax_label}:"
        if unified_tax_labels:
            tax_label = " ".join(str(tax_label).split()) or "VAT"
            if tax_label.upper() == "VAT":
                tax_label = "VAT"
            subtotal_label = f"Subtotal (excl. {tax_label}):"
        elif (
            renderer_version in {
                PRE_UNIFIED_TAX_LABEL_RENDERER_VERSION,
                MANUAL_ADAPTIVE_RENDERER_VERSION,
                FIXED_SPACING_RENDERER_VERSION,
                PRE_FOOTER_PAGINATION_RENDERER_VERSION,
            }
            and str(tax_label).strip().upper() == "VAT"
        ):
            subtotal_label = "Subtotal (excl. VAT):"
        totals.append((
            subtotal_label,
            snapshot.get("subtotal_before_vat"),
        ))
    if vat_amount:
        totals.append(
            (
                f"{value('tax_label')} Amount "
                f"({entered_value(snapshot, 'vat_rate', value('vat_rate', 0)) or number_text(value('vat_rate', 0))}%):",
                vat_amount,
            )
        )
    if deduction_amount:
        totals.append(("Deduction Amount:", deduction_amount))
    custom_amount = snapshot.get("custom_total_amount")
    custom_label = snapshot.get("custom_total_label") or ""
    has_custom_total = bool(snapshot.get("input_decimals") and (custom_label or Decimal(str(custom_amount or 0))))
    if has_custom_total:
        custom_currency = snapshot.get("custom_total_currency") or snapshot.get("currency") or ""
        totals.append((f"{custom_label or 'Total'} ({custom_currency}):", custom_amount))
    totals.append(("Grand Total:", snapshot.get("grand_total")))

    total_label_start = _label_start_column(
        [*subtotal_labels, *(label for label, _amount in totals)],
    )
    total_label_width = sum(widths[total_label_start - 1 : 6])
    for idx, (label, amount) in enumerate(totals):
        sheet.merge_cells(
            start_row=row,
            start_column=total_label_start,
            end_row=row,
            end_column=6,
        )
        sheet.cell(row, total_label_start, label)
        sheet.cell(row, 7, money(amount))
        sheet.cell(row, 7).number_format = numeric_format(
            amount,
            grouped=True,
        )
        field = (
            "deduction_amount" if label == "Deduction Amount:"
            else "custom_total_amount" if has_custom_total and idx == len(totals) - 2
            else None
        )
        if field:
            original = entered_cell(snapshot, field, amount, grouped=True)
            if original is not None:
                cell = sheet.cell(row, 7)
                cell.value, cell.number_format = original
        style_range(
            row,
            total_label_start,
            7,
            font=bold,
            border=cell_border,
            alignment=Alignment(horizontal="right", vertical="center"),
        )
        if unified_tax_labels and (
            label.startswith("Subtotal (excl. ")
            or label.startswith(f"{value('tax_label')} Amount (")
        ):
            sheet.cell(row, total_label_start).alignment = Alignment(
                horizontal="right", vertical="center", shrink_to_fit=True,
            )
        fit_row(
            row,
            label,
            width=max(1, int(total_label_width)),
        )
        row += 1
    spacer(row, 9)
    row += 1
    if not adaptive_spacing:
        spacer(row, 9)
        row += 1
    notes = str(value("remarks_disclaimer"))
    notes_line_height = 12
    if renderer_version == PREVIOUS_RENDERER_VERSION:
        notes_line_height = 9
    page_width = 595 - (
        sheet.page_margins.left + sheet.page_margins.right
    ) * 72
    column_unit_pixels = 8.5 if uses_current_layout else 7
    # LibreOffice renders one Excel column-width unit at about 8.5 pixels.
    sheet_width = sum(
        (width * column_unit_pixels + 5) * 0.75 for width in widths
    )
    if renderer_version == LEGACY_RENDERER_VERSION:
        notes_font_size = 9
        wrapped_notes = [
            wrapped_line
            for line in (
                notes.replace("\r\n", "\n").replace("\r", "\n").split("\n")
                or [""]
            )
            for wrapped_line in (
                textwrap.wrap(
                    line,
                    width=60,
                    replace_whitespace=False,
                    drop_whitespace=False,
                    break_on_hyphens=False,
                )
                or [""]
            )
        ]
        note_min_height = 30
        title_font = bold
    else:
        notes_font_size = (
            ADAPTIVE_DISCLAIMER_FONT_SIZE if adaptive_spacing
            else DEFAULT_DISCLAIMER_FONT_SIZE
        )
        # ponytail: average glyph width; measured font metrics if fonts change.
        notes_wrap_width = page_width / (notes_font_size * 0.45)
        source_lines = (
            notes.replace("\r\n", "\n").replace("\r", "\n").split("\n")
            or [""]
        )
        if adaptive_spacing:
            source_lines = _normalize_disclaimer_spacing(source_lines)
        wrapped_notes = [
            wrapped_line
            for line in source_lines
            for wrapped_line in _wrap_disclaimer_line(
                line,
                width=notes_wrap_width,
            )
        ]
        note_min_height = (
            9 if renderer_version == PREVIOUS_RENDERER_VERSION else 18
        )
        title_font = Font(
            name="Arial",
            size=9 if adaptive_spacing else 8.25,
            bold=True,
            color="0F172A",
        )
    if uses_current_layout:
        notes_rows = _current_disclaimer_rows(
            source_lines,
            text_width=sheet_width - 12,
            font_size=notes_font_size,
        )
    else:
        # Give each line its own row so unused height cannot collect.
        chunk_size = 1 if renderer_version == PREVIOUS_RENDERER_VERSION else 6
        notes_rows = [
            (
                "\n".join(chunk),
                max(note_min_height, len(chunk) * notes_line_height),
            )
            for chunk in (
                wrapped_notes[index : index + chunk_size]
                for index in range(0, len(wrapped_notes), chunk_size)
            )
        ]
    page_height = 842 - (
        sheet.page_margins.top + sheet.page_margins.bottom
    ) * 72
    page_scale = min(1, page_width / sheet_width)
    page_capacity = page_height / page_scale

    def row_height(index: int) -> float:
        dimension = sheet.row_dimensions[index]
        return (
            0 if dimension.hidden
            else dimension.height or sheet.sheet_format.defaultRowHeight
        )

    def page_space(start_row: int, end_row: int) -> tuple[int, float]:
        remaining = page_capacity
        for row_index in range(start_row, end_row):
            height = row_height(row_index)
            if height > remaining:
                start_row = row_index
                remaining = page_capacity
            remaining -= height
        return start_row, remaining

    notes_title_row = row
    title_height = 18
    last_note_row = None
    merged(
        row,
        1,
        7,
        "Additional Notes & Disclaimers:",
        font=title_font,
    )
    sheet.row_dimensions[row].height = title_height
    row += 1
    for index, (notes_text, notes_height) in enumerate(notes_rows):
        notes_border = Border(
            left=thin,
            right=thin,
            top=thin if index == 0 else Side(style=None),
            bottom=(
                thin
                if index == len(notes_rows) - 1
                else Side(style=None)
            ),
        )
        merged(
            row,
            1,
            7,
            notes_text,
            font=Font(
                name="Arial",
                size=notes_font_size,
                color="334155",
            ),
            border=notes_border,
            fill=muted_fill,
            alignment=Alignment(vertical="top", wrap_text=True),
        )
        sheet.row_dimensions[row].height = notes_height
        if notes_text.strip():
            last_note_row = row
        row += 1
    signing_gap = row
    for _ in range(1 if adaptive_spacing else 2):
        spacer(row, 12)
        row += 1
    acceptance_row = row
    merged(
        row,
        1,
        7,
        "To indicate Customer acceptance of this quotation, please sign "
        "below and return one copy of this quotation to OnePro Cloud.",
    )
    sheet.row_dimensions[row].height = 24
    row += 1
    merged(row, 1, 7, "")
    signature_spacer_row = row
    sheet.row_dimensions[row].height = 24
    row += 1
    merged(row, 1, 3, "")
    merged(row, 4, 4, "")
    issuer_company_name = str(value("issuer_company_name"))
    merged(row, 5, 7, issuer_company_name, font=bold)
    fit_row(row, issuer_company_name, width=42)
    row += 1
    signature_row = row
    merged(
        row,
        1,
        3,
        "________________________",
        alignment=Alignment(vertical="bottom"),
    )
    merged(
        row,
        5,
        7,
        "________________________",
        alignment=Alignment(vertical="bottom"),
    )
    sheet.row_dimensions[row].height = 30
    signature = _signature_image(str(value("issuer_signature")))
    if signature is not None:
        if adaptive_spacing:
            sheet.row_dimensions[row].height = max(
                30, signature.height * 0.75 + 4,
            )
        signature.anchor = _image_anchor(
            row=signature_row - 1,
            column=4,
            width=signature.width,
            height=signature.height,
        )
        sheet.add_image(signature)
    row += 1
    merged(row, 1, 3, "Name :")
    merged(
        row,
        5,
        7,
        "Name : "
        f"{issuer_value('issuer_contact_name', value('contact_person'))}",
    )
    fit_row(row, sheet.cell(row, 5).value, width=42)
    row += 1
    merged(row, 1, 3, "Title :")
    merged(
        row,
        5,
        7,
        f"Title : {issuer_value('issuer_contact_title', 'Sales Manager')}",
    )
    fit_row(row, sheet.cell(row, 5).value, width=42)
    row += 1
    merged(row, 1, 3, "Email :")
    merged(
        row,
        5,
        7,
        f"Email : {issuer_value('issuer_contact_email', value('email'))}",
    )
    fit_row(row, sheet.cell(row, 5).value, width=42)
    footer_height = sum(
        row_height(index) for index in range(notes_title_row, row + 1)
    )
    if adaptive_spacing:
        start, remaining = page_space(1, notes_title_row)
        gaps = [index for index in section_gaps if index >= start]
        spare = remaining - footer_height
        if spare < 0 and gaps:
            compact = normal_gap + floor(spare / len(gaps))
            if compact >= 8:
                for index in gaps:
                    sheet.row_dimensions[index].height = compact
            elif spare >= -(normal_gap - 5) * len(gaps) - 14:
                for index in gaps:
                    sheet.row_dimensions[index].height = 5
                sheet.row_dimensions[signature_spacer_row].height = 10
        elif start == 1 and spare > 14:
            growable = [index for index in gaps if index != signing_gap]
            if growable:
                roomy = min(
                    28, normal_gap + floor((spare - 14) / len(growable))
                )
                for index in growable:
                    sheet.row_dimensions[index].height = roomy

    page_start_row = 1
    if uses_current_layout:
        _, remaining = page_space(1, notes_title_row)
        first_chunk_height = notes_rows[0][1]
    else:
        used = sum(row_height(i) for i in range(1, notes_title_row))
        remaining = page_capacity - used % page_capacity
        first_chunk_height = max(
            note_min_height,
            min(len(wrapped_notes), 6) * notes_line_height,
        )
    if remaining < title_height + first_chunk_height + 12:
        sheet.row_breaks.append(Break(id=notes_title_row - 1))
        page_start_row = notes_title_row

    signature_start = signing_gap if adaptive_spacing else acceptance_row
    signature_block_height = sum(
        row_height(index) for index in range(signature_start, row + 1)
    )
    signature_page, signature_space = page_space(
        page_start_row, signature_start,
    )
    # Pin the final note at a predicted break; Calc may fit one more row.
    tail_at_page_break = (
        adaptive_spacing and last_note_row is not None
        and signature_page >= last_note_row
    )
    if (
        uses_current_layout
        and (signature_space < signature_block_height or tail_at_page_break)
    ):
        break_before_row = signature_start
        footer_height = sum(
            row_height(index) for index in range(notes_title_row, row + 1)
        )
        if (
            adaptive_spacing
            and last_note_row is not None
            and last_note_row > notes_title_row + 1
            and sum(row_height(i) for i in range(last_note_row, row + 1))
            <= page_capacity
        ):
            break_before_row = last_note_row
        elif (
            renderer_version in {
                PRE_UNIFIED_TAX_LABEL_RENDERER_VERSION,
                MANUAL_ADAPTIVE_RENDERER_VERSION,
                FIXED_SPACING_RENDERER_VERSION,
            }
            and footer_height <= page_capacity
        ):
            break_before_row = notes_title_row
        sheet.row_breaks.append(Break(id=break_before_row - 1))
    sheet.print_area = f"A1:G{row}"
    sheet.page_setup.orientation = "portrait"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    workbook.properties.created = datetime(2000, 1, 1)
    workbook.properties.modified = datetime(2000, 1, 1)
    content = _save_workbook_deterministic(workbook)
    workbook.close()
    generated = load_workbook(BytesIO(content), read_only=True)
    try:
        if DEFAULT_WORKSHEET not in generated.sheetnames:
            raise TemplateValidationError(
                "Generated quotation worksheet is missing",
                code="generated_worksheet_missing",
            )
    finally:
        generated.close()
    return content


def _terminate_process_group(process: subprocess.Popen) -> None:
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=3)


def convert_xlsx_to_pdf(excel_bytes: bytes, *, job_id: str) -> bytes:
    """Convert XLSX bytes while respecting shared process capacity."""
    with _libreoffice_conversion_slot():
        return _convert_xlsx_to_pdf_unlocked(excel_bytes, job_id=job_id)


def convert_attachment_to_pdf(
    content: bytes,
    file_name: str,
    *,
    job_id: str,
    timeout: float | None = None,
) -> bytes:
    """Convert a supported Office attachment to PDF."""
    with _libreoffice_conversion_slot():
        return _convert_file_to_pdf_unlocked(
            content,
            file_name,
            job_id=job_id,
            timeout=timeout,
        )

def _convert_file_to_pdf_unlocked(
    content: bytes,
    file_name: str,
    *,
    job_id: str,
    timeout: float | None = None,
) -> bytes:
    """Convert one attachment with an isolated LibreOffice profile."""
    extension = Path(file_name).suffix.lower() or ".bin"
    with TemporaryDirectory(prefix=f"quotation-attachment-{job_id}-") as root:
        root_path = Path(root)
        profile_path = root_path / "profile"
        output_path = root_path / "output"
        profile_path.mkdir()
        output_path.mkdir()
        input_path = root_path / f"attachment{extension}"
        input_path.write_bytes(content)
        command = [
            settings.QUOTATION_SOFFICE_BINARY,
            "--headless",
            "--nologo",
            "--nodefault",
            "--nofirststartwizard",
            f"-env:UserInstallation={profile_path.as_uri()}",
            "--convert-to",
            "pdf",
            "--outdir",
            str(output_path),
            str(input_path),
        ]
        try:
            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
            )
        except FileNotFoundError as exc:
            raise PdfConversionError(
                "LibreOffice executable is unavailable",
                code="libreoffice_unavailable",
            ) from exc
        try:
            limit = settings.QUOTATION_RENDER_TIMEOUT_SECONDS
            _stdout, stderr = process.communicate(
                timeout=min(limit, timeout) if timeout is not None else limit,
            )
        except subprocess.TimeoutExpired as exc:
            _terminate_process_group(process)
            raise PdfConversionTimeoutError(
                "LibreOffice conversion timed out",
                code="libreoffice_timeout",
            ) from exc
        except BaseException:
            _terminate_process_group(process)
            raise
        if process.returncode != 0:
            error_type = "conversion_failed" if stderr else "process_failed"
            raise PdfConversionError(
                "LibreOffice conversion failed",
                code=f"libreoffice_{error_type}",
            )
        pdf_path = output_path / "attachment.pdf"
        if not pdf_path.is_file():
            raise PdfConversionError(
                "LibreOffice produced no PDF file",
                code="libreoffice_no_output",
            )
        pdf_bytes = pdf_path.read_bytes()
        if not pdf_bytes.startswith(b"%PDF-"):
            raise PdfConversionError(
                "LibreOffice produced an invalid PDF file",
                code="libreoffice_invalid_pdf",
                retryable=False,
            )
        return pdf_bytes


def _convert_xlsx_to_pdf_unlocked(excel_bytes: bytes, *, job_id: str) -> bytes:
    """Convert XLSX bytes with an isolated headless LibreOffice profile."""
    with TemporaryDirectory(prefix=f"quotation-render-{job_id}-") as root:
        root_path = Path(root)
        profile_path = root_path / "profile"
        output_path = root_path / "output"
        profile_path.mkdir()
        output_path.mkdir()
        input_path = root_path / "quotation.xlsx"
        input_path.write_bytes(excel_bytes)
        command = [
            settings.QUOTATION_SOFFICE_BINARY,
            "--headless",
            "--nologo",
            "--nodefault",
            "--nofirststartwizard",
            f"-env:UserInstallation={profile_path.as_uri()}",
            "--convert-to",
            "pdf",
            "--outdir",
            str(output_path),
            str(input_path),
        ]
        try:
            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
            )
        except FileNotFoundError as exc:
            raise PdfConversionError(
                "LibreOffice executable is unavailable",
                code="libreoffice_unavailable",
            ) from exc
        try:
            _stdout, stderr = process.communicate(
                timeout=settings.QUOTATION_RENDER_TIMEOUT_SECONDS
            )
        except subprocess.TimeoutExpired as exc:
            _terminate_process_group(process)
            raise PdfConversionTimeoutError(
                "LibreOffice conversion timed out",
                code="libreoffice_timeout",
            ) from exc
        if process.returncode != 0:
            error_type = "conversion_failed" if stderr else "process_failed"
            raise PdfConversionError(
                "LibreOffice conversion failed",
                code=f"libreoffice_{error_type}",
            )
        pdf_path = output_path / "quotation.pdf"
        if not pdf_path.is_file():
            raise PdfConversionError(
                "LibreOffice produced no PDF file",
                code="libreoffice_no_output",
            )
        pdf_bytes = pdf_path.read_bytes()
        if not pdf_bytes.startswith(b"%PDF-"):
            raise PdfConversionError(
                "LibreOffice produced an invalid PDF file",
                code="libreoffice_invalid_pdf",
                retryable=False,
            )
        if len(pdf_bytes) > settings.QUOTATION_MAX_PDF_BYTES:
            raise PdfConversionError(
                "Generated PDF exceeds the size limit",
                code="libreoffice_pdf_too_large",
                retryable=False,
            )
        return pdf_bytes
