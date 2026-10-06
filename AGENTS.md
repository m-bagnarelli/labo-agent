# labo-agent — Agente WhatsApp para laboratorios LabWin

Agente conversacional por WhatsApp para laboratorios de análisis clínicos que usan LabWin (Biodata). Primer tenant: LAB DEMO (Argentina, 3 sedes, una base LabWin por sede). El agente interpreta órdenes médicas por foto, verifica cobertura, junta datos y da de alta la orden vía la API REST de LabWin. Diseño multi-tenant desde el día uno.

Índice operativo para Cursor. El detalle vive en `docs/` (ver mapa abajo); no dupliques contenido acá.

## Estado actual

Puntero grueso (ADR 0001). Ensayos de incremento y auditoría: `docs/roadmap.md`. Cierres de fase: `docs/phases/`.

- **2026-10-06:** Un estudio puede ser varias prácticas: «UROCULTIVO» = RDC + TIP + ATB (confirmado por el laboratorio). Estudios recordados con varias prácticas (migración), «Resolver prácticas» marca una o varias por renglón, «Nombres recordados» permite agregar un estudio sin caso, y un renglón ambiguo que la orden ya cubre toma esa práctica (TIPIFICACION bajo UROCULTIVO → TIP) (ADR 0079). Pendiente: recordar «UROCULTIVO» en staging.
- **2026-10-06:** Panel → «Resolver prácticas»: cada renglón tiene «Quitar» (un encabezado como «UROCULTIVO» sobre sus partes); lo quitado sale del pedido y no vuelve a derivar, y el resumen no repite prácticas. El matcher lee «RTO» como «recuento» y acepta las mismas palabras en otro orden («RTO DE COLONIAS» → COLONIAS RECUENTO DE) (enmiendas ADR 0071/0073).
- **2026-10-06:** Bienvenida con una línea en blanco entre párrafos. Panel: el hilo muestra la negrita de WhatsApp (`*…*`), «Pedido» nombra los renglones sin leer («Sin leer: 2 renglones de la orden») y el expediente ya no muestra los hallazgos de prácticas (están en el selector de prácticas). El título de la pestaña es fijo («Labo — Consola»).
- **2026-10-06:** Botones y listas de WhatsApp: obra social que no matchea exacta → lista con las de la planilla que contienen sus palabras («farmacéuticos» → AMFFA) + «Ninguna de estas»; sin ninguna, «no la encuentro…» + credencial + particular (nunca «no trabajamos»). Botones para orden sí/no, sede (herramienta `ask`) y «¿Confirmás el alta?». El toque llega como texto (ADR 0078). La pregunta que acompaña la lista es «¿Cuál de estas es la tuya?» (no «te muestro la lista»), y una cobertura aceptada se nombra. «Probar» del panel muestra lo mismo que hace el bot (`chat_insurer`).
- **2026-10-06:** Orden con estudios que no están en el catálogo → «Leí la orden. Algunos estudios los tiene que revisar una persona del laboratorio…», sin nombrarlos (eran abreviaturas del médico, largas y técnicas); el operador los ve en el expediente. Sin orden, el bot sigue nombrando el estudio que escribió el paciente.
- **2026-10-06:** Obra social escrita por su nombre exacto igual muestra la lista si otra fila comparte su palabra más rara («empleados de farmacia» → ADEF + FATFA); la sigla y lo tocado en la lista se aceptan directo (enmienda ADR 0078).
- **2026-10-06:** La bienvenida sale apenas llega el primer mensaje, sin esperar al modelo; si solo saluda, la bienvenida entera sin llamar al modelo (enmienda ADR 0072). Primera respuesta en ~3 s en vez de 7–15 s.
- **2026-10-06:** Al leer la orden el bot arranca con «Listo, ya leí tu orden.» y pide el dato que sigue. «Perfecto, estoy registrando la orden…» sale solo si el alta sigue corriendo 8 s después del «sí»: se encola diferido y el resultado del alta lo cancela si todavía no salió (`cancel_pending_notice`).
- **2026-10-06:** Si el modelo pregunta por la orden o la sede sin llamar `ask`, el código igual agrega los botones: lee la pregunta final y el dato que falta (ADR 0078 §5).
- **2026-10-06:** «Sí, confirmo» tocado en un resumen anterior ya no confirma el resumen nuevo: se guarda a qué mensaje respondió el toque (`messages.reply_to_wa_id`) y el bot pregunta por el último (ADR 0078 §2).
- **2026-10-06:** Sin preparación de estudios: se borraron `studies_mock.csv` (inventado, sin validar), la herramienta `preparation` y el bloque «Para venir:» de los cierres. Si el paciente pregunta por ayuno o preparación, el bot deriva. Pendiente: que el laboratorio defina la fuente (ADR 0077).
- **2026-10-06:** El resumen de «¿Confirmás el alta?» muestra el DNI completo con puntos («DNI: 39.339.557»), y la cobertura particular se escribe «Particular» en el resumen y en el cierre (enmienda ADR 0059). Al modelo le sigue llegando solo `dni_last4`.
- **2026-10-06:** Panel: el hilo sigue siempre el último mensaje; ya no fija el último mensaje del paciente arriba con espacio en blanco debajo.
- **2026-10-05:** Una sola pregunta por mensaje (primero la orden, después la sede, etc.). Al leer la orden el bot no enumera lo leído: pide el dato que sigue (los estudios van en el resumen). Orden que dice «Consumidor(es) final(es)» = particular. Una cobertura leída que no está en la planilla se pregunta sin decir que no se pudo leer.
- **2026-10-05:** Lectura de órdenes: en formularios preimpresos solo cuentan los estudios marcados (cruz, tilde, círculo relleno), más los escritos a mano como entradas aparte; estudios corridos en un texto se separan uno por uno. Casillero dudoso o tramo que no se puede separar → `unread_practice_count`. La visión pasa a Sonnet 5 con effort low: mismo costo, la mitad de latencia y lee bien las órdenes que 4.5 leía mal (ADR 0076). Pendiente: confirmar con el laboratorio que «Colesterol / LDL / HDL / Triglicéridos» llegue como cuatro estudios.
- **2026-10-05:** La orden en PDF se lee igual que una foto (mismo acuse «Recibí tu orden.», lectura y turno); una foto mandada como archivo cuenta como foto. En el panel, «Orden en PDF» abre el archivo (ADR 0075). Pendiente: probar por WhatsApp en staging con un PDF real.
- **2026-10-06:** Cierres y «¿cuándo puedo ir a hacerme X?» dicen los días en que se hacen los estudios (cruzados con el horario de la sede, solo si lo achican; si no comparten días, por estudio) y «Resultados: en N días hábiles» (el mayor; nada si falta un dato). Del catálogo, en todos los entornos (ADR 0074). Pendiente: estudios con hora fija.
- **2026-10-06:** Estudio con varias prácticas posibles (con o sin orden) → deriva; en el expediente un operador elige una por renglón (candidatos + búsqueda), puede marcar «Usar siempre esta» (lista en «Prácticas») y el bot retoma solo dentro de las 24 h de WhatsApp (si no, cuando el paciente escriba) (ADR 0073).
- **2026-10-05:** Panel → «Configuración → Prácticas» = catálogo del laboratorio (export de LabWin: abreviatura, nombre, días de realización, días para el resultado), importable por CSV/Excel; fuera de producción, con el mock y con filas, es el Nomen del bot (reemplaza ADR 0069). El matcher nunca elige entre varias prácticas: deriva como ambigua con candidatos («Amilasa», «Chagas») (ADR 0071). Staging ya tiene importado el catálogo real (1553 prácticas).
- **2026-10-05:** Bienvenida nueva por código: «👋 ¡Hola! Soy {assistant_name}…» (campo por tenant en tenants.json); si solo saluda, una burbuja con «¿En qué puedo ayudarte? 😊»; si ya pide algo, la bienvenida va aparte y después la respuesta. El bot puede decir que es IA (ADR 0072).
- **2026-10-05:** Un mensaje con varias preguntas se responde entero; «¿cuándo puedo ir?» = horarios. Los textos citados van antes de la pregunta final del bot.
- **2026-10-05:** Foto de la orden con un estudio que no está en el Nomen → deriva al leerla (no después de pedir sede; desde 2026-10-06 sin nombrar los estudios); en producción solo se reporta. El bot ya no dice «quedó anotado» antes del alta (ADR 0070).
- **2026-10-02:** Cierre «quedó registrada» / «Acercate a» en viñetas: protocolo en negrita, estudios, cobertura, sede con dirección y horario; después preparación («Para venir:») y validez.
- **2026-10-02:** Orden que dice «PARTICULAR» = particular (salvo que el paciente diga otra cobertura); con orden, el bot pide primero solo la foto y la cobertura y el DNI salen de ahí. «¿En qué te ayudamos?» solo si el paciente únicamente saludó. Una respuesta con una llamada a herramienta escrita como texto (`<invoke…>`) nunca se manda: se reintenta el paso o se deriva (PR #76).
- **2026-10-02:** Estudios con faltas de ortografía: «epatograma», «orina completo» matchean solos (chat y foto); un error de tipeo devuelve `did_you_mean` y el paciente confirma. `lookup_coverage` sin obra social responde «¿hacen X?»; el resumen muestra nombres del nomenclador (ADR 0068).
- **2026-09-28:** Obras sociales en Postgres por laboratorio, con revisiones. Panel → «Configuración»: editar, importar (Excel/CSV/link de Sheet con vista previa), exportar, «Probar» e historial con restaurar; solo `admin` escribe. El bot ya no lee el Sheet: cada entorno se importa apenas se deploya; staging importado el 2026-09-28 (87) (ADR 0067, PR #72).
- **2026-09-23:** Panel: lima solo como acento sobre neutros papel; cola, hilo, expediente y login pulidos con shadcn (ADR 0066).
- **2026-09-23:** «Finalizar» en el panel cierra un caso derivado o tomado con resultado (cargada a mano + protocolo, resuelto sin alta, descartado) en `case_resolutions`; sin mensaje al paciente (ADR 0065, T6/D3).
- **2026-09-23:** Dependencias Python fijadas en `uv.lock` (`uv sync`), Python 3.13 en todos lados, langfuse `>=4,<5` (ADR 0064).
- **2026-09-23:** Conversaciones golden: `python -m scripts.golden` (45 escenarios, ~137 llamadas al modelo, calificados por resultado, modelo real + mock). Correrlas al tocar prompt, herramientas o motor, previa consulta: cuestan créditos.
- **2026-09-23:** Alta en LabWin desde el motor nuevo: confirmación → `POST /Pacientes` con auditoría `started` previa (re-ejecución verifica antes de crear) → cierre «quedó registrada» con protocolo. «OSDE 210» matchea OSDE (ADR 0063).
- **2026-09-23:** Foto de la orden en el motor nuevo: acuse por plantilla, la visión guarda solo `orders` y agenda un turno; el turno anota la lectura y el modelo sigue. Ilegible → otra foto; dos → persona.
- **2026-09-23:** El motor nuevo responde por WhatsApp (`app/services/desk/engine.py`, prompt `app/prompts/desk.py`, Sonnet 5 + herramientas). Borrados `decide()`/compose/scratchpad/interpret, Jev y replay.
- **2026-09-23:** Formulario (`app/domain/form.py`), herramientas y plantillas del mostrador (`app/services/desk/`), caché de tablas LabWin. Aún sin conectar a WhatsApp.
- **2026-09-23:** Runtime de turnos: el webhook guarda el mensaje + agenda el turno en una tx (sin `BackgroundTasks`); ráfagas = un turno; outbox con lease, en paralelo y en orden por conversación. Arreglado B1 (`RecordingLLM` por `ContextVar`).
- **2026-09-23:** Esquema del runtime de turnos (versión, `handled_at`, lease del outbox, guardas de confirmación); tenant `labdemo`.
- **2026-09-23:** Dev con Postgres local (`docker compose up -d`, ADR 0062); SDK `anthropic` fijado en 1.x.
- **2026-09-23:** Rediseño aprobado (ADR 0061): una llamada a Sonnet 5 por turno con herramientas, formulario único en `requests`, plantillas para mensajes con consecuencias, cola de turnos con lease. Reemplaza `decide()`/compose/scratchpad. Implementado — roadmap «Tools engine» 1–11.
- **Hasta 2026-09-21:** pipeline «mostrador» (`decide()` + compose + scratchpad, ADR 0029–0060), reemplazado entero por ADR 0061. Las decisiones de copy y política de esos ADRs siguen vigentes donde el ADR 0061 no las toca (cierre «quedó registrada», «¿Confirmás el alta?», sin orden = acercate a la sede, cobertura exacta/prefijo). Detalle: `docs/roadmap.md`.
- **Pendientes:** probar por WhatsApp elegir práctica + retoma (roadmap «Practice catalog» 2b); equivalencias de abreviaturas del médico («eritro», «hba1c», «ac urico») validadas por el laboratorio; respuestas del laboratorio a la página de dudas del nomenclador → nombres recordados; fuente de la preparación de estudios (ADR 0077); estudios con hora fija; importar obras sociales en producción antes de que reciba el código de PR #72 (roadmap «Configuration panel» #6), T7 (watchdog), 0.5 (fuera de horario), proveedores por tenant antes de un segundo laboratorio, LabWin real (supuestos #1/#2/#7), planilla de estudios validada (#3).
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

Python 3.13 (`.python-version`; dependencias fijadas en `uv.lock`, ADR 0064) / FastAPI / POO · SDK de Anthropic directo (`claude-sonnet-5` conversación con herramientas — ADR 0061; visión `claude-sonnet-5` con effort low — ADR 0076; **sin LangChain/LangGraph**) · FSM propia persistida en Postgres · Meta WhatsApp Cloud API directo (sin BSP) · Postgres en Railway para staging/producción; en laptops Postgres local con `docker compose` (ADR 0062) · SQLAlchemy 2.0 + Alembic + asyncpg (lazy loading prohibido, `selectinload` explícito) · cola = tabla `outbox` con `FOR UPDATE SKIP LOCKED` (sin Redis) · media en object storage S3-compatible (bucket de Railway; migrable a Cloudflare R2 con solo cambiar endpoint/credenciales — ADR 0009) · consola operador `admin-ui/` same-origin en `/admin-ui/` (ADR 0027; Baseline 2024) · Langfuse (masking) + Sentry + structlog JSON · pagos Mercado Pago solo diseñado (F4) · `mock_labwin` como server FastAPI aparte, desplegado como el LabWin de staging (ADR 0021) · **sin suite de tests** (borrada el 2026-08-22, se retoma al final del proyecto); el rediseño se verifica con conversaciones golden calificadas por resultado (ADR 0061).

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

Siempre: este índice (principios + Estado) + la asignación. Tocá solo el camino del ticket. **No** abras al arrancar `docs/LabWin__WebService.pdf` ni el roadmap entero.

| Si el ticket es… | Abrí | Linkeá, no inlines |
|---|---|---|
| Cualquiera | Principios + Estado de este archivo; código del camino | Roadmap, phases, PDF, Project store salvo que la asignación los nombre |
| Motor / turnos / handoff | `docs/architecture.md` («One patient turn») + `app/services/desk/` + `app/domain/form.py` + `app/domain/conversation.py` | ADR 0017/0034/0045/0047 si cambiás actos, estados, el libreto de slots o el silencio en vuelo |
| LabWin / gates / mock | `docs/labwin-api.md` (no el PDF primero), ADR 0021, 0023, 0012/0018 según haga falta | Dumps de `mock_labwin/data.json`; planilla de cobertura |
| SPA operador | `.cursor/rules/admin-ui.mdc` + ADR 0027 **y 0028** + ADR 0048 + `app/admin/router.py` | Prompts de WhatsApp; PDF de LabWin |
| Schema / `/reset` | `docs/database.md` + ADR 0016/0046 | Roadmap entero |
| Env / Railway / Cloud VM | `README.md`; si es Cloud Agent, `.cursor/install.sh` | Runbook ADR 0015 salvo que estés deployando |
| Copy al paciente | `app/prompts/desk.py` + `app/services/desk/templates.py` (ADR 0061); reglas de idioma de este índice; correr `python -m scripts.golden` | Copy del panel operador |
| “Qué sigue / auditoría T6” | La sección pertinente de `docs/roadmap.md` | El archivo entero como always-on |
