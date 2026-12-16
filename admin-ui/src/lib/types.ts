import type { BookingOut } from "./bookings";

/** `preingreso`: queued for the LabWin TXT (ADR 0109); the rest are historical rows. */
export type LabwinWriteStatus = "preingreso" | "success" | "failed" | "paused" | "dry_run";
export type MessageSource = "agent" | "human";

/** An operator as the panel names them: who holds a conversation, who wrote a message (ADR 0085). */
export type OperatorRef = { id: string; display_name: string };

export type ConversationOut = {
  id: string;
  wa_phone: string;
  state: string;
  updated_at: string;
  last_message: string | null;
  last_message_at: string | null;
  sede_name: string | null;
  created_at: string | null;
  state_changed_at: string | null;
  patient_name: string | null;
  labwin_failed: boolean;
  /** Who has it while CONTROLADO_POR_HUMANO; null otherwise or when taken before ADR 0085. */
  controlled_by?: OperatorRef | null;
  /** When the patient's unanswered message arrived, while the latest message is theirs (ADR 0085). */
  awaiting_reply_since?: string | null;
  /** When the case ended (alta or «Finalizar») while the patient has not written since: «Cerradas». */
  closed_at?: string | null;
  /** When the patient last wrote; past 24 h WhatsApp only takes templates (ADR 0090). */
  last_inbound_at?: string | null;
};

export type MessageOut = {
  id: string;
  direction: "in" | "out" | string;
  type: string;
  content: string | null;
  source: MessageSource | null;
  has_media: boolean;
  created_at: string;
  /** Who wrote a human message (ADR 0085); null before it was recorded. */
  author?: OperatorRef | null;
  /** Type `undelivered` (ADR 0093): why WhatsApp did not take it; `content` is the text that did not go. */
  undelivered_reason?: string | null;
};

export type MediaOut = {
  url: string;
  expires_in: number;
};

export type SedeOut = {
  id: string;
  slug: string;
  name: string;
};

export type SessionOut = {
  username: string | null;
  tenant_display_name: string | null;
  /** The lab's logo, a path under the panel bundle (ADR 0084); null without one. */
  tenant_logo?: string | null;
  /** operator | admin; only an admin edits configuration (ADR 0067). */
  role: string | null;
  /** null for the bearer. */
  operator_id: string | null;
  display_name: string | null;
  /** An admin-issued temporary password: the console stays closed until it changes (ADR 0085). */
  must_change_password: boolean;
};

export type ExtractedPractice = {
  name: string;
  abbreviation?: string | null;
};

export type OrderExtraction = {
  is_medical_order?: boolean;
  patient_full_name?: string | null;
  document_type?: string | null;
  document_number?: string | null;
  birth_date?: string | null;
  insurer_name?: string | null;
  credential_number?: string | null;
  doctor_name?: string | null;
  order_date?: string | null;
  practices?: ExtractedPractice[];
  unread_practice_count?: number;
  illegible_fields?: string[];
};

export type GateFinding = {
  item?: string;
  level?: "critical" | "warn" | string;
  detail?: string;
};

export type ValidatedData = {
  mutual?: Record<string, unknown> | null;
  practices?: Record<string, unknown>[] | null;
  doctor?: Record<string, unknown> | null;
  photo_order_accepted?: boolean;
  report?: GateFinding[];
};

export type OrderOut = {
  id: string;
  status: string;
  extraction: OrderExtraction | null;
  validated_data: ValidatedData | null;
  labwin_numero: string | null;
  labwin_sucursal: string | null;
  created_at: string;
};

export type RequestSlot = {
  value: unknown;
  source: "stated" | "inferred" | "from_order" | string;
  at?: string | null;
};

export type RequestOut = {
  id: string | null;
  status: string;
  kind: string | null;
  slots: Record<string, RequestSlot>;
  needed: string[];
  confirm: string;
};

export type CaseOutcome = "loaded_by_hand" | "resolved_without_alta" | "discarded";

export type ResolutionOut = {
  /** An operator's close, or `abandoned`: the system's after a day without the patient (ADR 0090). */
  outcome: CaseOutcome | "abandoned";
  protocol: string | null;
  operator: string | null;
  from_state: string;
  created_at: string;
};

export type ConversationDetailOut = {
  id: string;
  wa_phone: string;
  state: string;
  created_at: string;
  updated_at: string;
  state_changed_at: string | null;
  sede_name: string | null;
  order: OrderOut | null;
  request?: RequestOut | null;
  labwin_error: string | null;
  labwin_write_status: LabwinWriteStatus | null;
  resolution?: ResolutionOut | null;
  controlled_by?: OperatorRef | null;
  /** Lines of a handed-off request that still need a Nomen practice (ADR 0073). */
  practices_to_resolve?: PendingPractice[];
  /** The case folded by topic for Administración (ADR 0080). */
  dossier?: DossierOut | null;
  /** What the patient asked about in the latest turns, from the agent's tool calls (ADR 0080 amendment). */
  inquiries?: Inquiry[];
  /** The request's home-visit booking (ADR 0107), null when it has none. */
  booking?: BookingOut | null;
};

/** How one line of the order (or one study named in chat) ended up (ADR 0080). */
export type DossierStudyStatus =
  | "resolved"
  | "included"
  | "to_resolve"
  | "not_in_nomen"
  | "removed"
  | "administrative"
  | "not_offered"
  | "unchecked";

export type DossierPractice = { abbreviation: string | null; name: string | null };

export type DossierStudy = {
  as_written: string;
  status: DossierStudyStatus;
  /** The line's LabWin practices; for `to_resolve`, the candidates. */
  practices: DossierPractice[];
};

export type DossierOut = {
  kind: string | null;
  patient: {
    name: string | null;
    document_type: string | null;
    document: string | null;
    birth_date: string | null;
    credential: string | null;
  };
  coverage: {
    read: string | null;
    sheet: string | null;
    labwin_code: string | null;
    particular: boolean;
    status: string | null;
  };
  studies: DossierStudy[];
  alta: {
    protocol: string | null;
    sede: string | null;
    write_status: LabwinWriteStatus | null;
    doctor: { name: string; status: string | null } | null;
    order_date: string | null;
    unread_lines: number;
    /** Order fields the vision marked illegible. */
    illegible: string[];
  };
  /** Gate findings other than practices and doctor. */
  findings: GateFinding[];
  /** Whether the findings still block (open case) or are history. */
  live: boolean;
  /** What the open request still needs: order_photo, has_order, practices, insurer, sede_id, dni. */
  missing: string[];
};

export type NomenRow = { abbreviation: string; name: string };

export type PendingPractice = {
  as_written: string;
  /** ambiguous: several practices fit · unknown: none does. */
  status: "ambiguous" | "unknown";
  candidates: NomenRow[];
};

/** One pending line's practices: one, or several for a study LabWin loads as several (ADR 0079). */
export type PracticeChoice = { as_written: string; abrevs: string[] };

export type ResolveOut = {
  id: string;
  state: string;
  /** now: the bot already answered · next_message: past the 24 h window. */
  resumes: "now" | "next_message";
};

export type ReportOut = {
  id: string;
};

export type ConversationStateOut = {
  id: string;
  state: string;
};

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;
  /** Structured `detail` from the configuration API (`{code, ...}`), else null. */
  readonly data: { code?: string; [key: string]: unknown } | null;

  constructor(status: number, detail: string, data: ApiError["data"] = null) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.data = data;
  }

  get code(): string | null {
    return typeof this.data?.code === "string" ? this.data.code : null;
  }
}

/** The queue's «Estado» filter; `open` is everything not handed off, taken or confirmed. */
export type QueueFilter = "human" | "preingreso" | "taken" | "open" | "closed";

export type AdminClient = {
  getSession: () => Promise<SessionOut>;
  listSedes: () => Promise<SedeOut[]>;
  listConversations: (params?: {
    group?: QueueFilter;
    limit?: number;
    offset?: number;
    signal?: AbortSignal;
  }) => Promise<ConversationOut[]>;
  getConversation: (id: string, signal?: AbortSignal) => Promise<ConversationDetailOut>;
  getMessages: (id: string, signal?: AbortSignal) => Promise<MessageOut[]>;
  getMedia: (messageId: string, signal?: AbortSignal) => Promise<MediaOut>;
  /** `expectedHolder`: who the panel showed holding it (null: nobody); 409 when that changed. */
  takeControl: (id: string, expectedHolder?: string | null) => Promise<ConversationStateOut>;
  returnControl: (id: string) => Promise<ConversationStateOut>;
  finalize: (id: string, outcome: CaseOutcome, protocol?: string) => Promise<ConversationStateOut>;
  sendMessage: (id: string, body: string) => Promise<ConversationStateOut>;
  /** Report the agent to the team (ADR 0086); `note` is optional. */
  reportConversation: (id: string, note: string) => Promise<ReportOut>;
  searchNomen: (id: string, q: string, signal?: AbortSignal) => Promise<NomenRow[]>;
  /** `removed`: the `as_written` of the lines to take off the request («Quitar»). */
  resolvePractices: (
    id: string,
    choices: PracticeChoice[],
    removed: string[],
    remember: string[],
  ) => Promise<ResolveOut>;
};

/** One question the bot answered with a tool (ADR 0080 amendment); the panel words it (`lib/inquiries.ts`). */
export type Inquiry = {
  kind: "hours" | "coverage" | "study" | "price" | "hand_off";
  /** hours: the sedes asked about; empty is all of them. */
  sedes?: string[];
  weekday?: string | null;
  practices?: string[];
  insurer?: string | null;
  /** coverage: the sheet takes it; null when several fit. */
  accepted?: boolean | null;
  practice?: string | null;
  practice_known?: boolean | null;
  /** coverage with a study: covered | conditioned | unknown. */
  verdict?: string | null;
  /** price: the studies that got a particular price (ADR 0096); the rest went to the front desk. */
  priced?: string[];
  reason?: string | null;
};
