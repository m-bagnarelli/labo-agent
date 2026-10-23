# labo-agent — Agente WhatsApp para laboratorios LabWin

Agente conversacional por WhatsApp para laboratorios de análisis clínicos que usan LabWin (Biodata). Primer laboratorio en producción: `dralorenzatti` (Argentina, una sede); `labdemo` («LAB DEMO», 3 sedes, una base LabWin por sede) es el laboratorio de demo en staging y en laptops. El agente interpreta órdenes médicas por foto, verifica cobertura, junta datos y da de alta la orden vía la API REST de LabWin. Diseño multi-tenant desde el día uno.

Índice operativo para agentes (Cursor y Claude Code). El detalle vive en `docs/` (ver mapa abajo); no dupliques contenido acá.

## Estado actual

Puntero grueso, ≤ 8 renglones (ADR 0001). Qué cambió y cuándo: `docs/changelog.md`. Estado fino por incremento: `docs/roadmap.md`. Qué ADR sigue vigente: `docs/adr/README.md`.

- **Motor:** tools engine (ADR 0061) en `app/services/desk/` — una llamada a `claude-sonnet-5` por turno con herramientas, formulario en `requests`, plantillas para mensajes con consecuencias. Visión `claude-sonnet-5` effort low (ADR 0076).
- **Prácticas (roadmap «Practice catalog» / «Study synonyms»):** catálogo real en staging (1551) y sinónimos cargados en staging (1382 en `data/practice_aliases_labdemo.csv`: 73 validados por el laboratorio, el resto borrador; panel «Sinónimos»). Lectura masiva de órdenes reales: `scripts.order_eval` (runbook); último lote, 50 órdenes del portal: 31 siguen solas. Falta: probar por WhatsApp elegir práctica + retoma (2b) y «Quitar» (#4).
- **Esperando al laboratorio:** la bioquímica valida `~/Desktop/Validacion_laboratorio_LabDemo.docx` (sinónimos, variantes, TG, microbiología, obras sociales que faltan; roadmap «Study synonyms»); fuente de la preparación (ADR 0077); estudios con hora fija; «Colesterol / LDL / HDL / Triglicéridos» como cuatro estudios (ADR 0076); la práctica de 72 de los 157 precios particulares de `dralorenzatti` (el bot da el total de los 85 con práctica; una consulta que incluye uno de los 72 se deriva — ADR 0096 enmienda; se confirman en «Configuración → Precios», nunca recargando el CSV — ADR 0097).
- **Antes de producción:** importar obras sociales en producción antes de que reciba el código de PR #72 (roadmap «Configuration panel» #6); LabWin: el primer laboratorio (`dralorenzatti`) no tiene el módulo de API → preingreso sin API (roadmap, esperando dos respuestas de Mariano), o LabWin real (supuestos #1/#2/#7); T7 (watchdog); 0.5 (fuera de horario); WhatsApp por laboratorio: número propio, coexistencia y alta como Tech Provider de Meta (ADR 0089, roadmap «WhatsApp numbers per laboratory»); planilla de estudios validada (#3); cargar los sinónimos de estudios (`scripts.seed_practice_aliases`): sin ellos, TSH o PSA sueltos van al operador; canal de Slack de reportes y sus variables en producción (runbook «Slack», ADR 0086).
- **WhatsApp staging:** cada conversación responde desde su número (ADR 0089). El chip prepago está prestado a `dralorenzatti` (laboratorio en prueba); `labdemo` usa el número de prueba de Meta. `/reset` en no-producción (ADR 0016/0046): 👍, sin burbuja.
- **Deploys:** push a `main` → staging; pre-deploy = Alembic + `seed_tenants` (ADR 0015).

## Principios no negociables

1. **El LLM conversa, el código custodia.** El LLM conversa y pide lecturas y anotaciones mediante herramientas que el código valida; el formulario, las transiciones y toda escritura los ejecuta código determinístico. Toda escritura pasa por una confirmación que el código habilita: el LLM nunca la dispara solo y jamás llama a LabWin (ADR 0061).
2. **Autonomía con compuertas:** validaciones determinísticas pre-escritura + confirmación del paciente antes del alta + supervisión por panel con toma de control. Si algo no valida → derivar, nunca un write dudoso.
3. **`DERIVADO_HUMANO` es la red universal.** Ninguna falla, ambigüedad o caso raro deja a un paciente sin respuesta.
4. **Heredar, no regenerar:** el contenido curado (condiciones de cobertura, textos institucionales) se cita textual; el LLM no lo reescribe.
5. **Idempotencia en las fronteras:** dedupe por `wa_message_id`, auditoría en `labwin_writes`, `POST /Pacientes` tratado como no-idempotente (verificar antes de reintentar).
6. **Multi-tenant en el modelo; un tenant por sesión de operador.** La cookie del panel queda scoped a un laboratorio (ADR 0028); el bearer `ADMIN_API_TOKEN` es break-glass y ve todos los tenants.
7. **Nunca se escribe en el sistema de un laboratorio real sin habilitarlo a propósito.** `DRY_RUN=true` es el default y lo que corre producción: las escrituras externas se loguean, no se ejecutan. **Staging corre `DRY_RUN=false` desde el 2026-08-22**, y no viola esto: escribe contra `mock_labwin`, no contra LabWin del laboratorio (ADR 0021). El flag mueve dos cosas juntas a propósito — habilita escrituras reales **y** hace que las compuertas bloqueen en vez de solo reportar (ADR 0018).

## Stack (decisiones cerradas)

Python 3.13 (`.python-version`; dependencias fijadas en `uv.lock`, ADR 0064) / FastAPI / POO · SDK de Anthropic directo (`claude-sonnet-5` conversación con herramientas — ADR 0061; visión `claude-sonnet-5` con effort low — ADR 0076; **sin LangChain/LangGraph**) · FSM propia persistida en Postgres · Meta WhatsApp Cloud API directo (sin BSP) · Postgres en Railway para staging/producción; en laptops Postgres local con `docker compose` (ADR 0062) · SQLAlchemy 2.0 + Alembic + asyncpg (lazy loading prohibido, `selectinload` explícito) · cola = tabla `outbox` con `FOR UPDATE SKIP LOCKED` (sin Redis) · media en object storage S3-compatible (bucket de Railway; migrable a Cloudflare R2 con solo cambiar endpoint/credenciales — ADR 0009) · consola operador `admin-ui/` same-origin en `/admin-ui/` (ADR 0027; Baseline 2024) · Langfuse (masking) + Sentry + structlog JSON · pagos Mercado Pago solo diseñado (F4) · `mock_labwin` como server FastAPI aparte, desplegado como el LabWin de staging (ADR 0021) · tests solo de permisos de la consola y del webhook de WhatsApp (`tests/`, pytest contra Postgres, también en CI — ADR 0088); el resto del rediseño se verifica con conversaciones golden calificadas por resultado (ADR 0061).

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
- **Un fix o feature no está terminado hasta que su documentación lo refleja.** Cerrá cada uno, en el mismo PR, con:
  1. una entrada en `docs/changelog.md` (inglés, la más nueva arriba) y el checkbox en `docs/roadmap.md`;
  2. ADR si hubo decisión no trivial, con su línea en `docs/adr/README.md`;
  3. toda doc que describa lo que tocaste: `docs/architecture.md` (y su «How it works today» si cambia una regla de prácticas, cobertura o cierre), `docs/database.md` si cambia el esquema, `docs/glossary.md`, `docs/runbook.md`, README, docstrings de entry points;
  4. el Estado de este índice **solo** si cambia el panorama (≤ 8 renglones).
- Golden (`python -m scripts.golden`): cuesta créditos. Al tocar prompt, herramientas o motor, proponé correr `--only` los escenarios tocados y esperá el OK. Recetas: `docs/runbook.md`.

## Mapa de documentación

| Archivo | Contenido |
|---|---|
| `docs/architecture.md` | Layout, capas, un turno, cómo funcionan hoy prácticas/cobertura/cierre, FSM, colas |
| `docs/database.md` | Esquema Postgres tabla por tabla |
| `docs/glossary.md` | Términos del dominio (español) ↔ identificadores del código |
| `docs/labwin-api.md` | Contrato de la API de LabWin (extraído del PDF; el mock lo implementa) |
| `docs/roadmap.md` | Fases y tracks con estado por incremento; gaps abiertos |
| `docs/changelog.md` | Qué cambió y cuándo, la entrada más nueva arriba |
| `docs/assumptions.md` | Supuestos abiertos, qué bloquea cada uno y su estado |
| `docs/runbook.md` | Recetas operativas (staging, golden, capturas del panel) |
| `docs/adr/README.md` | Índice de ADRs con estado |
| `docs/adr/` | Decisiones de diseño no triviales (una por archivo) |
| PDF de Biodata | Fuente del contrato; fuera del árbol: `git show 5aa3304^:docs/LabWin__WebService.pdf` |
| `data/README.md` | Nomenclador de LabWin local (`seed_practices`) |
| `docs/phases/` | Resumen de cierre de las fases F0–F3 (histórico) |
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
