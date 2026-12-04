import { useMutation, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, CircleDashed, Info, LoaderCircle, X, XCircle } from "lucide-react";
import { createContext, type ReactNode, useCallback, useContext, useEffect, useId, useRef, useState } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { words } from "./api";

// ---------------------------------------------------------------- status

const GOOD = ["approved", "answered", "confirmed", "resolved", "closed", "implemented", "passed", "pass", "succeeded", "completed", "ready", "done", "held", "verified", "ok", "accepted"];
const BAD = ["failed", "fail", "rejected", "invalid", "critical", "error"];
const WARN = ["in_review", "pending", "blocked", "needs_information", "passed_with_issues", "completed_with_issues", "unreviewed", "high", "must", "unverified", "processing"];
const LIVE = ["running", "planning", "consolidating", "queued", "in_progress"];

export const tone = (value: string) => (GOOD.includes(value) ? "good" : BAD.includes(value) ? "bad" : LIVE.includes(value) ? "live" : WARN.includes(value) ? "warn" : "plain");

export function Badge({ value, label }: { value: string; label?: string }) {
  return <span className={`badge ${tone(value)}`}>{label ?? words(value)}</span>;
}

export function StatusIcon({ value }: { value: string }) {
  const t = tone(value);
  const Icon = t === "good" ? CheckCircle2 : t === "bad" ? XCircle : t === "live" ? LoaderCircle : t === "warn" ? AlertTriangle : CircleDashed;
  return <Icon size={16} className={`status-icon ${t}${value === "running" ? " spin" : ""}`} aria-hidden />;
}

// ---------------------------------------------------------------- basics

export function Button({ kind = "default", busy, children, ...rest }: React.ButtonHTMLAttributes<HTMLButtonElement> & { kind?: "default" | "primary" | "quiet" | "danger"; busy?: boolean }) {
  return (
    <button type="button" {...rest} className={`btn ${kind} ${rest.className ?? ""}`} disabled={rest.disabled || busy} aria-busy={busy || undefined}>
      {busy && <LoaderCircle size={14} className="spin" aria-hidden />}
      {children}
    </button>
  );
}

export function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <label className="field">
      <span className="field-label">{label}</span>
      {children}
      {hint && <span className="hint">{hint}</span>}
    </label>
  );
}

export function Notice({ kind = "info", children, action }: { kind?: "info" | "warn" | "bad" | "good"; children: ReactNode; action?: ReactNode }) {
  const Icon = kind === "bad" ? XCircle : kind === "warn" ? AlertTriangle : kind === "good" ? CheckCircle2 : Info;
  return (
    <div className={`notice ${kind}`} role={kind === "bad" ? "alert" : undefined}>
      <Icon size={17} aria-hidden />
      <div className="grow">{children}</div>
      {action}
    </div>
  );
}

export function Empty({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="empty">
      <h3>{title}</h3>
      {children && <p>{children}</p>}
      {action}
    </div>
  );
}

export function Loading({ what = "Loading" }: { what?: string }) {
  return <p className="loading" role="status"><LoaderCircle size={16} className="spin" aria-hidden /> {what}</p>;
}

/** Loading and error states for a query, so every screen handles both. */
export function Await<T>({ query, children }: { query: { data?: T; error: Error | null; isPending: boolean; refetch: () => unknown }; children: (data: T) => ReactNode }) {
  if (query.data !== undefined) return <>{children(query.data)}</>;
  if (query.error) return <Notice kind="bad" action={<Button onClick={() => query.refetch()}>Try again</Button>}>{query.error.message}</Notice>;
  return <Loading />;
}

export function Page({ title, intro, actions, children }: { title: string; intro?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  useEffect(() => { document.title = `${title} | BA Intelligence Platform`; }, [title]);
  return (
    <div className="page">
      <header className="page-head">
        <div className="grow"><h1>{title}</h1>{intro && <p className="intro">{intro}</p>}</div>
        {actions && <div className="actions">{actions}</div>}
      </header>
      {children}
    </div>
  );
}

export function Tabs({ tabs, value, onChange, label }: { tabs: { key: string; label: string; count?: number }[]; value: string; onChange: (key: string) => void; label: string }) {
  return (
    <div className="tabs" role="tablist" aria-label={label}>
      {tabs.map((t) => (
        <button key={t.key} type="button" role="tab" aria-selected={t.key === value} onClick={() => onChange(t.key)}>
          {t.label}{t.count !== undefined && <span className="count">{t.count}</span>}
        </button>
      ))}
    </div>
  );
}

export function Meter({ label, value, total }: { label: string; value: number; total: number }) {
  const share = total ? Math.round((value / total) * 100) : 0;
  return (
    <div className="meter">
      <div className="meter-text"><span>{label}</span><span className="num">{total ? `${value} of ${total}` : "None yet"}</span></div>
      <div className="meter-track" role="meter" aria-label={label} aria-valuenow={share} aria-valuemin={0} aria-valuemax={100}><div style={{ width: `${share}%` }} /></div>
    </div>
  );
}

export function Md({ children }: { children: string }) {
  return (
    <div className="md">
      <Markdown remarkPlugins={[remarkGfm]} components={{
        a: ({ href, children: c }) => <a href={href} target="_blank" rel="noopener noreferrer nofollow">{c}</a>,
        img: ({ alt }) => <span>[image: {alt}]</span>, // remote images could leak data through their URL
        table: ({ children: c }) => <div className="table-wrap"><table>{c}</table></div>,
      }}>{children}</Markdown>
    </div>
  );
}

// ---------------------------------------------------------------- dialogs

function useDialog(onClose: () => void) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const node = ref.current;
    if (node && !node.open) node.showModal();
  }, []);
  return {
    ref,
    onCancel: (e: React.SyntheticEvent) => { e.preventDefault(); onClose(); },
    onMouseDown: (e: React.MouseEvent) => { if (e.target === ref.current) onClose(); },
  };
}

export function Modal({ title, onClose, children, wide, side }: { title: ReactNode; onClose: () => void; children: ReactNode; wide?: boolean; side?: boolean }) {
  const id = useId();
  const dialog = useDialog(onClose);
  return (
    <dialog {...dialog} className={side ? "drawer" : wide ? "modal wide" : "modal"} aria-labelledby={id}>
      <div className="dialog-inner">
        <header className="dialog-head"><h2 id={id}>{title}</h2><Button kind="quiet" onClick={onClose} aria-label="Close"><X size={18} /></Button></header>
        {children}
      </div>
    </dialog>
  );
}

// ---------------------------------------------------------------- toasts and mutations

type Toast = { id: number; text: string; kind: "good" | "bad" };
const ToastContext = createContext<(text: string, kind?: Toast["kind"]) => void>(() => {});
export const useToast = () => useContext(ToastContext);

export function ToastHost({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([]);
  const counter = useRef(0);
  const show = useCallback((text: string, kind: Toast["kind"] = "good") => {
    const id = ++counter.current;
    setItems((x) => [...x.slice(-3), { id, text, kind }]);
    setTimeout(() => setItems((x) => x.filter((t) => t.id !== id)), kind === "bad" ? 9000 : 4000);
  }, []);
  return (
    <ToastContext.Provider value={show}>
      {children}
      <div className="toasts" role="status" aria-live="polite">
        {items.map((t) => <div key={t.id} className={`toast ${t.kind}`}><StatusIcon value={t.kind === "good" ? "ok" : "error"} />{t.text}</div>)}
      </div>
    </ToastContext.Provider>
  );
}

/** Runs a change, refreshes everything on screen, and reports the server's own message on failure. */
export function useAction<V = void, R = unknown>(fn: (value: V) => Promise<R>, options: { done?: string | ((r: R) => string); onDone?: (r: R) => void } = {}) {
  const client = useQueryClient();
  const toast = useToast();
  return useMutation<R, Error, V>({
    mutationFn: fn,
    onSuccess: (r) => {
      void client.invalidateQueries();
      const text = typeof options.done === "function" ? options.done(r) : options.done;
      if (text) toast(text);
      options.onDone?.(r);
    },
    onError: (e) => toast(e.message, "bad"),
  });
}
