// The backend's JSON API. Every write carries the X-Kweights header (CSRF protection).
import type {
  AppConfig, Connection, ImportRequest, Job, ModelCard, ModelDetail, ModelList, ModelSummary, PrefixInfo,
  Project, Pvc, User,
} from "./types";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function request<T>(method: string, url: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (method !== "GET") headers["X-Kweights"] = "1";
  if (body !== undefined) headers["Content-Type"] = "application/json";
  let response: Response;
  try {
    response = await fetch(url, {
      method, headers, credentials: "same-origin",
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "kweights cannot be reached. Check your network and try again.");
  }
  if (response.status === 401 && url !== "/api/me") {
    // The session ended: reload, so the server can send the browser to the sign-in page.
    window.location.reload();
  }
  if (response.status === 204) return undefined as T;
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail;
    const message = typeof detail === "string" ? detail
      : Array.isArray(detail) ? detail.map((d: { msg?: string }) => d.msg).join("; ")
      : `Request failed (HTTP ${response.status}).`;
    throw new ApiError(response.status, message);
  }
  return data as T;
}

const enc = encodeURIComponent;
const conn = (ns: string, name: string) => `/api/connections/${enc(ns)}/${enc(name)}`;

export const api = {
  me: () => request<User>("GET", "/api/me"),
  config: () => request<AppConfig>("GET", "/api/config"),
  projects: () => request<Project[]>("GET", "/api/projects"),
  connections: (ns: string) => request<Connection[]>("GET", `/api/projects/${enc(ns)}/connections`),
  pvcs: (ns: string) => request<Pvc[]>("GET", `/api/projects/${enc(ns)}/pvcs`),

  inspect: (model: string, token: string | null, namespace?: string, connection?: string) =>
    request<ModelCard>("POST", "/api/hf/inspect", { model, token, namespace, connection }),
  prefix: (ns: string, name: string, path: string) =>
    request<PrefixInfo>("GET", `${conn(ns, name)}/prefix?path=${enc(path)}`),

  models: (ns: string, name: string) => request<ModelList>("GET", `${conn(ns, name)}/models`),
  model: (ns: string, name: string, prefix: string) =>
    request<ModelDetail>("GET", `${conn(ns, name)}/model?prefix=${enc(prefix)}`),
  recheck: (ns: string, name: string, prefix: string) =>
    request<ModelSummary>("POST", `${conn(ns, name)}/model/check?prefix=${enc(prefix)}`),
  deleteModel: (ns: string, name: string, prefix: string) =>
    request<{ deleted: number }>("DELETE", `${conn(ns, name)}/model?prefix=${enc(prefix)}`),

  jobs: () => request<Job[]>("GET", "/api/jobs"),
  createJob: (body: ImportRequest) => request<Job>("POST", "/api/jobs", body),
  cancelJob: (id: string) => request<Job>("POST", `/api/jobs/${enc(id)}/cancel`),
  resumeJob: (id: string, token: string | null) => request<Job>("POST", `/api/jobs/${enc(id)}/resume`, { token }),
  removeJob: (id: string) => request<void>("DELETE", `/api/jobs/${enc(id)}`),
};
