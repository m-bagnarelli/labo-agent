# Archify maps

> **Outdated since ADR 0061 (2026-09-23).** These maps draw the `decide()` / compose pipeline that the tools engine replaced. Read `docs/architecture.md` («One patient turn») until they are redrawn.

Presentable, validated diagrams of **staging as it runs today**. They illustrate; they do not govern.

**Source of truth is the code** (`app/domain/conversation.py`, `app/services/inbound.py`, `app/services/turn.py` + mixins, `app/services/compose.py`, `app/services/handoff.py`, `app/admin/router.py`, outbox/gates/extraction, Railway config). Archify JSON is a drawing. If the drawing and the code disagree, the code wins. ADRs and `docs/architecture.md` stay the prose.

The Viewer chrome (Legend, search, theme toggle) is English: Archify only localizes that UI for `en` / `zh-CN`. Authored labels are es-AR where they face a person, English for IDs and API paths.

## Artifacts

| Diagram | JSON | HTML | What it shows |
|---|---|---|---|
| Architecture | `staging-runtime.architecture.json` | `staging-runtime.architecture.html` | Meta WhatsApp → api (webhook + inbound + outbox worker in one process) → Postgres (`conversations`, `requests`, outbox); S3; Anthropic; coverage sheet; mock-labwin; `/admin-ui/` → `/admin/*`. Trust boundaries for Railway staging (`DRY_RUN=false`). |
| Lifecycle | `conversation-fsm.lifecycle.json` | `conversation-fsm.lifecycle.html` | Collapsed FSM: `INICIO` → `COLLECTING` → `EXTRACTING` → `READY` → `WRITING` → `DONE`; `DERIVADO_HUMANO` + `inbound.silenced`; take/return `CONTROLADO_POR_HUMANO` → resume open request (ADR 0035). **`FINALIZE` is proposed / not in code (roadmap T6/D3).** |
| Sequence | `order-happy-path.sequence.json` | `order-happy-path.sequence.html` | One happy-path photo: extract → gates → `COLLECTING` slots → `READY` ConfirmList → `WRITING` → `POST /Pacientes` → `DONE`. |

Open the HTML in a browser. Dark theme and `signal-flow` are authored; `T` toggles light/dark.

## Skill install (Cursor)

The renderer is **not** vendored in this repo. Install the Archify skill globally, then this chat can re-deliver:

```bash
npx -y skills add tt-a1i/archify --skill archify --agent cursor --global --copy --yes
node "$HOME/.agents/skills/archify/bin/archify.mjs" doctor
```

Cursor also loads `~/.agents/skills/`. If `doctor` cannot find the binary, the skill is not installed.

## Re-read these paths → re-deliver

When the runtime changes, **re-read the code**, edit the JSON, then validate/deliver. Do not invent nodes.

1. `app/domain/conversation.py` — `ConversationState`, `VALID_TRANSITIONS`, `ALLOWED_ACTS`
2. `app/services/inbound.py` — `HUMAN_STATES`, `assert_acts_declared()`, `handle()` (`inbound.silenced`), extraction/write outcomes
3. `app/services/handoff.py` — `derive_to_human`, `take_control`, `return_control` (resumes open request — ADR 0035)
4. `app/domain/request.py` — `resume_conversation_state`, `RequestStatus`
5. `app/services/turn.py` — `decide()` router; mixins in `turn_{types,parse,faq,slots,coverage}.py` (ADR 0045)
6. `app/services/compose.py` — WhatsApp line from `ReplyBrief` (ADR 0043)
7. `app/admin/router.py` — `/admin/*` (take-control, return-control, messages, media, sedes)
8. `app/main.py` — `POST /webhook/whatsapp`, worker in-process
9. `app/workers/outbox.py` + `app/repositories/outbox.py` — `order_extract`, `labwin_create_order`, `wa_send_text`
10. `app/services/extraction.py`, `app/services/gates.py`, `app/providers/knowledge.py`, `app/providers/labwin.py`
11. `mock_labwin/main.py`, `railway.json`

Do not implement T6/D3 while regenerating. Keep the `FINALIZE` node tagged **proposed / not in code**.

Do not resurrect `docs/flow/` or `scripts/export_flow.py` / `render_flow.py`.

## Commands

`ARCHIFY` is the skill directory after install (`~/.agents/skills/archify`):

```bash
ARCHIFY="$HOME/.agents/skills/archify"

node "$ARCHIFY/bin/archify.mjs" validate architecture docs/archify/staging-runtime.architecture.json --quality showcase --json
node "$ARCHIFY/bin/archify.mjs" validate lifecycle docs/archify/conversation-fsm.lifecycle.json --quality showcase --json
node "$ARCHIFY/bin/archify.mjs" validate sequence docs/archify/order-happy-path.sequence.json --quality showcase --json

node "$ARCHIFY/bin/archify.mjs" deliver architecture docs/archify/staging-runtime.architecture.json docs/archify/staging-runtime.architecture.html --quality showcase --json
node "$ARCHIFY/bin/archify.mjs" deliver lifecycle docs/archify/conversation-fsm.lifecycle.json docs/archify/conversation-fsm.lifecycle.html --quality showcase --json
node "$ARCHIFY/bin/archify.mjs" deliver sequence docs/archify/order-happy-path.sequence.json docs/archify/order-happy-path.sequence.html --quality showcase --json
```

Showcase acceptance is **9 artifact checks, composition pass, 0 errors, 0 warnings**. A 4-check receipt is not enough.

Optional: `visual-check` (Chrome). It is browser evidence, not a substitute for `deliver`. Vertical overflow at 1440×900 is expected while the cards sit under the diagram; do not treat that as a topology error.

## Receipts (this generation)

| Artifact | spec sha256 | spec bytes | HTML sha256 | HTML bytes | validate/deliver |
|---|---|---|---|---|---|
| architecture | `5eeae437fbc8a91dd63a593cad371ce31bc69b10afbfec824139f710f054a252` | 5708 | `b9283c10b5c5b4d379290c4caf74b2371e107e62c2bc45d8f5993868b91c18a9` | 813005 | 9/9, composition pass, 0/0 |
| lifecycle | `afb1c5965adb3d874f28748c78b45c5464fb3ff9683b794d6515024f6938f767` | 5971 | `2a13db565ad235c5ae1e1701bedf310f95f6f3f6949d63cf5ac5b690b6a216a0` | 813389 | 9/9, composition pass, 0/0 |
| sequence | `daa36cbd25ca1d84fed31de6ee8ae196d7962645d88115bc58edf0e5effd03c4` | 5532 | `d2e0f3567acdaef18818f770828af400a528a2084850079ca8a0a00bf8b6aa36` | 817149 | 9/9, composition pass, 0/0 |

Re-deliver updates these hashes. Spot-check after a change: every lifecycle label that names a `ConversationState` still exists in `conversation.py`; every architecture endpoint still exists in `main.py` / `admin/router.py`.

## Out of scope

- Runtime (inbound, handoff, FSM, outbox, gates, tenants, Railway, operator SPA)
- Implementing FINALIZE / T6 / D3
- Secrets, real phone numbers, or tenant credentials in labels
