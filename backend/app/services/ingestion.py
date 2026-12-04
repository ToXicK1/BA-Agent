"""Uploads: validation, storage, text extraction with locators, chunking."""

import csv
import hashlib
import io
import re
import uuid
import zipfile
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from pypdf import PdfReader
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import Invalid, NotFound, TooLarge
from app.models import DocumentChunk, SourceDocument
from app.security.principal import Principal
from app.security.untrusted import looks_like_injection, strip_invisible
from app.services.audit import audit
from app.services.docx_io import read_docx

ALLOWED = {"pdf", "docx", "xlsx", "txt", "csv", "md", "vtt", "srt"}
MAX_PAGES, MAX_CHARS, MAX_EXPANDED = 1500, 3_000_000, 250_000_000
CHUNK_CHARS = 1800
_TIME = re.compile(r"(\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d{1,3})?)")
_SPEAKER_LINE = re.compile(r"^\s*(?:\[?\(?\d{1,2}:\d{2}(?::\d{2})?\)?\]?\s*)?[A-Z][\w .'-]{1,40}:\s+\S")

Segment = tuple[str, str]  # (locator, text)


def storage_dir(project_id: str) -> Path:
    path = get_settings().resolved_data_dir() / "uploads" / project_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def _check_content(ext: str, data: bytes) -> None:
    """The bytes must match the extension; a renamed executable never reaches a parser."""
    if ext == "pdf" and b"%PDF-" not in data[:1024]:
        raise Invalid("This file is not a PDF.")
    if ext in ("docx", "xlsx"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                infos = z.infolist()
                if len(infos) > 5000 or sum(i.file_size for i in infos) > MAX_EXPANDED:
                    raise TooLarge("The file expands to an unsafe size.")
                needed = "word/document.xml" if ext == "docx" else "xl/workbook.xml"
                names = {i.filename for i in infos}
                if needed not in names:
                    raise Invalid(f"This file is not a valid {ext.upper()}.")
                if any(n.lower().endswith("vbaproject.bin") for n in names):
                    raise Invalid("Files with macros are not accepted.")
        except zipfile.BadZipFile:
            raise Invalid(f"This file is not a valid {ext.upper()}.") from None
    if ext in ("txt", "csv", "md", "vtt", "srt") and b"\x00" in data[:8192] and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise Invalid("This file contains binary data, not text.")


def store_upload(db: Session, project_id: str, filename: str, data: bytes, kind: str, actor: Principal) -> SourceDocument:
    name = re.sub(r"[\x00-\x1f<>:\"/\\|?*]", "_", Path(filename or "").name)[-200:].strip() or "document"
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in ALLOWED:
        raise Invalid(f"Unsupported file type. Use: {', '.join(sorted(ALLOWED))}.")
    if not data:
        raise Invalid("The file is empty.")
    if len(data) > get_settings().max_upload_mb * 1024 * 1024:
        raise TooLarge(f"The file is larger than {get_settings().max_upload_mb} MB.")
    _check_content(ext, data)
    digest = hashlib.sha256(data).hexdigest()
    duplicate = db.scalar(select(SourceDocument).where(SourceDocument.project_id == project_id, SourceDocument.sha256 == digest))
    if duplicate:
        raise Invalid(f"This file is already in the project as '{duplicate.filename}'.", document_id=duplicate.id)
    if ext in ("vtt", "srt"):
        kind = "transcript"
    storage_name = f"{uuid.uuid4().hex}.bin"  # never derived from user input
    (storage_dir(project_id) / storage_name).write_bytes(data)
    doc = SourceDocument(project_id=project_id, filename=name, kind="transcript" if kind == "transcript" else "document",
                         extension=ext, size=len(data), sha256=digest, storage_name=storage_name, uploaded_by=actor.id)
    db.add(doc)
    db.flush()
    audit(db, actor, "document.uploaded", project_id=project_id, entity_type="source_document", entity_id=doc.id,
          summary=name, detail={"sha256": digest, "size": len(data)})
    return doc


def get_document(db: Session, project_id: str, document_id: str) -> SourceDocument:
    doc = db.scalar(select(SourceDocument).where(SourceDocument.id == document_id, SourceDocument.project_id == project_id))
    if doc is None:
        raise NotFound("Document not found")
    return doc


def delete_document(db: Session, project_id: str, document_id: str, actor: Principal) -> None:
    actor.require_human("Deleting a document")
    doc = get_document(db, project_id, document_id)
    (storage_dir(project_id) / doc.storage_name).unlink(missing_ok=True)
    db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == doc.id))
    db.delete(doc)
    audit(db, actor, "document.deleted", project_id=project_id, entity_type="source_document", entity_id=document_id, summary=doc.filename)


# ---------------------------------------------------------------- extraction


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16") if data[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig",):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("cp1252", errors="replace")


def _pdf(data: bytes, meta: dict, warnings: list[str]) -> list[Segment]:
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted and not reader.decrypt(""):
        raise Invalid("This PDF is password protected. Remove the password and upload it again.")
    if len(reader.pages) > MAX_PAGES:
        raise Invalid(f"This PDF has more than {MAX_PAGES} pages.")
    meta["pages"] = len(reader.pages)
    if reader.metadata:
        meta.update({k: str(v)[:300] for k, v in (("title", reader.metadata.title), ("author", reader.metadata.author)) if v})
    out, empty = [], []
    for i, page in enumerate(reader.pages, 1):
        text = page.extract_text() or ""
        if text.strip():
            out.append((f"page {i}", text))
        else:
            empty.append(i)
    if empty:
        shown = ", ".join(map(str, empty[:15])) + ("..." if len(empty) > 15 else "")
        warnings.append(f"No text on page(s) {shown}. They may be scanned images; OCR is not supported.")
    return out


def _docx(data: bytes, meta: dict) -> list[Segment]:
    out: list[Segment] = []
    section, lines, paragraph, start = "start", [], 0, 1

    def flush() -> None:
        if lines:
            out.append((f"section '{section[:150]}', paragraph {start}", "\n".join(lines)))
            lines.clear()

    for kind, text in read_docx(data):
        paragraph += 1
        if kind == "heading":
            flush()
            section, start = text, paragraph
        elif not lines:
            start = paragraph
        lines.append(text)
    flush()
    meta["paragraphs"] = paragraph
    return out


def _xlsx(data: bytes, meta: dict, warnings: list[str]) -> list[Segment]:
    book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    out: list[Segment] = []
    meta["sheets"] = book.sheetnames
    for ws in book.worksheets:
        block, first = [], 1
        for n, row in enumerate(ws.iter_rows(values_only=True), 1):
            if n > 20_000:
                warnings.append(f"Sheet '{ws.title}' was cut at 20,000 rows.")
                break
            values = [str(v).strip() if v is not None else "" for v in row[:60]]
            if any(values):
                if not block:
                    first = n
                block.append(" | ".join(values).rstrip(" |"))
            if len(block) >= 25:
                out.append((f"sheet '{ws.title}', rows {first}-{n}", "\n".join(block)))
                block = []
        if block:
            out.append((f"sheet '{ws.title}', from row {first}", "\n".join(block)))
    book.close()
    return out


def _csv(text: str) -> list[Segment]:
    try:
        dialect: Any = csv.Sniffer().sniff(text[:5000], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = [(i, " | ".join(c.strip() for c in row)) for i, row in enumerate(csv.reader(io.StringIO(text), dialect), 1) if any(c.strip() for c in row)]
    return [(f"rows {b[0][0]}-{b[-1][0]}", "\n".join(r for _, r in b)) for b in (rows[i:i + 25] for i in range(0, len(rows), 25))]


def _markdown(text: str) -> list[Segment]:
    out: list[Segment] = []
    section, lines, start = "start", [], 1
    for n, line in enumerate(text.splitlines(), 1):
        if re.match(r"#{1,6}\s", line):
            if any(x.strip() for x in lines):
                out.append((f"section '{section[:150]}', line {start}", "\n".join(lines)))
            section, lines, start = line.lstrip("# ").strip(), [], n
        lines.append(line)
    if any(x.strip() for x in lines):
        out.append((f"section '{section[:150]}', line {start}", "\n".join(lines)))
    return out


def _captions(text: str) -> list[Segment]:
    """VTT and SRT: one segment per cue, located by its start time."""
    cues: list[Segment] = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n")):
        lines = block.strip().splitlines()
        at = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if at is None:
            continue
        stamp = _TIME.search(lines[at])
        body = " ".join(re.sub(r"<v\s+([^>]+)>", r"\1: ", line) for line in lines[at + 1:])
        body = re.sub(r"</?[^>]+>", "", body).strip()
        if body:
            cues.append((f"at {re.split(r'[.,]', stamp.group(1))[0]}" if stamp else "", body))
    return cues


def _plain(text: str, transcript: bool) -> list[Segment]:
    lines = text.splitlines()
    if transcript or sum(bool(_SPEAKER_LINE.match(x)) for x in lines[:60]) >= 4:
        out: list[Segment] = []
        for n, line in enumerate(lines, 1):
            if line.strip():
                stamp = _TIME.search(line[:24])
                out.append((f"at {stamp.group(1)}" if stamp else f"line {n}", line.strip()))
        return out
    out, block, start = [], [], 1
    for n, line in enumerate([*lines, ""], 1):
        if line.strip():
            if not block:
                start = n
            block.append(line)
        elif block:
            out.append((f"lines {start}-{n - 1}", "\n".join(block)))
            block = []
    return out


def extract(ext: str, data: bytes, kind: str) -> tuple[list[Segment], dict, list[str]]:
    meta: dict[str, Any] = {}
    warnings: list[str] = []
    if ext == "pdf":
        segments = _pdf(data, meta, warnings)
    elif ext == "docx":
        segments = _docx(data, meta)
    elif ext == "xlsx":
        segments = _xlsx(data, meta, warnings)
    else:
        text = _decode(data)
        segments = (_csv(text) if ext == "csv" else _captions(text) if ext in ("vtt", "srt")
                    else _markdown(text) if ext == "md" and kind != "transcript" else _plain(text, kind == "transcript"))
    total = sum(len(t) for _, t in segments)
    if not total:
        raise Invalid("No readable text was found in this file.")
    if total > MAX_CHARS:
        raise Invalid("The text is too long for one document. Split it and upload the parts.")
    meta["characters"] = total
    return segments, meta, warnings


def chunk(segments: list[Segment]) -> list[Segment]:
    """Merges small neighbours and splits long text; the locator always names where a chunk starts and ends."""
    out: list[Segment] = []
    buffer: list[str] = []
    first = last = ""
    size = 0

    def flush() -> None:
        nonlocal size
        if buffer:
            out.append((first if first == last else f"{first} to {last.removeprefix('at ')}", "\n".join(buffer)))
            buffer.clear()
            size = 0

    for locator, raw in segments:
        text = strip_invisible(raw.replace("\x00", "")).strip()
        mergeable = locator.startswith(("at ", "line "))
        if not mergeable or size + len(text) > CHUNK_CHARS:
            flush()
        while len(text) > CHUNK_CHARS * 1.3:
            cut = max(text.rfind("\n", 0, CHUNK_CHARS), text.rfind(". ", 0, CHUNK_CHARS) + 1, CHUNK_CHARS // 2)
            out.append((locator, text[:cut].strip()))
            text = text[cut:].strip()
        if not text:
            continue
        if not buffer:
            first = locator
        last = locator
        buffer.append(text)
        size += len(text)
        if not mergeable:
            flush()
    flush()
    return out


def read_document(doc: SourceDocument) -> tuple[list[Segment], dict, list[str]]:
    """Parsing can take a while, so it runs without a database session. Raises when the file is unreadable."""
    data = (storage_dir(doc.project_id) / doc.storage_name).read_bytes()
    segments, meta, warnings = extract(doc.extension, data, doc.kind)
    return chunk(segments), meta, warnings


def store_chunks(db: Session, doc: SourceDocument, chunks: list[Segment], meta: dict, warnings: list[str]) -> None:
    db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == doc.id))
    flagged = 0
    for i, (locator, text) in enumerate(chunks):
        suspicious = looks_like_injection(text)
        flagged += suspicious
        db.add(DocumentChunk(project_id=doc.project_id, document_id=doc.id, ordinal=i, locator=locator[:300], text=text,
                             suspicious=suspicious))
    if flagged:
        warnings.append(f"{flagged} passage(s) contain text that looks like instructions to an AI. They are treated as content only.")
    doc.doc_metadata = {**meta, "chunks": len(chunks)}
    doc.warnings = warnings
    doc.status, doc.error = "ready", ""
