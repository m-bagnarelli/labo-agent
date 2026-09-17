import { DEMO_CONVERSATIONS, DEMO_DETAILS, DEMO_MEDIA_AVAILABLE, DEMO_MESSAGES } from "./fixtures";
import type {
  AdminClient,
  ConversationDetailOut,
  ConversationOut,
  ConversationStateOut,
  MediaOut,
  MessageOut,
  SessionMode,
} from "./types";
import { ApiError } from "./types";

const TOKEN_KEY = "labo-admin-token";
const MODE_KEY = "labo-admin-mode";

export function readSession(): { mode: SessionMode; token: string | null } {
  const mode = sessionStorage.getItem(MODE_KEY);
  const token = sessionStorage.getItem(TOKEN_KEY);
  if (mode === "demo") return { mode: "demo", token: null };
  if (mode === "live" && token) return { mode: "live", token };
  return { mode: "live", token: null };
}

export function persistLiveToken(token: string): void {
  sessionStorage.setItem(MODE_KEY, "live");
  sessionStorage.setItem(TOKEN_KEY, token);
}

export function persistDemoMode(): void {
  sessionStorage.setItem(MODE_KEY, "demo");
  sessionStorage.removeItem(TOKEN_KEY);
}

export function clearSession(): void {
  sessionStorage.removeItem(MODE_KEY);
  sessionStorage.removeItem(TOKEN_KEY);
}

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

async function request<T>(path: string, token: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: {
      Authorization: `Bearer ${token}`,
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

export async function verifyToken(token: string): Promise<void> {
  await request<unknown>("/admin/sedes", token);
}

type DemoStore = {
  conversations: ConversationOut[];
  details: Record<string, ConversationDetailOut>;
  messages: Record<string, MessageOut[]>;
};

function cloneDemo(): DemoStore {
  return {
    conversations: structuredClone(DEMO_CONVERSATIONS),
    details: structuredClone(DEMO_DETAILS),
    messages: structuredClone(DEMO_MESSAGES),
  };
}

function createDemoClient(): AdminClient {
  const store = cloneDemo();

  const touch = (id: string, patch: Partial<ConversationOut> & { state?: string }) => {
    const row = store.conversations.find((c) => c.id === id);
    const detail = store.details[id];
    const now = new Date().toISOString();
    if (row) {
      const stateChanged = Boolean(patch.state && patch.state !== row.state);
      Object.assign(row, patch, { updated_at: now });
      if (stateChanged) row.state_changed_at = now;
    }
    if (detail) {
      const stateChanged = Boolean(patch.state && patch.state !== detail.state);
      Object.assign(detail, patch, { updated_at: now });
      if (stateChanged) detail.state_changed_at = now;
    }
  };

  return {
    mode: "demo",
    async listConversations(params) {
      let rows = store.conversations;
      if (params?.state) rows = rows.filter((c) => c.state === params.state);
      const offset = params?.offset ?? 0;
      const limit = params?.limit ?? 50;
      return rows.slice(offset, offset + limit);
    },
    async getConversation(id) {
      const detail = store.details[id];
      if (!detail) throw new ApiError(404, "conversation not found");
      return detail;
    },
    async getMessages(id) {
      return store.messages[id] ?? [];
    },
    async getMedia(messageId) {
      if (!DEMO_MEDIA_AVAILABLE.has(messageId)) {
        throw new ApiError(404, "media object not found");
      }
      return { url: `${import.meta.env.BASE_URL}demo-order.png`, expires_in: 300 };
    },
    async takeControl(id) {
      const row = store.conversations.find((c) => c.id === id);
      if (!row) throw new ApiError(404, "conversation not found");
      touch(id, { state: "CONTROLADO_POR_HUMANO" });
      return { id, state: "CONTROLADO_POR_HUMANO" };
    },
    async returnControl(id) {
      const row = store.conversations.find((c) => c.id === id);
      if (!row) throw new ApiError(404, "conversation not found");
      if (row.state !== "CONTROLADO_POR_HUMANO") {
        throw new ApiError(409, `return_control from ${row.state}`);
      }
      touch(id, { state: "CONSULTA_GENERAL" });
      return { id, state: "CONSULTA_GENERAL" };
    },
    async sendMessage(id, body) {
      const list = store.messages[id] ?? [];
      const message: MessageOut = {
        id: crypto.randomUUID(),
        direction: "out",
        type: "text",
        content: body,
        source: "human",
        has_media: false,
        created_at: new Date().toISOString(),
      };
      store.messages[id] = [...list, message];
      touch(id, { last_message: body, last_message_at: message.created_at });
      const row = store.conversations.find((c) => c.id === id);
      return { id, state: row?.state ?? "CONTROLADO_POR_HUMANO" };
    },
  };
}

function createLiveClient(token: string): AdminClient {
  return {
    mode: "live",
    listConversations(params) {
      const query = new URLSearchParams();
      if (params?.state) query.set("state", params.state);
      query.set("limit", String(params?.limit ?? 50));
      query.set("offset", String(params?.offset ?? 0));
      return request<ConversationOut[]>(`/admin/conversations?${query}`, token);
    },
    getConversation(id) {
      return request<ConversationDetailOut>(`/admin/conversations/${id}`, token);
    },
    getMessages(id) {
      return request<MessageOut[]>(`/admin/conversations/${id}/messages`, token);
    },
    getMedia(messageId) {
      return request<MediaOut>(`/admin/media/${messageId}`, token);
    },
    takeControl(id) {
      return request<ConversationStateOut>(`/admin/conversations/${id}/take-control`, token, {
        method: "POST",
      });
    },
    returnControl(id) {
      return request<ConversationStateOut>(`/admin/conversations/${id}/return-control`, token, {
        method: "POST",
      });
    },
    sendMessage(id, body) {
      return request<ConversationStateOut>(`/admin/conversations/${id}/messages`, token, {
        method: "POST",
        body: JSON.stringify({ body }),
      });
    },
  };
}

export function createClient(mode: SessionMode, token: string | null): AdminClient {
  if (mode === "demo") return createDemoClient();
  if (!token) throw new Error("missing admin token");
  return createLiveClient(token);
}
