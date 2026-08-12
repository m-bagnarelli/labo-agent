# labo-agent — Agente WhatsApp para laboratorios LabWin

Agente conversacional por WhatsApp para laboratorios de análisis clínicos que usan LabWin (Biodata). Primer tenant: Laboratorio Galizia (Argentina, 3 sedes, una base LabWin por sede). El agente interpreta órdenes médicas por foto, verifica cobertura, junta datos y da de alta la orden vía la API REST de LabWin. Diseño multi-tenant desde el día uno.

Este archivo es el índice operativo. El detalle vive en `docs/` (ver mapa abajo); no dupliques contenido acá.

## Estado actual

- **Fase: F0 cerrada (2026-08-08).** Resumen completo en `docs/phases/F0.md`. Criterio de salida verificado con tráfico real de Meta: mensaje de WhatsApp → respuesta automática en el mismo segundo, end to end contra staging.
- **Infra:** Railway aprovisionado (proyecto `labo-agent`, environments `staging` y `production`, Postgres + app por environment, migraciones como pre-deploy). **Sin base de datos local**: dev y tests usan el Postgres de staging (ADR 0002). URLs y setup de Meta en `README.md`.
- **Deploys por git (ADR 0015, 2026-08-12).** Se terminó el `railway up` a mano: **push a `main` → staging deploya solo** (verificado en vivo: los deploys ya traen el SHA, y los pushes de solo documentación quedan `SKIPPED` por watch patterns). Gate de CI activo: ruff en GitHub Actions + *Wait for CI* (toggle del dashboard, sin API; lo activó Mariano) deja el deploy en `WAITING` y lo `SKIPPED` si falla. Producción va a deployar desde una rama `production` movida a mano — **todavía no conectada**: hoy es un cascarón (3 variables, código de F0, y el único número de Meta apunta a staging), se cablea como paso previo de F3 (runbook en la ADR). Config de build/deploy versionada en `railway.json`; `DATABASE_URL` pasó a reference variable (`Settings` normaliza el driver a asyncpg). Rollback y sus límites: en el README y la ADR 0015.
- **`mock_labwin` listo**: implementa el contrato completo del PDF de Biodata; es contra esto que se construye F2/F3 hasta que el proxy del laboratorio esté disponible.
- **F1 cerrada (2026-08-08).** Resumen completo en `docs/phases/F1.md`. Incrementos: 1 LLMProvider (Haiku) + prompt institucional + Langfuse con masking; 2 KnowledgeProvider (Sheets + cache TTL); 3 FSM en `InboundService` (ADR 0005, ADR 0006, fix re-verificado en vivo); 4 `/admin/*` + **panel Retool "Panel de Conversaciones"** (https://labagent--panel-conversaciones.retool.app) con `messages.source` (ADR 0007); 4b **seguridad (ADR 0008)** — refusal determinístico pre-LLM ante prompt injection (sin escalar) + matching tolerante en `get_coverage` ("PAMI" → "PAMI UGL X - XXXVII" con condiciones verbatim; planilla sin tocar). Criterio de salida confirmado por Mariano. Seguimiento fino en `docs/roadmap.md`. **Actualizá "Estado actual" y el roadmap al cerrar cada incremento.**
- **F2 cerrada (2026-08-10).** Resumen completo en `docs/phases/F2.md`. Incrementos: 1 pipeline de media — descarga de Meta → **bucket S3-compatible de Railway** (ADR 0009; amenda el stack "Cloudflare R2") → extracción con Sonnet (`OrderExtraction`) en `orders.extraction`; 2 matching de cobertura (`services/coverage.py`: exacto→prefijo→fuzzy, difflib stdlib; sigla compartida → candidatos, no adivinar) + primer flujo de foto; 3 `order_intent` (detecta "tengo una orden" → invita la foto) + tono de administrativo sin emojis; 4 preprocesado de imagen (≤1600px JPEG) — fix de latencia; 5 **flujo post-orden por etapas (ADR 0010)**: cobertura → sede → DNI (con lookup LabWin best-effort) → cierre "acercate a [sede]" con condiciones verbatim; el paciente nunca recibe la orden recitada. Criterio de salida verificado en vivo (orden Bristol real). **Gates report-only y el script coverage↔ObraSoc se movieron a F3** (decisión de Mariano). Seguimiento fino en `docs/roadmap.md`. **Actualizá "Estado actual" y el roadmap al cerrar cada incremento.**
- **F3 en curso (increments 1–3 code-complete, sin tests corridos).** Resumen en `docs/phases/F3.md`. Incrementos: 1 **pipeline durable (ADR 0011)** — `order_extract` en outbox, worker procesa fuera de la transacción de claim, outcome atómico (order + FSM + reply), `orders.wa_message_id` UNIQUE (create-or-reuse); 2 **gates pre-write (ADR 0012)** — `services/gates.py` puro (prácticas→Nomen, obra social→ObraSoc vía `labwin_code`, médico→NumMedico), findings críticos → `DERIVADO_HUMANO`, tablas no disponibles bloquean, output en `orders.validated_data`, fix de bug latente F2 (facts de settlement ahora persisten a context); 3 **write durable (ADR 0013)** — confirmación mínima del paciente (no recitar, no corregir; decisión de Mariano) → `POST /Pacientes` vía outbox (`intake.py` puro, verify-then-create sin blind retry, audit en `labwin_writes`, `DRY_RUN` no escribe). Tests escritos sin correr (regla de Mariano). Seguimiento fino en `docs/roadmap.md`. **Actualizá "Estado actual" y el roadmap al cerrar cada incremento.**

- **Comando `/reset` (ADR 0016, 2026-08-12) — code-complete, sin verificar en vivo.** Retira el borrado a mano contra la base que hasta ahora hacía falta para reprobar un flujo: el tester escribe `/reset` por WhatsApp y la conversación vuelve a foja cero (purga `outbox` → `labwin_writes` → `orders` → `messages` en ese orden — ningún FK del esquema cascadea — y resetea la fila de `conversations` in-place, porque el `append_outbound` del worker tiene FK contra ella). Se intercepta en `handle()` **antes** del corte por `HUMAN_STATES`, que es lo único que sirve para un tester encallado en `DERIVADO_HUMANO`. Gateado por `environment != "production"`; apagado, el texto sigue el flujo normal (nunca contesta "no autorizado": delataría el comando). Borra `orders` junto con `messages` por obligación, no por criterio: son dos UNIQUE independientes sobre el mismo `wa_message_id`. **Arregla de paso un bug latente de producción**: `_replay_history` no descartaba turnos `assistant` iniciales y la Messages API los rechaza con 400 — post-reset era seguro, y hoy ya es alcanzable por la ventana deslizante de 20 de `recent_history`. Tests no escritos ni corridos (regla de Mariano).

- **Rediseño del panel operador en curso (arrancó 2026-08-10).** El panel de F1 se está reconstruyendo contra un diseño de Claude Design: consola densa de tres paneles (cola priorizada por tiempo de espera · hilo con identidad por remitente · expediente con la orden extraída). Incremento 1 ☑ **verificado en vivo contra staging**: `/admin/*` ahora expone sede, `state_changed_at` (columna nueva — `updated_at` no servía porque cada mensaje entrante la pisa), nombre del paciente, `labwin_failed`, el expediente completo (`GET /admin/conversations/{id}`), `/admin/sedes` y `/admin/media/{message_id}` (JSON con URL prefirmada — no un 302, porque un `<img>` no puede mandar el bearer; la key se **deriva**, porque `media_ref` guarda el media id de Meta — ADR 0014). Incremento 2 ◐: la UI en Retool. **Las compuertas de validación, la cobertura estructurada y el historial del paciente que muestra el mock NO se implementan**: no hay dato que las respalde y pintarlas le mentiría al operador (principio 2). Detalle en `docs/roadmap.md` y ADR 0014.

## Principios no negociables

1. **El LLM propone, el código dispone.** El LLM conversa y extrae datos; toda transición de estado, validación y escritura la ejecuta código determinístico. El LLM jamás llama a LabWin.
2. **Autonomía con compuertas:** validaciones determinísticas pre-escritura + confirmación del paciente antes del alta + supervisión por panel con toma de control. Si algo no valida → derivar, nunca un write dudoso.
3. **`DERIVADO_HUMANO` es la red universal.** Ninguna falla, ambigüedad o caso raro deja a un paciente sin respuesta.
4. **Heredar, no regenerar:** el contenido curado (condiciones de cobertura, textos institucionales) se cita textual; el LLM no lo reescribe.
5. **Idempotencia en las fronteras:** dedupe por `wa_message_id`, auditoría en `labwin_writes`, `POST /Pacientes` tratado como no-idempotente (verificar antes de reintentar).
6. **Multi-tenant en el modelo, mono-tenant en la operación.**
7. **`DRY_RUN=true` por default** fuera de prod: escrituras externas se loguean, no se ejecutan.

## Stack (decisiones cerradas)

Python 3.12+ / FastAPI / POO · SDK de Anthropic directo (Haiku conversación, Sonnet visión; **sin LangChain/LangGraph**) · FSM propia persistida en Postgres · Meta WhatsApp Cloud API directo (sin BSP) · Postgres en Railway · SQLAlchemy 2.0 + Alembic + asyncpg (lazy loading prohibido, `selectinload` explícito) · cola = tabla `outbox` con `FOR UPDATE SKIP LOCKED` (sin Redis) · media en object storage S3-compatible (bucket de Railway; migrable a Cloudflare R2 con solo cambiar endpoint/credenciales — ADR 0009) · panel Retool contra `/admin/*` · Langfuse (masking) + Sentry + structlog JSON · pagos Mercado Pago solo diseñado (F4) · tests pytest con mock de LabWin como server FastAPI aparte.

No introduzcas dependencias nuevas sin justificarlas antes.

## Reglas de idioma

- Contenido de cara al paciente (prompts, templates de mensajes): **español rioplatense**.
- Código, comentarios, nombres en DB, commits, documentación técnica en `docs/`: **inglés**.
- Este CLAUDE.md se mantiene en español (es el documento de trabajo con Mariano).

## Modo de trabajo

- **Una fase por vez, incrementos chicos.** Antes de código nuevo, mostrá el plan del incremento. Al cerrarlo, frená y esperá el OK de Mariano. No arranques una fase sin OK explícito.
- Ante duda de diseño, **preguntá antes de implementar**.
- **Tests: no los hagas automáticamente.** Todo lo relacionado a tests (escribirlos, correrlos) se coordina antes con Mariano: qué tests, cuándo y cuáles correr. No escribas ni ejecutes tests por tu cuenta.
- Nada de secretos hardcodeados; todo por env/config.
- Documentación como parte del trabajo: mantené actualizados este archivo (estado), `docs/roadmap.md`, `README.md`, ADRs cortas en `docs/adr/` para decisiones no triviales, resumen por fase en `docs/phases/`, y docstrings en los entry points de services/providers.

## Mapa de documentación

| Archivo | Contenido |
|---|---|
| `docs/architecture.md` | Layout del repo, reglas de capas, FSM, bases de conocimiento (Drive/Sheets + cache TTL), colas e idempotencia |
| `docs/database.md` | Esquema Postgres tabla por tabla |
| `docs/labwin-api.md` | Contrato de la API de LabWin (extraído del PDF; el mock lo implementa) |
| `docs/roadmap.md` | Fases F0–F5 con alcance, criterios de salida y estado por incremento |
| `docs/assumptions.md` | Supuestos abiertos, qué bloquea cada uno y su estado |
| `docs/LabWin__WebService.pdf` | PDF original de Biodata (fuente autoritativa del contrato) |
| `docs/adr/` | Decisiones de diseño no triviales (una por archivo) |
| `docs/phases/` | Resumen de cierre de cada fase |
| `README.md` | Setup local y de environments |
