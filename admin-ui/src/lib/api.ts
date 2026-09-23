import type {
  AdminClient,
  ConversationDetailOut,
  ConversationOut,
  ConversationStateOut,
  MediaOut,
  MessageOut,
  SedeOut,
  SessionOut,
} from "./types";
import { ApiError } from "./types";

async function parseDetail(response: Response): Promise<string> {
  try {
    const body: unknown = await response.json();
    if (body && typeof body === "object" && "detail" in body) {
      const detail = (body as { detail: unknown }).detail;
      if (typeof detail === "string") return detail;
    }
  } catch {
    // fall through
  }
  return response.statusText || "error";
}

export function isAbortError(err: unknown): boolean {
  return (err instanceof DOMException || err instanceof Error) && err.name === "AbortError";
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    credentials: "same-origin",
    ...init,
    headers: {
      ...(init?.body ? { "Content-Type": "application/json" } : {}),
      ...init?.headers,
    },
  });
  if (!response.ok) {
    throw new ApiError(response.status, await parseDetail(response));
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export async function login(username: string, password: string): Promise<void> {
  await request<{ ok: boolean }>("/admin/login", {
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

export async function probeSession(): Promise<void> {
  await request<SessionOut>("/admin/session");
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
      if (params?.state) query.set("state", params.state);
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
    takeControl(id) {
      return request<ConversationStateOut>(`/admin/conversations/${id}/take-control`, {
        method: "POST",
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
  };
}
