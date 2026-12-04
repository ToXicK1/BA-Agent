"""Minimal OOXML reader and writer (see docs/adr/0002). Output is styled, editable Word content:
real headings, lists, tables with repeating header rows, page numbers and an updatable contents field."""

import re
import zipfile
from collections.abc import Iterator
from io import BytesIO
from xml.sax.saxutils import escape

from defusedxml import ElementTree as SafeET

from app.services.markdown import Block, Run

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_q = f"{{{W}}}"
_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")
ACCENT = "1F4E5F"


def _esc(text: str) -> str:
    return escape(_CONTROL.sub("", text))


# ---------------------------------------------------------------- reading


def read_docx(data: bytes) -> Iterator[tuple[str, str]]:
    """Yields (kind, text) in document order; kind is heading | paragraph | table."""
    with zipfile.ZipFile(BytesIO(data)) as archive:
        body = SafeET.fromstring(archive.read("word/document.xml")).find(f"{_q}body")
        headings = _heading_styles(archive)
    if body is None:
        return
    yield from _blocks(body, headings)


def _heading_styles(archive: zipfile.ZipFile) -> set[str]:
    found = {f"Heading{i}" for i in range(1, 10)} | {"Title"}
    if "word/styles.xml" in archive.namelist():
        for style in SafeET.fromstring(archive.read("word/styles.xml")).iter(f"{_q}style"):
            name = style.find(f"{_q}name")
            if name is not None and (name.get(f"{_q}val") or "").lower().startswith(("heading", "title")):
                found.add(style.get(f"{_q}styleId") or "")
    return found


def _blocks(parent, headings: set[str]) -> Iterator[tuple[str, str]]:
    for child in parent:
        if child.tag == f"{_q}p":
            text = _paragraph(child)
            if text.strip():
                style = child.find(f"{_q}pPr/{_q}pStyle")
                is_heading = style is not None and style.get(f"{_q}val") in headings
                yield ("heading" if is_heading else "paragraph"), text.strip()
        elif child.tag == f"{_q}tbl":
            for row in child.iter(f"{_q}tr"):
                cells = [" ".join(_paragraph(p) for p in cell.iter(f"{_q}p")).strip() for cell in row.findall(f"{_q}tc")]
                if any(cells):
                    yield "table", " | ".join(cells)
        elif child.tag == f"{_q}sdt":
            content = child.find(f"{_q}sdtContent")
            if content is not None:
                yield from _blocks(content, headings)


def _paragraph(p) -> str:
    out = []
    for node in p.iter():
        if node.tag == f"{_q}t":
            out.append(node.text or "")
        elif node.tag == f"{_q}tab":
            out.append("\t")
        elif node.tag in (f"{_q}br", f"{_q}cr"):
            out.append("\n")
    return "".join(out)


# ---------------------------------------------------------------- writing


def _runs(runs: list[Run], extra: str = "") -> str:
    out = []
    for r in runs:
        props = extra
        if r.bold:
            props += "<w:b/>"
        if r.italic:
            props += "<w:i/>"
        if r.code:
            props += '<w:rFonts w:ascii="Consolas" w:hAnsi="Consolas"/>'
        pieces = _esc(r.text).split("\n")
        inner = "<w:br/>".join(f'<w:t xml:space="preserve">{p}</w:t>' for p in pieces)
        out.append(f"<w:r>{'<w:rPr>' + props + '</w:rPr>' if props else ''}{inner}</w:r>")
    return "".join(out)


def _p(runs: list[Run], style: str = "", props: str = "", extra: str = "") -> str:
    head = (f'<w:pStyle w:val="{style}"/>' if style else "") + props
    return f"<w:p>{'<w:pPr>' + head + '</w:pPr>' if head else ''}{_runs(runs, extra)}</w:p>"


def _table(rows: list[list[list[Run]]]) -> str:
    columns = max(len(r) for r in rows)
    weights = [max(min(sum(len(x.text) for x in r[c]), 60) if c < len(r) else 0 for r in rows) + 6 for c in range(columns)]
    total = sum(weights)
    widths = [int(9400 * w / total) for w in weights]
    out = ['<w:tbl><w:tblPr><w:tblStyle w:val="BATable"/><w:tblW w:w="9400" w:type="dxa"/>'
           '<w:tblLayout w:type="fixed"/><w:tblLook w:val="0020" w:firstRow="1"/></w:tblPr><w:tblGrid>',
           "".join(f'<w:gridCol w:w="{w}"/>' for w in widths), "</w:tblGrid>"]
    for i, row in enumerate(rows):
        head = '<w:trPr><w:cantSplit/><w:tblHeader/></w:trPr>' if i == 0 else "<w:trPr><w:cantSplit/></w:trPr>"
        out.append(f"<w:tr>{head}")
        for c in range(columns):
            shade = f'<w:shd w:val="clear" w:color="auto" w:fill="{ACCENT}"/>' if i == 0 else ""
            colour = '<w:b/><w:color w:val="FFFFFF"/>' if i == 0 else ""
            cell = row[c] if c < len(row) else []
            out.append(f'<w:tc><w:tcPr><w:tcW w:w="{widths[c]}" w:type="dxa"/>{shade}</w:tcPr>{_p(cell, "TableText", extra=colour)}</w:tc>')
        out.append("</w:tr>")
    out.append("</w:tbl><w:p/>")
    return "".join(out)


def write_docx(blocks: list[Block], *, title: str, subtitle: str, meta: list[tuple[str, str]], status: str) -> bytes:
    body = [_p([Run(title)], "Title"), _p([Run(subtitle)], "Subtitle") if subtitle else ""]
    if meta:
        body.append(_table([[[Run("Document control")], [Run("")]], *([[Run(k)], [Run(v)]] for k, v in meta)]))
    if any(b.kind == "heading" for b in blocks):
        body.append(_p([Run("Contents")], "TOCHeading"))
        body.append('<w:p><w:r><w:fldChar w:fldCharType="begin" w:dirty="true"/></w:r><w:r><w:instrText xml:space="preserve"> TOC \\o "1-3" \\h \\z \\u </w:instrText></w:r>'
                    '<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>Right-click and choose Update Field to build the contents.</w:t></w:r>'
                    '<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p><w:p><w:r><w:br w:type="page"/></w:r></w:p>')
    numbering = 1
    list_ids = [1]
    previous_ordered = False
    for b in blocks:
        ordered = b.kind == "list_item" and b.ordered
        if b.kind == "heading":
            body.append(_p(b.runs, f"Heading{min(b.level, 4)}"))
        elif b.kind == "list_item":
            if ordered and not previous_ordered and b.level == 0:
                numbering += 1
                list_ids.append(numbering)
            num = numbering if ordered else 1
            body.append(_p(b.runs, "ListParagraph", f'<w:numPr><w:ilvl w:val="{min(b.level, 3)}"/><w:numId w:val="{num}"/></w:numPr>'))
        elif b.kind == "table":
            body.append(_table(b.rows))
        elif b.kind == "quote":
            body.append(_p(b.runs, "Quote"))
        elif b.kind == "code":
            body.append(_p(b.runs, "Code"))
        elif b.kind == "paragraph":
            body.append(_p(b.runs))
        previous_ordered = ordered or (previous_ordered and b.kind == "list_item" and b.level > 0)
    section = ('<w:sectPr><w:headerReference w:type="default" r:id="rId3"/><w:footerReference w:type="default" r:id="rId4"/>'
               '<w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1300" w:right="1250" w:bottom="1200" w:left="1250" w:header="600" w:footer="600" w:gutter="0"/></w:sectPr>')
    root = f'xmlns:w="{W}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    xml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    ct = "application/vnd.openxmlformats-officedocument.wordprocessingml"
    files = {
        "[Content_Types].xml": xml + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
        + "".join(f'<Override PartName="/word/{n}.xml" ContentType="{ct}.{t}+xml"/>' for n, t in (
            ("document", "document.main"), ("styles", "styles"), ("numbering", "numbering"), ("header1", "header"), ("footer1", "footer"), ("settings", "settings")))
        + '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/></Types>',
        "_rels/.rels": xml + f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="{rel}/officeDocument" Target="word/document.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/></Relationships>',
        "docProps/core.xml": xml + '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<dc:title>{_esc(title)}</dc:title><dc:creator>BA Intelligence Platform</dc:creator></cp:coreProperties>",
        "word/_rels/document.xml.rels": xml + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + "".join(f'<Relationship Id="rId{i}" Type="{rel}/{t}" Target="{f}.xml"/>' for i, (t, f) in enumerate(
            (("styles", "styles"), ("numbering", "numbering"), ("header", "header1"), ("footer", "footer1"), ("settings", "settings")), 1)) + "</Relationships>",
        "word/document.xml": xml + f"<w:document {root}><w:body>{''.join(body)}{section}</w:body></w:document>",
        "word/styles.xml": xml + _styles(root),
        "word/numbering.xml": xml + _numbering(root, list_ids),
        "word/settings.xml": xml + f'<w:settings {root}><w:updateFields w:val="true"/></w:settings>',
        "word/header1.xml": xml + f'<w:hdr {root}>{_p([Run(f"{title}   |   {status}")], "Header")}</w:hdr>',
        "word/footer1.xml": xml + f'<w:ftr {root}><w:p><w:pPr><w:pStyle w:val="Footer"/></w:pPr><w:r><w:t xml:space="preserve">Page </w:t></w:r>'
        '<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText>PAGE</w:instrText></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r></w:p></w:ftr>',
    }
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def _styles(root: str) -> str:
    def style(sid: str, name: str, ppr: str = "", rpr: str = "", based: str = "Normal", following: str = "") -> str:
        return (f'<w:style w:type="paragraph" w:styleId="{sid}"><w:name w:val="{name}"/><w:basedOn w:val="{based}"/>'
                f'{f"<w:next w:val={chr(34)}{following}{chr(34)}/>" if following else ""}<w:qFormat/>'
                f'{"<w:pPr>" + ppr + "</w:pPr>" if ppr else ""}{"<w:rPr>" + rpr + "</w:rPr>" if rpr else ""}</w:style>')

    heads = "".join(
        style(f"Heading{i}", f"heading {i}",
              f'<w:keepNext/><w:spacing w:before="{before}" w:after="100"/><w:outlineLvl w:val="{i - 1}"/>',
              f'<w:b/><w:color w:val="{ACCENT}"/><w:sz w:val="{size}"/>', following="Normal")
        for i, (size, before) in enumerate(((34, 400), (27, 300), (24, 240), (22, 200)), 1))
    line = "".join(f'<w:{s} w:val="single" w:sz="4" w:space="0" w:color="BFC8CC"/>' for s in ("top", "left", "bottom", "right", "insideH", "insideV"))
    return (
        f'<w:styles {root}><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="Calibri" w:cs="Calibri"/><w:sz w:val="22"/><w:lang w:val="en-GB"/></w:rPr></w:rPrDefault>'
        '<w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="269" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>'
        '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>'
        + heads
        + style("Title", "Title", '<w:spacing w:before="1200" w:after="80"/>', f'<w:b/><w:color w:val="{ACCENT}"/><w:sz w:val="52"/>')
        + style("Subtitle", "Subtitle", '<w:spacing w:after="400"/>', '<w:color w:val="5A6A70"/><w:sz w:val="26"/>')
        + style("TOCHeading", "TOC Heading", '<w:spacing w:before="300"/>', f'<w:b/><w:color w:val="{ACCENT}"/><w:sz w:val="28"/>')
        + "".join(style(f"TOC{i}", f"toc {i}", f'<w:tabs><w:tab w:val="right" w:leader="dot" w:pos="9400"/></w:tabs><w:spacing w:after="60"/><w:ind w:left="{(i - 1) * 240}"/>') for i in (1, 2, 3))
        + style("ListParagraph", "List Paragraph", '<w:spacing w:after="60"/>')
        + style("TableText", "Table Text", '<w:spacing w:before="40" w:after="40" w:line="240" w:lineRule="auto"/>', '<w:sz w:val="18"/>')
        + style("Quote", "Quote", f'<w:pBdr><w:left w:val="single" w:sz="18" w:space="10" w:color="{ACCENT}"/></w:pBdr><w:ind w:left="300"/>', '<w:color w:val="404B50"/>')
        + style("Code", "Code", '<w:shd w:val="clear" w:color="auto" w:fill="F2F4F5"/>', '<w:rFonts w:ascii="Consolas" w:hAnsi="Consolas"/><w:sz w:val="18"/>')
        + style("Header", "header", "", '<w:color w:val="5A6A70"/><w:sz w:val="17"/>')
        + style("Footer", "footer", '<w:jc w:val="right"/>', '<w:color w:val="5A6A70"/><w:sz w:val="17"/>')
        + f'<w:style w:type="table" w:styleId="BATable"><w:name w:val="BA Table"/><w:tblPr><w:tblBorders>{line}</w:tblBorders>'
        '<w:tblCellMar><w:left w:w="90" w:type="dxa"/><w:right w:w="90" w:type="dxa"/></w:tblCellMar></w:tblPr></w:style></w:styles>'
    )


def _numbering(root: str, ids: list[int]) -> str:
    def levels(ordered: bool) -> str:
        out = ""
        for i in range(4):
            fmt, text = ("decimal", f"%{i + 1}.") if ordered else ("bullet", "•" if i % 2 == 0 else "–")
            out += (f'<w:lvl w:ilvl="{i}"><w:start w:val="1"/><w:numFmt w:val="{fmt}"/><w:lvlText w:val="{text}"/><w:lvlJc w:val="left"/>'
                    f'<w:pPr><w:ind w:left="{(i + 1) * 360}" w:hanging="300"/></w:pPr></w:lvl>')
        return out

    nums = '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>'
    for n in ids[1:]:
        nums += f'<w:num w:numId="{n}"><w:abstractNumId w:val="1"/><w:lvlOverride w:ilvl="0"><w:startOverride w:val="1"/></w:lvlOverride></w:num>'
    return (f'<w:numbering {root}><w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="hybridMultilevel"/>{levels(False)}</w:abstractNum>'
            f'<w:abstractNum w:abstractNumId="1"><w:multiLevelType w:val="hybridMultilevel"/>{levels(True)}</w:abstractNum>{nums}</w:numbering>')
