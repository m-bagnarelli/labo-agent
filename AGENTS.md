# labo-agent — Agente WhatsApp para laboratorios LabWin

Agente conversacional por WhatsApp para laboratorios de análisis clínicos que usan LabWin (Biodata). Primer tenant: LAB DEMO (Argentina, 3 sedes, una base LabWin por sede). El agente interpreta órdenes médicas por foto, verifica cobertura, junta datos y da de alta la orden vía la API REST de LabWin. Diseño multi-tenant desde el día uno.

Índice operativo para Cursor. El detalle vive en `docs/` (ver mapa abajo); no dupliques contenido acá.

## Estado actual

Puntero grueso (ADR 0001). Ensayos de incremento y auditoría: `docs/roadmap.md`. Cierres de fase: `docs/phases/`.

- **2026-09-23:** Conversaciones golden: `python -m scripts.golden` (25 escenarios, calificados por resultado, modelo real + mock). Correrlas al tocar prompt, herramientas o motor.
- **2026-09-23:** Alta en LabWin desde el motor nuevo: confirmación → `POST /Pacientes` con auditoría `started` previa (re-ejecución verifica antes de crear) → cierre «quedó registrada» con protocolo. «OSDE 210» matchea OSDE (ADR 0063).
- **2026-09-23:** Foto de la orden en el motor nuevo: acuse por plantilla, la visión guarda solo `orders` y agenda un turno; el turno anota la lectura y el modelo sigue. Ilegible → otra foto; dos → persona.
- **2026-09-23:** El motor nuevo responde por WhatsApp (`app/services/desk/engine.py`, prompt `app/prompts/desk.py`, Sonnet 5 + herramientas). Borrados `decide()`/compose/scratchpad/interpret, Jev y replay. Fotos derivan y escrituras fallan hasta #7/#8.
- **2026-09-23:** Formulario (`app/domain/form.py`), herramientas y plantillas del mostrador (`app/services/desk/`), caché de tablas LabWin. Aún sin conectar a WhatsApp.
- **2026-09-23:** Runtime de turnos: el webhook guarda el mensaje + agenda el turno en una tx (sin `BackgroundTasks`); ráfagas = un turno; outbox con lease, en paralelo y en orden por conversación. Arreglado B1 (`RecordingLLM` por `ContextVar`).
- **2026-09-23:** Esquema del runtime de turnos (versión, `handled_at`, lease del outbox, guardas de confirmación); tenant `labdemo` (antes `galizia`).
- **2026-09-23:** Dev con Postgres local (`docker compose up -d`, ADR 0062); SDK `anthropic` fijado en 1.x.
- **2026-09-23:** Rediseño aprobado (ADR 0061): una llamada a Sonnet 5 por turno con herramientas, formulario único en `requests`, plantillas para mensajes con consecuencias, cola de turnos con lease. Reemplaza `decide()`/compose/scratchpad. En curso — ver roadmap «Tools engine».
- **2026-09-21:** Mock Nomen: «VIH» aliasa la fila `HIV` (`660374`) (ADR 0021).
- **2026-09-21:** Mock Nomen: prácticas del listado que faltaban; «uremia» y «vdrl» aliasan filas que ya estaban (ADR 0021).
- **2026-09-21:** Mock Nomen: fila `ADN` (`660346`); «adn» matchea en vez de derivar (ADR 0021).
- **2026-09-21:** Expediente sin orden: Pedido muestra la práctica; Orden dice que no hay alta (ADR 0060).
- **2026-09-21:** Sin orden: estudio, cobertura y sede; «Acercate a {sede}»; sin DNI ni alta en LabWin (ADR 0060).
- **2026-09-21:** Cierre: cobertura con el mismo rótulo que la confirmación (`particular`, no `PARTICULAR`) (ADR 0059).
- **2026-09-21:** Confirmación de alta: la pregunta es «¿Confirmás el alta?» (ADR 0058).
- **2026-09-21:** Consulta de horarios: no pregunta sede ni estudio; el código pega los horarios (ADR 0057).
- **2026-09-21:** Cierre: el horario va con el nombre de la sede, igual que la consulta (ADR 0056).
- **2026-09-21:** Horarios al paciente: día con mayúscula y am/pm (`7:00 am`); el ayuno no se toca (ADR 0055).
- **2026-09-21:** Cierre de alta: «quedó registrada» + protocolo y cobertura; nunca «turno» (ADR 0054).
- **2026-09-21:** Expediente: booleanos Sí/No; sin Sucursal LabWin; Pedido no chippea el sí; alta success = Registrada.
- **2026-09-21:** Confirmación de alta: también lista la obra social (o particular) (ADR 0053).
- **2026-09-21:** Pregunta de sede: compose solo pregunta; el código pega dirección y horario heredados (ADR 0052).
- **2026-09-21:** First touch: «Hola, gracias por comunicarte con {lab}. ¿En qué te ayudamos?» (ADR 0044).
- **2026-09-21:** Obra social: varias filas → repregunta abierta; cero filas → no trabajamos con esa (ADR 0051).
- **2026-09-21:** Obra social sin fila única: preguntar abierto, sin menú; no derivar al primer miss (ADR 0050).
- **2026-09-21:** Match de obra social: exacto + prefijo; sin fuzzy (ADR 0049). OSFE ya no asienta OSDE.
- **2026-09-21:** Expediente Pedido: casillas faltantes como renglón con —; sin Alert “Falta…”.
- **2026-09-21:** Expediente: hallazgos de compuertas debajo de Lectura (español; sin blob Compuertas).
- **2026-09-21:** Expediente: documento/DNI con miles `es-AR` (`20.020.779`).
- **2026-09-21:** Expediente Pedido: sin etiquetas de fuente (`dicho` / `de la orden` / `inferido`).
- **2026-09-21:** Orden Blanca: mock Nomen `INSU`; visión un renglón = una práctica; compose de handoff sin pedir sede ni canal.
- **2026-09-21:** Expediente: Agente al pie (copy “Agente”, no “Haiku”); sin chip LabWin de prueba. Pedido/Orden como el renglón de abajo.
- **2026-09-21:** Expediente: Pedido (badges + falta + casillas) y Orden (estado/protocolo/alta); Lectura no cambia. Sin Compuertas.
- **2026-09-21:** Fondo papel + grano en login y consola (`--background` crema; halo lima en login). Shadcn lime sigue (ADR 0048).
- **2026-09-21:** Consola: abort al cambiar de hilo, draft si send falla, Notification tras gesto, skip/`<main>`/`h1`, compositor InputGroup, MessageGroup + Marker de día (ADR 0048).
- **2026-09-21:** Consola operador en shadcn (nova, Radix, lucide, tema lime de create): login, cola, hilo, expediente. Foto = Dialog; Haiku = Sheet. Tema `.dark`; light default (ADR 0048).
- **2026-09-21:** Texto en vuelo (EXTRACTING/WRITING) no manda Waiting: el outcome es la única burbuja (ADR 0047).
- **2026-09-21:** Expediente / hilo: la foto de la orden se agranda en un Dialog al cliquearla (ADR 0048).
- **2026-09-21:** `/reset` no manda texto: 👍 al comando cuando el wipe ya commiteó (ADR 0046). El próximo mensaje es first touch.
- **2026-09-21:** Jev apagado (ni shadow): hace falta `JEV_SHADOW_ENABLED=true` + key. El expediente ya no muestra Jev ni Compuertas / prácticas resueltas. Mock Nomen cubre PCR/HIDR/PXE/CPK/ARL/COR/INSU y aliasa plaquetas a hemograma.
- **2026-09-21:** Política de turno: un libreto de slot (`_answer_inferred` / `_retry_slot`) y `compute_needed` como cerebro del pedido; `turn.py` partido (ADR 0045). Actos sin cambio.
- **2026-09-21:** Compose no vuelve a saludar mid-hilo (`first_touch` / `re_greet`) ni copia la planilla: `cite_verbatim` es flag, el código la pega (ADR 0044). Jev sigue en shadow.
- **2026-09-20:** Respuesta al paciente = Haiku `compose_reply` desde un `ReplyBrief` de código; `render()` ya no tiene plantillas (ADR 0043). Si compose falla → `DERIVADO_HUMANO`. Jev sigue en shadow.
- **2026-09-20:** Dual estudio+día = horarios filtrados (sábado → Norte 8:00–11:00) y el nombre queda en el scratchpad; INICIO, sin foto ni sin-orden. Se cayó el diccionario positivo `detect_order_intent`; la foto sale de Haiku `order_photo` + código. `detect_order_negation` sigue. Jev en shadow (ADR 0042).
- **2026-09-20:** Expediente: drawer Haiku/Jev con **filas** de todo el catálogo Choice (ids en title case + % reales, no chips ni `[num]` en scores), ganadora marcada; confianza aparte. Jev sigue en shadow.
- **2026-09-20:** FAQ “¿atienden [obra social]?” sin estudio nombrado = sí/no de aceptación; nunca el blob `conditions_text` (ADR 0040). FAQ por práctica (ADR 0036) sigue sí/no del estudio.
- **2026-09-20:** Expediente del hilo abierto muestra Haiku y Jev (prompt + respuesta por turno, ADR 0039) en `/admin-ui/`. Persistido en `turn_debug`, no Langfuse. Jev sigue en shadow.
- **2026-09-20:** Camino vivo = mostrador (ADR 0029–0060): incrementos 0–3 + FAQ cobertura por práctica + match-before-claim (ADR 0037) + dual horarios+estudio (ADR 0042) + compose from facts (ADR 0043) + compose no-regreet/no-sheet-echo (ADR 0044) + libreto de slot / `compute_needed` / split de `turn.py` (ADR 0045) + `/reset` en silencio con 👍 (ADR 0046) + texto en vuelo sin Waiting (ADR 0047) + consola shadcn + cola subheaders/Item (ADR 0048) cerrados; Jev Choice = tipo de mensaje (ADR 0038) **apagado por ahora** (ni shadow). Pendiente 0.5 (fuera de horario). F3 y `docs/phases/` son históricos — no hay wizard en curso. Último ADR 0060. Panel `/admin-ui/` con Agente al pie del expediente (sin Jev ni Compuertas). Staging `DRY_RUN=false` vs `mock_labwin`; producción desconectada. Huecos: e2e WhatsApp→mock, BRISTOL/OSMEBA, T6/D3, T7. Sin suite; guard `assert_acts_declared()`. Detalle: `docs/roadmap.md`.
- **WhatsApp staging:** número de negocio LAB DEMO (no el test de Meta). `/reset` en no-producción (ADR 0016/0046): 👍, sin burbuja.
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

Python 3.12+ / FastAPI / POO · SDK de Anthropic directo (`claude-sonnet-5` conversación con herramientas — ADR 0061; visión `claude-sonnet-4-5` hasta pedido explícito de migrar; **sin LangChain/LangGraph**) · FSM propia persistida en Postgres · Meta WhatsApp Cloud API directo (sin BSP) · Postgres en Railway para staging/producción; en laptops Postgres local con `docker compose` (ADR 0062) · SQLAlchemy 2.0 + Alembic + asyncpg (lazy loading prohibido, `selectinload` explícito) · cola = tabla `outbox` con `FOR UPDATE SKIP LOCKED` (sin Redis) · media en object storage S3-compatible (bucket de Railway; migrable a Cloudflare R2 con solo cambiar endpoint/credenciales — ADR 0009) · consola operador `admin-ui/` same-origin en `/admin-ui/` (ADR 0027; Baseline 2024) · Langfuse (masking) + Sentry + structlog JSON · pagos Mercado Pago solo diseñado (F4) · `mock_labwin` como server FastAPI aparte, desplegado como el LabWin de staging (ADR 0021) · **sin suite de tests** (borrada el 2026-08-22, se retoma al final del proyecto); el rediseño se verifica con conversaciones golden calificadas por resultado (ADR 0061).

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
| FSM / inbound / handoff | `docs/architecture.md` (FSM) + `app/domain/conversation.py` + `inbound.py` `ALLOWED_ACTS` + `app/services/turn.py` | ADR 0017/0034/0045/0047 si cambiás actos, estados, el libreto de slots o el silencio en vuelo |
| LabWin / gates / mock | `docs/labwin-api.md` (no el PDF primero), ADR 0021, 0023, 0012/0018 según haga falta | Dumps de `mock_labwin/data.json`; planilla de cobertura |
| SPA operador | `.cursor/rules/admin-ui.mdc` + ADR 0027 **y 0028** + ADR 0048 + `app/admin/router.py` | Archify; prompts de WhatsApp; PDF de LabWin |
| Schema / `/reset` | `docs/database.md` + ADR 0016/0046 | Roadmap entero |
| Env / Railway / Cloud VM | `README.md`; si es Cloud Agent, `.cursor/install.sh` | Runbook ADR 0015 salvo que estés deployando |
| Copy al paciente | `app/prompts/` + `app/services/compose.py` (ADR 0043); reglas de idioma de este índice | Copy del panel operador |
| “Qué sigue / auditoría T6” | La sección pertinente de `docs/roadmap.md` | El archivo entero como always-on |
