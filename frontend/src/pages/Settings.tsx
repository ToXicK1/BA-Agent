import { useQuery } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { del, get, patch, post, put, when, words } from "../api";
import type { Me } from "../App";
import { Await, Badge, Button, Empty, Field, Modal, Notice, Page, Tabs, useAction } from "../ui";
import { AuditTable } from "./ProjectSettings";

const ADMIN = [["providers", "AI providers"], ["models", "Model choice"], ["agents", "Agents"], ["limits", "Limits"], ["research", "Research"], ["templates", "Templates"], ["users", "Users"], ["audit", "Platform audit"]];

export function SettingsPage({ me }: { me: Me }) {
  const { section } = useParams();
  const navigate = useNavigate();
  const tabs = [...(me.role === "admin" ? ADMIN : []), ["account", "My account"]].map(([key, label]) => ({ key, label }));
  const tab = tabs.some((t) => t.key === section) ? section! : tabs[0].key;
  const View = { providers: Providers, models: Models, agents: Agents, limits: Limits, research: Research, templates: Templates, users: Users, audit: () => <AuditTable url="/audit" queryKey={["audit"]} />, account: () => <Account me={me} /> }[tab]!;
  return <Page title="Settings"><Tabs label="Settings" value={tab} onChange={(k) => navigate(`/settings/${k}`)} tabs={tabs} /><View /></Page>;
}

const useProviders = () => useQuery<any>({ queryKey: ["providers"], queryFn: () => get("/providers") });
const useSettings = () => useQuery<any>({ queryKey: ["settings"], queryFn: () => get("/settings") });

function Providers() {
  const query = useProviders();
  const [editing, setEditing] = useState<any>(null);
  return <Await query={query}>{(d) => (
    <div className="stack">
      <div className="row"><p className="grow muted">Keys are encrypted on the server and never sent back to the browser.</p><Button kind="primary" onClick={() => setEditing({ name: "", kind: d.kinds[0], base_url: "", enabled: true, max_concurrency: 4 })}>Add provider</Button></div>
      {d.items.map((p: any) => <Provider key={p.id} p={p} onEdit={() => setEditing(p)} />)}
      {!d.items.length && <div className="panel"><Empty title="No AI provider yet">Add Anthropic with your API key, or any OpenAI-compatible service. A local Ollama server uses http://localhost:11434/v1 and needs no key.</Empty></div>}
      {editing && <ProviderForm initial={editing} kinds={d.kinds} onClose={() => setEditing(null)} />}
    </div>
  )}</Await>;
}

function Provider({ p, onEdit }: { p: any; onEdit: () => void }) {
  const [found, setFound] = useState<any[] | null>(null);
  const [model, setModel] = useState<any>(null);
  const check = useAction(() => post<any>(`/providers/${p.id}/check`), { onDone: (r) => setFound(r.models) });
  const remove = useAction(() => del(`/providers/${p.id}`), { done: "Provider removed" });
  const removeModel = useAction((id: string) => del(`/models/${id}`), { done: "Model removed" });
  const blank = { model_name: "", label: "", purpose: "chat", context_tokens: 32000, max_output_tokens: 8000, options: {}, enabled: true };
  return (
    <section className="panel">
      <header><h2 className="grow">{p.name}</h2>{!p.enabled && <Badge value="retired" label="Disabled" />}<Badge value={p.has_key ? "ok" : "pending"} label={p.has_key ? "Key saved" : "No key"} /><Button busy={check.isPending} onClick={() => check.mutate()}>Check connection</Button><Button onClick={onEdit}>Edit</Button><Button kind="quiet" onClick={() => confirm(`Remove ${p.name} and its models?`) && remove.mutate()}>Remove</Button></header>
      <div className="body stack">
        <span className="small muted">{words(p.kind)} {p.base_url}</span>
        {p.health?.message && <Notice kind={p.health.ok ? "good" : "bad"}>{p.health.message} {when(p.health.at)}</Notice>}
        {p.models.length > 0 && <table><thead><tr><th>Model</th><th>Purpose</th><th>Max output</th><th /></tr></thead><tbody>{p.models.map((m: any) => <tr key={m.id}><td>{m.label}{m.label !== m.model_name && <div className="small muted">{m.model_name}</div>}</td><td>{words(m.purpose)}</td><td className="num">{m.max_output_tokens.toLocaleString()}</td><td><div className="row"><Button kind="quiet" onClick={() => setModel(m)}>Edit</Button><Button kind="quiet" onClick={() => removeModel.mutate(m.id)}>Remove</Button></div></td></tr>)}</tbody></table>}
        <div className="row"><Button onClick={() => setModel(blank)}>Add model</Button>{found && found.length > 0 && <select style={{ width: "auto", maxWidth: 380 }} aria-label="Add an available model" value="" onChange={(e) => { const m = found.find((x) => x.model_name === e.target.value); if (m) setModel({ ...blank, ...m, context_tokens: m.context_tokens ?? 32000, max_output_tokens: Math.min(m.max_output_tokens ?? 8000, 32000) }); }}><option value="">Choose from {found.length} available models</option>{found.map((m) => <option key={m.model_name} value={m.model_name}>{m.label}</option>)}</select>}</div>
      </div>
      {model && <ModelForm provider={p} initial={model} onClose={() => setModel(null)} />}
    </section>
  );
}

function ProviderForm({ initial, kinds, onClose }: { initial: any; kinds: string[]; onClose: () => void }) {
  const [v, setV] = useState({ name: initial.name, kind: initial.kind, base_url: initial.base_url, enabled: initial.enabled, max_concurrency: initial.max_concurrency });
  const [key, setKey] = useState("");
  const body = { ...v, ...(key ? { api_key: key } : {}) };
  const save = useAction(() => (initial.id ? put(`/providers/${initial.id}`, body) : post("/providers", body)), { done: "Provider saved", onDone: onClose });
  return <Modal title={initial.id ? `Edit ${initial.name}` : "Add provider"} onClose={onClose}><form className="stack" onSubmit={(e: FormEvent) => { e.preventDefault(); save.mutate(); }}>
    <div className="grid-2"><Field label="Name"><input required autoFocus value={v.name} onChange={(e) => setV({ ...v, name: e.target.value })} /></Field><Field label="Kind"><select value={v.kind} onChange={(e) => setV({ ...v, kind: e.target.value })}>{kinds.map((k) => <option key={k} value={k}>{k === "anthropic" ? "Anthropic" : k === "openai_compatible" ? "OpenAI compatible" : words(k)}</option>)}</select></Field></div>
    <Field label="Base URL" hint={v.kind === "anthropic" ? "Leave empty for the official API." : "Ends in /v1, for example http://localhost:11434/v1"}><input required={v.kind !== "anthropic"} value={v.base_url} onChange={(e) => setV({ ...v, base_url: e.target.value })} /></Field>
    <Field label="API key" hint={initial.has_key ? "Leave empty to keep the saved key." : "Not needed for most local servers."}><input type="password" autoComplete="off" value={key} onChange={(e) => setKey(e.target.value)} /></Field>
    <Field label="Parallel requests" hint="Use 1 for a small local model."><input type="number" min={1} max={50} value={v.max_concurrency} onChange={(e) => setV({ ...v, max_concurrency: Number(e.target.value) })} /></Field>
    <label className="check"><input type="checkbox" checked={v.enabled} onChange={(e) => setV({ ...v, enabled: e.target.checked })} />Enabled</label>
    <div className="dialog-foot"><Button onClick={onClose}>Cancel</Button><Button type="submit" kind="primary" busy={save.isPending}>Save provider</Button></div>
  </form></Modal>;
}

function ModelForm({ provider, initial, onClose }: { provider: any; initial: any; onClose: () => void }) {
  const [v, setV] = useState({ model_name: initial.model_name, label: initial.label, purpose: initial.purpose, context_tokens: initial.context_tokens, max_output_tokens: initial.max_output_tokens, enabled: initial.enabled });
  const [options, setOptions] = useState(JSON.stringify(initial.options ?? {}, null, 2));
  const save = useAction(async () => { let parsed; try { parsed = JSON.parse(options || "{}"); } catch { throw new Error("Options must be valid JSON."); } const body = { ...v, options: parsed }; return initial.id ? put(`/models/${initial.id}`, body) : post(`/providers/${provider.id}/models`, body); }, { done: "Model saved", onDone: onClose });
  return <Modal title={initial.id ? "Edit model" : `Add a model to ${provider.name}`} onClose={onClose}><form className="stack" onSubmit={(e: FormEvent) => { e.preventDefault(); save.mutate(); }}>
    <div className="grid-2"><Field label="Model id" hint="Exactly as the provider names it"><input required value={v.model_name} onChange={(e) => setV({ ...v, model_name: e.target.value })} /></Field><Field label="Label"><input value={v.label} onChange={(e) => setV({ ...v, label: e.target.value })} /></Field></div>
    <div className="grid-2"><Field label="Purpose"><select value={v.purpose} onChange={(e) => setV({ ...v, purpose: e.target.value })}><option value="chat">Chat</option><option value="embedding">Embedding (semantic search)</option></select></Field><Field label="Max output tokens"><input type="number" min={256} value={v.max_output_tokens} onChange={(e) => setV({ ...v, max_output_tokens: Number(e.target.value) })} /></Field></div>
    <Field label="Options (JSON)" hint={provider.kind === "anthropic" ? 'For example {"effort": "high", "refusal_fallbacks": true}' : 'For example {"structured": "json", "temperature": 0.2}. structured is native, json or prompt.'}><textarea style={{ fontFamily: "ui-monospace, Consolas, monospace" }} value={options} onChange={(e) => setOptions(e.target.value)} /></Field>
    <div className="dialog-foot"><Button onClick={onClose}>Cancel</Button><Button type="submit" kind="primary" busy={save.isPending}>Save model</Button></div>
  </form></Modal>;
}

function ModelSelect({ value, onChange, none, purpose = "chat" }: { value: string; onChange: (v: string) => void; none: string; purpose?: string }) {
  const d = useProviders().data;
  return <select value={value} onChange={(e) => onChange(e.target.value)}><option value="">{none}</option>{d?.items.flatMap((p: any) => p.models.filter((m: any) => m.purpose === purpose).map((m: any) => <option key={m.id} value={m.id}>{p.name}: {m.label}</option>))}</select>;
}

function Models() {
  return <Await query={useSettings()}>{(s) => <ModelsForm initial={s.models} />}</Await>;
}

function ModelsForm({ initial }: { initial: any }) {
  const [v, setV] = useState(initial);
  const save = useAction(() => put("/settings/models", v), { done: "Model choice saved" });
  const help: Record<string, string> = { reasoning: "Supervisor, validation, process, traceability and impact", conversational: "Discovery", economy: "For agents you switch to cheaper extraction", structured: "Requirements, stories, QA, UAT and documents", research: "Domain research" };
  return <form className="panel" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}><div className="body stack" style={{ maxWidth: 820 }}>
    <div className="grid-2"><Field label="Default model" hint="Used wherever nothing more specific is chosen"><ModelSelect none="Not set" value={v.default} onChange={(x) => setV({ ...v, default: x })} /></Field><Field label="Fallback model" hint="Used when the chosen model fails or declines"><ModelSelect none="None" value={v.fallback} onChange={(x) => setV({ ...v, fallback: x })} /></Field></div>
    <h3>By type of work</h3><div className="grid-2">{Object.keys(v.profiles).map((k) => <Field key={k} label={words(k)} hint={help[k]}><ModelSelect none="Default model" value={v.profiles[k]} onChange={(x) => setV({ ...v, profiles: { ...v.profiles, [k]: x } })} /></Field>)}</div>
    <Field label="Embedding model" hint="Optional. Without it, document search matches words only."><ModelSelect purpose="embedding" none="None" value={v.embedding} onChange={(x) => setV({ ...v, embedding: x })} /></Field>
    <div><Button type="submit" kind="primary" busy={save.isPending}>Save model choice</Button></div>
  </div></form>;
}

function Agents() {
  const query = useQuery<any[]>({ queryKey: ["agents"], queryFn: () => get("/agents") });
  const [editing, setEditing] = useState<any>(null);
  return <Await query={query}>{(items) => <>
    <div className="panel table-wrap"><table><thead><tr><th>Agent</th><th>Model</th><th>Peer review</th><th>State</th><th /></tr></thead><tbody>{items.map((a) => <tr key={a.key}><td><div className="title">{a.name}{a.customised && <> <Badge value="edited" /></>}</div><div className="desc">{a.description}</div></td><td>{a.model_id ? "Own model" : `${words(a.model_profile)} profile`}</td><td>{a.peer_review ? "Required" : "Not required"}</td><td><Badge value={a.enabled ? "ready" : "retired"} label={a.enabled ? "Enabled" : "Disabled"} /></td><td><Button onClick={() => setEditing(a)}>Configure</Button></td></tr>)}</tbody></table></div>
    {editing && <AgentForm agent={editing} onClose={() => setEditing(null)} />}
  </>}</Await>;
}

const AGENT_FIELDS = ["enabled", "instructions", "model_profile", "model_id", "fallback_model_id", "max_output_tokens", "timeout_seconds", "max_attempts", "max_revisions", "transport_retries", "peer_review", "write", "tools"] as const;

function AgentForm({ agent: a, onClose }: { agent: any; onClose: () => void }) {
  const [v, setV] = useState<any>(() => Object.fromEntries(AGENT_FIELDS.map((k) => [k, a[k]])));
  const lead = a.key === "supervisor";
  const save = useAction(() => patch(`/agents/${a.key}`, v), { done: `${a.name} saved`, onDone: onClose });
  const reset = useAction(() => post(`/agents/${a.key}/reset`), { done: "Defaults restored", onDone: onClose });
  const num = (k: string, label: string, min: number, max: number, hint?: string) => <Field label={label} hint={hint}><input type="number" min={min} max={max} value={v[k]} onChange={(e) => setV({ ...v, [k]: Number(e.target.value) })} /></Field>;
  const toggle = (k: "write" | "tools", x: string) => setV({ ...v, [k]: v[k].includes(x) ? v[k].filter((y: string) => y !== x) : [...v[k], x] });
  return <Modal wide title={a.name} onClose={onClose}><form className="stack" onSubmit={(e: FormEvent) => { e.preventDefault(); save.mutate(); }}>
    {!lead && <label className="check"><input type="checkbox" checked={v.enabled} onChange={(e) => setV({ ...v, enabled: e.target.checked })} />Enabled</label>}
    <Field label="Instructions" hint="Platform rules on sources, approvals and untrusted content always apply as well."><textarea rows={11} value={v.instructions} onChange={(e) => setV({ ...v, instructions: e.target.value })} /></Field>
    <div className="grid-2"><Field label="Model profile"><select value={v.model_profile} onChange={(e) => setV({ ...v, model_profile: e.target.value })}>{["reasoning", "conversational", "economy", "structured", "research"].map((p) => <option key={p} value={p}>{words(p)}</option>)}</select></Field><Field label="Own model"><ModelSelect none="Use the profile" value={v.model_id} onChange={(x) => setV({ ...v, model_id: x })} /></Field><Field label="Own fallback"><ModelSelect none="Platform fallback" value={v.fallback_model_id} onChange={(x) => setV({ ...v, fallback_model_id: x })} /></Field></div>
    <div className="grid-2">{num("timeout_seconds", "Timeout per call (seconds)", 10, 1800)}{num("max_output_tokens", "Max output tokens", 0, 128000, "0 uses the model's limit")}{num("max_attempts", "Answers per revision", 1, 5)}{num("max_revisions", "Revisions after review", 0, 3)}{num("transport_retries", "Retries on provider errors", 0, 5)}</div>
    {!lead && <><label className="check"><input type="checkbox" checked={v.peer_review} onChange={(e) => setV({ ...v, peer_review: e.target.checked })} />Independent review before results are stored</label>
      <fieldset style={{ border: 0, padding: 0, margin: 0 }}><legend className="field-label">May create or update</legend><div className="row">{a.default_write.map((w: string) => <label key={w} className="check"><input type="checkbox" checked={v.write.includes(w)} onChange={() => toggle("write", w)} />{words(w)}</label>)}</div></fieldset>
      <fieldset style={{ border: 0, padding: 0, margin: 0 }}><legend className="field-label">May use</legend><div className="row">{["documents", "conversation", "research"].map((w) => <label key={w} className="check"><input type="checkbox" checked={v.tools.includes(w)} onChange={() => toggle("tools", w)} />{words(w)}</label>)}</div></fieldset></>}
    <div className="dialog-foot">{a.customised && <Button kind="quiet" onClick={() => reset.mutate()}>Restore defaults</Button>}<Button onClick={onClose}>Cancel</Button><Button type="submit" kind="primary" busy={save.isPending}>Save agent</Button></div>
  </form></Modal>;
}

function Limits() { return <Await query={useSettings()}>{(s) => <LimitsForm initial={s.limits} />}</Await>; }

function LimitsForm({ initial }: { initial: any }) {
  const [v, setV] = useState(initial);
  const save = useAction(() => put("/settings/limits", v), { done: "Limits saved" });
  return <form className="panel" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}><div className="body stack" style={{ maxWidth: 820 }}><p className="muted">These bound every run, so agents cannot loop or spend without limit. A token budget of 0 means no limit.</p><div className="grid-2">{Object.keys(v).map((k) => <Field key={k} label={words(k)}><input type="number" min={0} value={v[k]} onChange={(e) => setV({ ...v, [k]: Number(e.target.value) })} /></Field>)}</div><div><Button type="submit" kind="primary" busy={save.isPending}>Save limits</Button></div></div></form>;
}

function Research() { return <Await query={useSettings()}>{(s) => <ResearchForm initial={s.research} />}</Await>; }

function ResearchForm({ initial }: { initial: any }) {
  const [v, setV] = useState({ provider: initial.provider, url: initial.url, max_queries: initial.max_queries, max_pages: initial.max_pages });
  const [key, setKey] = useState("");
  const save = useAction(() => put("/settings/research", { ...v, ...(key ? { api_key: key } : {}) }), { done: "Research settings saved", onDone: () => setKey("") });
  return <form className="panel" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}><div className="body stack" style={{ maxWidth: 620 }}>
    <p className="muted">Without a search provider, research notes are general knowledge and are marked unverified. Client, project and stakeholder names are never sent to the search service.</p>
    <Field label="Search provider"><select value={v.provider} onChange={(e) => setV({ ...v, provider: e.target.value })}><option value="none">None</option><option value="model">The research model's own web search (Anthropic)</option><option value="tavily">Tavily</option><option value="brave">Brave Search</option><option value="searxng">SearXNG (self-hosted)</option></select></Field>
    {v.provider === "searxng" && <Field label="SearXNG address"><input required value={v.url} onChange={(e) => setV({ ...v, url: e.target.value })} /></Field>}
    {["tavily", "brave"].includes(v.provider) && <Field label="API key" hint={initial.has_key ? "Leave empty to keep the saved key." : undefined}><input type="password" autoComplete="off" required={!initial.has_key} value={key} onChange={(e) => setKey(e.target.value)} /></Field>}
    <div className="grid-2"><Field label="Searches per task"><input type="number" min={1} max={10} value={v.max_queries} onChange={(e) => setV({ ...v, max_queries: Number(e.target.value) })} /></Field><Field label="Pages opened per task"><input type="number" min={0} max={15} value={v.max_pages} onChange={(e) => setV({ ...v, max_pages: Number(e.target.value) })} /></Field></div>
    <div><Button type="submit" kind="primary" busy={save.isPending}>Save research settings</Button></div>
  </div></form>;
}

function Templates() {
  const query = useQuery<any>({ queryKey: ["templates"], queryFn: () => get("/templates") });
  const [editing, setEditing] = useState<any>(null);
  const reset = useAction((t: string) => del(`/templates/${t}`), { done: "Default template restored" });
  return <Await query={query}>{(d) => <>
    <div className="panel table-wrap"><table><thead><tr><th>Template</th><th>Sections</th><th /></tr></thead><tbody>{d.items.map((t: any) => <tr key={t.doc_type}><td><div className="title">{t.name}{t.customised && <> <Badge value="edited" /></>}</div><div className="desc">{t.description}</div></td><td>{t.sections.map((s: any) => s.title).join(", ")}</td><td><div className="row"><Button onClick={() => setEditing(structuredClone(t))}>Edit</Button>{t.customised && <Button kind="quiet" onClick={() => reset.mutate(t.doc_type)}>Restore</Button>}</div></td></tr>)}</tbody></table></div>
    {editing && <TemplateForm initial={editing} sources={d.data_sources} onClose={() => setEditing(null)} />}
  </>}</Await>;
}

function TemplateForm({ initial, sources, onClose }: { initial: any; sources: string[]; onClose: () => void }) {
  const [t, setT] = useState(initial);
  const save = useAction(() => put(`/templates/${t.doc_type}`, { name: t.name, description: t.description, sections: t.sections }), { done: "Template saved", onDone: onClose });
  const set = (i: number, change: any) => setT({ ...t, sections: t.sections.map((s: any, j: number) => (i === j ? { ...s, ...change } : s)) });
  const move = (i: number, by: number) => { const s = [...t.sections]; [s[i], s[i + by]] = [s[i + by], s[i]]; setT({ ...t, sections: s }); };
  return <Modal wide title={`Edit template: ${initial.name}`} onClose={onClose}><form className="stack" onSubmit={(e: FormEvent) => { e.preventDefault(); save.mutate(); }}>
    <div className="grid-2"><Field label="Name"><input required value={t.name} onChange={(e) => setT({ ...t, name: e.target.value })} /></Field><Field label="Description"><input value={t.description} onChange={(e) => setT({ ...t, description: e.target.value })} /></Field></div>
    {t.sections.map((s: any, i: number) => <fieldset key={s.key} className="panel" style={{ padding: 12, margin: 0 }}><legend className="sr">Section {i + 1}</legend><div className="row" style={{ flexWrap: "nowrap" }}>
      <input aria-label="Section title" value={s.title} onChange={(e) => set(i, { title: e.target.value })} />
      <select aria-label="Section content" value={s.kind === "data" ? s.data : ""} onChange={(e) => set(i, e.target.value ? { kind: "data", data: e.target.value, guidance: "" } : { kind: "narrative", data: "" })}><option value="">Written by the agent</option>{sources.map((x) => <option key={x} value={x}>From records: {words(x)}</option>)}</select>
      <Button kind="quiet" disabled={!i} onClick={() => move(i, -1)}>Up</Button><Button kind="quiet" disabled={i === t.sections.length - 1} onClick={() => move(i, 1)}>Down</Button><Button kind="quiet" onClick={() => setT({ ...t, sections: t.sections.filter((_: any, j: number) => j !== i) })}>Remove</Button></div>
      {s.kind === "narrative" && <textarea aria-label={`Guidance for ${s.title}`} placeholder="What the agent should write here" value={s.guidance} onChange={(e) => set(i, { guidance: e.target.value })} style={{ marginTop: 8 }} />}</fieldset>)}
    <div><Button onClick={() => setT({ ...t, sections: [...t.sections, { key: `section_${Date.now().toString(36)}`, title: "New section", kind: "narrative", guidance: "", data: "" }] })}>Add section</Button></div>
    <div className="dialog-foot"><Button onClick={onClose}>Cancel</Button><Button type="submit" kind="primary" busy={save.isPending}>Save template</Button></div>
  </form></Modal>;
}

function Users() {
  const query = useQuery<any[]>({ queryKey: ["users"], queryFn: () => get("/users") });
  const [adding, setAdding] = useState(false);
  const [v, setV] = useState({ name: "", email: "", password: "", role: "member" });
  const add = useAction(() => post("/users", v), { done: "User added", onDone: () => { setAdding(false); setV({ name: "", email: "", password: "", role: "member" }); } });
  const change = useAction((x: { id: string; body: any }) => patch(`/users/${x.id}`, x.body), { done: "User updated" });
  return <Await query={query}>{(items) => <div className="stack"><div><Button kind="primary" onClick={() => setAdding(true)}>Add user</Button></div>
    <div className="panel table-wrap"><table><thead><tr><th>Name</th><th>Email</th><th>Role</th><th>State</th><th /></tr></thead><tbody>{items.map((u) => <tr key={u.id}><td>{u.name}</td><td>{u.email}</td><td><select style={{ width: "auto" }} aria-label={`Role of ${u.name}`} value={u.role} onChange={(e) => change.mutate({ id: u.id, body: { role: e.target.value } })}><option value="member">Member</option><option value="admin">Administrator</option></select></td><td><Badge value={u.is_active ? "ready" : "retired"} label={u.is_active ? "Active" : "Disabled"} /></td><td><Button onClick={() => change.mutate({ id: u.id, body: { is_active: !u.is_active } })}>{u.is_active ? "Disable" : "Enable"}</Button></td></tr>)}</tbody></table></div>
    {adding && <Modal title="Add user" onClose={() => setAdding(false)}><form className="stack" onSubmit={(e: FormEvent) => { e.preventDefault(); add.mutate(); }}><Field label="Name"><input required autoFocus value={v.name} onChange={(e) => setV({ ...v, name: e.target.value })} /></Field><Field label="Email"><input required type="email" value={v.email} onChange={(e) => setV({ ...v, email: e.target.value })} /></Field><Field label="Initial password" hint="At least 12 characters. Ask them to change it."><input required type="password" autoComplete="new-password" value={v.password} onChange={(e) => setV({ ...v, password: e.target.value })} /></Field><div className="dialog-foot"><Button onClick={() => setAdding(false)}>Cancel</Button><Button type="submit" kind="primary" busy={add.isPending}>Add user</Button></div></form></Modal>}
  </div>}</Await>;
}

function Account({ me }: { me: Me }) {
  const tokens = useQuery<any[]>({ queryKey: ["tokens"], queryFn: () => get("/auth/tokens") });
  const [pw, setPw] = useState({ current: "", new: "" });
  const [name, setName] = useState("");
  const [secret, setSecret] = useState("");
  const coach = useAction((on: boolean) => patch("/auth/preferences", { coach: on }), { done: "Preference saved" });
  const change = useAction(() => post("/auth/password", pw), { done: "Password changed. Other sessions were signed out.", onDone: () => setPw({ current: "", new: "" }) });
  const create = useAction(() => post<any>("/auth/tokens", { name }), { onDone: (r) => { setSecret(r.token); setName(""); } });
  const revoke = useAction((id: string) => del(`/auth/tokens/${id}`), { done: "Token revoked" });
  return <div className="grid-2" style={{ alignItems: "start" }}>
    <section className="panel"><header><h2>Coaching</h2></header><div className="body"><label className="check"><input type="checkbox" checked={!!me.preferences.coach} onChange={(e) => coach.mutate(e.target.checked)} />Explain the BA technique behind each result</label></div></section>
    <section className="panel"><header><h2>Password</h2></header><form className="body stack" onSubmit={(e) => { e.preventDefault(); change.mutate(); }}><Field label="Current password"><input required type="password" autoComplete="current-password" value={pw.current} onChange={(e) => setPw({ ...pw, current: e.target.value })} /></Field><Field label="New password"><input required type="password" autoComplete="new-password" value={pw.new} onChange={(e) => setPw({ ...pw, new: e.target.value })} /></Field><div><Button type="submit" busy={change.isPending}>Change password</Button></div></form></section>
    <section className="panel"><header><h2>API tokens</h2></header><div className="body stack"><p className="small muted">For scripts and integrations. Tokens have your project roles but cannot approve, administer or create projects.</p>{secret && <Notice kind="good">Copy this token now. It is not shown again.<pre>{secret}</pre></Notice>}<ul className="list">{tokens.data?.map((t) => <li key={t.id} className="row"><span className="grow">{t.name}<div className="small muted">Expires {new Date(t.expires_at).toLocaleDateString()}{t.last_used_at && `, used ${when(t.last_used_at)}`}</div></span><Button kind="quiet" onClick={() => revoke.mutate(t.id)}>Revoke</Button></li>)}</ul><form className="row" onSubmit={(e) => { e.preventDefault(); create.mutate(); }}><input className="grow" required aria-label="Token name" placeholder="Token name" value={name} onChange={(e) => setName(e.target.value)} /><Button type="submit">Create token</Button></form></div></section>
  </div>;
}
