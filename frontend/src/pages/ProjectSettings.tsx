import { useQuery } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { del, get, patch, put, words } from "../api";
import { useProject } from "../App";
import { Await, Badge, Button, Field, Page, useAction } from "../ui";

export function ProjectSettings() {
  const { projectId } = useParams();
  const navigate = useNavigate();
  const p = useProject().data!;
  const owner = p.role === "owner";
  const [v, setV] = useState({ name: p.name, client: p.client, industry: p.industry, description: p.description, business_problem: p.business_problem, scope_summary: p.scope_summary, status: p.status, token_budget: p.token_budget });
  const [member, setMember] = useState({ email: "", role: "editor" });
  const [confirm, setConfirm] = useState("");
  const members = useQuery<any[]>({ queryKey: ["members", projectId], queryFn: () => get(`/projects/${projectId}/members`) });
  const save = useAction(() => { const { token_budget, ...rest } = v; return patch(`/projects/${projectId}`, owner ? { ...rest, token_budget } : rest); }, { done: "Project saved" });
  const setRole = useAction((b: { email: string; role: string | null }) => put(`/projects/${projectId}/members`, b), { done: "Members updated", onDone: () => setMember({ email: "", role: "editor" }) });
  const remove = useAction(() => del(`/projects/${projectId}?confirm=${encodeURIComponent(confirm)}`), { done: "Project deleted", onDone: () => navigate("/projects") });
  const text = (k: "name" | "client" | "industry") => <input value={v[k]} required={k === "name"} onChange={(e) => setV({ ...v, [k]: e.target.value })} />;
  const area = (k: "description" | "business_problem" | "scope_summary") => <textarea value={v[k]} onChange={(e) => setV({ ...v, [k]: e.target.value })} />;
  return (
    <Page title="Project settings" intro="The profile is part of every agent's context.">
      <div className="columns">
        <form className="panel" onSubmit={(e: FormEvent) => { e.preventDefault(); save.mutate(); }}><header><h2>Profile</h2></header><div className="body stack">
          <Field label="Name">{text("name")}</Field><div className="grid-2"><Field label="Client">{text("client")}</Field><Field label="Industry">{text("industry")}</Field></div>
          <Field label="Description">{area("description")}</Field><Field label="Business problem">{area("business_problem")}</Field><Field label="Scope">{area("scope_summary")}</Field>
          <div className="grid-2"><Field label="Status"><select value={v.status} onChange={(e) => setV({ ...v, status: e.target.value })}>{["active", "on_hold", "closed"].map((s) => <option key={s} value={s}>{words(s)}</option>)}</select></Field>
            <Field label="Token budget" hint="0 means no limit. Agents stop when it is reached."><input type="number" min={0} disabled={!owner} value={v.token_budget} onChange={(e) => setV({ ...v, token_budget: Number(e.target.value) })} /></Field></div>
          <div><Button type="submit" kind="primary" busy={save.isPending}>Save project</Button></div>
        </div></form>
        <div className="stack">
          <section className="panel"><header><h2>Members</h2></header><div className="body stack">
            <Await query={members}>{(items) => <ul className="list">{items.map((m) => <li key={m.user_id} className="row"><div className="grow">{m.name}<div className="small muted">{m.email}</div></div>{owner ? <><select style={{ width: "auto" }} aria-label={`Role of ${m.name}`} value={m.role} onChange={(e) => setRole.mutate({ email: m.email, role: e.target.value })}>{["viewer", "editor", "approver", "owner"].map((r) => <option key={r} value={r}>{words(r)}</option>)}</select><Button kind="quiet" onClick={() => setRole.mutate({ email: m.email, role: null })}>Remove</Button></> : words(m.role)}</li>)}</ul>}</Await>
            {owner && <form className="row" onSubmit={(e) => { e.preventDefault(); setRole.mutate(member); }}><input className="grow" type="email" required aria-label="Email" placeholder="Email of an existing user" value={member.email} onChange={(e) => setMember({ ...member, email: e.target.value })} /><Button type="submit">Add</Button></form>}
            <p className="small muted">Viewers read. Editors change records and run agents. Approvers also decide. Owners also manage members.</p>
          </div></section>
          {owner && <section className="panel"><header><h2>Delete project</h2></header><div className="body stack"><p>This permanently deletes all records, documents and conversations of this project.</p><Field label={`Type ${p.name} to confirm`}><input value={confirm} onChange={(e) => setConfirm(e.target.value)} /></Field><div><Button kind="danger" disabled={confirm.trim() !== p.name} busy={remove.isPending} onClick={() => remove.mutate()}>Delete project</Button></div></div></section>}
        </div>
      </div>
    </Page>
  );
}

export function AuditTable({ url, queryKey }: { url: string; queryKey: unknown[] }) {
  const query = useQuery<any[]>({ queryKey, queryFn: () => get(url) });
  const [kind, setKind] = useState("");
  return <Await query={query}>{(items) => <>
    <div className="toolbar"><select aria-label="Actor" value={kind} onChange={(e) => setKind(e.target.value)}><option value="">Everyone</option><option value="user">People</option><option value="agent">Agents</option><option value="api_token">API tokens</option></select></div>
    <div className="panel table-wrap"><table><thead><tr><th>When</th><th>Who</th><th>Action</th><th>Detail</th></tr></thead><tbody>{items.filter((e) => !kind || e.actor_kind === kind).map((e) => <tr key={e.id}><td style={{ whiteSpace: "nowrap" }}>{new Date(e.at).toLocaleString()}</td><td>{words(e.actor_name)} {e.actor_kind !== "user" && <Badge value={e.actor_kind} />}</td><td>{words(e.action.replace(".", " "))}</td><td>{e.summary}{e.detail.evidence && <div className="small muted">Evidence: {e.detail.evidence}</div>}</td></tr>)}</tbody></table></div>
  </>}</Await>;
}

export function AuditLog() {
  const { projectId } = useParams();
  return <Page title="Audit history" intro="Append-only. The database refuses edits and deletions."><AuditTable url={`/projects/${projectId}/audit?limit=500`} queryKey={["audit", projectId]} /></Page>;
}
