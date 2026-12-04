"""BPMN 2.0: structured process model <-> XML with diagram layout."""

import re
from collections import defaultdict
from typing import Any
from xml.sax.saxutils import quoteattr

from defusedxml import ElementTree as SafeET
from defusedxml.common import DefusedXmlException

from app.core.errors import Invalid
from app.schemas.records import ProcessModel

NS = {
    "bpmn": "http://www.omg.org/spec/BPMN/20100524/MODEL",
    "bpmndi": "http://www.omg.org/spec/BPMN/20100524/DI",
    "dc": "http://www.omg.org/spec/DD/20100524/DC",
    "di": "http://www.omg.org/spec/DD/20100524/DI",
}
TAGS = {
    "start": "startEvent", "end": "endEvent", "task": "task", "user_task": "userTask", "service_task": "serviceTask",
    "manual_task": "manualTask", "exclusive_gateway": "exclusiveGateway", "parallel_gateway": "parallelGateway",
    "timer_event": "intermediateCatchEvent", "message_event": "intermediateCatchEvent", "subprocess": "subProcess",
}
TYPES = {v: k for k, v in TAGS.items() if k not in ("timer_event", "message_event")} | {
    "inclusiveGateway": "exclusive_gateway", "eventBasedGateway": "exclusive_gateway", "complexGateway": "exclusive_gateway",
    "sendTask": "service_task", "receiveTask": "service_task", "scriptTask": "service_task", "businessRuleTask": "service_task",
    "callActivity": "subprocess", "intermediateThrowEvent": "message_event", "transaction": "subprocess",
}
_ID = re.compile(r"^[A-Za-z_][A-Za-z0-9_\-]{0,40}$")


def check(model: ProcessModel) -> list[str]:
    """Structural problems that make a process wrong, whoever drew it."""
    problems: list[str] = []
    ids = [n.id for n in model.nodes]
    if not ids:
        return ["The process has no steps."]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        problems.append(f"Duplicate step ids: {', '.join(dupes)}")
    known = set(ids)
    outgoing, incoming = defaultdict(list), defaultdict(list)
    for f in model.flows:
        if f.source not in known or f.target not in known:
            problems.append(f"A flow refers to a missing step: {f.source} -> {f.target}")
            continue
        outgoing[f.source].append(f)
        incoming[f.target].append(f)
    starts = [n for n in model.nodes if n.type == "start"]
    ends = [n for n in model.nodes if n.type == "end"]
    if not starts:
        problems.append("No start event.")
    if not ends:
        problems.append("No end event.")
    for n in model.nodes:
        label = n.name or n.id
        if n.type == "end" and outgoing[n.id]:
            problems.append(f"End event '{label}' has an outgoing flow.")
        if n.type == "start" and incoming[n.id]:
            problems.append(f"Start event '{label}' has an incoming flow.")
        if n.type != "end" and not outgoing[n.id]:
            problems.append(f"'{label}' leads nowhere.")
        if n.type == "exclusive_gateway" and len(outgoing[n.id]) > 1:
            unlabelled = [f for f in outgoing[n.id] if not f.condition.strip()]
            if len(unlabelled) > 1:
                problems.append(f"Decision '{label}' has branches without a condition.")
        if n.lane and model.lanes and n.lane not in model.lanes:
            problems.append(f"'{label}' is in lane '{n.lane}', which is not declared.")
    seen, stack = set(), [s.id for s in starts]
    while stack:
        current = stack.pop()
        if current not in seen:
            seen.add(current)
            stack += [f.target for f in outgoing[current]]
    unreachable = [n.name or n.id for n in model.nodes if n.id not in seen]
    if starts and unreachable:
        problems.append(f"Not reachable from the start: {', '.join(unreachable)}")
    return problems


def _size(node_type: str) -> tuple[int, int]:
    if node_type in ("start", "end", "timer_event", "message_event"):
        return 36, 36
    if "gateway" in node_type:
        return 50, 50
    return 120, 80


def _ranks(model: ProcessModel) -> dict[str, int]:
    """Longest-path columns, ignoring edges that close a loop."""
    out = defaultdict(list)
    for f in model.flows:
        out[f.source].append(f.target)
    state: dict[str, int] = {}
    forward: list[tuple[str, str]] = []
    order: list[str] = []
    roots = [n.id for n in model.nodes if n.type == "start"] + [n.id for n in model.nodes]
    for root in roots:
        if root in state:
            continue
        stack = [(root, iter(out[root]))]
        state[root] = 1
        while stack:
            node, children = stack[-1]
            child = next(children, None)
            if child is None:
                state[node] = 2
                order.append(node)
                stack.pop()
            elif state.get(child) != 1:
                forward.append((node, child))
                if child not in state:
                    state[child] = 1
                    stack.append((child, iter(out[child])))
    rank = {n.id: 0 for n in model.nodes}
    targets = defaultdict(list)
    for a, b in forward:
        targets[a].append(b)
    for node in reversed(order):
        for child in targets[node]:
            rank[child] = max(rank[child], rank[node] + 1)
    return rank


def to_xml(model: ProcessModel, name: str) -> str:
    lanes = list(dict.fromkeys([*model.lanes, *(n.lane for n in model.nodes if n.lane)]))
    if lanes and any(not n.lane for n in model.nodes):
        lanes.append("Unassigned")
    nodes = {n.id: n for n in model.nodes}
    rank = _ranks(model)
    lane_of = {n.id: (n.lane or ("Unassigned" if lanes else "")) for n in model.nodes}
    cells: dict[tuple[str, int], list[str]] = defaultdict(list)
    for n in model.nodes:
        cells[(lane_of[n.id], rank[n.id])].append(n.id)
    pool_x, pool_y, left, col, row = 160, 80, 60, 180, 110
    heights = {lane: max([len(v) for (key_lane, _), v in cells.items() if key_lane == lane] or [1]) * row + 40 for lane in (lanes or [""])}
    tops, y = {}, pool_y
    for lane in lanes or [""]:
        tops[lane] = y
        y += heights[lane]
    boxes: dict[str, tuple[float, float, int, int]] = {}
    for (lane, r), members in cells.items():
        offset = (heights[lane] - len(members) * row) / 2
        for i, node_id in enumerate(members):
            w, h = _size(nodes[node_id].type)
            cx = pool_x + 30 + left + r * col + 60
            cy = tops[lane] + offset + i * row + row / 2
            boxes[node_id] = (cx - w / 2, cy - h / 2, w, h)
    width = 30 + left + (max(rank.values(), default=0) + 1) * col + 40

    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           "<bpmn:definitions " + " ".join(f'xmlns:{k}="{v}"' for k, v in NS.items())
           + ' id="Definitions_1" targetNamespace="http://bpmn.io/schema/bpmn">']
    if lanes:
        out.append(f'<bpmn:collaboration id="Collaboration_1"><bpmn:participant id="Pool_1" name={quoteattr(name)} processRef="Process_1"/></bpmn:collaboration>')
    out.append(f'<bpmn:process id="Process_1" name={quoteattr(name)} isExecutable="false">')
    if lanes:
        out.append('<bpmn:laneSet id="LaneSet_1">')
        for i, lane in enumerate(lanes):
            refs = "".join(f"<bpmn:flowNodeRef>N_{n.id}</bpmn:flowNodeRef>" for n in model.nodes if lane_of[n.id] == lane)
            out.append(f'<bpmn:lane id="Lane_{i}" name={quoteattr(lane)}>{refs}</bpmn:lane>')
        out.append("</bpmn:laneSet>")
    flows = [f for f in model.flows if f.source in nodes and f.target in nodes]
    for n in model.nodes:
        inner = "".join(f"<bpmn:incoming>F_{i}</bpmn:incoming>" for i, f in enumerate(flows) if f.target == n.id)
        inner += "".join(f"<bpmn:outgoing>F_{i}</bpmn:outgoing>" for i, f in enumerate(flows) if f.source == n.id)
        if n.type == "timer_event":
            inner += f'<bpmn:timerEventDefinition id="TD_{n.id}"/>'
        if n.type == "message_event":
            inner += f'<bpmn:messageEventDefinition id="MD_{n.id}"/>'
        tag = TAGS[n.type]
        out.append(f"<bpmn:{tag} id={quoteattr('N_' + n.id)} name={quoteattr(n.name)}>{inner}</bpmn:{tag}>")
    for i, f in enumerate(flows):
        label = f" name={quoteattr(f.condition)}" if f.condition else ""
        out.append(f'<bpmn:sequenceFlow id="F_{i}" sourceRef="N_{f.source}" targetRef="N_{f.target}"{label}/>')
    out.append("</bpmn:process>")
    plane = "Collaboration_1" if lanes else "Process_1"
    out.append(f'<bpmndi:BPMNDiagram id="Diagram_1"><bpmndi:BPMNPlane id="Plane_1" bpmnElement="{plane}">')

    def shape(element: str, x, y_, w, h, extra: str = "", label: str = "") -> None:
        out.append(f'<bpmndi:BPMNShape id="{element}_di" bpmnElement="{element}"{extra}>'
                   f'<dc:Bounds x="{x:.0f}" y="{y_:.0f}" width="{w:.0f}" height="{h:.0f}"/>{label}</bpmndi:BPMNShape>')

    if lanes:
        shape("Pool_1", pool_x, pool_y, width, sum(heights.values()), ' isHorizontal="true"')
        for i, lane in enumerate(lanes):
            shape(f"Lane_{i}", pool_x + 30, tops[lane], width - 30, heights[lane], ' isHorizontal="true"')
    for n in model.nodes:
        x, y_, w, h = boxes[n.id]
        shape(f"N_{n.id}", x, y_, w, h, ' isMarkerVisible="true"' if n.type == "exclusive_gateway"
              else ' isExpanded="false"' if n.type == "subprocess" else "",
              # Above the gateway, clear of loops that run underneath.
              f'<bpmndi:BPMNLabel><dc:Bounds x="{x - 25:.0f}" y="{y_ - 20:.0f}" width="100" height="14"/></bpmndi:BPMNLabel>'
              if "gateway" in n.type and n.name else "")
    for i, f in enumerate(flows):
        points = _route(boxes[f.source], boxes[f.target])
        out.append(f'<bpmndi:BPMNEdge id="F_{i}_di" bpmnElement="F_{i}">'
                   + "".join(f'<di:waypoint x="{px:.0f}" y="{py:.0f}"/>' for px, py in points) + "</bpmndi:BPMNEdge>")
    out.append("</bpmndi:BPMNPlane></bpmndi:BPMNDiagram></bpmn:definitions>")
    return "\n".join(out)


def _route(a: tuple, b: tuple) -> list[tuple[float, float]]:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    sy, ty = ay + ah / 2, by + bh / 2
    if bx >= ax + aw:
        if abs(sy - ty) < 1:
            return [(ax + aw, sy), (bx, ty)]
        mid = bx - 20
        return [(ax + aw, sy), (mid, sy), (mid, ty), (bx, ty)]
    if abs((ax + aw / 2) - (bx + bw / 2)) < 1 and abs(sy - ty) > 1:
        return [(ax + aw / 2, ay + ah), (bx + bw / 2, by)] if ty > sy else [(ax + aw / 2, ay), (bx + bw / 2, by + bh)]
    low = max(ay + ah, by + bh) + 14  # a loop back: run underneath
    return [(ax + aw / 2, ay + ah), (ax + aw / 2, low), (bx + bw / 2, low), (bx + bw / 2, by + bh)]


def from_xml(xml: str) -> ProcessModel:
    """Reads an edited diagram back into the structured model, so agents and links see the same process."""
    if len(xml) > 2_000_000:
        raise Invalid("The diagram is too large.")
    try:
        root = SafeET.fromstring(xml)
    except (SafeET.ParseError, DefusedXmlException, ValueError):
        raise Invalid("This is not valid BPMN XML.") from None
    if root.tag != f"{{{NS['bpmn']}}}definitions":
        raise Invalid("This is not a BPMN 2.0 document.")
    lanes: list[str] = []
    lane_of: dict[str, str] = {}
    nodes: list[dict[str, Any]] = []
    flows: list[dict[str, Any]] = []
    mapping: dict[str, str] = {}
    for process in root.findall("bpmn:process", NS):
        for lane in process.iter(f"{{{NS['bpmn']}}}lane"):
            name = (lane.get("name") or lane.get("id") or "").strip()
            lanes.append(name)
            for ref in lane.findall("bpmn:flowNodeRef", NS):
                lane_of[(ref.text or "").strip()] = name
        for element in process:
            tag = element.tag.split("}")[-1]
            node_type = TYPES.get(tag)
            if tag == "intermediateCatchEvent":
                node_type = "timer_event" if element.find("bpmn:timerEventDefinition", NS) is not None else "message_event"
            if node_type:
                raw = element.get("id") or ""
                clean = raw.removeprefix("N_")
                if not _ID.match(clean) or clean in mapping.values():
                    clean = f"n{len(nodes)}"
                mapping[raw] = clean
                nodes.append({"id": clean, "type": node_type, "name": (element.get("name") or "").strip()[:300],
                              "lane": lane_of.get(raw, "")})
        for flow in process.findall("bpmn:sequenceFlow", NS):
            if flow.get("sourceRef") in mapping and flow.get("targetRef") in mapping:
                flows.append({"source": mapping[flow.get("sourceRef")], "target": mapping[flow.get("targetRef")],
                              "condition": (flow.get("name") or "")[:300]})
    return ProcessModel.model_validate({"lanes": lanes, "nodes": nodes, "flows": flows})
