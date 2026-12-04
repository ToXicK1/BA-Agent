import { useQuery } from "@tanstack/react-query";
import { Plus, Sparkles } from "lucide-react";
import { type FormEvent, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { get, post, type Project, when, words } from "../api";
import { useProject } from "../App";
import { Await, Badge, Button, Empty, Field, Meter, Modal, Notice, Page, StatusIcon, useAction } from "../ui";

export function SetupNotice() {
  const state = useQuery<{ llm_ready: boolean }>({ queryKey: ["setup-state"], queryFn: () => get("/setup-state") });
  if (!state.data || state.data.llm_ready) return null;
  return (
    <Notice kind="warn" action={<Link className="btn" to="/settings/providers">Connect a model</Link>}>
      No AI model is connected yet, so agents cannot work. Records, quality checks, traceability and exports already do.
    </Notice>
  );
}

export function Dashboard() {
  const query = useQuery<any>({ queryKey: ["dashboard"], queryFn: () => get("/dashboard"), refetchInterval: 15_000 });
  return (
    <Page title="Dashboard" intro="Every figure comes from project records."
      actions={<><Link className="btn" to="/projects?new=1"><Plus size={16} />New project</Link><Link className="btn primary" to="/assistant"><Sparkles size={16} />Ask the Lead BA</Link></>}>
      <SetupNotice />
      <Await query={query}>{(d) => {
        if (!d.projects.length) {
          return (
            <div className="panel">
              <Empty title="Start with a client" action={<Link className="btn primary" to="/assistant">Describe a new client</Link>}>
                Tell the Lead BA about the client in your own words. It creates the project and prepares your first discovery questions.
              </Empty>
            </div>
          );
        }
        const sum = (f: (p: any) => number) => d.projects.reduce((a: number, p: any) => a + f(p), 0);
        return (
          <>
            <div className="figures">
              <div><b>{d.projects.length}</b><span>Active projects</span></div>
              <div><b>{sum((p) => p.open_questions)}</b><span>Pending clarifications</span></div>
              <div><b>{sum((p) => p.requirements_awaiting)}</b><span>Requirements awaiting approval</span></div>
              <div><b>{sum((p) => p.open_changes)}</b><span>Open change requests</span></div>
              <div><b>{sum((p) => p.coverage.stories_with_criteria.total - p.coverage.stories_with_criteria.covered)}</b><span>Stories without acceptance criteria</span></div>
            </div>
            <div className="stack">
              <div className="panel table-wrap">
                <table>
                  <thead><tr><th>Project</th><th>Next action</th><th>Requirements</th><th>Stories</th><th>Quality</th><th>QA coverage</th><th>UAT passed</th></tr></thead>
                  <tbody>
                    {d.projects.map((p: any) => (
                      <tr key={p.project.id}>
                        <td><Link className="title" to={`/p/${p.project.id}`}>{p.project.name}</Link><div className="desc">{p.project.client}</div>{p.active_runs > 0 && <Badge value="running" label="Agents working" />}</td>
                        <td><Link to={`/p/${p.project.id}/${p.next_action.page}`}>{p.next_action.title}</Link></td>
                        <td className="num">{p.requirements_approved} of {p.requirements} approved</td>
                        <td className="num">{p.stories_total}{p.stories.approved ? `, ${p.stories.approved} approved` : ""}</td>
                        <td className="num">{p.quality === null ? "No data" : `${p.quality} of 100`}</td>
                        <td className="num">{p.coverage.requirements_with_tests.covered} of {p.coverage.requirements_with_tests.total}</td>
                        <td className="num">{p.uat.counts.pass} of {p.uat.total}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <section className="panel">
                <header><h2>Recent agent activity</h2></header>
                {d.activity.length ? (
                  <ul className="todo">
                    {d.activity.map((a: any) => (
                      <li key={a.id}>
                        <StatusIcon value={a.status} />
                        <div className="grow"><Link to={`/runs/${a.run_id}`}>{a.agent}{a.kind === "review" ? " (review)" : ""}</Link><div className="small muted">{a.objective.slice(0, 140)}</div></div>
                        <span className="small muted">{when(a.at)}</span>
                      </li>
                    ))}
                  </ul>
                ) : <Empty title="No agent has worked yet" />}
              </section>
            </div>
          </>
        );
      }}</Await>
    </Page>
  );
}

export function Projects() {
  const query = useQuery<Project[]>({ queryKey: ["projects"], queryFn: () => get("/projects") });
  const [creating, setCreating] = useState(new URLSearchParams(location.search).has("new"));
  return (
    <Page title="Projects" intro="Each project has its own records, documents, conversations and history."
      actions={<Button kind="primary" onClick={() => setCreating(true)}><Plus size={16} />New project</Button>}>
      <Await query={query}>{(items) => items.length ? (
        <div className="panel table-wrap">
          <table>
            <thead><tr><th>Project</th><th>Client</th><th>Industry</th><th>Status</th><th>Your role</th><th>Last activity</th></tr></thead>
            <tbody>
              {items.map((p) => (
                <tr key={p.id}><td><Link className="title" to={`/p/${p.id}`}>{p.name}</Link></td><td>{p.client}</td><td>{p.industry}</td><td><Badge value={p.status} /></td><td>{words(p.role)}</td><td>{when(p.updated_at)}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="panel"><Empty title="No projects yet" action={<Button kind="primary" onClick={() => setCreating(true)}>Create a project</Button>}>Create one here, or describe your client to the Lead BA.</Empty></div>
      )}</Await>
      {creating && <NewProject onClose={() => setCreating(false)} />}
    </Page>
  );
}

function NewProject({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate();
  const [v, setV] = useState({ name: "", client: "", industry: "", description: "" });
  const create = useAction(() => post<Project>("/projects", v), { done: "Project created", onDone: (p) => navigate(`/p/${p.id}`) });
  return (
    <Modal title="New project" onClose={onClose}>
      <form className="stack" onSubmit={(e: FormEvent) => { e.preventDefault(); create.mutate(); }}>
        <Field label="Project name"><input required minLength={2} autoFocus value={v.name} onChange={(e) => setV({ ...v, name: e.target.value })} /></Field>
        <div className="grid-2">
          <Field label="Client"><input value={v.client} onChange={(e) => setV({ ...v, client: e.target.value })} /></Field>
          <Field label="Industry"><input value={v.industry} onChange={(e) => setV({ ...v, industry: e.target.value })} /></Field>
        </div>
        <Field label="What do you know so far?"><textarea value={v.description} onChange={(e) => setV({ ...v, description: e.target.value })} /></Field>
        <div className="dialog-foot"><Button onClick={onClose}>Cancel</Button><Button type="submit" kind="primary" busy={create.isPending}>Create project</Button></div>
      </form>
    </Modal>
  );
}

export function Overview() {
  const { projectId } = useParams();
  const project = useProject().data!;
  const query = useQuery<any>({ queryKey: ["overview", projectId], queryFn: () => get(`/projects/${projectId}/overview`) });
  const to = (path: string) => `/p/${projectId}/${path}`;
  return (
    <Page title={project.name} intro={[project.client, project.industry].filter(Boolean).join(", ") || undefined}
      actions={<Link className="btn primary" to={to("assistant")}><Sparkles size={16} />Ask the Lead BA</Link>}>
      <SetupNotice />
      <Await query={query}>{(o) => {
        const c = o.counts;
        const open = (k: string, ...s: string[]) => s.reduce((a, x) => a + (c[k].by_status[x] ?? 0), 0);
        return (
          <>
            <div className="figures">
              <Link to={to("requirements")}><b>{c.requirement.total}</b><span>Requirements, {open("requirement", "approved")} approved</span></Link>
              <Link to={to("knowledge")}><b>{open("open_question", "open")}</b><span>Open questions</span></Link>
              <Link to={to("stories")}><b>{c.user_story.total}</b><span>User stories</span></Link>
              <Link to={to("changes")}><b>{open("change_request", "submitted", "in_review")}</b><span>Open changes</span></Link>
              <Link to={to("quality")}><b>{o.quality.average ?? "None"}</b><span>{o.quality.average === null ? "Quality score yet" : "Average quality of 100"}</span></Link>
              <Link to={to("approvals")}><b>{o.pending_approvals}</b><span>Pending approvals</span></Link>
            </div>
            <div className="columns">
              <section className="panel">
                <header><h2>What to do next</h2></header>
                <ol className="todo">
                  {o.next_actions.map((a: any, i: number) => (
                    <li key={a.title}>
                      <span className="n">{i + 1}</span>
                      <div className="grow"><strong>{a.title}</strong><div className="small muted">{a.why} {a.codes.join(", ")}</div></div>
                      {a.prompt ? <Link className="btn" to={to("assistant")} state={{ prompt: a.prompt }}>Delegate</Link> : <Link className="btn" to={to(a.page)}>Open</Link>}
                    </li>
                  ))}
                </ol>
              </section>
              <div className="stack">
                <section className="panel">
                  <header><h2>Coverage</h2></header>
                  <div className="body">
                    {([["Requirements with stories", "requirements_with_stories"], ["Stories with criteria", "stories_with_criteria"], ["Requirements with tests", "requirements_with_tests"], ["Requirements with UAT", "requirements_with_uat"]] as const)
                      .map(([label, key]) => <Meter key={key} label={label} value={o.coverage[key].covered} total={o.coverage[key].total} />)}
                    <Link to={to("traceability")}>{o.gaps} traceability gaps</Link>
                  </div>
                </section>
                <section className="panel">
                  <header><h2>UAT</h2></header>
                  <div className="body legend">{["pass", "fail", "blocked", "not_run"].map((k) => <span key={k}><StatusIcon value={k} />{words(k)} {o.uat.counts[k]}</span>)}</div>
                </section>
                <section className="panel">
                  <header><h2>Baseline</h2></header>
                  <div className="body">
                    {o.baseline ? (
                      <><strong>{o.baseline.number}. {o.baseline.name}</strong><p className="small muted">{o.baseline.size} requirements. Since then: {o.baseline.changed.length} changed, {o.baseline.added.length} added, {o.baseline.removed.length} removed.</p></>
                    ) : <p className="muted">No baseline yet. Approve requirements, then baseline them under Approvals.</p>}
                  </div>
                </section>
                <section className="panel">
                  <header><h2>Business problem</h2></header>
                  <div className="body">{project.business_problem || <span className="muted">Not recorded. The Lead BA fills this during discovery, or add it in Project settings.</span>}</div>
                </section>
              </div>
            </div>
          </>
        );
      }}</Await>
    </Page>
  );
}
