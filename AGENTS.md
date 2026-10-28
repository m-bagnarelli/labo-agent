# labo-agent — Agente WhatsApp para laboratorios LabWin

Agente conversacional por WhatsApp para laboratorios de análisis clínicos que usan LabWin (Biodata). Primer laboratorio en producción: `dralorenzatti` (Argentina, una sede); `labdemo` («LAB DEMO», 3 sedes, una base LabWin por sede) es el laboratorio de demo en staging y en laptops. El agente interpreta órdenes médicas por foto, verifica cobertura, junta datos y da de alta la orden vía la API REST de LabWin. Diseño multi-tenant desde el día uno.

Índice operativo (Cursor y Claude Code). El detalle vive en `docs/`; no dupliques contenido acá.

## Estado actual

Puntero grueso (ADR 0001). Cambios: `docs/changelog.md`. Estado fino: roadmap. ADRs vigentes: `docs/adr/README.md`.

- **Motor:** tools engine (ADR 0061) en `app/services/desk/` — una llamada a `claude-sonnet-5` por turno con herramientas; visión `claude-sonnet-5` effort low (ADR 0076).
- **Prácticas:** catálogo real (1551) y ~1382 sinónimos (84 validados, resto borrador) en staging; último lote de 50 órdenes del portal: 31 solas. Detalle y pendientes: roadmap «Study synonyms».
- **Esperando al laboratorio:** la bioquímica valida `~/Desktop/Validacion_laboratorio_LabDemo.docx` (sinónimos, variantes, TG, microbiología, obras sociales, 72 precios); validación de las 11 preparaciones cargadas (ADR 0108) y la regla de ayuno; estudios con hora fija. Detalle: roadmap «Study synonyms» / «Particular prices».
- **Antes de producción:** ver `docs/roadmap.md` → «Production blockers» (obras sociales a prod, LabWin con o sin API (ADR 0100), WhatsApp por laboratorio, planilla + sinónimos, Slack, T7, 0.5).
- **WhatsApp staging:** cada conversación responde desde su número (ADR 0089); chip prepago en `dralorenzatti`, `labdemo` en el número de prueba de Meta. **Sin pacientes reales en staging** (van a un número aparte en producción). `/reset` no-prod: 👍 sin burbuja (ADR 0016/0046).
- **Deploys:** push a `main` → staging; pre-deploy Alembic + `seed_tenants` (ADR 0015).

## Principios no negociables

1. **El LLM conversa, el código custodia.** El LLM conversa y pide lecturas y anotaciones mediante herramientas que el código valida; el formulario, las transiciones y toda escritura los ejecuta código determinístico. Toda escritura pasa por una confirmación que el código habilita: el LLM nunca la dispara solo y jamás llama a LabWin (ADR 0061).
2. **Autonomía con compuertas:** validaciones determinísticas pre-escritura + confirmación del paciente antes del alta + supervisión por panel con toma de control. Si algo no valida → derivar, nunca un write dudoso.
3. **`DERIVADO_HUMANO` es la red universal.** Ninguna falla, ambigüedad o caso raro deja a un paciente sin respuesta.
4. **Heredar, no regenerar:** el contenido curado (condiciones de cobertura, textos institucionales) se cita textual; el LLM no lo reescribe.
5. **Idempotencia en las fronteras:** dedupe por `wa_message_id`, auditoría en `labwin_writes`, `POST /Pacientes` tratado como no-idempotente (verificar antes de reintentar).
6. **Multi-tenant en el modelo; un tenant por sesión de operador.** La cookie del panel queda scoped a un laboratorio (ADR 0028); el bearer `ADMIN_API_TOKEN` es break-glass y ve todos los tenants.
7. **Nunca se escribe en el sistema de un laboratorio real sin habilitarlo a propósito.** La escritura se decide por laboratorio (`has_labwin_api`, ADR 0100) y no por un flag de proceso: sin API no se escribe (preingreso), y `WRITES_PAUSED` es el freno de emergencia que para todo o algunos laboratorios sin deploy (ADR 0101). **Staging escribe contra `mock_labwin`, nunca contra el LabWin del laboratorio** (ADR 0021). Las compuertas siempre bloquean (ADR 0012/0018): si algo no valida, se deriva.

## Stack (decisiones cerradas)

Python 3.13 (`.python-version`; dependencias fijadas en `uv.lock`, ADR 0064) / FastAPI / POO · SDK de Anthropic directo (`claude-sonnet-5` conversación con herramientas — ADR 0061; visión `claude-sonnet-5` con effort low — ADR 0076; **sin LangChain/LangGraph**) · FSM propia persistida en Postgres · Meta WhatsApp Cloud API directo (sin BSP) · Postgres en Railway para staging/producción; en laptops Postgres local con `docker compose` (ADR 0062) · SQLAlchemy 2.0 + Alembic + asyncpg (lazy loading prohibido, `selectinload` explícito) · cola = tabla `outbox` con `FOR UPDATE SKIP LOCKED` (sin Redis) · media en object storage S3-compatible (bucket de Railway; migrable a Cloudflare R2 con solo cambiar endpoint/credenciales — ADR 0009) · consola operador `admin-ui/` same-origin en `/admin-ui/` (ADR 0027; Baseline 2024) · Langfuse (masking) + Sentry + structlog JSON · pagos Mercado Pago solo diseñado (F4) · `mock_labwin` como server FastAPI aparte, desplegado como el LabWin de staging (ADR 0021) · tests solo de permisos de la consola y del webhook de WhatsApp (`tests/`, pytest contra Postgres, también en CI — ADR 0088); el resto del rediseño se verifica con conversaciones golden calificadas por resultado (ADR 0061).

No introduzcas dependencias nuevas sin justificarlas antes.

## Reglas de idioma

- Contenido de cara al paciente (prompts, templates de mensajes): **español rioplatense**.
- Código, comentarios, nombres en DB, commits, documentación técnica en `docs/`: **inglés**.
- Este AGENTS.md se mantiene en español (es el documento de trabajo con Mariano).

## Modo de trabajo

- **El proceso lo gobierna gentle-ai** (ODD + Engram): este archivo cubre el dominio, no el workflow; ante choque, gana gentle-ai. Trabajo grande → ODD con continuidad autorizada (no pido OK en cada transición). Frená solo ante decisión de producto abierta, consentimiento requerido, acción denegada o stop explícito. Incrementos chicos; en trabajo grande mostrá el plan antes de escribir.
- Ante duda de diseño, **preguntá antes**.
- **Tests: test-first por default (gentle-ai)**, RED → GREEN cuando aplique. Excepción: **golden cuesta créditos** (ver abajo), requiere tu OK.
- Nada de secretos hardcodeados: todo por env/config.
- **Nada está terminado hasta que la doc lo refleja (ODD paso 7).** Al cerrar un fix o feature:
  1. línea en `docs/changelog.md` (inglés, la más nueva arriba) + checkbox en `docs/roadmap.md`;
  2. `docs/architecture.md` «How it works today» si cambió una regla (prácticas/cobertura/cierre); `docs/database.md` si cambió el esquema; glossary, runbook, README y docstrings que describan lo tocado;
  3. ADR **solo** si hubo una decisión real, con su línea en `docs/adr/README.md`;
  4. el Estado de este índice **solo** si cambia el panorama (≤ 8 renglones);
  5. save en Engram (ODD ya lo exige).
  Detalle en vuelo: `odd/tasks/<feature>.md` + mirror Engram, no duplicado hasta cerrar. Modelo de 3 capas de doc: ADR 0001.
- Golden (`python -m scripts.golden`): cuesta créditos. Al tocar prompt, herramientas o motor, proponé correr `--only` los escenarios tocados y esperá el OK. Recetas: `docs/runbook.md`.

## Mapa de documentación

| Archivo | Contenido |
|---|---|
| `docs/architecture.md` | Layout, capas, un turno, cómo funcionan hoy prácticas/cobertura/cierre, FSM, colas |
| `docs/database.md` | Esquema Postgres tabla por tabla |
| `docs/glossary.md` | Términos del dominio (español) ↔ identificadores del código |
| `docs/labwin-api.md` | Contrato de la API de LabWin (extraído del PDF; el mock lo implementa) |
| `docs/roadmap.md` | Mapa estratégico: done (una línea c/u), tracks abiertos, open gaps, blockers de producción |
| `docs/changelog.md` | Qué cambió y cuándo, la entrada más nueva arriba (trimestre actual) |
| `docs/changelog-archive/` | Changelog viejo por trimestre (convención en su README) |
| `docs/assumptions.md` | Supuestos abiertos, qué bloquea cada uno y su estado |
| `docs/runbook.md` | Recetas operativas (staging, golden, capturas del panel) |
| `docs/adr/README.md` | Índice de ADRs con estado |
| `docs/adr/` | Decisiones de diseño no triviales (una por archivo) |
| PDF de Biodata | Fuente del contrato; fuera del árbol: `git show 5aa3304^:docs/LabWin__WebService.pdf` |
| `data/README.md` | Nomenclador de LabWin local (`seed_practices`) |
| `docs/phases/` | Resumen de cierre de las fases F0–F3 (histórico) |
| `odd/tasks/` | Specs de features en vuelo (ODD) + mirror en Engram |
| `admin-ui/` | Consola operador (Vite/React). Workflow: `.cursor/rules/admin-ui.mdc` + Modern Web Guidance + React Doctor |
| `README.md` | Setup local y de environments |

## Kickoff (qué abrir por tipo de ticket)

Siempre: este índice (principios + Estado) + la asignación. Tocá solo el camino del ticket. **No** abras al arrancar el PDF de LabWin ni el roadmap entero.

| Si el ticket es… | Abrí | Linkeá, no inlines |
|---|---|---|
| Cualquiera | Principios + Estado de este archivo; código del camino; `docs/glossary.md` si un término no te cierra | Roadmap, changelog, phases, PDF salvo que la asignación los nombre |
| Motor / turnos / handoff | `docs/architecture.md` («One patient turn») + `app/services/desk/` + `app/domain/form.py` + `app/domain/conversation.py` | ADR 0061 (motor), 0017/0034 (estados), 0065 (Finalizar), 0073 (retoma tras elegir práctica) |
| LabWin / gates / mock | `docs/labwin-api.md` (no el PDF primero), ADR 0021, 0023, 0012/0018 según haga falta | Dumps de `mock_labwin/data.json`; planilla de cobertura |
| SPA operador | `.cursor/rules/admin-ui.mdc` + ADR 0027 **y 0028** + ADR 0048 + `app/admin/router.py` | Prompts de WhatsApp; PDF de LabWin |
| Schema / `/reset` | `docs/database.md` + ADR 0016/0046 | Roadmap entero |
| Prácticas / cobertura / cierre | «How it works today» de `docs/architecture.md` + el código que nombra | Los ADRs de la cadena, solo por el porqué |
| Env / Railway / Cloud VM | `README.md` + `docs/runbook.md`; si es Cloud Agent, `.cursor/install.sh` | ADR 0015 salvo que estés deployando |
| Copy al paciente | `app/prompts/desk.py` + `app/services/desk/templates.py` (ADR 0061, 0072, 0078); reglas de idioma de este índice; golden `--only` de lo tocado, previa consulta | Copy del panel operador |
| “Qué sigue / auditoría T6” | La sección pertinente de `docs/roadmap.md` | El archivo entero como always-on |
