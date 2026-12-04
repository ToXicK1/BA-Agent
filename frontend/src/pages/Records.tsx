import { useQuery } from "@tanstack/react-query";
import { Download, Plus } from "lucide-react";
import { createContext, type FormEvent, type ReactNode, useContext, useState } from "react";
import { useParams } from "react-router-dom";
import { del, type EntityMeta, get, patch, post, type Rec, when, words } from "../api";
import { Await, Badge, Button, Empty, Field, Modal, Notice, Page, Tabs, useAction, useToast } from "../ui";

type Ref = { type: string; id: string };
const Host = createContext<(ref: Ref | string) => void>(() => {});
export const useOpenRecord = () => useContext(Host);
export const useMeta = () => useQuery<{ entities: Record<string, EntityMeta> }>({ queryKey: ["meta"], queryFn: () => get("/meta"), staleTime: Infinity });

/** Lets any screen open a record by id or by code. */
export function RecordHost({ children }: { children: ReactNode }) {
  const { projectId } = useParams();
  const toast = useToast();
  const [ref, setRef] = useState<Ref | null>(null);
  const open = async (target: Ref | string) => {
    if (typeof target !== "string") return setRef({ type: target.type, id: target.id });
    try {
      setRef(await get<Ref>(`/projects/${projectId}/lookup?code=${encodeURIComponent(target)}`));
    } catch (e) { toast((e as Error).message, "bad"); }
  };
  return <Host.Provider value={open}>{children}{ref && <RecordDrawer key={ref.id} target={ref} onClose={() => setRef(null)} />}</Host.Provider>;
}

export function Code({ code }: { code: string }) {
  const open = useOpenRecord();
  return <button type="button" className="code" onClick={(e) => { e.stopPropagation(); open(code); }}>{code}</button>;
}

const HIDDEN = new Set(["title", "description", "model", "content_md"]);
const COLUMNS: Record<string, string[]> = {
  requirement: ["req_type", "priority"], objective: ["success_metric", "priority"], business_rule: ["rule_type"], change_request: ["requested_by", "affected_codes"],
  test_case: ["kind", "result"], uat_scenario: ["business_role", "result"], defect: ["severity", "classification", "found_in"], dev_task: ["external_ref"],
  open_question: ["priority", "directed_to", "answer"], stakeholder: ["role", "influence", "interest"], decision: ["decided_by", "decided_on"],
  assumption: ["impact_if_false"], constraint: ["kind"], meeting: ["held_on", "attendees"], research_note: ["category", "evidence"], finding: ["kind", "severity", "target_codes"],
};
const BADGED = new Set(["priority", "severity", "result", "evidence"]);
const fieldLabel = (name: string) => words(name.replace("req_type", "type"));
const resolve = (meta: EntityMeta, schema: any): any => (schema?.$ref ? meta.schema.$defs?.[schema.$ref.split("/").pop()!] : schema) ?? {};

export function Value({ name, value }: { name: string; value: any }): ReactNode {
  if (value === "" || value === null || value === undefined || (Array.isArray(value) && !value.length)) return <span className="muted">Not recorded</span>;
  if (name.endsWith("_codes")) return <span className="row">{value.map((c: string) => <Code key={c} code={c} />)}</span>;
  if (Array.isArray(value)) {
    return (
      <ul style={{ margin: 0, paddingLeft: 18 }}>
        {value.map((v, i) => <li key={i}>{typeof v === "object" ? Object.entries(v).filter(([, x]) => x).map(([k, x]) => `${words(k)}: ${x}`).join(". ") : String(v)}</li>)}
      </ul>
    );
  }
  if (BADGED.has(name)) return <Badge value={String(value)} />;
  return typeof value === "string" && /^[a-z]+(_[a-z]+)*$/.test(value) ? words(value) : String(value);
}

export function RecordsPage({ title, intro, types }: { title: string; intro: string; types: string[] }) {
  const { projectId } = useParams();
  const meta = useMeta();
  const [type, setType] = useState(types[0]);
  return (
    <Page title={title} intro={intro} actions={<a className="btn" href={`/api/v1/projects/${projectId}/export/records?types=${types.join(",")}`}><Download size={16} />Excel</a>}>
      <Await query={meta}>{(m) => (
        <>
          {types.length > 1 && <Tabs label={title} value={type} onChange={setType} tabs={types.map((t) => ({ key: t, label: m.entities[t].plural }))} />}
          <RecordTable key={type} type={type} meta={m.entities[type]} />
        </>
      )}</Await>
    </Page>
  );
}

export function RecordTable({ type, meta }: { type: string; meta: EntityMeta }) {
  const { projectId } = useParams();
  const open = useOpenRecord();
  const [q, setQ] = useState("");
  const [filters, setFilters] = useState<Record<string, string>>({});
  const [chosen, setChosen] = useState<Set<string>>(new Set());
  const [creating, setCreating] = useState(false);
  const params = new URLSearchParams({ q, limit: "500", ...Object.fromEntries(Object.entries(filters).filter(([, v]) => v)) });
  const query = useQuery<{ items: Rec[]; total: number }>({
    queryKey: ["records", projectId, type, params.toString()], queryFn: () => get(`/projects/${projectId}/records/${type}?${params}`), placeholderData: (x) => x,
  });
  const submit = useAction(() => post(`/projects/${projectId}/approvals/submit`, { items: [...chosen].map((id) => ({ type, id })) }),
    { done: "Submitted for approval", onDone: () => setChosen(new Set()) });
  const columns = COLUMNS[type] ?? [];
  const enums = Object.entries(meta.schema.properties).filter(([, p]) => resolve(meta, p).enum);
  const canSubmit = meta.approvable || type === "change_request";
  const submittable = (r: Rec) => ["draft", "rejected", "submitted"].includes(r.status);
  const filtered = q || Object.values(filters).some(Boolean);
  const toggle = (id: string, on: boolean) => { const next = new Set(chosen); if (on) next.add(id); else next.delete(id); setChosen(next); };
  const all = (query.data?.items ?? []).filter(submittable);
  return (
    <>
      <div className="toolbar">
        <input type="search" placeholder={`Search ${meta.plural.toLowerCase()}`} aria-label="Search" value={q} onChange={(e) => setQ(e.target.value)} />
        <select aria-label="Status" value={filters.status ?? ""} onChange={(e) => setFilters({ ...filters, status: e.target.value })}>
          <option value="">Any status</option>{meta.statuses.map((s) => <option key={s} value={s}>{words(s)}</option>)}
        </select>
        {enums.map(([name, p]) => (
          <select key={name} aria-label={fieldLabel(name)} value={filters[name] ?? ""} onChange={(e) => setFilters({ ...filters, [name]: e.target.value })}>
            <option value="">Any {fieldLabel(name).toLowerCase()}</option>{resolve(meta, p).enum.map((v: string) => <option key={v} value={v}>{words(v)}</option>)}
          </select>
        ))}
        <span className="grow" />
        {chosen.size > 0 && <Button busy={submit.isPending} onClick={() => submit.mutate()}>Submit {chosen.size} for approval</Button>}
        <Button kind="primary" onClick={() => setCreating(true)}><Plus size={16} />Add {meta.label.toLowerCase()}</Button>
      </div>
      <Await query={query}>{({ items, total }) => items.length ? (
        <div className="panel table-wrap">
          <table>
            <thead>
              <tr>
                {canSubmit && <th><input type="checkbox" aria-label="Select all drafts" disabled={!all.length} checked={all.length > 0 && all.every((r) => chosen.has(r.id))} onChange={(e) => setChosen(new Set(e.target.checked ? all.map((r) => r.id) : []))} /></th>}
                <th>ID</th><th>{type === "stakeholder" ? "Name" : type === "open_question" ? "Question" : "Title"}</th>
                {columns.map((c) => <th key={c}>{fieldLabel(c)}</th>)}
                {type === "requirement" && <><th>Depends on</th><th>Criteria</th></>}
                <th>Status</th><th>Version</th>
              </tr>
            </thead>
            <tbody>
              {items.map((r) => (
                <tr key={r.id} className="click" onClick={() => open(r)}>
                  {canSubmit && <td onClick={(e) => e.stopPropagation()}>{submittable(r) && <input type="checkbox" aria-label={`Select ${r.code}`} checked={chosen.has(r.id)} onChange={(e) => toggle(r.id, e.target.checked)} />}</td>}
                  <td><button type="button" className="code" onClick={(e) => { e.stopPropagation(); open(r); }}>{r.code}</button></td>
                  <td>
                    <div className="title">{r.title}</div>
                    {r.description && <div className="desc">{r.description.slice(0, 260)}</div>}
                    {!!r.upstream?.length && <div className="small muted">From {r.upstream.join(", ")}</div>}
                  </td>
                  {columns.map((c) => <td key={c}><Value name={c} value={r[c]} /></td>)}
                  {type === "requirement" && <><td>{r.depends_on?.join(", ")}</td><td className="num">{r.criteria?.length ? <span title={r.criteria.join(", ")}>{r.criteria.length}</span> : "None"}</td></>}
                  <td><Badge value={r.status} /></td><td className="num">{r.version}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {total > items.length && <p className="loading">Showing {items.length} of {total}. Use search or filters to narrow the list.</p>}
        </div>
      ) : (
        <div className="panel">
          <Empty title={filtered ? "Nothing matches" : `No ${meta.plural.toLowerCase()} yet`}>
            {filtered ? "Clear the search or filters." : "Add one here, or ask the Lead BA to extract them from a conversation or document."}
          </Empty>
        </div>
      )}</Await>
      {creating && <RecordForm type={type} meta={meta} onClose={() => setCreating(false)} />}
    </>
  );
}

// ---------------------------------------------------------------- form, built from the server's schema

function Input({ name, schema, meta, value, onChange }: { name: string; schema: any; meta: EntityMeta; value: any; onChange: (v: any) => void }) {
  const s = resolve(meta, schema);
  const label = name === "title" && meta.label === "Open question" ? "Question" : name === "title" && meta.label === "Stakeholder" ? "Name" : fieldLabel(name);
  if (s.enum) return <Field label={label}><select value={value} onChange={(e) => onChange(e.target.value)}>{s.enum.map((v: string) => <option key={v} value={v}>{words(v)}</option>)}</select></Field>;
  if (s.type === "array") {
    const item = resolve(meta, s.items);
    if (item.type === "object") {
      const keys = Object.keys(item.properties);
      const rows: any[] = value ?? [];
      return (
        <fieldset style={{ border: 0, padding: 0, margin: 0 }}>
          <legend className="field-label">{label}</legend>
          {rows.map((r, i) => (
            <div className="row" key={i} style={{ marginBottom: 6, flexWrap: "nowrap" }}>
              {keys.map((k) => <input key={k} aria-label={words(k)} placeholder={words(k)} value={r[k] ?? ""} onChange={(e) => onChange(rows.map((x, j) => (j === i ? { ...x, [k]: e.target.value } : x)))} />)}
              <Button kind="quiet" onClick={() => onChange(rows.filter((_, j) => j !== i))}>Remove</Button>
            </div>
          ))}
          <Button onClick={() => onChange([...rows, Object.fromEntries(keys.map((k) => [k, ""]))])}>Add row</Button>
        </fieldset>
      );
    }
    return <Field label={label} hint="One per line"><textarea value={(value ?? []).join("\n")} onChange={(e) => onChange(e.target.value.split("\n"))} /></Field>;
  }
  const long = (!s.maxLength || s.maxLength > 600) && name !== "title" && name !== "doc_type";
  return (
    <Field label={label} hint={name === "title" ? undefined : s.description}>
      {long ? <textarea rows={3} value={value ?? ""} onChange={(e) => onChange(e.target.value)} /> : <input required={name === "title"} value={value ?? ""} onChange={(e) => onChange(e.target.value)} />}
    </Field>
  );
}

export function RecordForm({ type, meta, record, parents, extra, onClose }: {
  type: string; meta: EntityMeta; record?: Rec; parents?: string[]; extra?: Record<string, any>; onClose: () => void;
}) {
  const { projectId } = useParams();
  const toast = useToast();
  const fields = Object.entries(meta.schema.properties).filter(([n]) => n !== "model");
  const blank = (p: any) => p.default ?? (resolve(meta, p).type === "array" ? [] : resolve(meta, p).enum?.[0] ?? "");
  const [v, setV] = useState<Record<string, any>>(() => Object.fromEntries(fields.map(([n, p]) => [n, record?.[n] ?? blank(p)])));
  const [from, setFrom] = useState((parents ?? []).join(", "));
  const [reason, setReason] = useState("");
  const locked = record?.status === "approved" && meta.approvable;
  const clean = () => Object.fromEntries(Object.entries(v).map(([k, x]) => [k, Array.isArray(x) ? x.filter((i) => (typeof i === "string" ? i.trim() : Object.values(i).some(Boolean))) : x]));
  const save = useAction(
    () => record
      ? patch(`/projects/${projectId}/records/${type}/${record.id}`, { values: clean(), reason, expected_version: record.version })
      : post(`/projects/${projectId}/records/${type}`, { values: { ...clean(), ...extra }, derives_from: from.split(/[,\s]+/).filter(Boolean) }),
    { onDone: (r: any) => { toast(r.pending_approval_id ? "Change sent for approval" : record ? `${r.code} saved` : `${r.code} created`); onClose(); } },
  );
  return (
    <Modal title={record ? `Edit ${record.code}` : `Add ${meta.label.toLowerCase()}`} onClose={onClose}>
      <form className="stack" onSubmit={(e: FormEvent) => { e.preventDefault(); save.mutate(); }}>
        {locked && <Notice kind="warn">{record!.code} is approved. Saving raises a modification request. The approved text stays until someone decides.</Notice>}
        {fields.map(([n, p]) => <Input key={n} name={n} schema={p} meta={meta} value={v[n]} onChange={(x) => setV((old) => ({ ...old, [n]: x }))} />)}
        {!record && meta.upstream.length > 0 && <Field label="Comes from" hint="Codes such as BR-001, separated by commas"><input value={from} onChange={(e) => setFrom(e.target.value)} /></Field>}
        {record && <Field label="Reason for the change"><input required={locked} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>}
        <div className="dialog-foot"><Button onClick={onClose}>Cancel</Button><Button type="submit" kind="primary" busy={save.isPending}>{locked ? "Request change" : "Save"}</Button></div>
      </form>
    </Modal>
  );
}

// ---------------------------------------------------------------- detail

export function RecordDrawer({ target, onClose }: { target: Ref; onClose: () => void }) {
  const { projectId } = useParams();
  const meta = useMeta();
  const base = `/projects/${projectId}/records/${target.type}/${target.id}`;
  const query = useQuery<any>({ queryKey: ["record", target.id], queryFn: () => get(base) });
  const [tab, setTab] = useState("details");
  const [editing, setEditing] = useState(false);
  const setStatus = useAction((status: string) => patch(base, { status }), { done: "Status updated" });
  const archive = useAction(() => del(base), { done: "Archived", onDone: onClose });
  const restore = useAction(() => post(`${base}/restore`), { done: "Restored" });
  const submit = useAction(() => post(`/projects/${projectId}/approvals/submit`, { items: [target] }), { done: "Submitted for approval" });
  const entity = meta.data?.entities[target.type];
  return (
    <Modal side title={query.data ? `${query.data.code} ${query.data.title}` : "Record"} onClose={onClose}>
      <Await query={query}>{(r) => {
        if (!entity) return null;
        const approvable = entity.approvable || r.type === "change_request";
        const settable = entity.statuses.filter((s) => s !== r.status && !(entity.approvable && s !== "retired") && !(r.type === "change_request" && s !== "implemented"));
        return (
          <>
            <div className="row" style={{ marginBottom: 14 }}>
              <Badge value={r.archived ? "archived" : r.status} />
              <span className="muted small">Version {r.version}, {r.origin === "agent" ? `drafted by the ${words(r.created_by)} agent` : `created by ${r.created_by}`}, {when(r.updated_at)}</span>
              <span className="grow" />
              {!r.archived && r.status !== "in_review" && r.type !== "deliverable" && <Button onClick={() => setEditing(true)}>Edit</Button>}
              {approvable && ["draft", "rejected", "submitted"].includes(r.status) && !r.archived && <Button kind="primary" busy={submit.isPending} onClick={() => submit.mutate()}>Submit for approval</Button>}
            </div>
            <Tabs label="Record" value={tab} onChange={setTab} tabs={[
              { key: "details", label: "Details" }, { key: "links", label: "Links", count: r.links.length },
              { key: "sources", label: "Sources", count: r.sources.length }, { key: "history", label: "History", count: r.versions.length }]} />
            {tab === "details" && (
              <div className="stack">
                <dl className="facts">
                  {r.type !== "deliverable" && <><dt>Description</dt><dd>{r.description || <span className="muted">Not recorded</span>}</dd></>}
                  {Object.keys(entity.schema.properties).filter((k) => !HIDDEN.has(k)).map((k) => (
                    <div key={k} style={{ display: "contents" }}><dt>{fieldLabel(k)}</dt><dd><Value name={k} value={r[k]} /></dd></div>
                  ))}
                </dl>
                {r.type === "change_request" && r.impact?.affected && <Impact impact={r.impact} />}
                <div className="row">
                  {!r.archived && settable.length > 0 && (
                    <select style={{ width: "auto" }} aria-label="Change status" value="" onChange={(e) => e.target.value && setStatus.mutate(e.target.value)}>
                      <option value="">Change status</option>{settable.map((s) => <option key={s} value={s}>{words(s)}</option>)}
                    </select>
                  )}
                  {r.archived ? <Button onClick={() => restore.mutate()}>Restore</Button> : <Button kind="quiet" onClick={() => archive.mutate()}>Archive</Button>}
                </div>
              </div>
            )}
            {tab === "links" && <Links record={r} />}
            {tab === "sources" && (r.sources.length ? (
              <ul className="list">
                {r.sources.map((s: any) => (
                  <li key={s.id}>
                    <div className="row"><strong>{s.label || words(s.source_type)}</strong><span className="muted small">{s.locator}</span>
                      {s.quote && <Badge value={s.quote_verified ? "verified" : "unverified"} label={s.quote_verified ? "Quote found in source" : "Quote not found in source"} />}</div>
                    {s.quote && <blockquote>{s.quote}</blockquote>}
                  </li>
                ))}
              </ul>
            ) : <Empty title="No source recorded" />)}
            {tab === "history" && <History record={r} />}
            {editing && <RecordForm type={r.type} meta={entity} record={r} onClose={() => setEditing(false)} />}
          </>
        );
      }}</Await>
    </Modal>
  );
}

export function Impact({ impact }: { impact: any }) {
  const a = impact.analysis;
  return (
    <section className="stack tight">
      <h3>Impact</h3>
      <p>Relative rework: <Badge value={impact.rework.size} /> <span className="muted small">{impact.rework.basis}</span></p>
      {impact.approved_affected.length > 0 && <Notice kind="warn">Approved records are affected: {impact.approved_affected.join(", ")}</Notice>}
      <ul className="list">
        {impact.affected.map((x: any) => {
          const note = a?.affected?.find((n: any) => n.code === x.code);
          return <li key={x.id}><Code code={x.code} /> {x.title} <span className="muted small">{words(x.relation)} via {x.via}</span>{note && <div className="small">{note.effect} {note.action}</div>}</li>;
        })}
      </ul>
      <p><strong>Tests to repeat:</strong> {impact.retest.join(", ") || "none linked"}</p>
      {a?.risks?.length > 0 && <div><strong>Risks</strong><Value name="risks" value={a.risks} /></div>}
      {a?.testing_implications?.length > 0 && <div><strong>Testing</strong><Value name="testing" value={a.testing_implications} /></div>}
      {a?.recommendation && <p><strong>Recommendation (advice only):</strong> {a.recommendation}</p>}
    </section>
  );
}

function Links({ record }: { record: any }) {
  const { projectId } = useParams();
  const open = useOpenRecord();
  const [form, setForm] = useState({ code: "", direction: "upstream", link_type: "derives" });
  const add = useAction(() => {
    const up = form.direction === "upstream";
    return post(`/projects/${projectId}/links`, { link_type: form.link_type, upstream: up ? form.code : record.code, downstream: up ? record.code : form.code });
  }, { done: "Linked", onDone: () => setForm({ ...form, code: "" }) });
  const remove = useAction((id: string) => del(`/projects/${projectId}/links/${id}`), { done: "Link removed" });
  const confirm = useAction((id: string) => post(`/projects/${projectId}/links/${id}/confirm`), { done: "Link confirmed" });
  return (
    <div className="stack">
      {["upstream", "downstream"].map((direction) => {
        const rows = record.links.filter((l: any) => l.direction === direction);
        return rows.length > 0 && (
          <div key={direction}>
            <h3>{direction === "upstream" ? "Comes from or depends on" : "Leads to"}</h3>
            <ul className="list">
              {rows.map((l: any) => (
                <li key={l.id} className="row">
                  <button type="button" className="code" onClick={() => open(l.record)}>{l.record.code}</button>
                  <span className="grow">{l.record.title}{l.rationale && <span className="muted small"> {l.rationale}</span>}</span>
                  {l.link_type !== "derives" && <Badge value={l.link_type} />}
                  {!l.confirmed && <Button onClick={() => confirm.mutate(l.id)}>Confirm proposal</Button>}
                  <Button kind="quiet" onClick={() => remove.mutate(l.id)}>Remove</Button>
                </li>
              ))}
            </ul>
          </div>
        );
      })}
      {!record.links.length && <p className="muted">No links yet. Links are what make traceability and change impact work.</p>}
      <form className="row" onSubmit={(e) => { e.preventDefault(); add.mutate(); }}>
        <select style={{ width: "auto" }} aria-label="Direction" value={form.direction} onChange={(e) => setForm({ ...form, direction: e.target.value })}><option value="upstream">Comes from</option><option value="downstream">Leads to</option></select>
        <select style={{ width: "auto" }} aria-label="Link type" value={form.link_type} onChange={(e) => setForm({ ...form, link_type: e.target.value })}><option value="derives">Derives</option><option value="depends_on">Depends on</option><option value="conflicts_with">Conflicts with</option></select>
        <input style={{ width: 130 }} required aria-label="Code" placeholder="US-001" value={form.code} onChange={(e) => setForm({ ...form, code: e.target.value })} />
        <Button type="submit" busy={add.isPending}>Add link</Button>
      </form>
    </div>
  );
}

function History({ record }: { record: any }) {
  return (
    <ul className="list">
      {record.approvals.map((a: any) => (
        <li key={a.id}>
          <div className="row"><Badge value={a.status} /><strong>{words(a.checkpoint)}</strong>
            <span className="muted small">requested by {words(a.requested_by)}{a.decided_by && `, decided by ${a.decided_by}`}{a.on_behalf_of && ` for ${a.on_behalf_of}`}</span></div>
          {a.comment && <blockquote>{a.comment}</blockquote>}
        </li>
      ))}
      {record.versions.map((v: any, i: number) => {
        const before = record.versions[i + 1]?.snapshot;
        const changed = before ? Object.keys(v.snapshot).filter((k) => JSON.stringify(v.snapshot[k]) !== JSON.stringify(before[k])) : [];
        return (
          <li key={v.version}>
            <div className="row"><strong>Version {v.version}</strong><span className="grow">{v.reason}</span><span className="muted small">{words(v.actor_name)}, {when(v.created_at)}</span></div>
            {changed.map((k) => (
              <div key={k} className="small"><strong>{fieldLabel(k)}:</strong> {k === "content_md" || k === "model" ? "changed" : <><del className="muted">{String(before[k] || "empty")}</del> <ins>{String(v.snapshot[k] || "empty")}</ins></>}</div>
            ))}
          </li>
        );
      })}
    </ul>
  );
}
