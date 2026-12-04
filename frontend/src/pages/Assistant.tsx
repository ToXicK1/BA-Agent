import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Paperclip, Plus, SendHorizontal, Square, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { agentName, api, get, type Message, post, type Run, words } from "../api";
import { Await, Badge, Button, Loading, Md, Notice, StatusIcon, useAction, useToast } from "../ui";
import { SetupNotice } from "./Dashboard";
import { Code } from "./Records";

const MODE_HELP: Record<string, string> = {
  auto: "The Lead BA picks the specialists.", guided_discovery: "Records your answers and asks the next best questions.",
  document_analysis: "Reads the attached documents in full, or all documents of the project.", meeting_analysis: "Extracts decisions, actions and requirements from a transcript, and writes the summary.",
  quick: "One answer or one specialist.", full_analysis: "Checks quality, traceability and tests, then reports.", continue_project: "Reviews the state of the project and moves it forward.",
};
const STARTERS = {
  global: ["I have a new client who wants a healthcare appointment platform. Help me understand their requirements.", "Explain the difference between a BRD and an FRD with a short example.", "How do I prepare for a first client meeting?"],
  project: ["What should I do next on this project?", "Prepare questions for my next client meeting.", "Identify missing requirements.", "Convert the approved requirements into user stories.", "Create the AS-IS and TO-BE workflow.", "Prepare UAT scenarios."],
};

export function Assistant() {
  const { projectId } = useParams();
  const [params, setParams] = useSearchParams();
  const location = useLocation();
  const navigate = useNavigate();
  const client = useQueryClient();
  const toast = useToast();
  const conversationId = params.get("c");
  const [text, setText] = useState<string>((location.state as any)?.prompt ?? "");
  const [mode, setMode] = useState("auto");
  const [attached, setAttached] = useState<{ id: string; name: string }[]>([]);
  const file = useRef<HTMLInputElement>(null);
  const log = useRef<HTMLDivElement>(null);

  const modes = useQuery<Record<string, string>>({ queryKey: ["modes"], queryFn: () => get("/modes"), staleTime: Infinity });
  const threads = useQuery<any[]>({ queryKey: ["conversations", projectId], queryFn: () => get(`/conversations${projectId ? `?project_id=${projectId}` : ""}`) });
  const chat = useQuery<{ messages: Message[]; active_run: Run | null; project_id: string | null }>({
    queryKey: ["conversation", conversationId], queryFn: () => get(`/conversations/${conversationId}`), enabled: !!conversationId,
    refetchInterval: (q) => (q.state.data?.active_run ? 1500 : false),
  });
  const docs = useQuery<any[]>({ queryKey: ["source-documents", projectId], queryFn: () => get(`/projects/${projectId}/source-documents`), enabled: !!projectId && attached.length > 0, refetchInterval: 1500 });
  const active = chat.data?.active_run ?? null;
  const count = chat.data?.messages.length ?? 0;

  // When the Lead BA creates a project from a general conversation, continue inside that project.
  useEffect(() => {
    if (!projectId && chat.data?.project_id) { void client.invalidateQueries({ queryKey: ["projects"] }); navigate(`/p/${chat.data.project_id}/assistant?c=${conversationId}`, { replace: true }); }
  }, [projectId, chat.data?.project_id, conversationId, client, navigate]);
  const wasActive = useRef(false);
  useEffect(() => { if (wasActive.current && !active) void client.invalidateQueries(); wasActive.current = !!active; }, [active, client]);
  useEffect(() => { log.current?.scrollTo({ top: log.current.scrollHeight }); }, [count, active?.status, active?.tasks.length]);

  const send = useAction((content: string) => post<{ conversation_id: string }>("/messages", {
    content, project_id: projectId ?? null, conversation_id: conversationId, mode, document_ids: attached.map((a) => a.id),
  }), { onDone: (r) => { setText(""); setAttached([]); setParams({ c: r.conversation_id }); } });
  const cancel = useAction((id: string) => post(`/runs/${id}/cancel`), { done: "Stopping" });
  const upload = async (files: FileList | null) => {
    for (const f of Array.from(files ?? [])) {
      const form = new FormData();
      form.append("file", f);
      form.append("kind", mode === "meeting_analysis" ? "transcript" : "document");
      try {
        const d = await api("POST", `/projects/${projectId}/source-documents`, form);
        setAttached((a) => [...a, { id: d.id, name: d.filename }]);
        if (mode === "auto") setMode(["vtt", "srt"].includes(d.extension) ? "meeting_analysis" : "document_analysis");
      } catch (e: any) {
        if (e.details?.document_id) setAttached((a) => [...a, { id: e.details.document_id, name: f.name }]); else toast(e.message, "bad");
      }
    }
    if (file.current) file.current.value = "";
  };
  const waiting = attached.filter((a) => { const d = docs.data?.find((x) => x.id === a.id); return !d || ["queued", "processing"].includes(d.status); });
  const broken = attached.map((a) => docs.data?.find((x) => x.id === a.id)).filter((d) => d?.status === "failed");
  const submit = () => { if (text.trim() && !active && !waiting.length && !send.isPending) send.mutate(text); };

  return (
    <div className="assistant">
      <aside className="threads" aria-label="Conversations">
        <Button style={{ width: "100%", marginBottom: 10 }} onClick={() => { setParams({}); setText(""); }}><Plus size={15} />New conversation</Button>
        {threads.data?.filter((t) => projectId || !t.project_id).map((t) => <button type="button" key={t.id} className="thread" title={t.title} aria-current={t.id === conversationId} onClick={() => setParams({ c: t.id })}>{t.title}</button>)}
      </aside>
      <section className="chat" aria-label="Lead BA">
        <div className="chat-log" ref={log}>
          <SetupNotice />
          {!conversationId && (
            <div>
              <h1>Lead BA</h1>
              <p className="intro">{projectId ? "Delegate any BA task. The Lead BA plans the work, coordinates the specialists, checks their results and reports back." : "Describe a new client, or ask anything about business analysis."}</p>
              <div className="starters">{STARTERS[projectId ? "project" : "global"].map((s) => <Button key={s} onClick={() => setText(s)}>{s}</Button>)}</div>
            </div>
          )}
          {conversationId && <Await query={chat}>{(c) => <>{c.messages.map((m, i) => <Turn key={m.id} message={m} last={i === c.messages.length - 1} onPrompt={setText} />)}</>}</Await>}
          {active && <Progress run={active} onCancel={() => cancel.mutate(active.id)} />}
          {send.isPending && <Loading what="Sending" />}
        </div>
        <form className="composer" onSubmit={(e) => { e.preventDefault(); submit(); }}>
          <textarea aria-label="Message to the Lead BA" placeholder="Describe the task, paste notes, or answer a question" value={text} onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); submit(); } }} />
          {broken.map((d) => <Notice key={d.id} kind="bad">{d.filename}: {d.error}</Notice>)}
          <div className="row">
            {projectId && <><input ref={file} type="file" multiple hidden accept=".pdf,.docx,.xlsx,.txt,.csv,.md,.vtt,.srt" onChange={(e) => upload(e.target.files)} /><Button kind="quiet" aria-label="Attach documents" onClick={() => file.current?.click()}><Paperclip size={17} /></Button></>}
            {attached.map((a) => <span key={a.id} className="badge">{a.name}{waiting.some((w) => w.id === a.id) && " (reading)"} <button type="button" aria-label={`Remove ${a.name}`} style={{ border: 0, background: "none", padding: 0, cursor: "pointer" }} onClick={() => setAttached(attached.filter((x) => x.id !== a.id))}><X size={12} /></button></span>)}
            <select aria-label="Mode" value={mode} onChange={(e) => setMode(e.target.value)}>{Object.entries(modes.data ?? { auto: "Let the Lead BA decide" }).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
            <span className="small muted grow">{MODE_HELP[mode]}</span>
            <Button type="submit" kind="primary" busy={send.isPending} disabled={!text.trim() || !!active || waiting.length > 0}><SendHorizontal size={16} />Send</Button>
          </div>
        </form>
      </section>
    </div>
  );
}

function Progress({ run, onCancel }: { run: Run; onCancel: () => void }) {
  const label: Record<string, string> = { queued: "Waiting for a worker", planning: "Planning the work", running: "Specialists are working", consolidating: "Checking results and writing the reply" };
  return (
    <div className="panel" role="status">
      <header><StatusIcon value="running" /><h2 className="grow">{run.cancel_requested ? "Stopping" : label[run.status] ?? words(run.status)}</h2><Link to={`/runs/${run.id}`}>Details</Link><Button kind="quiet" disabled={run.cancel_requested} onClick={onCancel}><Square size={14} />Cancel</Button></header>
      {run.understanding && <div className="body">{run.understanding}</div>}
      {run.tasks.length > 0 && <div className="graph">{run.tasks.filter((t) => t.kind === "work").map((t) => {
        const review = run.tasks.filter((r) => r.parent_id === t.id).at(-1);
        return <div className="node" key={t.id}><StatusIcon value={t.status} /><div className="grow"><strong>{agentName(t.agent)}</strong> <span className="small muted">{t.status === "pending" && t.depends_on.length ? `waits for ${t.depends_on.join(", ")}` : review?.status === "running" ? "independent review in progress" : t.revision > 0 && t.status === "running" ? `revision ${t.revision}` : words(t.status)}</span><div className="small muted">{t.objective.slice(0, 160)}</div></div></div>;
      })}</div>}
    </div>
  );
}

function Turn({ message: m, last, onPrompt }: { message: Message; last: boolean; onPrompt: (s: string) => void }) {
  if (m.role === "user") return <div className="from-user">{m.content}</div>;
  const p = m.payload ?? {};
  const changed = [["Created", p.created], ["Updated", p.updated], ["Already recorded", p.merged]].filter(([, x]) => x?.length) as [string, any[]][];
  return (
    <article>
      <div className="speaker">Lead BA</div>
      {p.error ? <Notice kind="bad" action={last && m.run_id ? <Retry id={m.run_id} /> : undefined}>{m.content}</Notice> : <Md>{m.content}</Md>}
      <div className="stack tight" style={{ marginTop: 12 }}>
        {p.failures?.length > 0 && <Notice kind="warn" action={last && m.run_id ? <Retry id={m.run_id} /> : undefined}><strong>Not completed</strong><ul>{p.failures.map((f: any) => <li key={f.task}>{agentName(f.agent)}: {f.message}{f.missing?.length ? ` Missing: ${f.missing.join("; ")}` : ""}</li>)}</ul></Notice>}
        {changed.map(([label, items]) => <div key={label} className="row small"><strong>{label}</strong>{items.map((x) => <span key={x.id} title={x.title}><Code code={x.code} /></span>)}</div>)}
        {p.created?.length > 0 && <p className="small muted">New records are drafts until a person approves them.</p>}
        {p.modification_requests?.length > 0 && <Notice kind="warn">Changes to approved records wait for a decision: {p.modification_requests.map((x: any) => x.code).join(", ")}. Open Approvals.</Notice>}
        {p.contradictions?.length > 0 && <Notice kind="warn"><strong>Contradictions</strong><ul>{p.contradictions.map((x: string) => <li key={x}>{x}</li>)}</ul></Notice>}
        {p.assessments?.length > 0 && <Notice kind="warn"><strong>Lead BA check: not fully met</strong><ul>{p.assessments.map((x: any) => <li key={x.task}>{x.task}: {x.issue}</li>)}</ul></Notice>}
        {p.warnings?.length > 0 && <details className="small"><summary>{p.warnings.length} point{p.warnings.length === 1 ? "" : "s"} to check</summary><ul>{p.warnings.map((w: string) => <li key={w}>{w}</li>)}</ul></details>}
        {last && p.next_questions?.length > 0 && <div className="panel"><header><h2>Next questions to answer</h2></header><ul className="todo">{p.next_questions.map((q: any) => <li key={q.id}><Code code={q.code} /><div className="grow">{q.title}<div className="small muted">{q.directed_to && `For ${q.directed_to}. `}{q.why}</div></div><Button onClick={() => onPrompt(`${q.code} ${q.title}\nAnswer: `)}>Answer</Button></li>)}</ul></div>}
        {last && p.questions?.length > 0 && <div><strong className="small">The Lead BA asks</strong><ul>{p.questions.map((q: string) => <li key={q}>{q}</li>)}</ul></div>}
        {last && p.next_actions?.length > 0 && <div className="row">{p.next_actions.map((a: string) => <Button key={a} style={{ whiteSpace: "normal", textAlign: "left" }} onClick={() => onPrompt(a)}>{a}</Button>)}</div>}
        {m.run_id && <div className="small row"><Link to={`/runs/${m.run_id}`}>How this was done</Link>{p.cancelled && <Badge value="cancelled" />}</div>}
      </div>
    </article>
  );
}

function Retry({ id }: { id: string }) {
  const retry = useAction(() => post(`/runs/${id}/retry`), { done: "Trying again" });
  return <Button busy={retry.isPending} onClick={() => retry.mutate()}>Try again</Button>;
}
