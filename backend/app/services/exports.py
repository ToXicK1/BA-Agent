"""Markdown, DOCX, PDF and XLSX exports."""

import re
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFError, TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy.orm import Session

from app.core.errors import Invalid
from app.database.base import now
from app.models import Project
from app.services import records, traceability
from app.services.docx_io import write_docx
from app.services.entities import entity
from app.services.markdown import Run, parse

MEDIA = {
    "md": "text/markdown; charset=utf-8",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pdf": "application/pdf",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
ACCENT = colors.HexColor("#1F4E5F")


def safe_filename(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-.")[:100] or "export"


def status_label(record) -> str:
    return "Approved" if record.status == "approved" else f"{record.status.replace('_', ' ').title()} - not approved"


def export_deliverable(project: Project, record, fmt: str) -> tuple[bytes, str, str]:
    if fmt not in MEDIA:
        raise Invalid("Format must be md, docx, pdf or xlsx.")
    meta = [("Project", project.name), ("Client", project.client or "Not recorded"), ("Document", f"{record.code} version {record.version}"),
            ("Status", status_label(record)), ("Last updated", record.updated_at.strftime("%d %B %Y")), ("Exported", now().strftime("%d %B %Y %H:%M UTC"))]
    name = safe_filename(f"{record.code}-{record.title}-v{record.version}") + "." + fmt
    if fmt == "md":
        header = f"# {record.title}\n\n" + "\n".join(f"- **{k}:** {v}" for k, v in meta) + "\n\n"
        return (header + record.content_md).encode(), MEDIA[fmt], name
    blocks = parse(record.content_md)
    if fmt == "docx":
        return write_docx(blocks, title=record.title, subtitle=project.name, meta=meta, status=status_label(record)), MEDIA[fmt], name
    if fmt == "pdf":
        return _pdf(blocks, record.title, project.name, meta, status_label(record)), MEDIA[fmt], name
    return _document_xlsx(blocks, record.title, meta), MEDIA[fmt], name


# ---------------------------------------------------------------- PDF


def _fonts() -> tuple[str, str, str, str]:
    """A Unicode font when one is installed; otherwise the built-in Latin fonts."""
    candidates = [
        ("DejaVu", "/usr/share/fonts/truetype/dejavu", ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf", "DejaVuSans-Oblique.ttf", "DejaVuSansMono.ttf")),
        ("Arial", "C:/Windows/Fonts", ("arial.ttf", "arialbd.ttf", "ariali.ttf", "consola.ttf")),
        ("ArialMac", "/System/Library/Fonts/Supplemental", ("Arial.ttf", "Arial Bold.ttf", "Arial Italic.ttf", "Courier New.ttf")),
    ]
    for family, folder, files in candidates:
        names = tuple(f"{family}-{i}" for i in range(4))
        if names[0] in pdfmetrics.getRegisteredFontNames():
            return names
        try:
            if all((Path(folder) / f).exists() for f in files):
                for n, f in zip(names, files, strict=True):
                    pdfmetrics.registerFont(TTFont(n, str(Path(folder) / f)))
                return names
        except (TTFError, OSError):
            continue
    return "Helvetica", "Helvetica-Bold", "Helvetica-Oblique", "Courier"


def _markup(runs: list[Run], fonts: tuple[str, str, str, str]) -> str:
    out = []
    for r in runs:
        text = escape(re.sub("[\x00-\x08\x0b\x0c\x0e-\x1f]", "", r.text)).replace("\n", "<br/>")
        if r.code:
            text = f'<font name="{fonts[3]}">{text}</font>'
        elif r.bold:
            text = f'<font name="{fonts[1]}">{text}</font>'
        elif r.italic:
            text = f'<font name="{fonts[2]}">{text}</font>'
        out.append(text)
    return "".join(out)


def _pdf(blocks, title: str, subtitle: str, meta: list[tuple[str, str]], status: str) -> bytes:
    fonts = _fonts()
    body = ParagraphStyle("body", fontName=fonts[0], fontSize=10, leading=14.5, spaceAfter=6)
    small = ParagraphStyle("cell", parent=body, fontSize=8, leading=10.5, spaceAfter=0, splitLongWords=1)
    head_cell = ParagraphStyle("headcell", parent=small, fontName=fonts[1], textColor=colors.white)
    heads = {i: ParagraphStyle(f"h{i}", parent=body, fontName=fonts[1], textColor=ACCENT, fontSize=s, leading=s * 1.3,
                               spaceBefore=s * 0.9, spaceAfter=5, keepWithNext=1) for i, s in ((1, 16), (2, 13), (3, 11), (4, 10))}
    quote = ParagraphStyle("quote", parent=body, leftIndent=10, textColor=colors.HexColor("#404B50"), borderPadding=4)
    code = ParagraphStyle("code", parent=body, fontName=fonts[3], fontSize=8, leading=11, backColor=colors.HexColor("#F2F4F5"))
    story: list = [Spacer(1, 25 * mm), Paragraph(escape(title), ParagraphStyle("t", parent=heads[1], fontSize=25, leading=31)),
                   Paragraph(escape(subtitle), ParagraphStyle("s", parent=body, fontSize=13, leading=18, textColor=colors.HexColor("#5A6A70"))), Spacer(1, 6 * mm)]

    def grid(rows: list[list], header: bool = True) -> Table:
        columns = max(len(r) for r in rows)
        sizes = [max(min(sum(len(x.text) for x in r[c]), 55) if c < len(r) else 0 for r in rows) + 7 for c in range(columns)]
        width = 174 * mm
        data = [[Paragraph(_markup(r[c], fonts) if c < len(r) else "", head_cell if header and i == 0 else small) for c in range(columns)] for i, r in enumerate(rows)]
        style = [("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#BFC8CC")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                 ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]
        if header:
            style.append(("BACKGROUND", (0, 0), (-1, 0), ACCENT))
        return Table(data, colWidths=[width * s / sum(sizes) for s in sizes], repeatRows=1 if header else 0,
                     style=TableStyle(style), splitInRow=1)

    if meta:
        story += [grid([[[Run(k, bold=True)], [Run(v)]] for k, v in meta], header=False), Spacer(1, 8 * mm)]
    for b in blocks:
        if b.kind == "heading":
            story.append(Paragraph(_markup(b.runs, fonts), heads[min(b.level, 4)]))
        elif b.kind == "table":
            story += [grid(b.rows), Spacer(1, 4 * mm)]
        elif b.kind == "list_item":
            indent = 14 + b.level * 14
            style = ParagraphStyle(f"li{b.level}", parent=body, leftIndent=indent, bulletIndent=indent - 12, spaceAfter=3)
            story.append(Paragraph(_markup(b.runs, fonts), style, bulletText=f"{b.number}." if b.ordered else "•"))
        else:
            story.append(Paragraph(_markup(b.runs, fonts), {"quote": quote, "code": code}.get(b.kind, body)))

    def page(canvas, doc) -> None:
        canvas.saveState()
        canvas.setFont(fonts[0], 8)
        canvas.setFillColor(colors.HexColor("#5A6A70"))
        canvas.drawString(18 * mm, 10 * mm, f"{title[:80]}  |  {status}")
        canvas.drawRightString(192 * mm, 10 * mm, f"Page {doc.page}")
        canvas.restoreState()

    buffer = BytesIO()
    SimpleDocTemplate(buffer, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=18 * mm, bottomMargin=18 * mm,
                      title=title, author="BA Intelligence Platform").build(story, onFirstPage=page, onLaterPages=page)
    return buffer.getvalue()


# ---------------------------------------------------------------- XLSX


def _safe(value: object) -> object:
    """Text that starts like a formula is stored as text, so a hostile requirement cannot execute in Excel."""
    if value is None or isinstance(value, int | float):
        return value
    if isinstance(value, list):
        value = "\n".join(str(v) if not isinstance(v, dict) else " | ".join(str(x) for x in v.values()) for v in value)
    if isinstance(value, dict):
        value = str(value)
    text = re.sub("[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(value))[:32_000]
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _sheet(book: Workbook, name: str, headers: list[str], rows: list[list]) -> None:
    ws = book.create_sheet(re.sub(r"[\\/*?:\[\]]", " ", name)[:31])
    ws.append(headers)
    for row in rows:
        ws.append([_safe(v) for v in row])
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F4E5F")
    for i, header in enumerate(headers, 1):
        longest = max([len(header)] + [min(len(str(r[i - 1] or "")), 60) for r in rows if i <= len(r)])
        ws.column_dimensions[get_column_letter(i)].width = min(longest + 3, 60)
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "A2"
    if rows:
        ws.auto_filter.ref = ws.dimensions


def _save(book: Workbook) -> bytes:
    if "Sheet" in book.sheetnames and len(book.sheetnames) > 1:
        del book["Sheet"]
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _document_xlsx(blocks, title: str, meta: list[tuple[str, str]]) -> bytes:
    book = Workbook()
    _sheet(book, "Document", ["Field", "Value"], [["Title", title], *map(list, meta)])
    heading, text_rows, count = title, [], 0
    for b in blocks:
        plain = "".join(r.text for r in b.runs)
        if b.kind == "heading":
            heading = plain
        elif b.kind == "table":
            count += 1
            rows = [["".join(r.text for r in c) for c in row] for row in b.rows]
            _sheet(book, f"{count} {heading}", rows[0], rows[1:])
        else:
            text_rows.append([heading, plain])
    _sheet(book, "Text", ["Section", "Content"], text_rows)
    return _save(book)


def export_records(db: Session, project_id: str, type_keys: list[str]) -> bytes:
    book = Workbook()
    for key in type_keys:
        et = entity(key)
        rows = records.live(db, project_id, key)
        columns = [f for f in et.field_names if f not in ("model", "content_md")]
        _sheet(book, et.plural, ["ID", *(c.replace("_", " ").capitalize() for c in columns), "Status", "Version", "Created by"],
               [[r.code, *(getattr(r, c) for c in columns), r.status, r.version, r.created_by] for r in rows])
    return _save(book)


def export_traceability(db: Session, project_id: str) -> bytes:
    book = Workbook()
    data = traceability.matrix(db, project_id)
    stages = [s for s in data["stages"]]
    _sheet(book, "Traceability matrix", ["ID", "Requirement", "Status", "Priority", *(s["label"] for s in stages), "Acceptance"],
           [[r["code"], r["title"], r["status"], r["priority"], *(", ".join(c["code"] for c in r["cells"][s["key"]]) for s in stages), r["acceptance"]]
            for r in data["rows"]])
    _sheet(book, "Gaps", ["ID", "Title", "Severity", "Gap"],
           [[g["code"], g["title"], g["severity"], g["message"]] for g in traceability.gaps(db, project_id)])
    return _save(book)
