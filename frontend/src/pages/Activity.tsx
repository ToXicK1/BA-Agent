import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { agentName, get, isActive, post, type Run, type Task, when, words } from "../api";
import { Await, Badge, Button, Empty, Notice, Page, StatusIcon, Tabs, useAction } from "../ui";

const n = (x: number) => x.toLocaleString();
const seconds = (a: string | null, b: string | null) => (a && b ? `${((new Date(b).getTime() - new Date(a).getTime()) / 1000).toFixed(1)} s` : "");

export function ActivityPage() {
  const { projectId } = useParams();
  const [tab, setTab] = useState("runs");
  const runs = useQuery<Run[]>({ queryKey: ["runs", projectId], queryFn: () => get(`/runs${projectId ? `?project_id=${projectId}` : ""}`), refetchInterval: (q) => (q.state.data?.some((r) => isActive(r.status)) ? 2000 : 15_000) });
  const agents = useQuery<any[]>({ queryKey: ["agents"], queryFn: () => get("/agents") });
  const calls = useQuery<any[]>({ queryKey: ["llm-calls"], queryFn: () => get("/llm-calls"), enabled: tab === "calls" });
  return (
    <Page title="Agent activity" intro="Recorded execution state, outputs, errors and model usage.">
      <Tabs label="Activity" value={tab} onChange={setTab} tabs={[{ key: "runs", label: "Runs" }, { key: "agents", label: "Agents" }, { key: "calls", label: "Model calls" }]} />
      {tab === "runs" && <Await query={runs}>{(items) => items.length ? (
        <div className="panel table-wrap"><table>
          <thead><tr><th>Request</th><th>Status</th><th>Agents</th><th>Tokens</th><th>Started</th></tr></thead>
          <tbody>{items.map((r) => <tr key={r.id}><td><Link to={`/runs/${r.id}`}>{r.objective.slice(0, 110)}</Link>{r.error && <div className="small" style={{ color: "var(--bad)" }}>{r.error.message}</div>}</td><td><Badge value={r.status} /></td><td>{[...new Set(r.tasks.filter((t) => t.kind === "work").map((t) => agentName(t.agent)))].join(", ") || "Lead BA only"}</td><td className="num">{n(r.usage.input_tokens + r.usage.output_tokens)}</td><td>{when(r.created_at)}</td></tr>)}</tbody>
        </table></div>
      ) : <div className="panel"><Empty title="No runs yet">Ask the Lead BA to do something.</Empty></div>}</Await>}
      {tab === "agents" && <Await query={agents}>{(items) => (
        <div className="panel table-wrap"><table>
          <thead><tr><th>Agent</th><th>State</th><th>Tasks in 30 days</th><th>Model calls</th><th>Tokens in</th><th>Tokens out</th><th>Call errors</th></tr></thead>
          <tbody>{items.map((a) => <tr key={a.key}><td><div className="title">{a.name}</div><div className="desc">{a.description}</div></td><td><Badge value={a.tasks.running ? "running" : a.enabled ? "ready" : "retired"} label={a.tasks.running ? "Working" : a.enabled ? "Available" : "Disabled"} /></td><td>{Object.entries(a.tasks).map(([k, v]) => `${words(k)} ${v}`).join(", ") || "None"}</td><td className="num">{n(a.usage.calls)}</td><td className="num">{n(a.usage.input_tokens)}</td><td className="num">{n(a.usage.output_tokens)}</td><td className="num">{a.usage.errors}</td></tr>)}</tbody>
        </table></div>
      )}</Await>}
      {tab === "calls" && <Await query={calls}>{(items) => <Calls items={items} />}</Await>}
    </Page>
  );
}

function Calls({ items }: { items: any[] }) {
  if (!items.length) return <div className="panel"><Empty title="No model calls yet" /></div>;
  return <div className="panel table-wrap"><table><thead><tr><th>Time</th><th>Agent</th><th>Purpose</th><th>Model</th><th>Result</th><th>Tokens in</th><th>Tokens out</th><th>Duration</th></tr></thead>
    <tbody>{items.map((c) => <tr key={c.id}><td>{new Date(c.at).toLocaleTimeString()}</td><td>{agentName(c.agent)}</td><td>{words(c.purpose)}</td><td>{c.provider}, {c.model}{c.is_fallback && <> <Badge value="pending" label="Fallback" /></>}</td><td><Badge value={c.status === "ok" ? "ok" : "error"} label={c.status === "ok" ? "OK" : words(c.status)} />{c.error && <div className="small muted">{c.error}</div>}</td><td className="num">{n(c.input_tokens)}</td><td className="num">{n(c.output_tokens)}</td><td className="num">{(c.latency_ms / 1000).toFixed(1)} s</td></tr>)}</tbody></table></div>;
}

export function RunPage() {
  const { runId } = useParams();
  const [tab, setTab] = useState("tasks");
  const query = useQuery<Run>({ queryKey: ["run", runId], queryFn: () => get(`/runs/${runId}`), refetchInterval: (q) => (q.state.data && isActive(q.state.data.status) ? 1500 : false) });
  const retry = useAction(() => post(`/runs/${runId}/retry`), { done: "Trying again" });
  const cancel = useAction(() => post(`/runs/${runId}/cancel`), { done: "Stopping" });
  return <Await query={query}>{(r) => (
    <Page title="Agent run" intro={r.objective.slice(0, 300)} actions={<>
      <Link className="btn" to={`${r.project_id ? `/p/${r.project_id}` : ""}/assistant?c=${r.conversation_id}`}>Conversation</Link>
      {isActive(r.status) ? <Button onClick={() => cancel.mutate()}>Cancel</Button> : r.status !== "completed" && <Button kind="primary" onClick={() => retry.mutate()}>Retry unfinished work</Button>}</>}>
      <div className="figures"><div><Badge value={r.status} /><br /><span>{words(r.mode)} mode</span></div><div><b>{r.tasks.length}</b><span>Tasks and reviews</span></div><div><b>{r.usage.calls}</b><span>Model calls</span></div><div><b>{n(r.usage.input_tokens + r.usage.output_tokens)}</b><span>Tokens</span></div><div><b>{seconds(r.started_at, r.finished_at) || "Running"}</b><span>Duration</span></div></div>
      {r.understanding && <Notice><strong>Plan.</strong> {r.understanding}</Notice>}
      {r.error && <Notice kind="bad">{r.error.message}</Notice>}
      {r.recoveries > 0 && <Notice kind="warn">The worker was interrupted and the run resumed {r.recoveries} time(s). Finished tasks were kept.</Notice>}
      <Tabs label="Run" value={tab} onChange={setTab} tabs={[{ key: "tasks", label: "Execution graph", count: r.tasks.length }, { key: "messages", label: "Agent messages", count: r.messages?.length }, { key: "calls", label: "Model calls", count: r.calls?.length }]} />
      {tab === "tasks" && (r.tasks.length ? <div className="panel graph">{order(r.tasks).map((t) => <TaskRow key={t.id} task={t} />)}</div> : <div className="panel"><Empty title="No specialists were needed" /></div>)}
      {tab === "messages" && <div className="panel"><ul className="todo">{r.messages?.map((m) => <li key={m.id}><div className="grow"><strong>{agentName(m.sender)}</strong> to <strong>{agentName(m.recipient)}</strong> <Badge value={m.type} /><details className="small"><summary>Content</summary><pre>{JSON.stringify(m.payload, null, 2)}</pre></details></div><span className="small muted">{new Date(m.at).toLocaleTimeString()}</span></li>)}</ul></div>}
      {tab === "calls" && <Calls items={r.calls ?? []} />}
    </Page>
  )}</Await>;
}

const order = (tasks: Task[]) => tasks.filter((t) => t.kind === "work").flatMap((t) => [t, ...tasks.filter((r) => r.parent_id === t.id)]);

function TaskRow({ task: t }: { task: Task }) {
  const c = t.committed;
  return (
    <div className={`node ${t.kind}`}>
      <StatusIcon value={t.status} />
      <div className="grow">
        <div className="row"><strong>{t.kind === "review" ? "Independent review" : agentName(t.agent)}</strong><span className="code">{t.key}</span><Badge value={t.status} />{t.kind === "work" && !["not_required", "pending"].includes(t.validation_status) && <Badge value={t.validation_status} />}
          <span className="small muted">{t.depends_on.length > 0 && `after ${t.depends_on.join(", ")}. `}{t.attempt > 0 && `${t.attempt} answer${t.attempt > 1 ? "s" : ""}. `}{t.revision > 0 && `${t.revision} revision. `}{seconds(t.started_at, t.finished_at)}</span></div>
        <div className="small muted">{t.kind === "work" ? t.objective : t.output?.summary}</div>
        {t.kind === "work" && t.summary && <p>{t.summary}</p>}
        {t.error && <Notice kind={t.status === "failed" ? "bad" : "warn"}>{t.error.message}{t.error.missing && <ul>{t.error.missing.map((m: string) => <li key={m}>{m}</li>)}</ul>}</Notice>}
        {c && <div className="small">{["created", "updated", "merged", "modification_requests"].filter((k) => c[k]?.length).map((k) => <div key={k}><strong>{words(k)}:</strong> {c[k].map((x: any) => `${x.code} ${x.title}`).join("; ")}</div>)}{[...(c.check_warnings ?? []), ...(c.skipped ?? [])].map((w: string) => <div key={w} className="muted">{w}</div>)}</div>}
        {t.output && <details className="small"><summary>Output ({t.output_schema})</summary><pre>{JSON.stringify(t.output, null, 2)}</pre></details>}
      </div>
    </div>
  );
}
