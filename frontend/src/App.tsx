import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity, BookOpenText, ClipboardCheck, FileText, FolderKanban, GitCompareArrows, House, LayoutDashboard, ListChecks, LogOut, Menu, MessagesSquare, Moon, Network,
  ScrollText, Settings as Cog, ShieldCheck, Sparkles, SquareStack, Sun, TestTubeDiagonal, Workflow,
} from "lucide-react";
import { type FormEvent, lazy, Suspense, useEffect, useState } from "react";
import { NavLink, Outlet, Route, Routes, useLocation, useNavigate, useParams } from "react-router-dom";
import { get, patch, post, type Project } from "./api";
import { ActivityPage, RunPage } from "./pages/Activity";
import { Approvals } from "./pages/Approvals";
import { Assistant } from "./pages/Assistant";
import { AuditLog, ProjectSettings } from "./pages/ProjectSettings";
import { Dashboard, Overview, Projects } from "./pages/Dashboard";
import { DeliverablePage, Documents } from "./pages/Documents";
import { Quality } from "./pages/Quality";
import { RecordHost, RecordsPage } from "./pages/Records";
import { SettingsPage } from "./pages/Settings";
import { Stories } from "./pages/Stories";
import { Traceability } from "./pages/Traceability";
import { Button, Empty, Field, Loading, Notice, Page } from "./ui";

const Processes = lazy(() => import("./pages/Processes"));

export type Me = { id: string; name: string; email: string; role: string; preferences: { coach?: boolean; theme?: string } };
export const useMe = () => useQuery<Me>({ queryKey: ["me"], queryFn: () => get("/auth/me"), retry: false, staleTime: 60_000 });
export const useProject = () => {
  const { projectId } = useParams();
  return useQuery<Project>({ queryKey: ["project", projectId], queryFn: () => get(`/projects/${projectId}`), enabled: !!projectId });
};

export function App() {
  const me = useMe();
  const client = useQueryClient();
  useEffect(() => {
    const out = () => { client.clear(); void client.invalidateQueries({ queryKey: ["me"] }); };
    window.addEventListener("bip:signed-out", out);
    return () => window.removeEventListener("bip:signed-out", out);
  }, [client]);
  const theme = me.data?.preferences.theme;
  useEffect(() => {
    const dark = theme ? theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
    document.documentElement.dataset.theme = dark ? "dark" : "light";
  }, [theme]);

  if (me.isPending) return <Loading />;
  if (!me.data) return <SignIn onDone={() => client.resetQueries()} />;
  return (
    <Routes>
      <Route element={<Shell me={me.data} />}>
        <Route index element={<Dashboard />} />
        <Route path="projects" element={<Projects />} />
        <Route path="assistant" element={<Assistant key="global" />} />
        <Route path="activity" element={<ActivityPage />} />
        <Route path="runs/:runId" element={<RunPage />} />
        <Route path="settings/:section?" element={<SettingsPage me={me.data} />} />
        <Route path="p/:projectId" element={<ProjectGate />}>
          <Route index element={<Overview />} />
          <Route path="assistant" element={<Assistant />} />
          <Route path="requirements" element={<RecordsPage title="Requirements" intro="The single source of truth for what the solution must do." types={["requirement", "business_rule", "objective"]} />} />
          <Route path="stories" element={<Stories />} />
          <Route path="processes" element={<Suspense fallback={<Loading />}><Processes /></Suspense>} />
          <Route path="documents" element={<Documents />} />
          <Route path="documents/:docId" element={<DeliverablePage />} />
          <Route path="traceability" element={<Traceability />} />
          <Route path="quality" element={<Quality />} />
          <Route path="changes" element={<RecordsPage title="Change requests" intro="Every change is analysed against linked records before anyone decides on scope." types={["change_request"]} />} />
          <Route path="qa" element={<RecordsPage title="QA and UAT" intro="Test cases, defects and the client's business scenarios." types={["test_case", "uat_scenario", "defect", "dev_task"]} />} />
          <Route path="knowledge" element={<RecordsPage title="Project knowledge" intro="Questions, people, decisions and context that agents use as memory." types={["open_question", "stakeholder", "decision", "assumption", "constraint", "meeting", "research_note"]} />} />
          <Route path="approvals" element={<Approvals />} />
          <Route path="activity" element={<ActivityPage />} />
          <Route path="audit" element={<AuditLog />} />
          <Route path="settings" element={<ProjectSettings />} />
        </Route>
        <Route path="*" element={<Page title="Page not found"><Empty title="There is nothing at this address">Choose a page from the menu.</Empty></Page>} />
      </Route>
    </Routes>
  );
}

function ProjectGate() {
  const project = useProject();
  if (project.error) return <Page title="Project not available"><Notice kind="bad">{project.error.message}</Notice></Page>;
  return project.data ? <RecordHost key={project.data.id}><Outlet /></RecordHost> : <Loading />;
}

const PROJECT_LINKS = [
  ["", "Overview", LayoutDashboard], ["assistant", "Lead BA", Sparkles], ["requirements", "Requirements", ListChecks], ["stories", "User stories", SquareStack],
  ["processes", "Processes", Workflow], ["documents", "Documents", FileText], ["traceability", "Traceability", Network], ["quality", "Quality", ClipboardCheck],
  ["changes", "Changes", GitCompareArrows], ["qa", "QA and UAT", TestTubeDiagonal], ["knowledge", "Knowledge", BookOpenText], ["approvals", "Approvals", ShieldCheck],
  ["activity", "Agent activity", Activity], ["audit", "Audit history", ScrollText], ["settings", "Project settings", Cog],
] as const;

function Shell({ me }: { me: Me }) {
  const location = useLocation();
  const navigate = useNavigate();
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const projectId = location.pathname.match(/^\/p\/([^/]+)/)?.[1];
  const projects = useQuery<Project[]>({ queryKey: ["projects"], queryFn: () => get("/projects") });
  const pending = useQuery<any[]>({ queryKey: ["approvals", projectId, "pending"], queryFn: () => get(`/projects/${projectId}/approvals?status=pending`), enabled: !!projectId });
  useEffect(() => setOpen(false), [location.pathname]);
  const dark = document.documentElement.dataset.theme === "dark";
  const item = (to: string, label: string, Icon: typeof Activity, end = false, count = 0) => (
    <NavLink key={to} to={to} end={end} className={({ isActive }) => `link${isActive ? " active" : ""}`}><Icon size={17} aria-hidden />{label}{count > 0 && <span className="count" aria-label={`${count} pending`}>{count}</span>}</NavLink>
  );
  return (
    <div className="shell">
      <nav className={open ? "nav open" : "nav"} aria-label="Main">
        <div><button type="button" className="menu-button" aria-expanded={open} aria-label="Menu" onClick={() => setOpen(!open)}><Menu size={20} /></button><NavLink className="brand" to="/">BA Intelligence</NavLink></div>
        {item("/", "Dashboard", House, true)}
        {item("/projects", "Projects", FolderKanban)}
        {!projectId && item("/assistant", "Lead BA", MessagesSquare)}
        {!projectId && item("/activity", "Agent activity", Activity)}
        <hr />
        <select aria-label="Project" value={projectId ?? ""} onChange={(e) => navigate(e.target.value ? `/p/${e.target.value}` : "/")}>
          <option value="">Choose a project</option>
          {projects.data?.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </select>
        {projectId && PROJECT_LINKS.map(([path, label, Icon]) => item(`/p/${projectId}${path && "/" + path}`, label, Icon, !path, path === "approvals" ? pending.data?.length ?? 0 : 0))}
        <div className="nav-foot">
          <hr />
          {item("/settings", "Settings", Cog)}
          <div className="row">
            <span className="small grow" style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{me.name}</span>
            <button type="button" aria-label={dark ? "Use light theme" : "Use dark theme"} onClick={async () => { await patch("/auth/preferences", { theme: dark ? "light" : "dark" }); void client.invalidateQueries({ queryKey: ["me"] }); }}>{dark ? <Sun size={16} /> : <Moon size={16} />}</button>
            <button type="button" aria-label="Sign out" onClick={async () => { await post("/auth/logout"); client.clear(); navigate("/"); void client.resetQueries(); }}><LogOut size={16} /></button>
          </div>
        </div>
      </nav>
      <main><Outlet /></main>
    </div>
  );
}

export function SignIn({ onDone }: { onDone: () => void }) {
  const status = useQuery<{ needs_setup: boolean }>({ queryKey: ["auth-status"], queryFn: () => get("/auth/status") });
  const [form, setForm] = useState({ name: "", email: "", password: "" });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const setup = status.data?.needs_setup;
  if (status.error) return <div className="auth"><Notice kind="bad" action={<Button onClick={() => status.refetch()}>Try again</Button>}>{status.error.message}</Notice></div>;
  if (!status.data) return <Loading />;
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true); setError("");
    try {
      await post(setup ? "/auth/setup" : "/auth/login", setup ? form : { email: form.email, password: form.password });
      onDone();
    } catch (x) { setError((x as Error).message); } finally { setBusy(false); }
  };
  const input = (key: keyof typeof form, type: string, auto: string) => <input type={type} required autoComplete={auto} value={form[key]} onChange={(e) => setForm({ ...form, [key]: e.target.value })} />;
  return (
    <div className="auth">
      <form onSubmit={submit} className="stack">
        <div><h1>{setup ? "Set up your workspace" : "Sign in"}</h1><p className="intro">{setup ? "Create the administrator account. This page closes after that." : "BA Intelligence Platform"}</p></div>
        {error && <Notice kind="bad">{error}</Notice>}
        {setup && <Field label="Your name">{input("name", "text", "name")}</Field>}
        <Field label="Email">{input("email", "email", "username")}</Field>
        <Field label="Password" hint={setup ? "At least 12 characters" : undefined}>{input("password", "password", setup ? "new-password" : "current-password")}</Field>
        <Button type="submit" kind="primary" busy={busy}>{setup ? "Create account" : "Sign in"}</Button>
      </form>
    </div>
  );
}

