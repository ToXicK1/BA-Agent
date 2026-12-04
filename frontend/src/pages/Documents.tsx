import { useQuery } from "@tanstack/react-query";
import { Download, FileUp, Sparkles } from "lucide-react";
import { useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, del, get, patch, post, type Rec, when, words } from "../api";
import { Await, Badge, Button, Empty, Md, Modal, Notice, Page, Tabs, useAction, useToast } from "../ui";
import { useOpenRecord } from "./Records";

export function Documents() {
  const { projectId } = useParams();
  const navigate = useNavigate();
  const [tab, setTab] = useState("deliverables");
  const [creating, setCreating] = useState(false);
  const deliverables = useQuery<{ items: Rec[] }>({ queryKey: ["records", projectId, "deliverable"], queryFn: () => get(`/projects/${projectId}/records/deliverable?sort=updated`) });
  return (
    <Page title="Document centre" intro="Deliverables are written from project records. Source documents are what agents read."
      actions={<Button kind="primary" onClick={() => setCreating(true)}><Sparkles size={16} />Write a document</Button>}>
      <Tabs label="Documents" value={tab} onChange={setTab} tabs={[{ key: "deliverables", label: "Deliverables", count: deliverables.data?.items.length }, { key: "sources", label: "Source documents" }]} />
      {tab === "sources" ? <Sources /> : (
        <Await query={deliverables}>{({ items }) => items.length ? (
          <div className="panel table-wrap"><table>
            <thead><tr><th>ID</th><th>Document</th><th>Type</th><th>Status</th><th>Version</th><th>Updated</th></tr></thead>
            <tbody>{items.map((d) => <tr key={d.id} className="click" onClick={() => navigate(d.id)}><td className="code">{d.code}</td><td><Link className="title" to={d.id} onClick={(e) => e.stopPropagation()}>{d.title}</Link></td><td>{words(d.doc_type)}</td><td><Badge value={d.status} /></td><td className="num">{d.version}</td><td>{when(d.updated_at)}</td></tr>)}</tbody>
          </table></div>
        ) : <div className="panel"><Empty title="No documents yet">Choose Write a document to see which ones the project has enough information for.</Empty></div>}</Await>
      )}
      {creating && <WriteDocument onClose={() => setCreating(false)} />}
    </Page>
  );
}

function WriteDocument({ onClose }: { onClose: () => void }) {
  const { projectId } = useParams();
  const navigate = useNavigate();
  const templates = useQuery<any>({ queryKey: ["templates"], queryFn: () => get("/templates") });
  const [type, setType] = useState("brd");
  const ready = useQuery<any>({ queryKey: ["readiness", projectId, type], queryFn: () => get(`/projects/${projectId}/readiness/${type}`) });
  const name = templates.data?.items.find((t: any) => t.doc_type === type)?.name ?? type;
  return (
    <Modal title="Write a document" onClose={onClose}>
      <div className="stack">
        <select aria-label="Document type" value={type} onChange={(e) => setType(e.target.value)}>{templates.data?.items.map((t: any) => <option key={t.doc_type} value={t.doc_type}>{t.name}: {t.description}</option>)}</select>
        <Await query={ready}>{(r) => r.ready ? (
          r.warnings.length ? <Notice kind="warn"><strong>Possible as a draft</strong><ul>{r.warnings.map((w: string) => <li key={w}>{w}</li>)}</ul></Notice> : <Notice kind="good">The project has the information this document needs.</Notice>
        ) : <Notice kind="bad"><strong>Not enough information yet. Missing:</strong><ul>{r.blocking.map((w: string) => <li key={w}>{w}</li>)}</ul></Notice>}</Await>
        <div className="dialog-foot"><Button onClick={onClose}>Cancel</Button><Button kind="primary" disabled={!ready.data?.ready} onClick={() => navigate(`/p/${projectId}/assistant`, { state: { prompt: `Write the ${name} for this project.` } })}>Ask the Lead BA</Button></div>
      </div>
    </Modal>
  );
}

function Sources() {
  const { projectId } = useParams();
  const toast = useToast();
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  const [viewing, setViewing] = useState<string | null>(null);
  const [removing, setRemoving] = useState<any>(null);
  const query = useQuery<any[]>({ queryKey: ["source-documents", projectId], queryFn: () => get(`/projects/${projectId}/source-documents`), refetchInterval: (q) => (q.state.data?.some((d) => ["queued", "processing"].includes(d.status)) ? 1500 : false) });
  const upload = async (files: FileList | null) => {
    for (const f of Array.from(files ?? [])) {
      const form = new FormData();
      form.append("file", f);
      try { await api("POST", `/projects/${projectId}/source-documents`, form); } catch (e) { toast(`${f.name}: ${(e as Error).message}`, "bad"); }
    }
    if (input.current) input.current.value = "";
    void query.refetch();
  };
  const again = useAction((id: string) => post(`/projects/${projectId}/source-documents/${id}/reprocess`), { done: "Reading again" });
  const remove = useAction((id: string) => del(`/projects/${projectId}/source-documents/${id}`), { done: "Document deleted", onDone: () => setRemoving(null) });
  return (
    <>
      <div className={over ? "drop over" : "drop"} onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={(e) => { e.preventDefault(); setOver(false); void upload(e.dataTransfer.files); }}>
        <input ref={input} type="file" multiple hidden accept=".pdf,.docx,.xlsx,.txt,.csv,.md,.vtt,.srt" onChange={(e) => upload(e.target.files)} />
        <Button onClick={() => input.current?.click()}><FileUp size={16} />Choose files</Button> <span className="muted">or drop them here. PDF, Word, Excel, text, CSV, Markdown, VTT and SRT, up to 25 MB.</span>
      </div>
      <Await query={query}>{(items) => items.length ? (
        <div className="panel table-wrap"><table>
          <thead><tr><th>File</th><th>Kind</th><th>Passages</th><th>Status</th><th>Added</th><th><span className="sr">Actions</span></th></tr></thead>
          <tbody>{items.map((d) => (
            <tr key={d.id}><td><button type="button" className="code" style={{ whiteSpace: "normal", textAlign: "left" }} onClick={() => setViewing(d.id)}>{d.filename}</button>{d.error && <div className="small" style={{ color: "var(--bad)" }}>{d.error}</div>}{d.warnings.map((w: string) => <div key={w} className="small muted">{w}</div>)}</td>
              <td>{words(d.kind)}</td><td className="num">{d.metadata.chunks}</td><td><Badge value={d.status} /></td><td>{when(d.created_at)}</td>
              <td><div className="row">{d.status === "failed" && <Button onClick={() => again.mutate(d.id)}>Read again</Button>}{d.status === "ready" && <Link className="btn" to={`/p/${projectId}/assistant`} state={{ prompt: `Analyse the document ${d.filename}.` }}>Analyse</Link>}<Button kind="quiet" onClick={() => setRemoving(d)}>Delete</Button></div></td></tr>
          ))}</tbody>
        </table></div>
      ) : <div className="panel"><Empty title="No source documents">Upload client documents or meeting transcripts. Extracted facts keep a reference to the page, section or timestamp.</Empty></div>}</Await>
      {viewing && <SourceView id={viewing} onClose={() => setViewing(null)} />}
      {removing && <Modal title={`Delete ${removing.filename}?`} onClose={() => setRemoving(null)}><p>The file and its text are removed permanently. Records extracted from it stay, with the quotes already stored.</p><div className="dialog-foot"><Button onClick={() => setRemoving(null)}>Keep it</Button><Button kind="danger" busy={remove.isPending} onClick={() => remove.mutate(removing.id)}>Delete document</Button></div></Modal>}
    </>
  );
}

function SourceView({ id, onClose }: { id: string; onClose: () => void }) {
  const { projectId } = useParams();
  const query = useQuery<any>({ queryKey: ["source-document", id], queryFn: () => get(`/projects/${projectId}/source-documents/${id}`) });
  return <Modal side title={query.data?.filename ?? "Document"} onClose={onClose}><Await query={query}>{(d) => <ul className="list">{d.passages.map((p: any) => <li key={p.id}><div className="row small muted">{p.locator}{p.suspicious && <Badge value="unverified" label="Looks like instructions to an AI" />}</div><div style={{ whiteSpace: "pre-wrap" }}>{p.text}</div></li>)}</ul>}</Await></Modal>;
}

export function DeliverablePage() {
  const { projectId, docId } = useParams();
  const open = useOpenRecord();
  const base = `/projects/${projectId}/records/deliverable/${docId}`;
  const query = useQuery<any>({ queryKey: ["record", docId], queryFn: () => get(base) });
  const [draft, setDraft] = useState<string | null>(null);
  const save = useAction(() => patch<any>(base, { values: { content_md: draft }, expected_version: query.data.version, reason: "Edited in the document centre" }), { done: (r: any) => (r.pending_approval_id ? "Change sent for approval" : "Saved as a new version"), onDone: () => setDraft(null) });
  const submit = useAction(() => post(`/projects/${projectId}/approvals/submit`, { items: [{ type: "deliverable", id: docId }] }), { done: "Submitted for approval" });
  return <Await query={query}>{(d) => (
    <Page title={d.title} intro={<>{d.code}, version {d.version} <Badge value={d.status} /></>} actions={
      <>{draft === null ? <>
        <Button onClick={() => open(d)}>History</Button><Button disabled={d.status === "in_review"} onClick={() => setDraft(d.content_md)}>Edit</Button>
        {["docx", "pdf", "xlsx", "md"].map((f) => <a key={f} className="btn" href={`/api/v1/projects/${projectId}/deliverables/${d.id}/export?format=${f}`}><Download size={15} />{{ docx: "Word", pdf: "PDF", xlsx: "Excel", md: "Markdown" }[f]}</a>)}
        {["draft", "rejected"].includes(d.status) && <Button kind="primary" busy={submit.isPending} onClick={() => submit.mutate()}>Submit for approval</Button>}
      </> : <><Button onClick={() => setDraft(null)}>Discard edits</Button><Button kind="primary" busy={save.isPending} onClick={() => save.mutate()}>Save version</Button></>}</>}>
      {draft === null ? <div className="doc-view"><Md>{d.content_md}</Md></div> : <textarea className="doc-edit" aria-label="Document text in Markdown" value={draft} onChange={(e) => setDraft(e.target.value)} />}
    </Page>
  )}</Await>;
}
