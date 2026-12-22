import base64
import io
import shutil
import subprocess
from datetime import datetime
from tempfile import TemporaryDirectory
from threading import Event, Thread
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

import pymupdf
from django.conf import settings
from django.test import SimpleTestCase, TestCase, override_settings
from openpyxl import load_workbook
from PIL import Image
from pypdf import PdfReader
from quotation.models import QuotationTemplate
from quotation.services.export_pipeline import _attachment_pdf_bytes
from quotation.services.storage import (
    attachment_pdf_cache_key,
    delete_document,
    resolve_document_path,
    write_document,
)
from quotation.services.export_renderer import (
    COMPACT_RENDERER_VERSION,
    DEFAULT_TEMPLATE_NAME,
    LEGACY_DEFAULT_TEMPLATE_NAME,
    LEGACY_RENDERER_VERSION,
    PREVIOUS_RENDERER_VERSION,
    PRE_UNIFIED_TAX_LABEL_RENDERER_VERSION,
    UNIFIED_TAX_FIXED_RENDERER_VERSION,
    UNIFIED_TAX_IMPORTED_RENDERER_VERSION,
    PdfConversionBusyError,
    TemplateValidationError,
    _build_managed_template_bytes,
    _signature_image,
    _wrap_disclaimer_line,
    build_default_template_bytes,
    convert_xlsx_to_pdf,
    convert_attachment_to_pdf,
    ensure_default_template,
    estimate_wrapped_lines,
    register_template_version,
    render_quotation_xlsx,
    validate_template_bytes,
)


class QuotationNotesSpacingTests(SimpleTestCase):
    def test_adaptive_workbook_keeps_payment_terms_as_text(self):
        terms = "= Payment due after delivery."
        workbook = load_workbook(io.BytesIO(render_quotation_xlsx(
            None, {"payment_terms": terms},
        )))
        self.addCleanup(workbook.close)
        cell = workbook["Quotation"]["F19"]
        self.assertEqual(cell.value, terms)
        self.assertEqual(cell.data_type, "s")

    def test_empty_notes_keep_a_visible_blank_box_and_signature(self):
        for notes in ("", " \n "):
            with self.subTest(notes=notes):
                workbook = load_workbook(io.BytesIO(render_quotation_xlsx(
                    None,
                    {"items": _line_items(1), "remarks_disclaimer": notes},
                )))
                self.addCleanup(workbook.close)
                sheet = workbook["Quotation"]
                title = next(
                    (
                        cell for row in sheet.iter_rows() for cell in row
                        if cell.value == "Additional Notes & Disclaimers:"
                    ),
                    None,
                )
                self.assertIsNotNone(title)
                box = sheet.cell(title.row + 1, 1)
                self.assertIsNone(box.value)
                self.assertEqual(box.border.bottom.style, "thin")
                self.assertTrue(any(
                    isinstance(cell.value, str)
                    and cell.value.startswith("To indicate Customer acceptance")
                    for row in sheet.iter_rows() for cell in row
                ))

    def test_adaptive_notes_keep_only_one_blank_line_between_paragraphs(self):
        snapshot = {"remarks_disclaimer": "\n  First\n\n \nSecond\n\n"}
        workbook = load_workbook(io.BytesIO(render_quotation_xlsx(
            None, snapshot,
        )))
        self.addCleanup(workbook.close)
        sheet = workbook.active
        title = next(
            cell for row in sheet for cell in row
            if cell.value == "Additional Notes & Disclaimers:"
        )
        self.assertEqual(sheet.cell(title.row + 1, 1).value, "  First")
        self.assertIsNone(sheet.cell(title.row + 2, 1).value)
        self.assertEqual(sheet.cell(title.row + 3, 1).value, "Second")
        self.assertTrue(sheet.cell(title.row + 3, 1).border.bottom.style)

    def test_short_quotation_distributes_space_between_sections(self):
        workbook = load_workbook(io.BytesIO(render_quotation_xlsx(
            None, {"items": _line_items(1), "remarks_disclaimer": "Short."},
        )))
        self.addCleanup(workbook.close)
        sheet = workbook["Quotation"]
        gaps = [sheet.row_dimensions[row].height for row in (4, 11, 16, 20)]
        self.assertEqual(len(set(gaps)), 1)
        self.assertGreater(gaps[0], 15)
        self.assertFalse(sheet.row_breaks.brk)

    def test_source_lines_have_uniform_spacing(self):
        notes = "\n".join([*(f"Line {i}" for i in range(6)), "", "备注"])
        content = render_quotation_xlsx(None, {"remarks_disclaimer": notes})
        workbook = load_workbook(io.BytesIO(content))
        self.addCleanup(workbook.close)
        sheet = workbook["Quotation"]
        title_row = next(
            cell.row
            for row in sheet.iter_rows()
            for cell in row
            if cell.value == "Additional Notes & Disclaimers:"
        )
        start = title_row + 1
        lines = notes.split("\n")
        for offset, line in enumerate(lines):
            row = start + offset
            cell = sheet.cell(row, 1)
            self.assertEqual(cell.value or "", line)
            self.assertEqual(
                sheet.row_dimensions[row].height,
                14 if line == "备注" else 12,
            )
            self.assertEqual(cell.border.left.style, "thin")
            self.assertEqual(cell.border.right.style, "thin")
            self.assertEqual(
                cell.border.top.style, "thin" if offset == 0 else None
            )
            self.assertEqual(
                cell.border.bottom.style,
                "thin" if offset == len(lines) - 1 else None,
            )
        self.assertEqual(sheet.cell(start + len(lines), 1).value, None)

    def test_pinned_renderers_keep_their_previous_notes_layout(self):
        for version, font_size in (
            (LEGACY_RENDERER_VERSION, 9),
            (COMPACT_RENDERER_VERSION, 6.75),
        ):
            with self.subTest(version=version):
                content = render_quotation_xlsx(
                    None,
                    {"remarks_disclaimer": "\n".join(["Short"] * 7)},
                    renderer_version=version,
                )
                workbook = load_workbook(io.BytesIO(content))
                self.addCleanup(workbook.close)
                sheet = workbook["Quotation"]
                cell = next(
                    cell
                    for row in sheet.iter_rows()
                    for cell in row
                    if cell.value == "\n".join(["Short"] * 6)
                )
                self.assertEqual(cell.font.sz, font_size)
                self.assertEqual(sheet.row_dimensions[cell.row].height, 72)

    def test_previous_renderer_keeps_one_wrapped_line_per_row(self):
        content = render_quotation_xlsx(
            None,
            {"remarks_disclaimer": "\n".join(["Short"] * 7)},
            renderer_version=PREVIOUS_RENDERER_VERSION,
        )
        workbook = load_workbook(io.BytesIO(content))
        self.addCleanup(workbook.close)
        sheet = workbook["Quotation"]
        cell = next(
            cell
            for row in sheet.iter_rows()
            for cell in row
            if cell.value == "Short"
        )
        self.assertEqual(cell.font.sz, 6.75)
        self.assertEqual(sheet.row_dimensions[cell.row].height, 9)

    def test_pinned_renderers_keep_their_previous_wrap_boundary(self):
        notes = "a" * 170
        expected_cells = {
            COMPACT_RENDERER_VERSION: ["a" * 160 + "\n" + "a" * 10],
            PREVIOUS_RENDERER_VERSION: ["a" * 160, "a" * 10],
        }
        for version, expected in expected_cells.items():
            with self.subTest(version=version):
                content = render_quotation_xlsx(
                    None,
                    {"remarks_disclaimer": notes},
                    renderer_version=version,
                )
                workbook = load_workbook(io.BytesIO(content))
                self.addCleanup(workbook.close)
                sheet = workbook["Quotation"]
                title_row = next(
                    cell.row
                    for row in sheet.iter_rows()
                    for cell in row
                    if cell.value == "Additional Notes & Disclaimers:"
                )
                actual = [
                    sheet.cell(title_row + offset, 1).value
                    for offset in range(1, len(expected) + 1)
                ]
                self.assertEqual(actual, expected)

    def test_pinned_renderers_keep_their_previous_pagination(self):
        notes = "\n".join(f"Remark {index}" for index in range(9))
        for version in (
            LEGACY_RENDERER_VERSION,
            COMPACT_RENDERER_VERSION,
            PREVIOUS_RENDERER_VERSION,
        ):
            for item_count, expected_breaks in ((0, []), (4, [37])):
                with self.subTest(version=version, items=item_count):
                    content = render_quotation_xlsx(
                        None,
                        {
                            "items": _line_items(item_count),
                            "remarks_disclaimer": notes,
                        },
                        renderer_version=version,
                    )
                    workbook = load_workbook(io.BytesIO(content))
                    self.addCleanup(workbook.close)
                    sheet = workbook["Quotation"]
                    self.assertEqual(
                        [page_break.id for page_break in sheet.row_breaks.brk],
                        expected_breaks,
                    )

    def test_current_disclaimer_splits_rows_taller_than_a_page(self):
        notes = "Long paragraph text. " * 1500
        content = render_quotation_xlsx(None, {"remarks_disclaimer": notes})
        workbook = load_workbook(io.BytesIO(content))
        self.addCleanup(workbook.close)
        sheet = workbook["Quotation"]
        title_row = next(
            cell.row
            for row in sheet.iter_rows()
            for cell in row
            if cell.value == "Additional Notes & Disclaimers:"
        )
        rows = []
        row = title_row + 1
        while sheet.cell(row, 1).value:
            rows.append(row)
            row += 1
        self.assertGreater(len(rows), 1)
        self.assertEqual(
            "".join(sheet.cell(row, 1).value for row in rows),
            notes,
        )
        self.assertTrue(
            all(sheet.row_dimensions[row].height <= 360 for row in rows)
        )


def _line_items(count):
    return [
        {
            "type": "Software",
            "line_no": index + 1,
            "description": f"Line item {index + 1}",
            "qty": "1.00",
            "list_price": "100.00",
            "discount_percent": "0.00",
            "net_unit_price": "100.00",
            "extended_price": "100.00",
        }
        for index in range(count)
    ]


def _signature_break_rows(content):
    workbook = load_workbook(io.BytesIO(content), data_only=False)
    try:
        sheet = workbook["Quotation"]
        acceptance_row = next(
            cell.row
            for row in sheet.iter_rows()
            for cell in row
            if isinstance(cell.value, str)
            and cell.value.startswith("To indicate Customer acceptance")
        )
        breaks = {page_break.id for page_break in sheet.row_breaks.brk}
        notes_title_row = next(
            cell.row
            for row in sheet.iter_rows()
            for cell in row
            if cell.value == "Additional Notes & Disclaimers:"
        )
        return notes_title_row, acceptance_row, breaks
    finally:
        workbook.close()


class QuotationTemplateRendererTests(TestCase):
    def setUp(self):
        self.storage = TemporaryDirectory()
        self.settings_override = override_settings(QUOTATION_STORAGE=self.storage.name)
        self.settings_override.enable()

    def tearDown(self):
        self.settings_override.disable()
        self.storage.cleanup()

    def test_default_template_renders_snapshot_and_dynamic_rows(self):
        template = ensure_default_template()
        snapshot = {
            "quote_no": "PINNED-001",
            "quote_date": "2026-07-24",
            "expire_date": "2026-08-24",
            "client_company": "Snapshot Client",
            "contact_person": "Buyer",
            "email": "buyer@example.com",
            "billing_company": "Billing Client",
            "billing_contact": "Billing",
            "billing_email": "billing@example.com",
            "project_name": "Pinned project",
            "payment_terms": "NET 30",
            "currency": "USD",
            "remarks_disclaimer": "Immutable snapshot",
            "issuer_company_name": "OnePro Cloud Limited",
            "issuer_contact_name": "Owner",
            "issuer_contact_email": "owner@example.com",
            "tax_label": "GST",
            "vat_rate": "10.00",
            "subtotal_before_vat": "300.00",
            "vat_amount": "30.00",
            "grand_total": "330.00",
            "items": [
                {
                    "type": "Software",
                    "line_no": 1,
                    "description": "Software",
                    "qty": "1.00",
                    "list_price": "100.00",
                    "discount_percent": "0.00",
                    "net_unit_price": "100.00",
                    "extended_price": "100.00",
                },
                {
                    "type": "Other",
                    "line_no": 2,
                    "description": "Service",
                    "qty": "2.00",
                    "list_price": "100.00",
                    "discount_percent": "0.00",
                    "net_unit_price": "100.00",
                    "extended_price": "200.00",
                },
            ],
            "software_subtotal": "100.00",
            "others_subtotal": "200.00",
        }

        content = render_quotation_xlsx(template, snapshot)

        workbook = load_workbook(io.BytesIO(content), data_only=False)
        sheet = workbook["Quotation"]
        self.assertEqual(sheet["G7"].value, "PINNED-001")
        self.assertEqual(sheet["B23"].value, "Software")
        self.assertEqual(sheet["B28"].value, "Service")
        self.assertEqual(sheet["G31"].value, 300)
        self.assertEqual(sheet["G31"].number_format, "#,##0")
        self.assertEqual(sheet["G33"].value, 330)
        self.assertEqual(sheet["D32"].value, "GST Amount (10%):")
        title_row = next(
            cell.row
            for row in sheet.iter_rows()
            for cell in row
            if cell.value == "Additional Notes & Disclaimers:"
        )
        notes_row = title_row + 1
        self.assertEqual(sheet.cell(notes_row, 1).value, "Immutable snapshot")
        self.assertEqual(sheet.cell(title_row, 1).font.sz, 9)
        self.assertEqual(sheet.cell(notes_row, 1).font.sz, 7.5)
        self.assertIsNone(sheet.cell(title_row, 1).border.left)
        self.assertIsNotNone(sheet.cell(notes_row, 1).border.left.style)
        acceptance_row = next(
            cell.row
            for row in sheet.iter_rows()
            for cell in row
            if isinstance(cell.value, str)
            and cell.value.startswith("To indicate Customer acceptance")
        )
        self.assertEqual(acceptance_row - notes_row, 2)
        self.assertTrue(
            all(
                sheet.cell(row, 1).value in (None, "")
                for row in range(notes_row + 1, acceptance_row)
            )
        )
        merged_ranges = {str(item) for item in sheet.merged_cells.ranges}
        self.assertIn("A4:G4", merged_ranges)
        self.assertIn("A5:G5", merged_ranges)
        self.assertIn("A16:G16", merged_ranges)
        self.assertIn("A17:G17", merged_ranges)
        self.assertIn("A21:G21", merged_ranges)
        self.assertIn("D31:F31", merged_ranges)
        self.assertIn("A34:G34", merged_ranges)
        self.assertIn("A35:G35", merged_ranges)
        self.assertEqual(
            sheet.print_area, f"'Quotation'!$A$1:$G${acceptance_row + 6}"
        )

    def test_default_template_preserves_four_decimal_discount(self):
        template = ensure_default_template()
        snapshot = {
            "currency": "MYR",
            "items": [
                {
                    "type": "Software",
                    "line_no": 1,
                    "description": "Yearly license",
                    "qty": "14.00",
                    "list_price": "1574.07",
                    "discount_percent": "71.7647",
                    "net_unit_price": "444.44",
                    "extended_price": "6222.16",
                }
            ],
        }

        content = render_quotation_xlsx(template, snapshot)

        workbook = load_workbook(io.BytesIO(content), data_only=False)
        sheet = workbook["Quotation"]
        self.assertAlmostEqual(sheet["E23"].value, 71.7647)
        self.assertEqual(sheet["E23"].number_format, '0.0000"%"')

    def test_sections_hide_discount_columns_independently(self):
        template = ensure_default_template()
        snapshot = {
            "items": [
                {
                    "type": "Software",
                    "description": "License",
                    "list_price": 105,
                    "discount_percent": 0,
                    "net_unit_price": 105,
                    "extended_price": 105,
                },
                {
                    "type": "Other",
                    "description": "Deployment",
                    "list_price": 6095,
                    "discount_percent": 20,
                    "net_unit_price": 4876,
                    "extended_price": 4876,
                },
            ],
        }

        workbook = load_workbook(
            io.BytesIO(render_quotation_xlsx(template, snapshot)),
        )
        sheet = workbook["Quotation"]
        software_row = next(
            cell.row
            for row in sheet.iter_rows()
            for cell in row
            if cell.value == "Software"
        )
        others_row = next(
            cell.row
            for row in sheet.iter_rows()
            for cell in row
            if cell.value == "Others"
        )
        merged_ranges = {str(item) for item in sheet.merged_cells.ranges}

        self.assertIn(f"D{software_row + 1}:F{software_row + 1}", merged_ranges)
        self.assertNotIn(f"D{others_row + 1}:F{others_row + 1}", merged_ranges)
        self.assertIsNone(sheet.cell(software_row + 2, 5).value)
        self.assertEqual(sheet.cell(others_row + 2, 5).value, 20)
        workbook.close()

    def test_default_template_expands_long_total_labels(self):
        template = ensure_default_template()
        tax_label = "KooGallery WHT & Platform Fee"
        snapshot = {
            "currency": "USD",
            "tax_label": tax_label,
            "vat_rate": "36.31",
            "items": [],
        }

        content = render_quotation_xlsx(template, snapshot)

        workbook = load_workbook(io.BytesIO(content), data_only=False)
        sheet = workbook["Quotation"]
        label = f"Subtotal (excl. {tax_label}):"
        label_cell = next(
            cell
            for row in sheet.iter_rows()
            for cell in row
            if cell.value == label
        )
        self.assertEqual(label_cell.column, 3)
        self.assertIn(
            f"C{label_cell.row}:F{label_cell.row}",
            {str(item) for item in sheet.merged_cells.ranges},
        )

    def test_unified_subtotal_preserves_amounts_and_pinned_versions(self):
        template = ensure_default_template()
        for tax_label in ("VAT", "GST", "SST", "Digital Service Tax (DST)"):
            snapshot = {
                "currency": "USD",
                "tax_label": tax_label,
                "vat_rate": "10",
                "subtotal_before_vat": "1000",
                "vat_amount": "100",
                "deduction_amount": "25",
                "grand_total": "1075",
            }
            for version in (
                None,
                UNIFIED_TAX_FIXED_RENDERER_VERSION,
                UNIFIED_TAX_IMPORTED_RENDERER_VERSION,
                PRE_UNIFIED_TAX_LABEL_RENDERER_VERSION,
            ):
                with self.subTest(tax_label=tax_label, version=version):
                    kwargs = {"renderer_version": version} if version else {}
                    content = render_quotation_xlsx(
                        template, snapshot, **kwargs,
                    )
                    workbook = load_workbook(io.BytesIO(content))
                    sheet = workbook["Quotation"]
                    old = version == PRE_UNIFIED_TAX_LABEL_RENDERER_VERSION
                    label = (
                        f"Subtotal before {tax_label}:"
                        if old and tax_label != "VAT"
                        else f"Subtotal (excl. {tax_label}):"
                    )
                    row = next(
                        cell.row for row in sheet for cell in row
                        if cell.value == label
                    )
                    self.assertEqual(sheet.cell(row, 7).value, 1000)
                    self.assertEqual(sheet.cell(row + 1, 7).value, 100)
                    self.assertEqual(sheet.cell(row + 2, 7).value, 25)
                    self.assertEqual(sheet.cell(row + 3, 7).value, 1075)
                    workbook.close()

    @skipUnless(shutil.which("soffice"), "LibreOffice is not installed")
    def test_maximum_width_tax_label_is_complete_in_pdf(self):
        tax_label = "W" * 40
        content = render_quotation_xlsx(
            None,
            {
                "tax_label": tax_label,
                "currency": "USD",
                "vat_rate": "10",
                "vat_amount": "100",
                "subtotal_before_vat": "1000",
                "grand_total": "1100",
            },
        )
        pdf = convert_xlsx_to_pdf(content, job_id="max-tax-label")
        with pymupdf.open(stream=pdf, filetype="pdf") as doc:
            text = " ".join(
                " ".join(page.get_text().split()) for page in doc
            )
            self.assertIn(f"Subtotal (excl. {tax_label}):", text)
            self.assertIn(f"{tax_label} Amount (10%):", text)

    def test_estimates_wrapped_lines_for_long_notes(self):
        notes = "This is a long paragraph that must wrap across the merged notes area."

        self.assertGreater(estimate_wrapped_lines(notes, width=24), 1)
        self.assertEqual(estimate_wrapped_lines("first\nsecond", width=24), 2)

    def test_disclaimer_wrap_preserves_full_width_characters_and_spaces(self):
        notes = "  备注内容 " * 30

        wrapped = _wrap_disclaimer_line(notes, width=60)

        self.assertEqual("".join(wrapped), notes)
        self.assertGreater(len(wrapped), 1)

    def test_preview_length_disclaimer_is_not_hard_wrapped(self):
        template = ensure_default_template()
        notes = (
            "Please note that the quoted price does not include any cloud "
            "resource consumption costs. All prices quoted are exclusive of "
            "VAT and any applicable taxes."
        )

        content = render_quotation_xlsx(
            template,
            {"remarks_disclaimer": notes},
        )

        workbook = load_workbook(io.BytesIO(content), data_only=False)
        sheet = workbook["Quotation"]
        title_row = next(
            cell.row
            for row in sheet.iter_rows()
            for cell in row
            if cell.value == "Additional Notes & Disclaimers:"
        )
        notes_cell = sheet.cell(title_row + 1, 1)
        self.assertEqual(notes_cell.value, notes)
        self.assertEqual(notes_cell.font.sz, 7.5)
        self.assertEqual(sheet.cell(title_row, 1).font.sz, 9)
        workbook.close()

    def test_long_cjk_disclaimer_lines_are_width_bounded(self):
        notes = "备" * 100

        wrapped = _wrap_disclaimer_line(notes, width=60)

        self.assertEqual("".join(wrapped), notes)
        self.assertTrue(all(len(line) <= 26 for line in wrapped))

    def test_current_disclaimer_keeps_soft_wraps_out_of_cell_value(self):
        template = ensure_default_template()
        notes = "备注内容" * 80

        content = render_quotation_xlsx(
            template,
            {"remarks_disclaimer": notes},
        )

        workbook = load_workbook(io.BytesIO(content), data_only=False)
        self.addCleanup(workbook.close)
        sheet = workbook["Quotation"]
        title_row = next(
            cell.row
            for row in sheet.iter_rows()
            for cell in row
            if cell.value == "Additional Notes & Disclaimers:"
        )
        notes_cell = sheet.cell(title_row + 1, 1)
        self.assertEqual(notes_cell.value, notes)
        self.assertNotIn("\n", notes_cell.value)
        self.assertGreater(sheet.row_dimensions[notes_cell.row].height, 12)

    def test_current_disclaimer_uses_the_full_sheet_width_for_height(self):
        for length, height in ((85, 14), (90, 25)):
            with self.subTest(length=length):
                notes = "备" * length
                workbook = load_workbook(io.BytesIO(render_quotation_xlsx(
                    None, {"remarks_disclaimer": notes},
                )))
                self.addCleanup(workbook.close)
                sheet = workbook["Quotation"]
                notes_cell = next(
                    cell
                    for row in sheet.iter_rows()
                    for cell in row
                    if cell.value == notes
                )
                self.assertEqual(
                    sheet.row_dimensions[notes_cell.row].height, height,
                )

    def test_notes_move_with_signature_when_signature_does_not_fit(self):
        template = ensure_default_template()
        notes = "\n".join(f"Remark {index}" for index in range(16))

        notes_title_row, acceptance_row, breaks = _signature_break_rows(
            render_quotation_xlsx(
                template,
                {"remarks_disclaimer": notes},
                renderer_version="quotation-preview-xlsx-v14",
            )
        )

        self.assertEqual(breaks, {notes_title_row - 1})
        self.assertNotIn(acceptance_row - 1, breaks)

    def test_pinned_v13_breaks_before_signature_only(self):
        notes = "\n".join(f"Remark {index}" for index in range(16))
        notes_title_row, acceptance_row, breaks = _signature_break_rows(
            render_quotation_xlsx(
                None,
                {"remarks_disclaimer": notes},
                renderer_version="quotation-preview-xlsx-v13",
            )
        )

        self.assertEqual(breaks, {acceptance_row - 1})
        self.assertNotIn(notes_title_row - 1, breaks)

    def test_long_notes_are_not_moved_as_a_single_footer(self):
        notes = "\n".join(f"Remark {index}" for index in range(100))
        notes_title_row, _, breaks = _signature_break_rows(
            render_quotation_xlsx(None, {"remarks_disclaimer": notes})
        )

        self.assertNotIn(notes_title_row - 1, breaks)

    def test_signature_block_stays_on_the_page_when_it_fits(self):
        template = ensure_default_template()
        notes = "\n".join(f"Remark {index}" for index in range(10))

        _, _, breaks = _signature_break_rows(
            render_quotation_xlsx(template, {"remarks_disclaimer": notes})
        )

        self.assertFalse(breaks)

    @skipUnless(
        shutil.which(settings.QUOTATION_SOFFICE_BINARY),
        "LibreOffice is required for PDF pagination regression",
    )
    def test_short_quotation_with_ten_notes_fits_one_pdf_page(self):
        template = ensure_default_template()
        notes = "\n".join(f"Remark {index}" for index in range(10))

        excel = render_quotation_xlsx(
            template,
            {"remarks_disclaimer": notes},
        )
        pdf = convert_xlsx_to_pdf(excel, job_id="ten-notes-one-page")

        self.assertEqual(len(PdfReader(io.BytesIO(pdf)).pages), 1)

    @skipUnless(
        shutil.which(settings.QUOTATION_SOFFICE_BINARY),
        "LibreOffice is required for PDF pagination regression",
    )
    def test_pdf_second_page_contains_notes_and_signature(self):
        notes = "\n".join(f"Remark {index}" for index in range(16))
        excel = render_quotation_xlsx(
            None,
            {"remarks_disclaimer": notes},
            renderer_version="quotation-preview-xlsx-v14",
        )
        pdf = convert_xlsx_to_pdf(excel, job_id="notes-signature-pagination")
        pages = [page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages]

        self.assertEqual(len(pages), 2)
        self.assertIn("Grand Total:", pages[0])
        self.assertNotIn("Additional Notes & Disclaimers:", pages[0])
        self.assertIn("Additional Notes & Disclaimers:", pages[1])
        self.assertIn("Remark 0", pages[1])
        self.assertIn("Remark 15", pages[1])
        self.assertIn("To indicate Customer acceptance", pages[1])
        self.assertIn("Title : Sales Manager", pages[1])

    @skipUnless(
        shutil.which(settings.QUOTATION_SOFFICE_BINARY),
        "LibreOffice is required for PDF pagination regression",
    )
    def test_pdf_keeps_a_near_boundary_footer_on_the_first_page(self):
        items = _line_items(5)
        for index, item in enumerate(items):
            item["description"] = (
                f"Line {index + 1:02}: HyperBDR migration license"
            )
            if index % 4 == 3:
                item["type"] = "Other"
        snapshot = {
            "items": items,
            "remarks_disclaimer": "First note.\n\nLast note.",
            "client_company": "Meridian Logistics Asia Ltd.",
            "issuer_company_name": "OnePro Cloud Limited",
            "tax_label": "VAT",
            "vat_rate": "10",
            "vat_amount": "50",
            "subtotal_before_vat": "500",
            "grand_total": "550",
        }
        excel = render_quotation_xlsx(None, snapshot)
        pdf = convert_xlsx_to_pdf(excel, job_id="adaptive-footer-spacing")
        pages = PdfReader(io.BytesIO(pdf)).pages
        self.assertEqual(len(pages), 1)
        text = pages[0].extract_text()
        self.assertIn("Last note.", text)
        self.assertIn("To indicate Customer acceptance", text)
        self.assertIn("550", text)

    @skipUnless(
        shutil.which(settings.QUOTATION_SOFFICE_BINARY),
        "LibreOffice is required for PDF pagination regression",
    )
    def test_tight_spacing_keeps_multiline_items_and_footer_on_one_page(self):
        items = _line_items(5)
        for index, item in enumerate(items):
            item["type"] = "Other" if index >= 3 else "Software"
            item["description"] = "Recovery license\n" * 3
        snapshot = {
            "items": items,
            "remarks_disclaimer": "First note.\nSecond note.",
            "issuer_company_name": "OnePro Cloud Limited",
            "client_company": "Example",
            "tax_label": "VAT",
            "hide_zero_vat_subtotal": True,
        }
        workbook = render_quotation_xlsx(None, snapshot)
        pdf = convert_xlsx_to_pdf(workbook, job_id="tight-footer-spacing")
        with pymupdf.open(stream=pdf, filetype="pdf") as document:
            self.assertEqual(len(document), 1)
            page = document[0]
            text = page.get_text()
            self.assertIn("Second note.", text)
            self.assertIn("To indicate Customer acceptance", text)
            self.assertEqual(text.count("Recovery license"), 15)

    @skipUnless(
        shutil.which(settings.QUOTATION_SOFFICE_BINARY),
        "LibreOffice is required for PDF pagination regression",
    )
    def test_pdf_uses_first_page_for_notes_before_signing_on_the_next(self):
        for count in (24, 30):
            with self.subTest(count=count):
                notes = "\n".join(
                    f"Clause {index:02}" for index in range(count)
                )
                excel = render_quotation_xlsx(
                    None,
                    {"items": _line_items(1), "remarks_disclaimer": notes},
                )
                pdf = convert_xlsx_to_pdf(
                    excel, job_id=f"adaptive-notes-continuation-{count}",
                )
                pages = [
                    p.extract_text() for p in PdfReader(io.BytesIO(pdf)).pages
                ]
                self.assertEqual(len(pages), 2)
                self.assertIn("Clause 00", pages[0])
                self.assertIn(f"Clause {count - 1:02}", pages[1])
                self.assertIn("To indicate Customer acceptance", pages[1])

    @skipUnless(
        shutil.which(settings.QUOTATION_SOFFICE_BINARY),
        "LibreOffice is required for PDF pagination regression",
    )
    def test_pdf_signature_image_does_not_cover_the_signer(self):
        image = io.BytesIO()
        Image.new("RGB", (180, 60), "blue").save(image, format="PNG")
        encoded = base64.b64encode(image.getvalue()).decode("ascii")
        excel = render_quotation_xlsx(None, {
            "issuer_signature": f"data:image/png;base64,{encoded}",
            "issuer_contact_name": "Synthetic Name",
        })
        pdf = convert_xlsx_to_pdf(excel, job_id="adaptive-signature-image")
        with pymupdf.open(stream=pdf, filetype="pdf") as document:
            page = document[-1]
            signer, = page.search_for("Name : Synthetic Name")
            signature, = [
                entry for entry in page.get_image_info()
                if entry["width"] == 180 and entry["height"] == 60
            ]
            self.assertLessEqual(signature["bbox"][3], signer.y0)

    @skipUnless(
        shutil.which(settings.QUOTATION_SOFFICE_BINARY),
        "LibreOffice is required for PDF pagination regression",
    )
    def test_pdf_keeps_the_end_of_an_oversized_item_without_repeating_it(self):
        item, = _line_items(1)
        item["description"] = "\n".join(
            f"Detail line {number:02}" for number in range(85)
        )
        excel = render_quotation_xlsx(
            None, {"items": [item], "remarks_disclaimer": "Last note."},
        )
        pdf = convert_xlsx_to_pdf(excel, job_id="adaptive-long-description")
        pages = PdfReader(io.BytesIO(pdf)).pages
        self.assertGreater(len(pages), 1)
        text = "\n".join(page.extract_text() for page in pages)
        with pymupdf.open(stream=pdf, filetype="pdf") as document:
            for number in range(85):
                matches = [
                    (page, hit)
                    for page in document
                    for hit in page.search_for(f"Detail line {number:02}")
                ]
                self.assertEqual(len(matches), 1, f"Detail line {number:02}")
                page, hit = matches[0]
                self.assertGreaterEqual(hit.y0, 71)
                self.assertLessEqual(hit.y1, page.rect.height - 71)
        self.assertEqual(text.count("To indicate Customer acceptance"), 1)

    @skipUnless(
        shutil.which(settings.QUOTATION_SOFFICE_BINARY),
        "LibreOffice is required for PDF pagination regression",
    )
    def test_long_first_note_stays_with_title_in_pdf(self):
        template = ensure_default_template()
        notes = ("FIRST NOTE CONTENT " + "long note " * 230)[:2000]
        items = [
            {
                "type": "Software",
                "line_no": index + 1,
                "description": f"Line item {index + 1}",
                "qty": "1.00",
                "list_price": "100.00",
                "discount_percent": "0.00",
                "net_unit_price": "100.00",
                "extended_price": "100.00",
            }
            for index in range(9)
        ]

        excel = render_quotation_xlsx(
            template,
            {
                "items": items,
                "remarks_disclaimer": notes,
            },
        )
        pdf = convert_xlsx_to_pdf(excel, job_id="title-note-pagination")
        pages = [
            " ".join((page.extract_text() or "").split())
            for page in PdfReader(io.BytesIO(pdf)).pages
        ]
        title_page = next(
            index
            for index, text in enumerate(pages)
            if "Additional Notes & Disclaimers:" in text
        )
        note_page = next(
            index
            for index, text in enumerate(pages)
            if "FIRST NOTE CONTENT" in text
        )

        self.assertEqual(title_page, note_page)

    def test_long_notes_receive_height_for_wrapped_content(self):
        template = ensure_default_template()
        notes = "\n".join(f"Remark paragraph {index}." for index in range(25))

        content = render_quotation_xlsx(
            template,
            {"remarks_disclaimer": notes},
        )

        workbook = load_workbook(io.BytesIO(content), data_only=False)
        sheet = workbook["Quotation"]
        title_row = next(
            cell.row
            for row in sheet.iter_rows()
            for cell in row
            if cell.value == "Additional Notes & Disclaimers:"
        )
        notes_row = title_row + 1
        self.assertIsNone(sheet.cell(title_row, 1).border.left)
        self.assertIsNotNone(sheet.cell(notes_row, 1).border.left.style)
        note_cells = []
        for row in range(notes_row, sheet.max_row + 1):
            value = sheet.cell(row, 1).value
            if row > notes_row and value in (None, ""):
                break
            note_cells.append(value)
        self.assertEqual(
            "\n".join(
                line
                for cell in note_cells
                for line in str(cell).splitlines()
            ),
            notes,
        )
        self.assertTrue(
            all(
                sheet.row_dimensions[notes_row + offset].height <= 84
                for offset in range(len(note_cells))
            )
        )
        workbook.close()

    def test_default_template_upgrades_legacy_active_version(self):
        legacy = register_template_version(
            name=LEGACY_DEFAULT_TEMPLATE_NAME,
            version=1,
            content=_build_managed_template_bytes(version=1),
            status="active",
        )

        upgraded = ensure_default_template()

        legacy.refresh_from_db()
        self.assertEqual(legacy.status, "archived")
        self.assertEqual(upgraded.version, 2)
        self.assertEqual(upgraded.name, DEFAULT_TEMPLATE_NAME)
        content = render_quotation_xlsx(
            upgraded,
            {"tax_label": "GST", "vat_rate": "10.00"},
        )
        rendered = load_workbook(io.BytesIO(content))
        self.assertEqual(
            rendered["Quotation"]["D32"].value,
            "Grand Total:",
        )
        rendered.close()

    def test_zero_vat_is_hidden_and_deduction_is_rendered(self):
        template = ensure_default_template()
        content = render_quotation_xlsx(
            template,
            {
                "tax_label": "VAT",
                "vat_rate": "0",
                "hide_zero_vat_subtotal": True,
                "vat_amount": "0",
                "deduction_amount": "25",
                "subtotal_before_vat": "100",
                "grand_total": "75",
            },
        )

        workbook = load_workbook(io.BytesIO(content), data_only=False)
        values = [
            cell.value
            for row in workbook["Quotation"].iter_rows()
            for cell in row
        ]
        self.assertNotIn("VAT Amount (0%):", values)
        self.assertNotIn("Subtotal (excl. VAT):", values)
        self.assertIn("Deduction Amount:", values)
        self.assertIn(25, values)
        workbook.close()

    def test_nonzero_vat_keeps_subtotal_even_when_tax_rounds_to_zero(self):
        template = ensure_default_template()
        content = render_quotation_xlsx(template, {
            "hide_zero_vat_subtotal": True,
            "tax_label": "VAT", "vat_rate": "0.01", "vat_amount": "0",
            "subtotal_before_vat": "0.01", "grand_total": "0.01",
        })
        workbook = load_workbook(io.BytesIO(content))
        values = [cell.value for row in workbook["Quotation"] for cell in row]
        self.assertIn("Subtotal (excl. VAT):", values)
        workbook.close()

    def test_legacy_zero_vat_snapshot_keeps_subtotal(self):
        template = ensure_default_template()
        content = render_quotation_xlsx(template, {
            "tax_label": "VAT", "vat_rate": "0", "vat_amount": "0",
            "subtotal_before_vat": "100", "grand_total": "100",
        })
        workbook = load_workbook(io.BytesIO(content))
        values = [cell.value for row in workbook["Quotation"] for cell in row]
        self.assertIn("Subtotal (excl. VAT):", values)
        workbook.close()

    def test_new_quote_without_discount_gives_subtotal_label_more_space(self):
        content = render_quotation_xlsx(None, {
            "hide_zero_vat_subtotal": True,
            "items": [{"type": "Software", "description": "License",
                       "qty": "1", "list_price": "100",
                       "net_unit_price": "100", "extended_price": "100"},
                      {"type": "Other", "description": "Service",
                       "qty": "1", "list_price": "20",
                       "net_unit_price": "20", "extended_price": "20"}],
        })
        workbook = load_workbook(io.BytesIO(content))
        sheet = workbook["Quotation"]
        labels = [cell for row in sheet for cell in row
                  if cell.value == "Software subscription subtotal:"]
        self.assertEqual(len(labels), 1)
        self.assertEqual(labels[0].column, 3)
        workbook.close()

    def test_subtract_vat_is_rendered_without_negative_sign(self):
        template = ensure_default_template()
        content = render_quotation_xlsx(
            template,
            {
                "tax_label": "DST",
                "vat_rate": "10",
                "vat_amount": "30",
                "tax_calculation_mode": "subtract",
                "subtotal_before_vat": "300",
                "grand_total": "270",
            },
        )

        workbook = load_workbook(io.BytesIO(content), data_only=False)
        values = [
            cell.value
            for row in workbook["Quotation"].iter_rows()
            for cell in row
        ]
        self.assertIn(30, values)
        self.assertNotIn(-30, values)
        workbook.close()

    def test_default_template_preserves_same_name_custom_version_one(self):
        workbook = load_workbook(io.BytesIO(_build_managed_template_bytes(version=1)))
        workbook["Quotation"]["A1"] = "Custom Issuer"
        output = io.BytesIO()
        workbook.save(output)
        workbook.close()
        custom = register_template_version(
            name=LEGACY_DEFAULT_TEMPLATE_NAME,
            version=1,
            content=output.getvalue(),
            status="active",
        )

        selected = ensure_default_template()

        custom.refresh_from_db()
        self.assertEqual(selected, custom)
        self.assertEqual(custom.status, "active")
        self.assertFalse(
            QuotationTemplate.objects.filter(
                name=DEFAULT_TEMPLATE_NAME,
                version=2,
            ).exists()
        )

    def test_default_template_does_not_activate_conflicting_draft(self):
        legacy = register_template_version(
            name=LEGACY_DEFAULT_TEMPLATE_NAME,
            version=1,
            content=_build_managed_template_bytes(version=1),
            status="active",
        )
        register_template_version(
            name=DEFAULT_TEMPLATE_NAME,
            version=2,
            content=build_default_template_bytes() + b"different",
            status="draft",
        )

        with self.assertRaises(TemplateValidationError) as raised:
            ensure_default_template()

        legacy.refresh_from_db()
        self.assertEqual(
            raised.exception.code,
            "default_template_version_conflict",
        )
        self.assertEqual(legacy.status, "active")

    def test_default_template_embeds_snapshot_signature_image(self):
        template = ensure_default_template()
        png_bytes = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwC"
            "AAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )
        snapshot = {
            "issuer_signature": (
                "data:image/png;base64,"
                f"{base64.b64encode(png_bytes).decode('ascii')}"
            )
        }

        content = render_quotation_xlsx(template, snapshot)

        workbook = load_workbook(io.BytesIO(content), data_only=False)
        sheet = workbook["Quotation"]
        self.assertEqual(len(sheet._images), 2)

    def test_legacy_template_without_tax_ranges_remains_renderable(self):
        workbook = load_workbook(io.BytesIO(build_default_template_bytes()))
        del workbook.defined_names["tax_label"]
        del workbook.defined_names["vat_rate"]
        output = io.BytesIO()
        workbook.save(output)
        workbook.close()
        template = register_template_version(
            name="Legacy quotation",
            version=1,
            content=output.getvalue(),
            status="active",
        )

        content = render_quotation_xlsx(
            template,
            {"tax_label": "GST", "vat_rate": "10.00"},
        )

        rendered = load_workbook(io.BytesIO(content))
        self.assertNotIn("tax_label", rendered.defined_names)
        self.assertNotIn("vat_rate", rendered.defined_names)
        rendered.close()

    def test_preview_rows_expand_without_truncating_items(self):
        template = ensure_default_template()
        items = [
            {
                "type": "Software" if index < 4 else "Other",
                "description": f"Item {index + 1}",
            }
            for index in range(10)
        ]

        content = render_quotation_xlsx(
            template,
            {"items": items},
        )

        rendered = load_workbook(io.BytesIO(content))
        sheet = rendered["Quotation"]
        self.assertEqual(sheet["B26"].value, "Item 4")
        self.assertEqual(sheet["B36"].value, "Item 10")
        self.assertEqual(sheet.row_dimensions[26].height, 24)
        self.assertEqual(sheet.row_dimensions[36].height, 24)
        rendered.close()

    def test_preview_rows_match_items_with_one_empty_row_per_section(self):
        template = ensure_default_template()
        content = render_quotation_xlsx(
            template,
            {
                "items": [
                    {"type": "Software", "description": "Software 1"},
                    {"type": "Software", "description": "Software 2"},
                ]
            },
        )

        rendered = load_workbook(io.BytesIO(content))
        sheet = rendered["Quotation"]
        self.assertEqual(
            [sheet.cell(row, 2).value for row in range(23, 25)],
            ["Software 1", "Software 2"],
        )
        self.assertEqual(sheet["D25"].value, "Software subscription subtotal:")
        self.assertIn(
            "D25:F25",
            {str(item) for item in sheet.merged_cells.ranges},
        )
        self.assertEqual(sheet["A27"].value, "Others")
        self.assertIsNone(sheet["B29"].value)
        self.assertEqual(sheet["D30"].value, "Others Subtotal:")
        rendered.close()

    def test_preview_rows_grow_for_wrapped_descriptions(self):
        template = ensure_default_template()
        content = render_quotation_xlsx(
            template,
            {
                "items": [
                    {
                        "type": "Software",
                        "description": (
                            "License Type: Hypermotion license with a valid "
                            "period of 3 months"
                        ),
                    }
                ]
            },
        )

        rendered = load_workbook(io.BytesIO(content))
        self.assertGreater(rendered["Quotation"].row_dimensions[23].height, 24)
        rendered.close()

    def test_variable_text_rows_grow_without_height_caps(self):
        template = ensure_default_template()
        long_project = "Long project name " * 12
        long_description = "Detailed implementation scope " * 20
        content = render_quotation_xlsx(
            template,
            {
                "quote_no": "LAYOUT-LONG-QUOTATION-NUMBER-001",
                "client_company": "Long customer company name " * 6,
                "issuer_company_name": "Long issuer company name " * 6,
                "project_name": long_project,
                "items": [
                    {
                        "type": "Software",
                        "description": long_description,
                    }
                ],
            },
        )

        rendered = load_workbook(io.BytesIO(content))
        sheet = rendered["Quotation"]
        self.assertGreater(sheet.row_dimensions[2].height, 24)
        self.assertGreater(sheet.row_dimensions[8].height, 18)
        self.assertGreater(sheet.row_dimensions[19].height, 18)
        self.assertGreater(sheet.row_dimensions[23].height, 120)
        self.assertTrue(sheet["G7"].alignment.wrap_text)
        rendered.close()

    def test_preview_uses_the_managed_logo(self):
        template = ensure_default_template()

        content = render_quotation_xlsx(template, {"items": []})

        rendered = load_workbook(io.BytesIO(content))
        rendered_image = rendered["Quotation"]._images[0]
        self.assertEqual(len(rendered["Quotation"]._images), 1)
        self.assertEqual(rendered_image.anchor._from.row, 0)
        self.assertEqual(rendered_image.anchor._from.col, 0)
        rendered.close()

    def test_same_template_and_snapshot_produce_identical_xlsx(self):
        template = ensure_default_template()
        snapshot = {"quote_no": "DETERMINISTIC-001"}

        class FirstSaveTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 7, 24, 8, 0, 0, tzinfo=tz)

        class SecondSaveTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 7, 24, 9, 0, 0, tzinfo=tz)

        with patch(
            "openpyxl.writer.excel.datetime.datetime",
            FirstSaveTime,
        ):
            first = render_quotation_xlsx(template, snapshot)
        with patch(
            "openpyxl.writer.excel.datetime.datetime",
            SecondSaveTime,
        ):
            second = render_quotation_xlsx(template, snapshot)

        self.assertEqual(first, second)

    def test_template_validation_rejects_macros(self):
        template = ensure_default_template()
        from quotation.services.storage import resolve_document_path

        original = resolve_document_path(template.storage_key).read_bytes()
        modified = io.BytesIO(original)
        with ZipFile(modified, mode="a", compression=ZIP_DEFLATED) as archive:
            archive.writestr("xl/vbaProject.bin", b"macro")

        with self.assertRaises(TemplateValidationError) as raised:
            validate_template_bytes(modified.getvalue())

        self.assertEqual(raised.exception.code, "template_macros_forbidden")

    @override_settings(QUOTATION_MAX_TEMPLATE_EXPANDED_BYTES=1)
    def test_template_validation_rejects_excessive_expanded_size(self):
        with self.assertRaises(TemplateValidationError) as raised:
            validate_template_bytes(build_default_template_bytes())

        self.assertEqual(raised.exception.code, "template_expanded_too_large")

    @override_settings(QUOTATION_MAX_SIGNATURE_BYTES=3)
    @patch("quotation.services.export_renderer.base64.b64decode")
    def test_signature_size_is_rejected_before_base64_decode(self, decode):
        with self.assertRaises(TemplateValidationError) as raised:
            _signature_image("data:image/png;base64,AAAAAAAA")

        self.assertEqual(raised.exception.code, "signature_too_large")
        decode.assert_not_called()


class FakeLibreOfficeProcess:
    pid = 1234
    returncode = 0

    def __init__(self, command, **kwargs):
        self.command = command
        self.kwargs = kwargs

    def communicate(self, timeout):
        output_dir = self.command[self.command.index("--outdir") + 1]
        input_path = self.command[-1]
        pdf_name = input_path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        with open(f"{output_dir}/{pdf_name}.pdf", "wb") as output:
            output.write(b"%PDF-rendered")
        return b"converted", b""


class TimeoutLibreOfficeProcess(FakeLibreOfficeProcess):
    returncode = None

    def communicate(self, timeout):
        raise subprocess.TimeoutExpired(self.command, timeout)

    def wait(self, timeout=None):
        self.returncode = -15
        return self.returncode


class LibreOfficeConversionTests(SimpleTestCase):
    def setUp(self):
        self.lock_dir = TemporaryDirectory()
        self.settings_override = override_settings(
            QUOTATION_RENDER_LOCK_DIR=self.lock_dir.name,
        )
        self.settings_override.enable()

    def tearDown(self):
        self.settings_override.disable()
        self.lock_dir.cleanup()

    @patch("quotation.services.export_pipeline.convert_attachment_to_pdf")
    def test_public_office_attachment_is_converted_before_merge(
        self,
        convert_attachment_to_pdf,
    ):
        convert_attachment_to_pdf.return_value = b"%PDF-converted"
        asset = SimpleNamespace(
            storage_key="documents/test",
            file_name="scope.docx",
        )

        with TemporaryDirectory() as storage, override_settings(
            QUOTATION_STORAGE=storage,
        ):
            content = b"PK\x03\x04document"
            write_document(content, asset.storage_key)
            for job_id in ("job-id", "other-job"):
                self.assertEqual(
                    _attachment_pdf_bytes(asset, job_id), b"%PDF-converted",
                )
            convert_attachment_to_pdf.assert_called_once_with(
                content, "scope.docx", job_id="job-id", timeout=None,
            )
            write_document(content + b"edited", asset.storage_key)
            _attachment_pdf_bytes(asset, "edited-job")
            self.assertEqual(convert_attachment_to_pdf.call_count, 2)
            delete_document(asset.storage_key)
            cache_key = attachment_pdf_cache_key(asset.storage_key)
            self.assertFalse(resolve_document_path(cache_key).exists())

    @patch("quotation.services.export_pipeline.resolve_document_path")
    def test_public_attachment_merge_rejects_unsupported_content(
        self,
        resolve_document_path,
    ):
        resolve_document_path.return_value.read_bytes.return_value = (
            b"\x89PNG\r\n\x1a\ncontent"
        )
        asset = SimpleNamespace(
            storage_key="documents/test",
            file_name="screenshot.png",
        )

        with self.assertRaisesMessage(
            TemplateValidationError,
            "Public attachment format is not supported",
        ):
            _attachment_pdf_bytes(asset, "job-id")

    @patch(
        "quotation.services.export_renderer.subprocess.Popen",
        side_effect=FakeLibreOfficeProcess,
    )
    def test_conversion_uses_isolated_profile_and_validates_pdf(self, popen):
        result = convert_xlsx_to_pdf(b"PK\x03\x04xlsx", job_id="job-1")

        self.assertEqual(result, b"%PDF-rendered")
        command = popen.call_args.args[0]
        self.assertTrue(
            any(
                argument.startswith("-env:UserInstallation=file://")
                for argument in command
            )
        )
        self.assertTrue(popen.call_args.kwargs["start_new_session"])

    @patch("quotation.services.export_renderer.os.killpg")
    @patch(
        "quotation.services.export_renderer.subprocess.Popen",
        side_effect=TimeoutLibreOfficeProcess,
    )
    def test_timeout_terminates_the_process_group(self, _popen, killpg):
        with self.assertRaises(TimeoutError):
            convert_xlsx_to_pdf(b"PK\x03\x04xlsx", job_id="job-2")

        killpg.assert_called_once()

    def test_conversion_defers_when_all_slots_are_busy(self):
        conversion_started = Event()
        release_conversion = Event()
        first_result = []
        first_error = []

        class BlockingLibreOfficeProcess(FakeLibreOfficeProcess):
            def communicate(self, timeout):
                conversion_started.set()
                release_conversion.wait(timeout=2)
                return super().communicate(timeout)

        def run_first_conversion():
            try:
                first_result.append(
                    convert_xlsx_to_pdf(
                        b"PK\x03\x04xlsx",
                        job_id="job-busy-1",
                    )
                )
            except Exception as exc:
                first_error.append(exc)

        with TemporaryDirectory() as lock_dir:
            with self.settings(
                QUOTATION_RENDER_CONCURRENCY=1,
                QUOTATION_RENDER_LOCK_DIR=lock_dir,
            ):
                with patch(
                    "quotation.services.export_renderer.subprocess.Popen",
                    side_effect=BlockingLibreOfficeProcess,
                ) as popen:
                    thread = Thread(target=run_first_conversion)
                    thread.start()
                    self.assertTrue(conversion_started.wait(timeout=1))

                    with self.assertRaises(PdfConversionBusyError):
                        convert_xlsx_to_pdf(
                            b"PK\x03\x04xlsx",
                            job_id="job-busy-2",
                        )

                    release_conversion.set()
                    thread.join(timeout=2)

        self.assertFalse(thread.is_alive())
        self.assertEqual(first_result, [b"%PDF-rendered"])
        self.assertEqual(first_error, [])
        self.assertEqual(popen.call_count, 1)
