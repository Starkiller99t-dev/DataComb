import type {
  Answer, Change, ChangeEvent, Dataset, DatasetDetail, Plan, RowDetail, SavedReport, Summary,
} from "./types";

const TOKEN_KEY = "tdb.token";
let token: string | null = (() => { try { return sessionStorage.getItem(TOKEN_KEY); } catch { return null; } })();

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string) { super(message); }
}

export const auth = {
  get token() { return token; },
  set(t: string | null) {
    token = t;
    try { t ? sessionStorage.setItem(TOKEN_KEY, t) : sessionStorage.removeItem(TOKEN_KEY); } catch { /* storage may be blocked */ }
  },
};

let onUnauthorized: () => void = () => {};
export const setUnauthorizedHandler = (fn: () => void) => { onUnauthorized = fn; };

async function request<T>(path: string, init: RequestInit = {}, raw = false): Promise<T> {
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  const res = await fetch(`/api${path}`, { ...init, headers });
  if (!res.ok) {
    let code = "http_error", message = res.statusText;
    try { const body = await res.json(); code = body.error?.code ?? code; message = body.error?.message ?? message; } catch { /* not json */ }
    if (res.status === 401 && token) { auth.set(null); onUnauthorized(); }
    throw new ApiError(res.status, code, message);
  }
  if (raw) return (await res.blob()) as unknown as T;
  return res.status === 204 ? (undefined as T) : ((await res.json()) as T);
}

const json = (body: unknown): RequestInit => ({ method: "POST", body: JSON.stringify(body) });

export const api = {
  register: (email: string, password: string) => request<{ access_token: string }>("/auth/register", json({ email, password })),
  login: (email: string, password: string) => request<{ access_token: string }>("/auth/login", json({ email, password })),
  me: () => request<{ id: number; email: string }>("/auth/me"),

  datasets: () => request<Dataset[]>("/datasets"),
  dataset: (id: string) => request<DatasetDetail>(`/datasets/${id}`),
  upload: (file: File) => { const fd = new FormData(); fd.append("file", file); return request<Dataset>("/datasets", { method: "POST", body: fd }); },
  remove: (id: string) => request<void>(`/datasets/${id}`, { method: "DELETE" }),
  rows: (id: string, view: "raw" | "clean", limit: number, offset: number) =>
    request<{ columns: string[]; rows: Record<string, string | number | null>[] }>(`/datasets/${id}/rows?view=${view}&limit=${limit}&offset=${offset}`),
  row: (id: string, rowId: number) => request<RowDetail>(`/datasets/${id}/rows/${rowId}`),

  changes: (id: string, q: Record<string, string | number | undefined>) => {
    const p = new URLSearchParams();
    Object.entries(q).forEach(([k, v]) => v !== undefined && v !== "" && p.set(k, String(v)));
    return request<{ total: number; items: Change[] }>(`/datasets/${id}/changes?${p}`);
  },
  decide: (id: string, body: Record<string, unknown>) =>
    request<{ updated: number; summary: Summary }>(`/datasets/${id}/changes/decide`, json(body)),
  history: (id: string, changeId: number) => request<ChangeEvent[]>(`/datasets/${id}/changes/${changeId}/history`),

  ask: (id: string, question: string, hints: Record<string, string>) => request<Answer>(`/datasets/${id}/ask`, json({ question, hints })),
  runPlan: (id: string, plan: Plan) => request<Answer>(`/datasets/${id}/query`, json({ plan })),
  saveReport: (id: string, title: string, question: string, plan: Plan) =>
    request<SavedReport>(`/datasets/${id}/reports`, json({ title, question, plan })),
  reports: (id: string) => request<SavedReport[]>(`/datasets/${id}/reports`),
  runReport: (rid: number) => request<Answer & { title?: string }>(`/reports/${rid}/run`),
  deleteReport: (rid: number) => request<void>(`/reports/${rid}`, { method: "DELETE" }),

  download: async (path: string, filename: string, init?: RequestInit) => {
    const blob = await request<Blob>(path, init, true);
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url; a.download = filename; a.click();
    URL.revokeObjectURL(url);
  },
  exportPlan: (id: string, plan: Plan) => api.download(`/datasets/${id}/query/export`, "report.csv", json({ plan })),
  exportReport: (rid: number) => api.download(`/reports/${rid}/export.csv`, "report.csv"),
  exportClean: (id: string) => api.download(`/datasets/${id}/export/clean.csv`, "clean.csv"),
  exportAudit: (id: string) => api.download(`/datasets/${id}/export/audit.csv`, "audit-trail.csv"),
};
