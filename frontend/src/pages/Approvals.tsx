import { useQuery } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { useParams } from "react-router-dom";
import { get, post, when, words } from "../api";
import { useProject } from "../App";
import { Await, Badge, Button, Empty, Field, Modal, Notice, Page, Tabs, useAction } from "../ui";
import { useOpenRecord, Value } from "./Records";

const KIND: Record<string, string> = { record: "Record approval", modification: "Modification of an approved record", baseline: "Requirement baseline", scope_change: "Scope change", uat_acceptance: "Final UAT acceptance" };

export function Approvals() {
  const { projectId } = useParams();
  const open = useOpenRecord();
  const role = useProject().data!.role;
  const [tab, setTab] = useState("pending");
  const [deciding, setDeciding] = useState<any>(null);
  const [baseline, setBaseline] = useState<string | null>(null);
  const query = useQuery<any[]>({ queryKey: ["approvals", projectId], queryFn: () => get(`/projects/${projectId}/approvals`) });
  const baselines = useQuery<any>({ queryKey: ["baselines", projectId], queryFn: () => get(`/projects/${projectId}/baselines`) });
  const askBaseline = useAction(() => post(`/projects/${projectId}/approvals/baseline`, { name: baseline }), { done: "Baseline request created", onDone: () => setBaseline(null) });
  const askUat = useAction(() => post(`/projects/${projectId}/approvals/uat`), { done: "UAT acceptance request created" });
  const canDecide = ["approver", "owner"].includes(role);
  return (
    <Page title="Approvals" intro="Only a signed-in person can decide. Agents and API tokens cannot approve anything."
      actions={<><Button onClick={() => setBaseline("")}>Request baseline</Button><Button busy={askUat.isPending} onClick={() => askUat.mutate()}>Request UAT acceptance</Button></>}>
      <Await query={query}>{(rows) => {
        const pending = rows.filter((r) => r.status === "pending");
        const list = tab === "pending" ? pending : rows.filter((r) => r.status !== "pending");
        return (
          <>
            <Tabs label="Approvals" value={tab} onChange={setTab} tabs={[{ key: "pending", label: "Waiting", count: pending.length }, { key: "decided", label: "Decided" }, { key: "baselines", label: "Baselines", count: baselines.data?.items.length }]} />
            {tab === "baselines" ? <Baselines data={baselines.data} /> : list.length ? (
              <div className="panel"><ul className="todo">{list.map((a) => (
                <li key={a.id}><div className="grow">
                  <strong>{a.title}</strong><div className="small muted">{KIND[a.checkpoint]}, requested by {words(a.requested_by)}{a.requested_by_kind === "agent" ? " (agent)" : ""}, {when(a.requested_at)}{a.decided_by && `. Decided by ${a.decided_by}${a.on_behalf_of ? ` for ${a.on_behalf_of}` : ""}, ${when(a.decided_at)}`}</div>
                  {a.comment && <blockquote>{a.comment}</blockquote>}</div>
                  {a.entity_id && <Button kind="quiet" onClick={() => open({ type: a.entity_type, id: a.entity_id })}>Open record</Button>}
                  {a.status === "pending" ? canDecide && <Button kind="primary" onClick={() => setDeciding(a)}>Review</Button> : <Badge value={a.status} />}</li>
              ))}</ul></div>
            ) : <div className="panel"><Empty title={tab === "pending" ? "Nothing is waiting" : "No decisions yet"}>{tab === "pending" ? "Select draft records in Requirements or User stories and submit them for approval." : ""}</Empty></div>}
          </>
        );
      }}</Await>
      {deciding && <Decide approval={deciding} onClose={() => setDeciding(null)} />}
      {baseline !== null && <Modal title="Request a requirement baseline" onClose={() => setBaseline(null)}><form className="stack" onSubmit={(e) => { e.preventDefault(); askBaseline.mutate(); }}><p>All approved requirements are frozen as a reference. Later changes are reported against it.</p><Field label="Name"><input required autoFocus placeholder="Release 1" value={baseline} onChange={(e) => setBaseline(e.target.value)} /></Field><div className="dialog-foot"><Button onClick={() => setBaseline(null)}>Cancel</Button><Button kind="primary" type="submit" busy={askBaseline.isPending}>Request baseline</Button></div></form></Modal>}
    </Page>
  );
}

function Decide({ approval: a, onClose }: { approval: any; onClose: () => void }) {
  const { projectId } = useParams();
  const [v, setV] = useState({ comment: "", on_behalf_of: "", evidence: "", acknowledge_gaps: false });
  const decide = useAction((decision: string) => post(`/projects/${projectId}/approvals/${a.id}/decide`, { decision, ...v }), { done: "Decision recorded", onDone: onClose });
  const uat = a.checkpoint === "uat_acceptance";
  const p = a.payload;
  return (
    <Modal title={a.title} onClose={onClose}>
      <form className="stack" onSubmit={(e: FormEvent) => { e.preventDefault(); decide.mutate("approved"); }}>
        {a.checkpoint === "modification" && <div><p>{p.reason}</p><table><thead><tr><th>Field</th><th>Approved text</th><th>Proposed</th></tr></thead><tbody>{Object.keys(p.changes).map((k) => <tr key={k}><td>{words(k)}</td><td>{k === "model" ? "Current diagram" : <Value name={k} value={p.before[k]} />}</td><td>{k === "model" ? "Edited diagram" : <Value name={k} value={p.changes[k]} />}</td></tr>)}</tbody></table></div>}
        {a.checkpoint === "baseline" && <><p>{p.codes.length} approved requirements: {p.codes.join(", ")}</p>{p.excluded_unapproved.length > 0 && <Notice kind="warn">Not included because they are not approved: {p.excluded_unapproved.join(", ")}</Notice>}</>}
        {a.checkpoint === "scope_change" && <>{p.impact?.affected ? <p>{p.impact.affected.length} linked records are affected. Relative rework: {p.impact.rework.size}.</p> : <Notice kind="warn">No impact analysis is stored for this change. Ask the Lead BA to analyse it first.</Notice>}<p>Approving creates a finding for each directly affected record. It does not rewrite them.</p></>}
        {uat && <><p>You record the client's decision. Enter who gave it and where.</p>{p.gaps.length > 0 && <Notice kind="warn"><strong>Open points</strong><ul>{p.gaps.map((g: string) => <li key={g}>{g}</li>)}</ul></Notice>}</>}
        <div className="grid-2">
          <Field label={uat ? "Client representative" : "On behalf of (optional)"}><input required={uat} value={v.on_behalf_of} onChange={(e) => setV({ ...v, on_behalf_of: e.target.value })} /></Field>
          <Field label={uat ? "Evidence, such as an email or signed form" : "Evidence (optional)"}><input required={uat} value={v.evidence} onChange={(e) => setV({ ...v, evidence: e.target.value })} /></Field>
        </div>
        <Field label="Comment" hint="Required when you reject"><textarea value={v.comment} onChange={(e) => setV({ ...v, comment: e.target.value })} /></Field>
        {uat && p.gaps.length > 0 && <label className="check"><input type="checkbox" checked={v.acknowledge_gaps} onChange={(e) => setV({ ...v, acknowledge_gaps: e.target.checked })} />The client accepted these open points</label>}
        <div className="dialog-foot"><Button kind="quiet" onClick={() => decide.mutate("withdrawn")}>Withdraw request</Button><Button kind="danger" disabled={!v.comment.trim()} onClick={() => decide.mutate("rejected")}>Reject</Button><Button kind="primary" type="submit" busy={decide.isPending}>{uat ? "Record acceptance" : "Approve"}</Button></div>
      </form>
    </Modal>
  );
}

function Baselines({ data }: { data: any }) {
  if (!data?.items.length) return <div className="panel"><Empty title="No baselines">Approve requirements, then request a baseline.</Empty></div>;
  return <div className="stack">
    {data.drift && <Notice kind={data.drift.changed.length + data.drift.added.length + data.drift.removed.length ? "warn" : "good"}>Since {data.drift.name}: changed {data.drift.changed.join(", ") || "none"}; added {data.drift.added.join(", ") || "none"}; removed {data.drift.removed.join(", ") || "none"}.</Notice>}
    {data.items.map((b: any) => <details key={b.id} className="panel"><summary style={{ padding: 14 }}>{b.number}. {b.name}, {b.items.length} requirements, {when(b.created_at)}</summary><div className="table-wrap"><table><tbody>{b.items.map((i: any) => <tr key={i.code}><td className="code">{i.code}</td><td>{i.description || i.title}</td><td className="num">v{i.version}</td></tr>)}</tbody></table></div></details>)}
  </div>;
}
