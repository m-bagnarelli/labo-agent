import type {
  AdminClient,
  ConversationDetailOut,
  ConversationOut,
  ConversationStateOut,
  MediaOut,
  MessageOut,
  NomenRow,
  ReportOut,
  ResolveOut,
  SedeOut,
  SessionOut,
} from "./types";
import { ApiError } from "./types";

async function parseDetail(response: Response): Promise<{ message: string; data: ApiError["data"] }> {
  try {
    const body: unknown = await response.json();
    if (body && typeof body === "object" && "detail" in body) {
      const detail = (body as { detail: unknown }).detail;
      if (typeof detail === "string") return { message: detail, data: null };
      if (detail && typeof detail === "object" && !Array.isArray(detail)) {
        const data = detail as NonNullable<ApiError["data"]>;
        const message = typeof data.message === "string" ? data.message : String(data.code ?? "error");
        return { message, data };
      }
    }
  } catch {
    // fall through
  }
  return { message: response.statusText || "error", data: null };
}

export function isAbortError(err: unknown): boolean {
  return (err instanceof DOMException || err instanceof Error) && err.name === "AbortError";
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    credentials: "same-origin",
    ...init,
    headers: {
      ...(typeof init?.body === "string" ? { "Content-Type": "application/json" } : {}),
      ...init?.headers,
    },
  });
  if (!response.ok) {
    const { message, data } = await parseDetail(response);
    throw new ApiError(response.status, message, data);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

/** `must_change_password`: the account has a temporary password to replace first (ADR 0085). */
export async function login(username: string, password: string): Promise<{ must_change_password: boolean }> {
  return request<{ ok: boolean; must_change_password: boolean }>("/admin/login", {
    method: "POST",
    body: JSON.stringify({ username, password }),
  });
}

export async function logout(): Promise<void> {
  try {
    await request<{ ok: boolean }>("/admin/logout", { method: "POST" });
  } catch {
    // Cookie already gone or login never configured — still leave the UI.
  }
}

/** The browser tab: «LabDemo - Portal del laboratorio», or just the portal when the lab is unknown. */
export function setPortalTitle(name: string | null | undefined): void {
  document.title = name ? `${name} - Portal del laboratorio` : "Portal del laboratorio";
}

/** The lab this panel host belongs to, before login (ADR 0084); null when the host names none. */
export async function getPortal(): Promise<{ name: string | null; logo?: string | null }> {
  return request<{ name: string | null; logo?: string | null }>("/admin/portal");
}

export async function probeSession(): Promise<SessionOut> {
  return request<SessionOut>("/admin/session");
}

export function createClient(): AdminClient {
  return {
    getSession() {
      return request<SessionOut>("/admin/session");
    },
    listSedes() {
      return request<SedeOut[]>("/admin/sedes");
    },
    listConversations(params) {
      const query = new URLSearchParams();
      if (params?.group) query.set("group", params.group);
      query.set("limit", String(params?.limit ?? 50));
      query.set("offset", String(params?.offset ?? 0));
      return request<ConversationOut[]>(`/admin/conversations?${query}`, {
        signal: params?.signal,
      });
    },
    getConversation(id, signal) {
      return request<ConversationDetailOut>(`/admin/conversations/${id}`, { signal });
    },
    getMessages(id, signal) {
      return request<MessageOut[]>(`/admin/conversations/${id}/messages`, { signal });
    },
    getMedia(messageId, signal) {
      return request<MediaOut>(`/admin/media/${messageId}`, { signal });
    },
    takeControl(id, expectedHolder) {
      return request<ConversationStateOut>(`/admin/conversations/${id}/take-control`, {
        method: "POST",
        body: JSON.stringify({ expected_holder: expectedHolder ?? null }),
      });
    },
    returnControl(id) {
      return request<ConversationStateOut>(`/admin/conversations/${id}/return-control`, {
        method: "POST",
      });
    },
    finalize(id, outcome, protocol) {
      return request<ConversationStateOut>(`/admin/conversations/${id}/finalize`, {
        method: "POST",
        body: JSON.stringify({ outcome, protocol: protocol ?? null }),
      });
    },
    sendMessage(id, body) {
      return request<ConversationStateOut>(`/admin/conversations/${id}/messages`, {
        method: "POST",
        body: JSON.stringify({ body }),
      });
    },
    reportConversation(id, note) {
      return request<ReportOut>(`/admin/conversations/${id}/report`, {
        method: "POST",
        body: JSON.stringify({ note: note || null }),
      });
    },
    searchNomen(id, q, signal) {
      return request<NomenRow[]>(`/admin/conversations/${id}/nomen?${new URLSearchParams({ q })}`, { signal });
    },
    resolvePractices(id, choices, removed, remember) {
      return request<ResolveOut>(`/admin/conversations/${id}/practices`, {
        method: "POST",
        body: JSON.stringify({ choices, removed, remember }),
      });
    },
  };
}
