import io
import zipfile

import pytest
from app.core.errors import Invalid
from app.core.text import normalise, similarity
from app.schemas.records import ProcessModel
from app.services import bpmn, exports, ingestion, quality
from app.services.docx_io import read_docx, write_docx
from app.services.markdown import parse, table
from defusedxml import ElementTree as ET
from openpyxl import Workbook, load_workbook
from pypdf import PdfReader

# ---- text

def test_normalise_and_similarity():
    assert normalise("It’s  a\n“Test”") == "it's a \"test\""
    assert similarity("The system shall send appointment reminders", "System shall send reminders for appointments") > 0.8
    assert similarity("Send reminders", "Export invoices to the ledger") < 0.2


# ---- quality rules

@pytest.mark.parametrize("text,rule", [
    ("The system shall be user friendly and fast", "vague-term"),
    ("The system shall notify the patient TBD hours before", "placeholder"),
    ("The system shall store records and the admin shall export them", "compound"),
    ("", "no-statement"),
])
def test_lint_finds(text, rule):
    assert rule in {i.rule for i in quality.lint_requirement("FR-001", "Some title", text, "functional")}


def test_lint_accepts_good_requirement():
    text = "The system shall send the patient an SMS reminder 24 hours before the appointment."
    assert quality.lint_requirement("FR-001", "Reminder", text, "functional") == []


def test_nfr_needs_measure():
    rules = lambda t: {i.rule for i in quality.lint_requirement("NFR-001", "Speed", t, "non_functional")}  # noqa: E731
    assert "nfr-no-measure" in rules("The system shall respond to searches without delay for patients")
    assert "nfr-no-measure" not in rules("The system shall return 95% of searches within 2 seconds")


def test_duplicates():
    found = quality.duplicates([("FR-001", "The system shall send SMS reminders to patients"),
                                ("FR-002", "System must send patients SMS reminders"), ("FR-003", "Export invoices")])
    assert [i.codes for i in found] == [["FR-001", "FR-002"]]


# ---- BPMN

def process(**kw):
    base = {"lanes": ["Patient", "System"], "nodes": [
        {"id": "start", "type": "start", "name": "Need", "lane": "Patient"}, {"id": "t1", "type": "user_task", "name": "Pick slot", "lane": "Patient"},
        {"id": "g1", "type": "exclusive_gateway", "name": "Free?", "lane": "System"}, {"id": "t2", "type": "service_task", "name": "Confirm <b> & notify", "lane": "System"},
        {"id": "end", "type": "end", "name": "Booked", "lane": "System"}],
        "flows": [{"source": "start", "target": "t1"}, {"source": "t1", "target": "g1"}, {"source": "g1", "target": "t2", "condition": "Yes"},
                  {"source": "g1", "target": "t1", "condition": "No"}, {"source": "t2", "target": "end"}]}
    return ProcessModel.model_validate({**base, **kw})


def test_bpmn_round_trip_with_layout():
    model = process()
    assert bpmn.check(model) == []
    xml = bpmn.to_xml(model, "Booking & more")
    root = ET.fromstring(xml)
    shapes = root.findall(".//bpmndi:BPMNShape", bpmn.NS)
    assert len(shapes) == 1 + 2 + 5
    assert len(root.findall(".//bpmndi:BPMNEdge", bpmn.NS)) == 5
    assert bpmn.from_xml(xml) == model


def test_bpmn_lane_boxes_contain_their_nodes():
    root = ET.fromstring(bpmn.to_xml(process(), "x"))
    box = {s.get("bpmnElement"): {k: float(v) for k, v in s.find("dc:Bounds", bpmn.NS).items()} for s in root.findall(".//bpmndi:BPMNShape", bpmn.NS)}
    for node, lane in (("N_t1", "Lane_0"), ("N_g1", "Lane_1"), ("N_end", "Lane_1")):
        n, la = box[node], box[lane]
        assert la["x"] <= n["x"] and n["x"] + n["width"] <= la["x"] + la["width"]
        assert la["y"] <= n["y"] and n["y"] + n["height"] <= la["y"] + la["height"]


def test_bpmn_problems():
    m = process(flows=[{"source": "start", "target": "t1"}, {"source": "t1", "target": "nowhere"}])
    text = " ".join(bpmn.check(m))
    assert "missing step" in text and "leads nowhere" in text and "Not reachable" in text


def test_bpmn_rejects_entities():
    with pytest.raises(Invalid):
        bpmn.from_xml('<?xml version="1.0"?><!DOCTYPE a [<!ENTITY x "y">]><a>&x;</a>')


# ---- markdown, DOCX, PDF, XLSX

MD = "## 1. Scope\n\nText with **bold** and `code`.\n\n1. One\n2. Two\n   - nested\n\n| ID | Req |\n|---|---|\n| FR-001 | Send a \\| pipe |\n\n> Note\n"


def test_markdown_blocks():
    blocks = parse(MD)
    assert [b.kind for b in blocks] == ["heading", "paragraph", "list_item", "list_item", "list_item", "table", "quote"]
    assert blocks[5].rows[1][1][0].text == "Send a | pipe"
    assert table(["A"], [["x|y\nz"]]).endswith("| x\\|y z |")


def test_docx_round_trip():
    data = write_docx(parse(MD), title="BRD <&>", subtitle="Clinic", meta=[("Status", "Draft")], status="Draft")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for name in z.namelist():
            ET.fromstring(z.read(name))
        assert b"w:tblHeader" in z.read("word/document.xml")
    text = list(read_docx(data))
    assert ("heading", "1. Scope") in text
    assert ("table", "FR-001 | Send a | pipe") in text


def test_pdf_contains_text():
    data = exports._pdf(parse(MD + "\n\nŁódź — “ok”"), "BRD", "Clinic", [("Status", "Draft")], "Draft")
    text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(data)).pages)
    assert "FR-001" in text and "Scope" in text


def test_xlsx_neutralises_formulas():
    book = Workbook()
    exports._sheet(book, "a/b", ["X"], [['=HYPERLINK("http://evil")'], ["-1+1"], [5]])
    ws = load_workbook(io.BytesIO(exports._save(book))).worksheets[0]
    assert ws["A2"].value.startswith("'=") and ws["A3"].value.startswith("'-") and ws["A4"].value == 5


# ---- ingestion

def test_docx_extraction_has_sections():
    data = write_docx(parse("# Goals\n\nCut no-shows by 30%.\n\n# Users\n\nReceptionists book for patients."), title="T", subtitle="", meta=[], status="")
    segments, _, _ = ingestion.extract("docx", data, "document")
    assert any("section 'Goals'" in loc and "no-shows" in t for loc, t in segments)


def test_xlsx_and_csv_locators():
    book = Workbook()
    book.active.title = "Reqs"
    for i in range(30):
        book.active.append([i, f"Requirement {i}"])
    buffer = io.BytesIO()
    book.save(buffer)
    segments, meta, _ = ingestion.extract("xlsx", buffer.getvalue(), "document")
    assert segments[0][0] == "sheet 'Reqs', rows 1-25" and meta["sheets"] == ["Reqs"]
    assert ingestion.extract("csv", b"id;text\n1;Hello\n", "document")[0][0][0] == "rows 1-2"


def test_transcript_locators():
    vtt = b"WEBVTT\n\n00:01:05.000 --> 00:01:09.000\n<v Dana>We need SMS reminders.\n\n00:02:00.000 --> 00:02:03.000\nAgreed.\n"
    segments, _, _ = ingestion.extract("vtt", vtt, "transcript")
    assert segments == [("at 00:01:05", "Dana: We need SMS reminders."), ("at 00:02:00", "Agreed.")]
    assert ingestion.chunk(segments)[0][0] == "at 00:01:05 to 00:02:00"


def test_chunk_never_loses_text():
    long = " ".join(f"word{i}." for i in range(3000))
    joined = " ".join(t for _, t in ingestion.chunk([("page 1", long)]))
    assert joined.split() == long.split()


def test_pdf_extraction_reports_page():
    data = exports._pdf(parse("Patients must confirm."), "T", "S", [], "Draft")
    segments, meta, _ = ingestion.extract("pdf", data, "document")
    assert segments[0][0] == "page 1" and meta["pages"] == 1


