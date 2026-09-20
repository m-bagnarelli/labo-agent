# labo-agent — Agente WhatsApp para laboratorios LabWin

Agente conversacional por WhatsApp para laboratorios de análisis clínicos que usan LabWin (Biodata). Primer tenant: LAB DEMO (Argentina, 3 sedes, una base LabWin por sede). El agente interpreta órdenes médicas por foto, verifica cobertura, junta datos y da de alta la orden vía la API REST de LabWin. Diseño multi-tenant desde el día uno.

Índice operativo para Cursor. El detalle vive en `docs/` (ver mapa abajo); no dupliques contenido acá.

## Estado actual

Puntero grueso (ADR 0001). Ensayos de incremento y auditoría: `docs/roadmap.md`. Cierres de fase: `docs/phases/`.

- **Fase:** F3 en curso (incrementos 1–3 code-complete, sin suite). F0–F2 cerradas. Panel operador `/admin-ui/` cerrado (ADR 0027/0028).
- **Último ADR:** 0036 — FAQ cobertura por práctica: con estudio + obra social nombrados, `decide()` resuelve vía planilla (`coverage_practice.py`) y cita solo la fila condicionada o un sí acotado; sin interpretar → `DERIVADO_HUMANO`. Pregunta solo de obra social sigue con el `conditions_text` completo.
- **ADR previo:** 0035 — mostrador fase 6: `return_control` retoma el pedido abierto (`COLLECTING`/`READY`/`EXTRACTING`/`WRITING`); `DONE` si ya hubo alta; `INICIO` si el papel es `HUMAN`/`NONE` o no está. Sin auto-retomar desde `DERIVADO_HUMANO`. Jev sigue en sombra: `scripts/jev_agreement.py` + `docs/jev-shadow-report.md` (números pendientes de tráfico).
- **Mostrador redesign (plan aprobado 2026-09-19):** incrementos 0–2, 1.5/replay y Phase 6 cerrados (ADR 0029–0035). Pendiente: 0.5 (fuera de horario/retomar).
- **Staging:** `DRY_RUN=false` contra `mock_labwin` (ADR 0021). Producción sigue `DRY_RUN=true` y desconectada (ADR 0015).
- **Camino feliz demo (ADR 0023):** estructuralmente completable (OSDE 69). **Huecos vivos:** BRISTOL/OSMEBA sin código en la planilla; e2e WhatsApp→mock no verificado en vivo; T6/D3 y T7 (`DERIVADO_HUMANO` sin salida).
- **Árbol:** ADR 0017/0018/0019/0020/0034/0035 aplicadas. Suite `tests/` borrada (2026-08-22); único guard runtime: `assert_acts_declared()` (ADR 0034, espíritu 0017).
- **WhatsApp staging:** número de negocio LAB DEMO (no el test de Meta). `/reset` en no-producción (ADR 0016).
- **Deploys:** push a `main` → staging; pre-deploy = Alembic + `seed_tenants` (ADR 0015).
- **Docs Archify (2026-09-20):** `docs/archify/` regenerado post-rediseño mostrador (ADR 0029–0035); F3/`docs/phases/` siguen siendo históricos — el mostrador no es un cierre de fase nueva.

## Principios no negociables

1. **El LLM propone, el código dispone.** El LLM conversa y extrae datos; toda transición de estado, validación y escritura la ejecuta código determinístico. El LLM jamás llama a LabWin.
2. **Autonomía con compuertas:** validaciones determinísticas pre-escritura + confirmación del paciente antes del alta + supervisión por panel con toma de control. Si algo no valida → derivar, nunca un write dudoso.
3. **`DERIVADO_HUMANO` es la red universal.** Ninguna falla, ambigüedad o caso raro deja a un paciente sin respuesta.
4. **Heredar, no regenerar:** el contenido curado (condiciones de cobertura, textos institucionales) se cita textual; el LLM no lo reescribe.
5. **Idempotencia en las fronteras:** dedupe por `wa_message_id`, auditoría en `labwin_writes`, `POST /Pacientes` tratado como no-idempotente (verificar antes de reintentar).
6. **Multi-tenant en el modelo; un tenant por sesión de operador.** La cookie del panel queda scoped a un laboratorio (ADR 0028); el bearer `ADMIN_API_TOKEN` es break-glass y ve todos los tenants.
7. **Nunca se escribe en el sistema de un laboratorio real sin habilitarlo a propósito.** `DRY_RUN=true` es el default y lo que corre producción: las escrituras externas se loguean, no se ejecutan. **Staging corre `DRY_RUN=false` desde el 2026-08-22**, y no viola esto: escribe contra `mock_labwin`, no contra LabWin del laboratorio (ADR 0021). El flag mueve dos cosas juntas a propósito — habilita escrituras reales **y** hace que las compuertas bloqueen en vez de solo reportar (ADR 0018).

## Stack (decisiones cerradas)

Python 3.12+ / FastAPI / POO · SDK de Anthropic directo (Haiku conversación, visión `claude-sonnet-4-5` hasta pedido explícito de migrar; **sin LangChain/LangGraph**) · FSM propia persistida en Postgres · Meta WhatsApp Cloud API directo (sin BSP) · Postgres en Railway (laptops: staging, ADR 0002; las VMs de Cloud Agent pueden levantar Postgres local) · SQLAlchemy 2.0 + Alembic + asyncpg (lazy loading prohibido, `selectinload` explícito) · cola = tabla `outbox` con `FOR UPDATE SKIP LOCKED` (sin Redis) · media en object storage S3-compatible (bucket de Railway; migrable a Cloudflare R2 con solo cambiar endpoint/credenciales — ADR 0009) · consola operador `admin-ui/` same-origin en `/admin-ui/` (ADR 0027; Baseline 2024) · Langfuse (masking) + Sentry + structlog JSON · pagos Mercado Pago solo diseñado (F4) · `mock_labwin` como server FastAPI aparte, desplegado como el LabWin de staging (ADR 0021) · **sin suite de tests** (borrada el 2026-08-22, se retoma al final del proyecto).

No introduzcas dependencias nuevas sin justificarlas antes.

## Reglas de idioma

- Contenido de cara al paciente (prompts, templates de mensajes): **español rioplatense**.
- Código, comentarios, nombres en DB, commits, documentación técnica en `docs/`: **inglés**.
- Este AGENTS.md se mantiene en español (es el documento de trabajo con Mariano).

## Modo de trabajo

- **Una fase por vez, incrementos chicos.** Antes de código nuevo, mostrá el plan del incremento. Al cerrarlo, frená y esperá el OK de Mariano. No arranques una fase sin OK explícito.
- Ante duda de diseño, **preguntá antes de implementar**.
- **Tests: no los hagas automáticamente.** Todo lo relacionado a tests (escribirlos, correrlos) se coordina antes con Mariano: qué tests, cuándo y cuáles correr. No escribas ni ejecutes tests por tu cuenta.
- Nada de secretos hardcodeados; todo por env/config.
- Documentación como parte del trabajo: al cerrar, un renglón puntero en Estado actual + checkbox en `docs/roadmap.md`; ADR si hubo decisión no trivial. No agregues ensayos de incremento al índice. README, `docs/phases/` y docstrings en los entry points de services/providers según corresponda.

## Mapa de documentación

| Archivo | Contenido |
|---|---|
| `docs/architecture.md` | Layout del repo, reglas de capas, FSM, bases de conocimiento (Drive/Sheets + cache TTL), colas e idempotencia |
| `docs/archify/` | Mapas Archify (JSON + HTML) del runtime de staging y la FSM; ilustran el código, no lo reemplazan |
| `docs/database.md` | Esquema Postgres tabla por tabla |
| `docs/labwin-api.md` | Contrato de la API de LabWin (extraído del PDF; el mock lo implementa) |
| `docs/roadmap.md` | Fases F0–F5 con alcance, criterios de salida y estado por incremento |
| `docs/assumptions.md` | Supuestos abiertos, qué bloquea cada uno y su estado |
| `docs/LabWin__WebService.pdf` | PDF original de Biodata (fuente autoritativa del contrato) |
| `docs/adr/` | Decisiones de diseño no triviales (una por archivo) |
| `data/README.md` | Planilla local de estudios y su advertencia de validación clínica |
| `docs/phases/` | Resumen de cierre de cada fase |
| `admin-ui/` | Consola operador (Vite/React). Workflow: `.cursor/rules/admin-ui.mdc` + Modern Web Guidance + React Doctor |
| `README.md` | Setup local y de environments |

## Kickoff (qué abrir por tipo de ticket)

Siempre: este índice (principios + Estado) + la asignación. Tocá solo el camino del ticket. **No** abras al arrancar Archify `*.html`, `docs/LabWin__WebService.pdf` ni el roadmap entero.

| Si el ticket es… | Abrí | Linkeá, no inlines |
|---|---|---|
| Cualquiera | Principios + Estado de este archivo; código del camino | Roadmap, phases, Archify HTML, PDF, Project store salvo que la asignación los nombre |
| FSM / inbound / handoff | `docs/architecture.md` (FSM) + `app/domain/conversation.py` + `inbound.py` `ALLOWED_ACTS` | ADR 0017/0034 si cambiás actos o estados |
| LabWin / gates / mock | `docs/labwin-api.md` (no el PDF primero), ADR 0021, 0023, 0012/0018 según haga falta | Dumps de `mock_labwin/data.json`; planilla de cobertura |
| SPA operador | `.cursor/rules/admin-ui.mdc` + ADR 0027 **y 0028** + `app/admin/router.py` | Archify; prompts de WhatsApp; PDF de LabWin |
| Schema / `/reset` | `docs/database.md` + el ADR nombrado | Roadmap entero |
| Env / Railway / Cloud VM | `README.md`; si es Cloud Agent, `.cursor/install.sh` | Runbook ADR 0015 salvo que estés deployando |
| Copy al paciente | Prompts/templates del repo; reglas de idioma de este índice | Copy del panel operador |
| “Qué sigue / auditoría T6” | La sección pertinente de `docs/roadmap.md` | El archivo entero como always-on |
