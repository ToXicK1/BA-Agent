"""Markdown -> neutral blocks, consumed by the DOCX and PDF writers."""

from dataclasses import dataclass, field

from markdown_it import MarkdownIt

_md = MarkdownIt("commonmark", {"html": False}).enable("table")


@dataclass
class Run:
    text: str
    bold: bool = False
    italic: bool = False
    code: bool = False


@dataclass
class Block:
    kind: str  # heading | paragraph | list_item | table | code | quote
    runs: list[Run] = field(default_factory=list)
    level: int = 0
    ordered: bool = False
    number: int = 0
    rows: list[list[list[Run]]] = field(default_factory=list)


def _inline(token) -> list[Run]:
    runs: list[Run] = []
    bold = italic = 0
    href = ""
    for child in token.children or []:
        if child.type == "strong_open":
            bold += 1
        elif child.type == "strong_close":
            bold -= 1
        elif child.type == "em_open":
            italic += 1
        elif child.type == "em_close":
            italic -= 1
        elif child.type == "link_open":
            href = str(child.attrGet("href") or "")
        elif child.type == "link_close":
            if href.startswith("http") and (not runs or href not in runs[-1].text):
                runs.append(Run(f" ({href})"))
            href = ""
        elif child.type == "code_inline":
            runs.append(Run(child.content, bold > 0, italic > 0, True))
        elif child.type == "softbreak":
            runs.append(Run(" "))
        elif child.type == "hardbreak":
            runs.append(Run("\n"))
        elif child.content:
            runs.append(Run(child.content, bold > 0, italic > 0))
    return runs


def parse(text: str) -> list[Block]:
    blocks: list[Block] = []
    lists: list[list] = []  # [ordered, counter]
    first_in_item = False
    quote = 0
    rows: list[list[list[Run]]] = []
    in_table = False
    heading = 0
    for t in _md.parse(text or ""):
        if t.type == "heading_open":
            heading = int(t.tag[1])
        elif t.type == "heading_close":
            heading = 0
        elif t.type in ("bullet_list_open", "ordered_list_open"):
            lists.append([t.type.startswith("ordered"), 0])
        elif t.type in ("bullet_list_close", "ordered_list_close"):
            lists.pop()
        elif t.type == "list_item_open":
            lists[-1][1] += 1
            first_in_item = True
        elif t.type == "blockquote_open":
            quote += 1
        elif t.type == "blockquote_close":
            quote -= 1
        elif t.type == "table_open":
            rows, in_table = [], True
        elif t.type == "tr_open":
            rows.append([])
        elif t.type == "table_close":
            in_table = False
            if rows:
                blocks.append(Block("table", rows=rows))
        elif t.type in ("fence", "code_block"):
            blocks.append(Block("code", [Run(t.content.rstrip("\n"), code=True)]))
        elif t.type == "inline":
            runs = _inline(t)
            if in_table:
                rows[-1].append(runs)
            elif heading:
                blocks.append(Block("heading", runs, level=heading))
            elif lists and first_in_item:
                blocks.append(Block("list_item", runs, level=len(lists) - 1, ordered=lists[-1][0], number=lists[-1][1]))
                first_in_item = False
            elif quote:
                blocks.append(Block("quote", runs))
            else:
                blocks.append(Block("paragraph", runs))
    return blocks


def cell(text: object) -> str:
    """Escapes a value for use inside a Markdown table cell."""
    value = str(text if text not in (None, "") else "—")
    return value.replace("\\", "\\\\").replace("|", "\\|").replace("\r", "").replace("\n", " ").strip()


def table(headers: list[str], rows: list[list[object]]) -> str:
    if not rows:
        return "_None recorded._"
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(cell(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)
