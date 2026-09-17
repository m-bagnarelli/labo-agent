# Archify maps

Presentable, validated diagrams of **staging as it runs today**. They illustrate; they do not govern.

**Source of truth is the code** (`app/domain/conversation.py`, `app/services/inbound.py`, `app/services/handoff.py`, `app/admin/router.py`, outbox/gates/extraction, Railway config). Archify JSON is a drawing. If the drawing and the code disagree, the code wins. ADRs and `docs/architecture.md` stay the prose.

The Viewer chrome (Legend, search, theme toggle) is English: Archify only localizes that UI for `en` / `zh-CN`. Authored labels are es-AR where they face a person, English for IDs and API paths.

## Artifacts

| Diagram | JSON | HTML | What it shows |
|---|---|---|---|
| Architecture | `staging-runtime.architecture.json` | `staging-runtime.architecture.html` | Meta WhatsApp → api (webhook + inbound + outbox worker in one process) → Postgres; S3; Anthropic; coverage sheet; mock-labwin; `/admin-ui/` → `/admin/*`. Trust boundaries for Railway staging (`DRY_RUN=false`). |
| Lifecycle | `conversation-fsm.lifecycle.json` | `conversation-fsm.lifecycle.html` | FSM happy path to `CONFIRMADA`; `DERIVADO_HUMANO` + `inbound.silenced`; take/return `CONTROLADO_POR_HUMANO` → `CONSULTA_GENERAL`. **`FINALIZE` is proposed / not in code (roadmap T6/D3).** |
| Sequence | `order-happy-path.sequence.json` | `order-happy-path.sequence.html` | One happy-path photo: extract → gates → sede/DNI → confirm → `POST /Pacientes`. |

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

1. `app/domain/conversation.py` — `ConversationState`, `VALID_TRANSITIONS`, `CROSS_CUTTING_STATES`
2. `app/services/inbound.py` — `HUMAN_STATES`, `ROUTER_ROUTES`, `handle()` (`inbound.silenced`), extraction/write outcomes
3. `app/services/handoff.py` — `derive_to_human`, `take_control`, `return_control` (always → `CONSULTA_GENERAL`)
4. `app/admin/router.py` — `/admin/*` (take-control, return-control, messages, media, sedes)
5. `app/main.py` — `POST /webhook/whatsapp`, worker in-process
6. `app/workers/outbox.py` + `app/repositories/outbox.py` — `order_extract`, `labwin_create_order`, `wa_send_text`
7. `app/services/extraction.py`, `app/services/gates.py`, `app/providers/knowledge.py`, `app/providers/labwin.py`
8. `mock_labwin/main.py`, `railway.json`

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
| architecture | `cf6de0e0a7898613f3fc51ecac1617fe3fc607fd958c1884ff08e2a6ce0df3ed` | 5661 | `d0cce405ecebf7bb1da474a02103a562b7ffd37e103389277bd47cb4a962e3ed` | 812879 | 9/9, composition pass, 0/0 |
| lifecycle | `05d728955e89966e4bd79d6b3c8822f09ce83c79de19fc0c0bc30ded82375626` | 6320 | `3d686f00bef709b6a80cd7016a7283697ac904ed74517eb61aa545e883cc9a22` | 814895 | 9/9, composition pass, 0/0 |
| sequence | `f42a6c9bddbb7b88ef0e6773eebf1c775cecfe2d521f5a4486fcf7fffc6bd53e` | 5475 | `92891b82848f197995985697e6484a3e15b6aadca0e804818c8e1dc47b7252bd` | 817059 | 9/9, composition pass, 0/0 |

Re-deliver updates these hashes. Spot-check after a change: every lifecycle label that names a `ConversationState` still exists in `conversation.py`; every architecture endpoint still exists in `main.py` / `admin/router.py`.

## Out of scope

- Runtime (inbound, handoff, FSM, outbox, gates, tenants, Railway, operator SPA)
- Implementing FINALIZE / T6 / D3
- Secrets, real phone numbers, or tenant credentials in labels
