# ADR index

Read this before opening an ADR: about half of them describe code that no longer exists. The status here comes from each ADR's own «Supersedes / Amends» lines plus ADR 0061, which deleted the mostrador pipeline. An ADR's header is not edited when it is superseded; this index is where its status is kept. A new ADR adds its line here in the same PR. For the end state of the practice, coverage and closing chains, read `docs/architecture.md` «How it works today» first.

- **Current** — describes how the code works today (possibly amended by a later ADR).
- **Superseded** — the code it describes was replaced or deleted; read only for history.
- **Mostrador era** — written for the `decide()`/compose pipeline that ADR 0061 replaced. Its *mechanism* is gone; its *copy and policy* decisions still hold where ADR 0061 and later ADRs do not touch them. Check the current prompt/templates before relying on one.

«revisar» marks a classification Mariano has not confirmed.

## Current

| ADR | Title | Notes |
|---|---|---|
| 0001 | Documentation structure | Amended 2026-10-06: changelog, budgets, this index |
| 0003 | Outbox worker runs inside the API process | Claim became a lease (0061) |
| 0004 | Normalize Argentine WhatsApp ids before sending | |
| 0005 | The LLM call runs outside the inbound transaction | |
| 0007 | `messages.source` | Author of human messages: 0085 |
| 0009 | Media storage: Railway bucket, derived keys | |
| 0011 | Durable order-extraction pipeline behind the outbox | |
| 0012 | Pre-write gates against LabWin tables | Matching rules amended by 0068/0071 |
| 0013 | Durable order write | |
| 0014 | Operator panel read surface | |
| 0015 | Git-triggered deploys, config as code | |
| 0016 | `/reset` dev command | Ack amended by 0046 |
| 0017 | Transitions fail closed | Boot gate part gone with the pipeline; `VALID_TRANSITIONS` still checked |
| 0018 | Absence is not prohibition; report-only gates; first-attempt writes | |
| 0020 | Stop giving up on the patient | Shortlist part amended by 0050, then 0078 — revisar |
| 0021 | `mock_labwin` is staging's LabWin | |
| 0023 | Demo happy path against `mock_labwin` | Coverage codes now in Postgres (0067) |
| 0024 | A photo is a read when it has practices | revisar |
| 0025 | Confirmation shows the practices | Amended by 0053; summary is a template since 0061 |
| 0026 | Sanitize structured-output schemas | `_sanitize_schema` in `app/providers/llm.py` |
| 0027 | Own the operator panel | Login amended by 0084 |
| 0028 | Operators per tenant, cookie scoped to one lab | Accounts in the panel, forced change, deactivation: 0085 |
| 0034 | Request form, collapsed FSM | `requests` + states live on; sin-orden write amended by 0060; engine part by 0061 |
| 0035 | Operator return resumes the request | Jev part superseded; amended by 0065, 0073 |
| 0046 | `/reset` acks with a thumbs-up | |
| 0048 | Operator console uses shadcn | Theme amended by 0066, 0083; nav by 0082 |
| 0060 | Sin orden is a walk-in, not a LabWin alta | |
| 0061 | **Tools engine** — the model converses with tools, code keeps the form and the write | The current engine; §9 (masking in Langfuse) made true by 0092 |
| 0062 | Local Postgres for development | |
| 0063 | An insurer written with its plan matches; a leading «Obra social» / «OS» is ignored when nothing else matched (amendment 2026-10-19) | |
| 0064 | uv lockfile and Python 3.13 | |
| 0065 | The operator finalizes a handed-off case | Amended 2026-10-20: «Cerradas» in the queue |
| 0066 | Operator console theme | Point 1 (lime primary) amended by 0083 |
| 0067 | Coverage lives in Postgres; spreadsheets are imports | |
| 0068 | Practice names tolerate patient spelling | Amended by 0070, 0071 |
| 0070 | Order studies checked against Nomen on read; an order whose studies are all unreadable hands off at once (amendment 2026-10-19) | Amended by 0071, 0073 |
| 0071 | Practice catalog; a matcher that never picks among several | Amended by 0073, 0079, 0091 |
| 0072 | Code-owned welcome; the assistant says it is an AI | Unnamed assistant amendment 2026-10-20 |
| 0073 | An operator picks the practice; the bot resumes | Amended by 0079 |
| 0074 | Days each study is done; results turnaround | |
| 0075 | Orders sent as a PDF are read like a photo | |
| 0076 | Order reading on Sonnet 5 at low effort | |
| 0077 | No study preparation until a real source | |
| 0078 | Options the patient answers with a tap | Amended 2026-10-21: a «Quiero cambiar algo» tap blocks `confirm_order` in its burst |
| 0079 | A study can be several practices | Amended 2026-10-21: synonyms are global (the file and the panel write every laboratory); amended by 0091, 0098 (the file never undoes the panel) |
| 0080 | The dossier is composed by the API, by topic | Amended 2026-10-20: no-request view, `inquiries`; price questions since ADR 0096 |
| 0081 | Study names as the patient reads them | |
| 0082 | Operator console: configuration behind a gear | |
| 0083 | Operator console: neutral primary, lime as the brand accent | |
| 0084 | The panel names its laboratory by host | Amended 2026-10-20: `portal_logo` |
| 0085 | Operator accounts, «Mi perfil», per-operator control | Admins grant admin: amendment 2026-10-18; «Sin responder» and release on deactivation, deleting unused accounts: 2026-10-19 |
| 0086 | Operators report the agent to the team, in Slack | Increment 1 (reports) shipped; increment 2 (alerts) is ADR 0095 |
| 0087 | Throttle panel logins | Amended 2026-10-21: a cap per username across IPs |
| 0088 | Permission tests for the operator panel | Amended 2026-10-21: laboratory isolation over every panel route, the WhatsApp webhook |
| 0089 | WhatsApp numbers per laboratory: Tech Provider, coexistence, one number per conversation | Increment 1 (numbers, conversations by number) built; 2–4 in the roadmap |
| 0090 | A case ends after a day without the patient | |
| 0091 | Synonyms that depend on the rest of the order | Built: data, matcher, gates, seed, panel |
| 0092 | Patient data out of telemetry: one redactor for Langfuse, Sentry and Slack; errors in logs reach Sentry | Free-text names still reach Langfuse |
| 0093 | A text WhatsApp does not take: operator text checked, long agent texts split, dead sends logged and derived | |
| 0094 | The LabWin token comes from the environment | Amends 0089 §4 |
| 0095 | Failure alerts for the developers, in Slack | Dead letters, LabWin, WhatsApp refusals, stuck queue; Slack is the developers' channel |
| 0096 | Particular prices, quoted from the laboratory's list | `practice_prices`, `lookup_price`; amounts are code's citation; amends 0043, 0080; the table holds pending studies since 0097; since 2026-10-23 one total, and a study without a price hands off |
| 0097 | Particular prices in the panel, the whole list in the table | Configuración → Precios: every operator reads, an admin edits a price and its practices; no file upload, no history; amended 2026-10-23: the CSV loads only the first list |
| 0098 | The synonym file never undoes the panel | `practice_aliases.origin` + removal mark; the script updates only its own rows and reports the rest; amends the 0079 amendment |
| 0099 | A message that lands mid-turn supersedes the turn | `StaleTurn` before anything is sent; folded into the newer turn; capped by `TURN_SUPERSEDE_SECONDS` (20 s) |

## Superseded

| ADR | Title | By |
|---|---|---|
| 0002 | No local database | 0062 (laptops), 0064 (`requirements.txt`) |
| 0006 | Replay assistant history in the output grammar | 0061 (the model gets the whole conversation) — revisar |
| 0008 | Deterministic injection refusal + tolerant coverage | 0061 (pre-filter), 0049 (fuzzy match) |
| 0010 | Staged post-order flow (F2.5) | 0034, then 0061 |
| 0019 | Splitting `CONFIRMACION_PACIENTE` | 0034 (wizard states collapsed) |
| 0022 | Fasting as a number | 0077 |
| 0029 | Order-negation veto + Jev shadow | 0061 (pipeline and Jev deleted) |
| 0030 | `TurnProposal` | 0061 |
| 0031 | Offline replay tool | 0061 (replay deleted) |
| 0032 | Validators + scratchpad | 0061 (validators live on in `app/services/validators.py`) |
| 0033 | `decide()` + `DialogueAct` + render | 0061 |
| 0038 | Jev Choice is message kind | 0061 (Jev deleted) |
| 0039 | Haiku/Jev prompts on the turn | 0061 (`turn_debug` holds the tool transcript; old rows keep this shape) |
| 0041 | Jev Choice full probabilities | 0061 (Jev deleted) |
| 0042 | Drop the order-phrase matcher; dual hours+study | 0061 |
| 0043 | Compose the reply from a facts packet | 0061 |
| 0044 | Compose must not re-greet or echo sheet text | 0061; first-touch line by 0072 |
| 0045 | One slot libretto | 0061 (`IntakeForm.missing()`) |
| 0047 | In-flight text stays silent | 0061 (now a code branch of the turn) |
| 0069 | Mock Nomen edited from the panel | 0071 |

## Mostrador era (copy and policy may still hold)

| ADR | Title | Today |
|---|---|---|
| 0036 | Practice-scoped coverage FAQ | revisar against `lookup_coverage` |
| 0037 | Match-before-claim; «no order» is a slot | Rules live on in `app/services/gates.py` / `validators.py` |
| 0040 | Insurer-only FAQ is accept yes/no | revisar |
| 0049 | Drop fuzzy insurer matching | Still exact + prefix (amended by 0063); lists by 0078 |
| 0050 | Unknown insurer asks open, no shortlist | Shortlist reintroduced as a tap list (0078) |
| 0051 | Unmatched insurer is a no | Holds again since 2026-10-23 (0078 amendment): no + particular, no credential ask |
| 0052 | Sede ask inherits address and hours | revisar |
| 0053 | ConfirmList includes the settled insurer | Holds in the summary template |
| 0054 | Closing is a registered order, never a turno | Holds |
| 0055 | Present inherited opening hours | Holds; amended by 0056, 0074 |
| 0056 | Closing hours labeled with the sede | Holds |
| 0057 | Hours FAQ does not open an alta | revisar |
| 0058 | «¿Confirmás el alta?» | Holds |
| 0059 | Closing uses the confirm coverage label | Holds; «Particular» since 2026-10-06 |
