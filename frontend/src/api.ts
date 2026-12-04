export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public details: Record<string, unknown> = {}) {
    super(message);
  }
}

export async function api<T = any>(method: string, path: string, body?: unknown): Promise<T> {
  const form = body instanceof FormData;
  let response: Response;
  try {
    response = await fetch("/api/v1" + path, {
      method,
      credentials: "same-origin",
      headers: { "x-bip-request": "1", ...(body !== undefined && !form ? { "content-type": "application/json" } : {}) },
      body: body === undefined ? undefined : form ? body : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "offline", "Cannot reach the server. Check that it is running.");
  }
  if (response.status === 204) return undefined as T;
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    if (response.status === 401 && !path.startsWith("/auth/")) window.dispatchEvent(new Event("bip:signed-out"));
    const e = data?.error;
    throw new ApiError(response.status, e?.code ?? "error", e?.message ?? `The server returned an error (${response.status}).`, e?.details);
  }
  return data as T;
}

export const get = <T = any>(path: string) => api<T>("GET", path);
export const post = <T = any>(path: string, body: unknown = {}) => api<T>("POST", path, body);
export const put = <T = any>(path: string, body: unknown) => api<T>("PUT", path, body);
export const patch = <T = any>(path: string, body: unknown) => api<T>("PATCH", path, body);
export const del = (path: string) => api("DELETE", path);

export type Rec = {
  id: string; type: string; code: string; title: string; description: string; status: string; version: number; origin: string;
  created_by: string; updated_by: string; created_at: string; updated_at: string; archived: boolean;
  upstream?: string[]; depends_on?: string[]; downstream?: { type: string; code: string }[]; [field: string]: any;
};
export type Project = {
  id: string; name: string; client: string; industry: string; description: string; business_problem: string; scope_summary: string;
  status: string; token_budget: number; role: string; updated_at: string;
};
export type EntityMeta = {
  label: string; plural: string; prefix: string; statuses: string[]; approvable: boolean; upstream: string[];
  schema: { properties: Record<string, any>; $defs?: Record<string, any>; required?: string[] };
};
export type Task = {
  id: string; key: string; kind: "work" | "review"; parent_id: string | null; agent: string; objective: string; depends_on: string[];
  status: string; validation_status: string; attempt: number; revision: number; summary: string; error: any; committed: any; review: any; output?: any;
  started_at: string | null; finished_at: string | null; output_schema: string;
};
export type Run = {
  id: string; project_id: string | null; conversation_id: string; objective: string; mode: string; status: string; understanding: string; error: any;
  round: number; cancel_requested: boolean; recoveries: number; created_at: string; started_at: string | null; finished_at: string | null;
  usage: { input_tokens: number; output_tokens: number; calls: number }; tasks: Task[]; messages?: any[]; calls?: any[];
};
export type Message = { id: string; role: "user" | "assistant"; content: string; run_id: string | null; payload: any; created_at: string };

export const ACTIVE = ["queued", "planning", "running", "consolidating"];
export const isActive = (status: string) => ACTIVE.includes(status);

export function words(value: string): string {
  const text = value.replace(/_/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export function when(iso: string | null | undefined): string {
  if (!iso) return "";
  const date = new Date(iso);
  const minutes = Math.round((Date.now() - date.getTime()) / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  if (minutes < 1440) return `${Math.round(minutes / 60)} h ago`;
  return date.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

export const AGENT_NAMES: Record<string, string> = {
  supervisor: "Lead BA Supervisor", requirement_discovery: "Requirement Discovery", business_process: "Business Process Analysis",
  requirements_engineering: "Requirements Engineering", user_story: "User Story", requirement_validation: "Requirement Validation",
  domain_research: "Domain Research", traceability: "Traceability", change_impact: "Change Impact", qa_coordination: "QA Coordination",
  uat: "UAT", documentation: "Documentation", engine: "Platform", retrieval: "Retrieval",
};
export const agentName = (key: string) => AGENT_NAMES[key] ?? words(key);
