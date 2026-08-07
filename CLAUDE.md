# Agente conversacional WhatsApp para Laboratorio Galizia (LabWin)

Este documento es la fuente de verdad del proyecto. Contiene el contexto, las decisiones técnicas cerradas, la arquitectura y el itinerario de implementación por fases. No te desvíes de lo definido acá sin plantearlo explícitamente antes.

---

## 1. Contexto

Agente conversacional por WhatsApp para un laboratorio de análisis clínicos en Argentina (Laboratorio Galizia, 3 sedes, cada sede con su propia base de datos LabWin). El agente atiende pacientes: interpreta órdenes médicas enviadas por foto, verifica cobertura de obra social, junta los datos necesarios y da de alta la orden en LabWin (sistema de gestión de Biodata) vía su API REST. A futuro, el producto se ofrecerá a otros laboratorios que usen LabWin (diseño multi-tenant desde el día uno, aunque hoy el tenant sea uno).

Idiomas: todo el contenido de cara al paciente en **español rioplatense**. **Código, comentarios, nombres de tablas/columnas, commits y documentación técnica: inglés.**

### El sistema LabWin (Biodata)

- API REST sobre **HTTP plano** en la LAN del laboratorio, expuesta a internet por un **reverse proxy nginx** montado por el IT del laboratorio en `https://labgalizia.ddns.net` (detalle de ruteo por sede: **pendiente de confirmar**, ver §8).
- Auth: Bearer estático opcional (pendiente confirmar si está activo).
- Lectura: `GET` con body JSON o endpoints tipo `/Medicos/Numero/1`. Escritura: `POST`/`PUT`.
- Tablas relevantes: `Pacientes` (= órdenes/protocolos), `Turnos`, `Medicos`, `ObraSoc` (mutuales), `Nomen` (nomenclador de prácticas), `LOrigen`, `InterChg`, `Diagnos`.
- Alta de orden: `POST /Pacientes` con datos demográficos + `Determinaciones[]` (abreviaturas de `Nomen`). Responde `{Numero, Sucursal}`.
- Identidad única de persona: `TipoDoc` + `HClin` (nro. de documento).
- Consultas de pacientes requieren rango `FechaBegin`/`FechaEnd` (formato `yyyymmdd`).
- Endpoint `/novedades` para cambios incrementales. Campos `PDFFileName`/`PDFBase64` para el informe final. `Completo: "1"` filtra protocolos con todos los resultados validados.
- **Los códigos de `ObraSoc`, `Medicos` y `Nomen` son iguales en las 3 sedes** (confirmado por el cliente). Solo la conexión (URL/path) difiere por sede.
- La documentación completa de la API está en `docs/LabWin__WebService.pdf` del repo.

### Bases de conocimiento

1. **Coberturas de obras sociales**: planilla mantenida por el cliente en Google Drive (~87 obras sociales). Columnas útiles: Nombre, Sigla, Condiciones de atención (texto ya formateado para WhatsApp: se cita textual, no se regenera), Requiere autorización, Vencimiento de la orden en días, Acepta orden por foto. El mapeo nombre/sigla → código de `ObraSoc` en LabWin se resuelve con un script de cruce contra `GET /ObraSoc` (una vez, en F2).
2. **Estudios/prácticas**: hoy viven en el portal del bot actual (AsisteClick); el cliente los migrará a mano a una planilla en Drive con formato `{abreviatura_labwin, nombres_alternativos, requisitos_preanaliticos, datos_requeridos}`. **Hasta que exista, usar un mock con datos inventados** (mismo formato de planilla, para que el reemplazo sea solo de datos).

Patrón para ambas: **consulta directa a la API de Google Drive/Sheets** (sin espejo en base de datos). El cliente edita el Drive y el cambio rige de inmediato. El provider de knowledge mantiene un **cache en memoria con TTL corto** (p. ej. 5 min) para no pegarle a Drive en cada mensaje y tolerar caídas breves; si Drive no responde y el cache expiró → `DERIVADO_HUMANO` para consultas que dependan de ese dato, nunca inventar cobertura.

---

## 2. Principios rectores (no negociables)

1. **"El LLM propone, el código dispone."** El LLM conversa y extrae datos. Toda transición de estado, validación, decisión y escritura la ejecuta código determinístico. El LLM jamás llama a LabWin directamente.
2. **Autonomía con compuertas.** No hay aprobación de operador en el flujo normal. La seguridad se garantiza con: (a) compuertas determinísticas pre-escritura — la mutual existe en `ObraSoc`, cada abreviatura existe en `Nomen`, documento válido, campos obligatorios completos; si algo no valida → `DERIVADO_HUMANO`, nunca un write dudoso; (b) **confirmación del paciente** con el resumen de la orden antes del alta; (c) supervisión en tiempo real por panel con toma de control.
3. **`DERIVADO_HUMANO` es la red universal.** Cualquier falla, ambigüedad o caso no contemplado deriva a humano. Ningún paciente queda sin respuesta.
4. **Heredar, no regenerar.** El contenido curado (condiciones de cobertura, textos institucionales) se cita textual desde las bases de conocimiento; el LLM no lo reescribe.
5. **Idempotencia en las fronteras.** Dedupe de webhooks entrantes por `wa_message_id` UNIQUE. Auditoría de cada write a LabWin en `labwin_writes`. Tratar el `POST /Pacientes` como no-idempotente hasta que Biodata confirme lo contrario: nunca reintentar un POST sin verificar antes si la orden ya quedó creada.
6. **Multi-tenant desde el modelo, mono-tenant en la operación.** Jerarquía Tenant → Sedes → conexión LabWin en la config desde F0.
7. **`DRY_RUN` global**: con `DRY_RUN=true`, toda escritura externa (LabWin, y a futuro pagos) se loguea pero no se ejecuta. Staging corre siempre en DRY_RUN salvo contra el mock.

---

## 3. Stack y decisiones cerradas

| Área | Decisión | Notas |
|---|---|---|
| Lenguaje / framework | Python 3.12+, FastAPI, POO | Clases con responsabilidad clara. Sin ABCs dogmáticas: interfaz concreta hasta que exista un segundo provider. |
| LLM | SDK de Anthropic directo. **Sin LangChain ni LangGraph.** | Haiku para conversación, Sonnet para extracción por visión. Loop de tool-use propio. |
| Orquestación | Máquina de estados (FSM) propia, persistida en Postgres | Las transiciones las decide código, nunca el LLM. |
| WhatsApp | Meta WhatsApp Business Cloud API, directo (sin BSP) | Webhook en FastAPI. Responder 200 rápido y procesar async. |
| Base de datos | Postgres (Railway) | Ver esquema en §5. |
| ORM / migraciones | SQLAlchemy 2.0 declarativo + Alembic, driver `asyncpg` | Lazy loading prohibido: `selectinload` explícito. |
| Cola | Tabla `outbox` en Postgres con `FOR UPDATE SKIP LOCKED` | Sin Redis, sin broker. Locks de conversación: advisory locks de Postgres. |
| Archivos (fotos de órdenes) | Cloudflare R2; en la base solo la referencia | Se integra en F2. |
| Hosting | Railway, dos environments (staging / prod) | Add-on de IP estática saliente para allowlist en el nginx del laboratorio. |
| Panel de control | Retool contra endpoints `/admin/*` del backend | Ver conversaciones en tiempo real, tomar control, devolver control. |
| Observabilidad LLM | Langfuse (evaluar self-host temprano por PII; mínimo, masking activado) | Tokens, costo, latencia y trazas por llamada. |
| Errores / logs | Sentry + `structlog` JSON | Correlación por `conversation_id` y `wa_message_id`. |
| Pagos | Mercado Pago | Solo contemplado en diseño (F4); no se implementa en la primera iteración. |
| Tests | pytest + pytest-asyncio; mock de LabWin como servidor FastAPI aparte | El mock imita los endpoints del PDF de Biodata. |

---

## 4. Arquitectura del proyecto

```
labo-agent/
├── app/
│   ├── main.py                  # FastAPI app + webhook WhatsApp (verify + receive)
│   ├── config.py                # Pydantic Settings: env, feature flags, DRY_RUN, tenants/sedes
│   ├── domain/                  # Modelos puros, sin I/O
│   │   ├── conversation.py      # Estados de la FSM y transiciones válidas
│   │   ├── order.py             # Orden médica: extracción cruda vs datos validados
│   │   └── tenant.py            # Tenant, Sede
│   ├── providers/               # Una clase por servicio externo. Todo I/O externo vive acá.
│   │   ├── llm.py               # LLMProvider: única puerta al modelo (cambio de modelo = solo acá)
│   │   ├── whatsapp.py          # Cloud API: enviar texto/media, marcar leído, descargar media
│   │   ├── labwin.py            # Cliente REST por sede: get_tabla, buscar_paciente, crear_orden
│   │   └── knowledge.py         # Coberturas + estudios vía Google Drive/Sheets API, cache en memoria con TTL
│   ├── services/                # Casos de uso. Orquestan domain + providers + repositories.
│   │   ├── inbound.py           # Mensaje entrante → dedupe → lock → FSM → respuesta
│   │   ├── extraction.py        # Foto de orden → datos estructurados (visión)
│   │   ├── coverage.py          # Matching de obra social + condiciones (determinístico + fuzzy)
│   │   ├── gates.py             # Compuertas pre-escritura (validaciones contra Nomen/ObraSoc)
│   │   ├── order_intake.py      # Confirmación del paciente → outbox → POST a LabWin
│   │   └── handoff.py           # DERIVADO_HUMANO / CONTROLADO_POR_HUMANO / retorno
│   ├── repositories/            # Acceso a Postgres, una clase por agregado
│   ├── workers/                 # Consumidor del outbox, purga por retención
│   └── admin/                   # Endpoints para Retool (listar, ver, enviar como humano, tomar/devolver control)
├── mock_labwin/                 # Servidor FastAPI que imita la API de Biodata (datos inventados)
├── migrations/                  # Alembic
├── tests/
└── docs/                        # PDF de LabWin, este archivo, decisiones (ADRs cortas)
```

### FSM de conversación (estados mínimos)

`INICIO → CONSULTA_GENERAL | ESPERANDO_ORDEN → EXTRAYENDO → VERIFICANDO_COBERTURA → PIDIENDO_DATOS → CONFIRMACION_PACIENTE → CARGANDO_LABWIN → CONFIRMADA`

Estados transversales alcanzables desde cualquier punto: `DERIVADO_HUMANO`, `CONTROLADO_POR_HUMANO` (operador tomó el chat: el LLM queda mudo hasta que devuelve el control).

---

## 5. Esquema de base de datos

- **`tenants` / `sedes`**: config por laboratorio y sede (`base_url`, `bearer_token`, horarios, textos, dirección).
- **`conversations`**: `wa_phone`, `tenant_id`, `sede_id` (nullable hasta que el paciente elige), `estado` FSM, `contexto` JSONB (datos parciales), timestamps. El estado vive acá y solo acá.
- **`messages`**: append-only, dirección in/out, `wa_message_id` **UNIQUE** (dedupe de reintentos de Meta), tipo, contenido, referencia a media en R2.
- **`orders`**: `extraction` JSONB (crudo del modelo de visión), `validated_data` JSONB (post-compuertas), estado propio (`extraida → validada → confirmada → cargada | fallida`), `labwin_numero`, `labwin_sucursal`.
- **`labwin_writes`**: auditoría de **cada** request de escritura: payload, respuesta, status, timestamp, `order_id`. Obligatoria dada la autonomía.
- **`outbox`**: cola de efectos (envíos WhatsApp, POSTs a LabWin): `tipo`, `payload`, `estado`, `intentos`, `next_retry_at`. Se escribe en la **misma transacción** que el cambio de estado que lo origina. Consumo con `FOR UPDATE SKIP LOCKED`.

Las coberturas y estudios **no se persisten en la base**: se consultan a Drive vía API (ver §1). Nombres de tablas y columnas en inglés (`conversations.state`, `orders.extraction`, etc.); los nombres en español de esta sección son descriptivos.

Retención (definir valor exacto con el cliente, default propuesto 90 días): purga programada de mensajes y media; las órdenes y la auditoría se conservan más tiempo.

---

## 6. Itinerario por fases

Cada fase termina con sus criterios de salida cumplidos y **revisión con Mariano antes de pasar a la siguiente**. No arranques una fase sin OK explícito.

### F0 — Fundaciones
**Alcance:** scaffold del repo según §4; config con Pydantic Settings (tenants/sedes, feature flags, `DRY_RUN`); Postgres + Alembic con el esquema de §5; webhook de WhatsApp (verificación + recepción) respondiendo 200 y persistiendo en `messages` con dedupe; outbox + worker consumidor; envío de texto saliente por Cloud API; `structlog` + Sentry + Langfuse cableados; `mock_labwin` con las tablas y endpoints del PDF y datos inventados; entorno local (número de test de Meta + cloudflared + Postgres local) documentado en README.
**Fuera de alcance:** cualquier lógica de negocio, LLM en el flujo.
**Criterios de salida:** un mensaje de WhatsApp entra, se persiste una sola vez aunque Meta reintente, y una respuesta fija sale por el outbox. Tests de dedupe y del ciclo outbox.

### F1 — Consultas generales + red de derivación + panel
**Alcance:** LLMProvider (Haiku) con system prompt institucional; respuestas sobre horarios, sedes, direcciones y condiciones de cobertura **citando textual** desde `knowledge_coberturas`; integración con Google Drive/Sheets API + cache TTL (coberturas real, estudios mock en una planilla con el formato definitivo); FSM con `CONSULTA_GENERAL`, `DERIVADO_HUMANO` y `CONTROLADO_POR_HUMANO`; manejo de tipos de mensaje no soportados (audio, sticker, ubicación → respuesta amable o derivación); endpoints `/admin/*` y panel Retool: listar conversaciones con estado, ver historial en tiempo real, tomar control, escribir como humano, devolver control.
**Criterios de salida:** un operador puede interceptar cualquier conversación desde Retool y el LLM enmudece hasta la devolución; ninguna entrada posible deja al paciente sin respuesta.

### F2 — Interpretación de órdenes + cobertura (solo lectura)
**Alcance:** recepción de imágenes (descarga de media de Meta → R2); extracción con Sonnet (visión) a JSON estructurado (`extraction`): paciente, documento, obra social, credencial, médico, prácticas; matching de obra social contra `knowledge_coberturas` (normalización + fuzzy; ambigüedad → el LLM ofrece candidatos, el código decide); informe al paciente de condiciones, autorización y vigencia; lecturas reales a LabWin (`GET ObraSoc`, `Nomen`, búsqueda de paciente por `TipoDoc`+`HClin`) a través del proxy; script one-off de cruce coberturas ↔ `ObraSoc`; compuertas (`gates.py`) implementadas y corriendo en modo informe.
**Fuera de alcance:** cualquier escritura a LabWin.
**Criterios de salida:** foto de orden real → JSON de extracción correcto en los casos de prueba; cobertura informada citando la planilla; compuertas detectan y reportan inconsistencias (abreviatura inexistente, mutual desconocida).

### F3 — Alta autónoma de órdenes
**Alcance:** flujo completo: extracción → compuertas → pedido de datos faltantes al paciente → elección de sede → **resumen y confirmación del paciente** → `POST /Pacientes` (vía outbox, auditado en `labwin_writes`) → confirmación con número de protocolo. Manejo de fallas del POST: sin retry ciego (verificar existencia antes de reintentar); toda falla no recuperable → `DERIVADO_HUMANO` con aviso al paciente. Primero contra `mock_labwin` y en `DRY_RUN` contra prod; el switch a escritura real lo hace Mariano a mano.
**Criterios de salida:** orden de punta a punta contra el mock, con auditoría completa; cero writes sin confirmación del paciente; cero duplicados ante reintentos simulados de webhook y de outbox.

### F4 — Factura y link de pago (diseño contemplado, implementación diferida)
**Alcance ahora:** dejar los puntos de extensión listos: estados FSM reservados (`ESPERANDO_PAGO`, `PAGO_CONFIRMADO`), campos en `orders` (`payment_status`, `invoice_ref`), y el envío de documentos por WhatsApp resuelto genéricamente en el provider. **No implementar Mercado Pago ni facturación.**
**Criterios de salida:** agregar pagos después no requiere migrar el esquema ni tocar la FSM existente, solo poblar los puntos de extensión.

### F5 — Resultados por WhatsApp
**Alcance:** consulta de resultados vía `/novedades` y/o búsqueda por documento; validación de identidad (documento + coincidencia parcial de teléfono, criterio a cerrar con el cliente); entrega del PDF (`PDFBase64`) solo con protocolo `Completo`; fan-out a sedes si aplica según la respuesta pendiente del §8.
**Criterios de salida:** paciente con resultados completos los recibe; paciente sin resultados o con identidad dudosa → mensaje claro o derivación.

---

## 7. Modo de trabajo con Claude Code

- Trabajá **una fase por vez**, y dentro de la fase, incrementos chicos y revisables. Antes de código nuevo, mostrá el plan del incremento.
- Mariano revisa y entiende cada pieza; ante duda de diseño, **preguntá antes de implementar**. No introduzcas dependencias nuevas sin justificarlas.
- Tests junto con el código, no después. Los flujos críticos (dedupe, outbox, compuertas, confirmación) se testean primero.
- Nada de secretos hardcodeados; todo por env/config. `DRY_RUN=true` es el default en todo entorno no productivo.
- **Idiomas**: código, comentarios, nombres en base de datos, commits y documentación técnica en **inglés**. Solo el contenido de cara al paciente (prompts del LLM, templates de mensajes) en español rioplatense.
- **Documentación como parte del trabajo**: mantené actualizado este `CLAUDE.md` cuando una decisión cambie (con OK de Mariano), un `README.md` con setup local y de cada environment, ADRs cortas en `docs/adr/` para cada decisión de diseño no trivial que tomes, y docstrings en los puntos de entrada de cada service/provider. Al cerrar cada fase, dejá un resumen de lo implementado y lo pendiente en `docs/phases/`.

---

## 8. Supuestos a validar (bloquean lo que se indica, no el resto)

1. **Nginx del laboratorio**: ¿rutea a las 3 sedes (¿con qué paths?) o a una sola? ¿Bearer activo? ¿Puede restringir por IP de origen? → bloquea lecturas reales de F2 (mientras tanto: mock).
2. **Idempotencia del `POST /Pacientes`** y tabla de códigos de error de LabWin (pedir a Biodata) → bloquea el switch a escritura real en F3.
3. **Planilla de estudios** migrada desde AsisteClick por el cliente → hasta entonces, mock.
4. **Cruce coberturas ↔ códigos `ObraSoc`** (script de F2) → bloquea compuerta de mutual con datos reales.
5. **Política de retención** de mensajes/media y criterio exacto de validación de identidad para resultados → bloquea purga automática y F5.
