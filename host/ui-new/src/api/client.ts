const API_BASE = "";

function getAdminToken(): string {
  return localStorage.getItem("admin_token") || "";
}

async function apiGet(path: string) {
  const r = await fetch(API_BASE + path, {
    headers: { "X-Admin-Token": getAdminToken() },
  });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || "HTTP " + r.status);
  return r.json();
}

async function apiPost(path: string, body: unknown) {
  const r = await fetch(API_BASE + path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Admin-Token": getAdminToken() },
    body: JSON.stringify(body),
  });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || "HTTP " + r.status);
  return r.json();
}

async function apiPut(path: string, body: unknown) {
  const r = await fetch(API_BASE + path, {
    method: "PUT",
    headers: { "Content-Type": "application/json", "X-Admin-Token": getAdminToken() },
    body: JSON.stringify(body),
  });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || "HTTP " + r.status);
  return r.json();
}

async function apiDelete(path: string) {
  const r = await fetch(API_BASE + path, {
    method: "DELETE",
    headers: { "X-Admin-Token": getAdminToken() },
  });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || "HTTP " + r.status);
  return r.json();
}

export interface Agent {
  name: string;
  description?: string;
  url: string;
  status: string;
  type?: string;
  version?: string;
  skills?: Array<{ id?: string; name?: string; description?: string; tags?: string[]; examples?: string[] }>;
  error_message?: string | null;
}

export interface TaskItem {
  local_task_id: string;
  display_id: string;
  agent_name: string;
  state: string;
  context_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface TasksPage {
  items: TaskItem[];
  total: number;
  page: number;
  size: number;
}

export interface ContextItem {
  context_id: string;
  agent_name: string;
  task_count: number;
  latest_at: string;
  latest_state: string;
}

export interface ContextMessage {
  id: number;
  task_id: string;
  role: string;
  content: string;
  timestamp: string;
}

export interface TraceEvent {
  time: string;
  type: string;
  paren: string;
  content: string;
  detail: string;
}

export const client = {
  getAgents: (): Promise<Agent[]> => apiGet("/api/agents"),
  getAgent: (name: string): Promise<Agent> => apiGet("/api/agents/" + encodeURIComponent(name)),
  deleteAgent: (name: string): Promise<{ ok: boolean }> => apiDelete("/api/agents/" + encodeURIComponent(name)),
  addAgent: (url: string): Promise<{ ok: boolean }> => apiPost("/api/agents", { url }),
  updateAgentCard: (name: string, agent_card_json: string): Promise<{ ok: boolean }> =>
    apiPut("/api/agents/" + encodeURIComponent(name) + "/card", { agent_card_json }),

  getTasks: (params?: { search?: string; page?: number; size?: number; agent_name?: string; state?: string }): Promise<TasksPage> => {
    const qs = new URLSearchParams();
    if (params?.search) qs.set("search", params.search);
    if (params?.page) qs.set("page", String(params.page));
    if (params?.size) qs.set("size", String(params.size));
    if (params?.agent_name) qs.set("agent_name", params.agent_name);
    if (params?.state) qs.set("state", params.state);
    return apiGet("/api/tasks?" + qs.toString());
  },

  getContexts: (agent_name?: string): Promise<ContextItem[]> => {
    const qs = new URLSearchParams();
    if (agent_name) qs.set("agent_name", agent_name);
    return apiGet("/api/contexts?" + qs.toString());
  },

  getContextTrace: (context_id: string): Promise<{ context_id: string; trace: string }> =>
    apiGet("/api/traces/" + encodeURIComponent(context_id)),

  getContextMessages: (context_id: string): Promise<ContextMessage[]> =>
    apiGet("/api/contexts/" + encodeURIComponent(context_id) + "/messages"),

  chat: (agent_name: string, message: string, context_id?: string | null): Promise<Response> =>
    fetch(API_BASE + "/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ agent_name, message, context_id: context_id || null }),
    }),
};
