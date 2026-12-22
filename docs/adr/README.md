# ADR index

This index lists the **Current** ADRs: the decisions that describe how the code works today (each possibly amended by a later ADR). The status comes from each ADR's own «Supersedes / Amends» lines plus ADR 0061, which deleted the mostrador pipeline. An ADR's header is not edited when it is amended; this index is where its status is kept. A new ADR adds its line here in the same PR. For the end state of the practice, coverage and closing chains, read `docs/architecture.md` «How it works today» first.

On 2026-10-24 the superseded and mostrador-era ADRs (34 files whose mechanism the current code replaced) were removed to keep this index lean; their still-live policy was folded into `docs/architecture.md` and the files are recoverable from git (see the notes at the end).

## Current

| ADR | Title | Notes |
|---|---|---|
| 0001 | Documentation structure | Amended 2026-10-06: changelog, budgets, this index |
| 0003 | Outbox worker runs inside the API process | Claim became a lease (0061); no LabWin writes since 0109 |
| 0004 | Normalize Argentine WhatsApp ids before sending | |
| 0005 | The LLM call runs outside the inbound transaction | |
| 0007 | `messages.source` | Author of human messages: 0085 |
| 0009 | Media storage: Railway bucket, derived keys | |
| 0011 | Durable order-extraction pipeline behind the outbox | |
| 0014 | Operator panel read surface | |
| 0015 | Git-triggered deploys, config as code | |
| 0016 | `/reset` dev command | Ack amended by 0046 |
| 0017 | Transitions fail closed | Boot gate part gone with the pipeline; `VALID_TRANSITIONS` still checked |
| 0020 | Stop giving up on the patient | Shortlist part amended by 0050, then 0078 — revisar |
| 0024 | A photo is a read when it has practices | revisar |
| 0025 | Confirmation shows the practices | Amended by 0053; summary is a template since 0061 |
| 0026 | Sanitize structured-output schemas | `_sanitize_schema` in `app/providers/llm.py` |
| 0027 | Own the operator panel | Login amended by 0084 |
| 0028 | Operators per tenant, cookie scoped to one lab | Accounts in the panel, forced change, deactivation: 0085 |
| 0034 | Request form, collapsed FSM | `requests` + states live on; sin-orden write amended by 0060; engine part by 0061 |
| 0035 | Operator return resumes the request | Jev part superseded; amended by 0065, 0073 |
| 0046 | `/reset` acks with a thumbs-up | |
| 0048 | Operator console uses shadcn | Theme amended by 0066, 0083; nav by 0082 |
| 0060 | Sin orden is a walk-in, not a LabWin alta | Amended by 0109: no order is written to LabWin either; orders are queued for the TXT |
| 0061 | **Tools engine** — the model converses with tools, code keeps the form and the write | The current engine; §9 (masking in Langfuse) made true by 0092 |
| 0062 | Local Postgres for development | |
| 0063 | An insurer written with its plan matches; a leading «Obra social» / «OS» is ignored when nothing else matched (amendment 2026-10-19) | |
| 0064 | uv lockfile and Python 3.13 | |
| 0065 | The operator finalizes a handed-off case | Amended 2026-10-20: «Cerradas» in the queue |
| 0066 | Operator console theme | Point 1 (lime primary) amended by 0083 |
| 0067 | Coverage lives in Postgres; spreadsheets are imports | |
| 0068 | Practice names tolerate patient spelling | Amended by 0070, 0071 |
| 0070 | Order studies checked against Nomen on read; an order whose studies are all unreadable hands off at once (amendment 2026-10-19) | Amended by 0071, 0073 |
| 0071 | Practice catalog; a matcher that never picks among several | Amended by 0073, 0079, 0091; 0109 (the catalog is the Nomen for every laboratory, no mock) |
| 0072 | Code-owned welcome; the assistant says it is an AI | Unnamed assistant amendment 2026-10-20 |
| 0073 | An operator picks the practice; the bot resumes | Amended by 0079 |
| 0074 | Days each study is done; results turnaround | Amended 2026-10-28: lowercase weekdays; one sede cites its address |
| 0075 | Orders sent as a PDF are read like a photo | |
| 0076 | Order reading on Sonnet 5 at low effort | |
| 0077 | No study preparation until a real source | Superseded by 0108 |
| 0078 | Options the patient answers with a tap | Amended 2026-10-21: a «Quiero cambiar algo» tap blocked `confirm_order` in its burst; the summary and its taps went with ADR 0109 (2026-12-17) |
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
| 0095 | Failure alerts for the developers, in Slack | Dead letters, WhatsApp refusals, Anthropic refusing the account (2026-10-24 amendment), stuck queue; Slack is the developers' channel; `labwin_write_failed` removed by 0109 |
| 0096 | Particular prices, quoted from the laboratory's list | `practice_prices`, `lookup_price`; amounts are code's citation; amends 0043, 0080; the table holds pending studies since 0097; since 2026-10-23 one total, and a study without a price hands off. Amended 2026-10-26: a total above `particular_bonus_from` offers a bonificación and hands off; a particular walk-in hears its price at the closing unasked |
| 0097 | Particular prices in the panel, the whole list in the table | Configuración → Precios: every operator reads, an admin edits a price and its practices; no file upload, no history; amended 2026-10-23: the CSV loads only the first list |
| 0098 | The synonym file never undoes the panel | `practice_aliases.origin` + removal mark; the script updates only its own rows and reports the rest; amends the 0079 amendment |
| 0099 | A message that lands mid-turn supersedes the turn | `StaleTurn` before anything is sent; folded into the newer turn; capped by `TURN_SUPERSEDE_SECONDS` (20 s) |
| 0100 | Preingreso mode: a laboratory without LabWin's API | Amended by 0109: preingreso is every laboratory's flow (no `has_labwin_api`, no `WRITES_PAUSED`): gates from Postgres, no insurer LabWin code, no DNI and no summary to confirm, preingreso closing, «Para cargar en LabWin» group; the order is queued for the sede's InterChg TXT |
| 0103 | Studies the laboratory does not do | Code list (by word family, checked before Nomen) for what is not a clinical analysis: ecografía, ECG, Holter, placas, mielograma…; a catalog flag for a LabWin practice not done here (PPD); code's text «En el laboratorio no hacemos …»; order line `not_offered`, never loaded |
| 0104 | An expired order goes to a person | Pre-write gate: order date past its insurer's `order_validity_days` → critical finding, generic hand-off; no days (OSDE, unfilled) or particular = no check; only a full past date read counts; reverses the 2026-10-21 «ignore expiry» call |
| 0105 | Other names for an insurer | «Sigla» holds several names separated by commas, each matched as an acronym; rows sharing them are a list to pick from (Unidad Coronaria with or without Método); an order photo naming several rows asks with the list |
| 0106 | An insurer's per-order charges and patient notice | Four blocks per insurer (charges, per-study rules, notice, internal notes; FHIR `InsurancePlan`); stage 1: «Cargos por pedido» and «Aviso al paciente» in the panel, said by code when the insurer is accepted and in every closing; the model never computes with them |
| 0107 | Agendas and home visits | An agenda (when: weekly rows, duration, notice in days, window) and, for home visits, where and how much (origin, distance bands, exempt insurers); addresses located with Georef, the locality asked apart; bookings are code's, copied and capacity-locked; the bot books them, «Reservas» in the panel; reminders are stage 2 |
| 0108 | Study preparation from the laboratory's own texts | Title + verbatim text + practices per laboratory; one practice, one preparation; none = pending, never sent; the closings end with them; amended: `lookup_preparation` answers questions when every study has a text, else a person; «Configuración → Preparaciones» |
| 0109 | LabWin through the InterChg TXT; the Cloud API dropped | The way out of an order is LabWin's interchange TXT, generated by a pure function (Latin-1, CRLF, one defaults table), downloaded from the panel and imported by the lab; practices or insurers without a LabWin code hold the order; we number the protocol (`sucursal_virtual` or `rango_reservado`, a Postgres counter); the API client, `mock_labwin` and `has_labwin_api` are removed; supersedes 0012, 0013, 0018, 0021, 0023, 0094, 0101, 0102; amends 0003, 0060, 0071, 0095, 0100 |
| 0110 | Domain skills loaded on demand | `app/skills/<name>/SKILL.md`; the prompt carries name and description, `load_skill` the rest; a skill grants no permission; first one: `domicilios` |
| 0111 | An operator reviews each order before the TXT | Opt-in `labwin_txt.require_approval`: approve, correct or reject; a decision is bound to a version; corrections sit beside the original |

## Superseded

The 20 superseded ADRs (their mechanism was replaced by current code) were removed on 2026-10-24 to keep this index lean. They are pure history, recoverable from git: `git log --diff-filter=D --name-only -- 'docs/adr/*'`. The removed numbers were 0002, 0006, 0008, 0010, 0019, 0022, 0029-0033, 0038, 0039, 0041-0045, 0047, 0069 - all superseded by ADR 0061 (tools engine) or the current catalog/coverage ADRs in the Current table above.

On 2026-12-16 ADR 0109 (LabWin through the InterChg TXT) superseded the eight ADRs built on LabWin's REST API, its mock and its write path: 0012 (pre-write gates against LabWin tables), 0013 (durable order write), 0018 (report-only gates, first-attempt writes), 0021 (`mock_labwin` as staging's LabWin), 0023 (demo happy path against the mock), 0094 (LabWin token from the environment), 0101 (`WRITES_PAUSED`), 0102 (verify before retry). Their files were removed and are recoverable from git. The gates that still run during the conversation are described in `docs/architecture.md` «How it works today».

## Mostrador era (removed 2026-10-24)

The 14 front-desk-pipeline ADRs (0036, 0037, 0040, 0049-0059) described the `decide()` / `render()` / compose / Haiku mechanism that ADR 0061 (tools engine) replaced. Their still-live copy and policy were folded into `docs/architecture.md` «How it works today» before removal; the files are recoverable from git. Open `docs/architecture.md` for the current coverage, closing, hours and FAQ rules.
