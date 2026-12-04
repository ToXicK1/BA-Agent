import Modeler from "bpmn-js/lib/Modeler";
import "bpmn-js/dist/assets/bpmn-font/css/bpmn-embedded.css";
import "bpmn-js/dist/assets/bpmn-js.css";
import "bpmn-js/dist/assets/diagram-js.css";
import { useQuery } from "@tanstack/react-query";
import { Download, Plus } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useParams } from "react-router-dom";
import { get, put, type Rec, words } from "../api";
import { Await, Badge, Button, Empty, Notice, Page, useAction, useToast } from "../ui";
import { RecordForm, useMeta, useOpenRecord, Value } from "./Records";

/** New processes start with a valid start-to-end diagram. */
const EMPTY = { lanes: [], nodes: [{ id: "start", type: "start", name: "Start" }, { id: "end", type: "end", name: "End" }], flows: [{ source: "start", target: "end" }] };

export default function Processes() {
  const { projectId } = useParams();
  const meta = useMeta();
  const query = useQuery<{ items: Rec[] }>({ queryKey: ["records", projectId, "business_process"], queryFn: () => get(`/projects/${projectId}/records/business_process`) });
  const [selected, setSelected] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const items = query.data?.items ?? [];
  const current = items.find((p) => p.id === selected) ?? items[0];
  return (
    <Page title="Process designer" intro="AS-IS, TO-BE and decision models in BPMN 2.0. The drawing and the structured model are saved together."
      actions={<Button kind="primary" onClick={() => setAdding(true)}><Plus size={16} />New process</Button>}>
      <Await query={query}>{() => current ? (
        <div className="stack">
          <div className="toolbar"><select aria-label="Process" style={{ maxWidth: 460 }} value={current.id} onChange={(e) => setSelected(e.target.value)}>{items.map((p) => <option key={p.id} value={p.id}>{p.code} {p.title} ({words(p.kind)})</option>)}</select></div>
          <Editor key={`${current.id}:${current.version}`} record={current} />
        </div>
      ) : <div className="panel"><Empty title="No processes yet">Ask the Lead BA to model the current workflow, or start an empty diagram.</Empty></div>}</Await>
      {adding && meta.data && <RecordForm type="business_process" meta={meta.data.entities.business_process} extra={{ model: EMPTY }} onClose={() => setAdding(false)} />}
    </Page>
  );
}

function Editor({ record }: { record: Rec }) {
  const { projectId } = useParams();
  const open = useOpenRecord();
  const toast = useToast();
  const host = useRef<HTMLDivElement>(null);
  const modeler = useRef<any>(null);
  const [dirty, setDirty] = useState(false);
  const query = useQuery<{ xml: string; problems: string[]; version: number }>({ queryKey: ["bpmn", record.id, record.version], queryFn: () => get(`/projects/${projectId}/processes/${record.id}/bpmn`), refetchOnWindowFocus: false });
  const xml = query.data?.xml;
  useEffect(() => {
    if (!xml || !host.current) return;
    const instance: any = new Modeler({ container: host.current });
    modeler.current = instance;
    instance.importXML(xml).then(() => {
      const canvas = instance.get("canvas");
      canvas.zoom("fit-viewport", "auto");
      canvas.zoom(canvas.zoom() * 0.85, "auto");
      canvas.scroll({ dx: 40, dy: 0 }); // keep the pool clear of the tool palette
      instance.on("commandStack.changed", () => setDirty(true));
    }).catch((e: Error) => toast(`The diagram could not be shown: ${e.message}`, "bad"));
    return () => instance.destroy();
  }, [xml, toast]);
  const save = useAction(async () => put<any>(`/projects/${projectId}/processes/${record.id}/bpmn`, { xml: (await modeler.current.saveXML({ format: true })).xml, expected_version: record.version }),
    { done: (r: any) => (r.pending_approval_id ? "Change sent for approval" : "Diagram saved"), onDone: () => setDirty(false) });
  const download = async (kind: "bpmn" | "svg") => {
    const content = kind === "svg" ? (await modeler.current.saveSVG()).svg : (await modeler.current.saveXML({ format: true })).xml;
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([content], { type: kind === "svg" ? "image/svg+xml" : "application/xml" }));
    a.download = `${record.code}.${kind}`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };
  return (
    <>
      <div className="row"><Badge value={record.status} /><span className="muted small">Version {record.version}</span><span className="grow" />
        <Button onClick={() => open(record)}>Details</Button><Button onClick={() => download("bpmn")}><Download size={15} />BPMN</Button><Button onClick={() => download("svg")}><Download size={15} />SVG</Button>
        <Button kind="primary" disabled={!dirty || record.status === "in_review"} busy={save.isPending} onClick={() => save.mutate()}>Save diagram</Button></div>
      <Await query={query}>{(d) => <>{d.problems.length > 0 && <Notice kind="warn"><strong>The process is not complete</strong><ul>{d.problems.map((p) => <li key={p}>{p}</li>)}</ul></Notice>}<div ref={host} className="canvas" aria-label={`BPMN diagram of ${record.title}`} /></>}</Await>
      <div className="grid-2">
        <section className="panel"><header><h2>Pain points</h2></header><div className="body"><Value name="pain_points" value={record.pain_points} /></div></section>
        <section className="panel"><header><h2>Improvements and automation</h2></header><div className="body"><Value name="improvements" value={record.improvements} /></div></section>
      </div>
    </>
  );
}
