"""Render and freeze an A4 credit note independently of the invoice PDF."""

from base64 import b64decode
from datetime import date
from decimal import Decimal
from html import escape
from io import BytesIO
from pathlib import Path

import pymupdf
from PIL import Image

from invoice.services.pdf_renderer import validate_signature_data_url


def render_credit_pdf(note):
    source = note["invoice"]
    currency = note["currency"]

    def txt(value):
        return escape(str(value or ""), quote=True)

    def money(value):
        prefix = {
            "USD": "$",
            "MYR": "RM",
            "CNY": "¥",
            "HKD": "HK$",
            "SGD": "S$",
            "GBP": "£",
            "EUR": "€",
        }.get(currency, currency)
        return f"{txt(prefix)} {Decimal(value):,.2f}"

    reason = note["reason"]

    def display_date(value):
        return date.fromisoformat(value).strftime("%d.%m.%y") if value else "—"

    def info(label, key):
        value = source.get(key)
        if not value:
            return ""
        value = txt(value).replace(chr(10), "<br>")
        if key == "customer_contact_email":
            value = f'<span class="link">{value}</span>'
        return f"{label}: {value}<br>"

    logo_dir = Path(__file__).resolve().parents[2] / "quotation" / "assets"
    archive = pymupdf.Archive(str(logo_dir))
    signature = validate_signature_data_url(note.get("issuer_signature", ""))
    signature_html = '<div class="signature-line">&nbsp;</div>'
    if signature:
        data = b64decode(signature.split(",", 1)[1], validate=True)
        with Image.open(BytesIO(data)) as image:
            width, height = image.size
        scale = min(110 / width, 30 / height)
        archive.add((data, "credit-signature.png"))
        signature_html = (
            f'<img src="credit-signature.png" width="{width * scale:.2f}" '
            f'height="{height * scale:.2f}"><br>'
            '<div style="border-bottom:.6pt solid #777"></div>'
        )
    number = txt(note["number"])
    remarks = txt(source.get("remarks")).replace("\n", "<br>")
    description = txt(note["description"] or reason).replace("\n", "<br>")
    notes = txt(note["terms"]).replace("\n", "<br>")
    bank = "".join(
        info(label, key)
        for label, key in (
            ("Account Name", "bank_account_name"),
            ("Bank Name", "bank_name"),
            ("Bank Address", "bank_address"),
            ("Account Number", "bank_account_number"),
            ("Bank Code", "bank_code"),
            ("Branch Code", "bank_branch_code"),
            ("SWIFT Code", "bank_swift_code"),
        )
    )
    tax_rows = ""
    if Decimal(source["tax_rate"]) or Decimal(note["tax"]):
        tax_rows = f"""
        <p>Subtotal: &nbsp; {money(note["base"])}</p>
        <p>{txt(source.get("tax_label") or "Tax")}
        ({Decimal(source["tax_rate"]).normalize():f}%):
        &nbsp; {money(note["tax"])}</p>"""
    rows = []
    for line in source.get("lines", []):
        title = "<br>".join(
            txt(v).replace(chr(10), "<br>")
            for v in (line["product_name"], line["description"])
            if v
        )
        price = Decimal(line["unit_price"])
        shown = (
            money(price)
            if price == price.quantize(Decimal(".01"))
            else money(0).split()[0] + f" {price:,.4f}"
        )
        rows.append(
            f'<tr><td>{len(rows)+1}</td><td class="left">{title}</td>'
            f'<td>{txt(line["quantity"])}</td><td class="right">{shown}</td>'
            f'<td class="right">{money(line["extended"])}</td></tr>'
        )
    if not rows:
        rows.append(
            f'<tr><td>1</td><td class="left">{description}</td><td>1</td>'
            f'<td class="right">{money(note["base"])}</td>'
            f'<td class="right">{money(note["base"])}</td></tr>'
        )
    rows.extend(
        ["<tr>" + "<td>&nbsp;</td>" * 5 + "</tr>"] * max(0, 4 - len(rows))
    )
    header = f"""
    <img src="onepro-logo.png" width="90">
    <div class="heading"><h2>{txt(source["seller_name"])}</h2>
    <h3>Credit Note</h3></div>
    <table class="meta"><tr><td class="seller-meta">
    <b>{txt(source["seller_name"])}</b><br>
    {txt(source.get("seller_address")).replace(chr(10), "<br>")}<br>
    <span class="link">{txt(source.get("seller_website"))}</span><br>
    <span class="link">{txt(source.get("seller_email"))}</span><br>
    {info("Tax ID", "seller_tax_id")}</td>
    <td class="right document-meta">
    <table class="identifiers">
    <tr><td>Date:</td><td class="value">{display_date(note["date"])}</td></tr>
    <tr><td>Original Invoice No.:</td>
    <td class="value">{txt(source["invoice_no"])}</td></tr>
    <tr><td>Credit Note No.:</td><td class="value">{number}</td></tr>
    <tr><td>Original Invoice Date:</td>
    <td class="value">{display_date(source["invoice_date"])}</td></tr>
    </table></td></tr></table>
    <table class="customer"><tr><th>Bill to:</th></tr>
    <tr><td>Company: {txt(source["customer_name"])}<br>
    {info("Name", "customer_contact_person")}
    {info("Address", "customer_address")}
    {info("Contact#", "customer_contact_phone")}
    {info("Email", "customer_contact_email")}
    {info("Tax ID", "customer_tax_id")}</td></tr></table>
    <table class="grid contact"><tr>
    <th style="width:119pt">Contact Person</th>
    <th style="width:133pt">Email</th>
    <th style="width:90pt">Contract Number</th>
    <th style="width:42pt">Currency</th></tr>
    <tr><td>{txt(source.get("contact_person"))}</td>
    <td><span class="link">{txt(source.get("contact_email"))}</span></td>
    <td>{txt(source.get("contract_number"))}</td>
    <td>{txt(currency)}</td></tr></table>
    {info("PO No.", "purchase_order_no")}
    """
    columns = """
    <table class="grid items"><tr>
    <th style="width:26pt">Item</th>
    <th style="width:310pt">Description</th>
    <th style="width:29pt">Qty</th>
    <th style="width:52pt">Price</th>
    <th style="width:64pt">Extended Price</th></tr>
    """
    totals = f"""
    <div class="totals">{tax_rows}
    <p><b>Total Credit Amount:
    &nbsp; {money(note["amount"])}</b></p></div>
    <div class="terms"><b>
    Reason for Credit Note / Additional Notes:
    </b><br>{txt(reason)}<br>{notes}</div>
    """
    footer = f"""
    <div class="remarks"><b>Remarks:</b> {remarks}
    <div class="bank">{bank}</div>
    <i>{txt(source.get("remittance_instruction"))}</i></div>
    <div class="signature"><b>{txt(source["seller_name"])}</b><br>
    {signature_html}
    Name: {txt(note.get("signatory_name", source.get("signatory_name")))}<br>
    Title: {txt(note.get("signatory_title", source.get("signatory_title")))}<br>
    Date: {display_date(note["date"])}</div>
    """
    css = """
    body {margin:0;font-family:sans-serif;font-size:7.5pt;color:#181818;
        overflow-wrap:anywhere;line-height:1.4}
    .link {color:#1548b3;text-decoration:underline}
    .heading {text-align:center;margin:12pt 0 22pt}
    h2 {font-size:13.5pt;font-weight:normal;margin:2pt}
    h3 {font-size:11pt;font-weight:normal;text-decoration:underline}
    table {width:100%;border-collapse:collapse;margin:8pt 0}
    td,th {padding:1pt 2pt;vertical-align:top;overflow-wrap:anywhere}
    .right {text-align:right}
    .left {text-align:left}
    .meta {table-layout:fixed;margin-bottom:18pt}
    .seller-meta {width:48%;overflow-wrap:anywhere}
    .document-meta {width:52%;white-space:nowrap;overflow-wrap:normal}
    .identifiers {margin:0;table-layout:fixed}
    .identifiers td {padding:1pt 3pt;text-align:right;font-weight:bold}
    .identifiers .value {text-align:center;font-weight:normal;
        white-space:normal;overflow-wrap:anywhere;border-bottom:.6pt solid #777}
    th {background:#808080;color:white;font-weight:bold}
    .grid td,.grid th,.customer td,.customer th {border:.6pt solid #777}
    .grid td {text-align:center}
    .grid td.right {text-align:right}
    .grid td.left {text-align:left;font-weight:bold}
    .customer {width:67%;margin-bottom:13pt}
    .contact {width:78%;margin-bottom:3pt;table-layout:fixed}
    .items {table-layout:fixed;margin:0}
    .items td {vertical-align:middle}
    .items th {background:#dadada;color:#222}
    .items td {height:15pt}
    .totals {text-align:right;margin:8pt 0}
    .totals p {margin:3pt 0}
    .terms {font-style:italic;border:.6pt solid #777;padding:4pt;margin-top:10pt}
    .remarks {width:72%;margin-top:16pt}
    .bank {border:.6pt solid #777;padding:3pt}
    .signature {margin-left:67%;margin-top:12pt;font-size:7pt}
    .signature-line {border-bottom:.6pt solid #777;height:23pt}
    """
    if len(rows) > 4:
        css += """
        .contact {margin-bottom:0}
        .items td {padding:0 2pt;height:12pt;line-height:1.2}
        .totals, .remarks, .signature {margin-top:8pt}
        """
    page = pymupdf.paper_rect("a4")
    content = page + (45, 30, -45, -30)
    output = BytesIO()
    writer = pymupdf.DocumentWriter(output)
    device = writer.begin_page(page)
    top = content.y0

    def new_page():
        """Continue on a fresh sheet with the document reference."""
        nonlocal device, top
        writer.end_page()
        device = writer.begin_page(page)
        label = f'<div class="right">Credit Note &nbsp; {number}</div>'
        banner = pymupdf.Story(label, user_css=css)
        _, box = banner.place(content)
        banner.draw(device)
        top = box[3] + 8

    def block(markup, gap=0, continuation=None):
        """Move a complete section when it fits on the next sheet."""
        nonlocal top
        story = pymupdf.Story(markup, user_css=css, archive=archive)
        if top + gap + 20 > content.y1:
            new_page()
        rect = pymupdf.Rect(content)
        rect.y0 = top + gap
        more, box = story.place(rect)
        if more and not continuation:
            story.reset()
            fits = not story.place(content + (0, 20, 0, 0))[0]
            story.reset()
            if fits:
                new_page()
                rect.y0 = top
            more, box = story.place(rect)
        while more:
            if box[3] <= rect.y0:
                raise ValueError("Credit note section exceeds page size")
            story.draw(device)
            new_page()
            if continuation:
                block(continuation)
            rect.y0 = top
            more, box = story.place(rect)
        story.draw(device)
        top = box[3]

    try:
        block(header)
        # Fit whole line items and repeat the heading on every sheet.
        gap = 22
        while rows:
            rect = content + (0, top + gap - content.y0, 0, 0)
            low, high = 0, min(len(rows), 64)
            while low < high:
                count = (low + high + 1) // 2
                table = columns + "".join(rows[:count]) + "</table>"
                probe = pymupdf.Story(table, user_css=css)
                if rect.height < 30 or probe.place(rect)[0]:
                    high = count - 1
                else:
                    low = count
            if not low and gap:
                new_page()
                gap = 0
                continue
            count = max(1, low)
            block(
                columns + "".join(rows[:count]) + "</table>",
                gap=gap,
                continuation=columns + "</table>",
            )
            del rows[:count]
            if rows:
                new_page()
                gap = 0
        block(totals)
        block(footer)
        writer.end_page()
    finally:
        writer.close()
    with pymupdf.open(stream=output.getvalue(), filetype="pdf") as pdf:
        pdf.subset_fonts()
        return pdf.tobytes(garbage=4, deflate=True)
