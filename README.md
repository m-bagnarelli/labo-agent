# LabAgent: agente de WhatsApp para laboratorios de análisis clínicos

Trabajo Final Integrador · Certificación Profesional en AI Agent Developer, ITBA.

## Integrantes

- Mariano Bagnarelli

## Problema

Un laboratorio de análisis clínicos recibe por WhatsApp fotos de órdenes médicas y las mismas consultas una y otra vez: horarios, coberturas, precios, preparación. Una persona lee cada orden, verifica la cobertura, pide lo que falta y vuelve a tipear todo en LabWin, el sistema del laboratorio. Es lento, se responde solo en horario de mostrador y cada tipeo puede introducir un error en un dato de salud.

## Usuario

- **Paciente:** pide estudios o consulta por chat, a cualquier hora.
- **Personal de recepción:** revisa cada orden en un panel, toma las conversaciones que lo necesitan y genera el archivo que importa en LabWin.

## Descripción

El agente conversa, lee la foto de la orden, verifica cobertura y estudios con herramientas, pide solo los datos que faltan y deja la orden en una cola. Un operador la aprueba, corrige o rechaza. Las aprobadas salen en un archivo TXT con el formato de intercambio de LabWin.

Flujo principal:

1. El paciente escribe y envía la foto de su orden.
2. El agente la lee y decide qué herramientas usar.
3. El código valida cada dato. Si algo no valida, vuelve a preguntar o pasa la conversación a una persona.
4. La orden completa queda en la cola, pausada.
5. El operador decide. Solo lo aprobado entra en el archivo.

## Arquitectura

```mermaid
flowchart LR
    P[Paciente] -->|WhatsApp o chat de demo| I[Ingreso<br/>deduplica mensajes]
    I --> Q[(Cola outbox<br/>Postgres)]
    Q --> M[Motor del agente<br/>máximo de pasos por turno]
    M <-->|decide| L[Claude Sonnet 5]
    M -->|valida y ejecuta| T[Herramientas]
    M -->|carga bajo demanda| S[Skill: domicilios]
    T <--> D[(Postgres<br/>formulario, catálogo,<br/>coberturas, precios)]
    T --> G[Georef<br/>direcciones]
    Q --> V[Visión: lee la orden]
    T -->|orden completa| R{Revisión humana}
    T -->|derivar| O[Operador en el panel]
    R -->|corregir| R
    R -->|rechazar| X[No sale]
    R -->|aprobar| F[TXT para LabWin]
```

| Componente | Implementación |
|---|---|
| Agente | Un único agente con un ciclo decisión → herramienta → resultado, de hasta 4 pasos por turno ([engine.py](app/services/desk/engine.py)) |
| Modelo | `claude-sonnet-5` para conversar y para leer la orden, con el SDK de Anthropic |
| Herramientas | 9 fijas (registrar datos y estudios, cobertura, precio, preparación, horarios, preguntar, completar, derivar) y 2 más si el laboratorio hace domicilios, `locate_address` y `load_skill`. Esquemas estrictos; los errores vuelven al modelo con una indicación ([tools.py](app/services/desk/tools.py)) |
| Skill | [`domicilios`](app/skills/domicilios/SKILL.md): procedimiento, ejemplos y herramientas de una extracción a domicilio. El prompt lleva solo su nombre y descripción; el agente la carga cuando la necesita |
| Estado y memoria | Historial, formulario del pedido y estado de la conversación en Postgres. Sobreviven a un reinicio |
| Human-in-the-loop | Aprobar, corregir o rechazar cada orden en «Archivos LabWin». Además, un operador puede tomar cualquier conversación |
| Integraciones | WhatsApp Cloud API, archivo de intercambio de LabWin, Georef (direcciones de Argentina) y almacenamiento S3 |
| Trazabilidad | Por turno se guardan herramientas, argumentos, resultados, errores y versión de la skill. Se ven al lado del chat de demo |

Más detalle en [docs/architecture.md](docs/architecture.md).

## Decisiones técnicas

- **Un solo agente (arquitectura A).** Es una sola tarea con un solo interlocutor. Varios agentes sumarían latencia, costo y puntos de falla sin resolver nada nuevo.
- **El modelo conversa, el código custodia.** El modelo nunca escribe un precio ni cierra una orden por su cuenta: pide herramientas, y el código valida, calcula y decide si se puede cerrar.
- **Claude Sonnet 5 sin framework.** El ciclo es corto y propio; así los límites, los errores y la traza quedan a la vista.
- **Sin RAG.** Coberturas, precios y estudios son datos estructurados que exigen una respuesta exacta. Se consultan en la base; los textos del laboratorio se citan textuales.
- **Postgres para todo el estado.** También es la cola de trabajo, con lo que un mensaje y su efecto se guardan en la misma transacción.
- **La decisión humana está atada a una versión.** Corregir una orden crea una versión nueva y anula la aprobación anterior: lo que se aprobó es exactamente lo que sale ([ADR 0111](docs/adr/0111-operator-reviews-each-order.md)).
- **Una skill no otorga permisos.** Describe cómo proceder; qué herramientas existen lo decide la configuración ([ADR 0110](docs/adr/0110-domain-skills-on-demand.md)).

## Instalación

Requisitos: Docker con Compose y una clave de la API de Anthropic. No hacen falta credenciales de WhatsApp ni de almacenamiento.

```bash
git clone --branch v1.0-tfi https://github.com/m-bagnarelli/labo-agent.git
cd labo-agent
```

Para correr los tests y la evaluación también hace falta [uv](https://docs.astral.sh/uv/), que instala Python 3.13 y las dependencias de `uv.lock`.

## Configuración

Creá un archivo `.env` en la raíz con tu clave:

```text
ANTHROPIC_API_KEY=tu-clave
```

La demo toma el resto de [docker-compose.demo.yml](docker-compose.demo.yml). Opcionales:

| Variable | Valor inicial | Uso |
|---|---|---|
| `DEMO_PORT` | `8010` | Puerto de la aplicación |
| `DEMO_DB_PORT` | `5544` | Puerto de la base, para la evaluación |
| `DEMO_OPERATOR` | `operador` | Usuario del panel |
| `DEMO_PASSWORD` | `demo-local` | Contraseña del panel, solo local |

[.env.example](.env.example) lista las variables de una instalación completa, con WhatsApp y almacenamiento reales.

## Ejecución

```bash
docker compose -f docker-compose.demo.yml up --build
```

Al iniciar crea la base y carga un laboratorio ficticio, LAB DEMO.

- Chat del paciente: <http://localhost:8010/demo>
- Panel del operador: <http://localhost:8010/admin-ui/>

Para borrar la demo y sus datos: `docker compose -f docker-compose.demo.yml down -v`.

## Uso

**Una orden, de la foto al archivo**

1. En el chat, escribí «Hola, tengo una orden médica».
2. Tocá «Orden de ejemplo»: envía una orden ficticia con fecha de hoy. A la derecha se ven las decisiones del agente.
3. Elegí una sede. El agente cierra el pedido y la orden queda en la cola.
4. Entrá al panel con `operador` / `demo-local` y abrí «Archivos LabWin».
5. Corregí un dato, por ejemplo el DNI. La orden pide aprobación otra vez.
6. Aprobala, tocá «Generar archivo» en la misma sede y descargalo.

**La skill de domicilios.** En una conversación nueva: «Quiero un hemograma sin orden, particular, pero que vengan a mi casa». El agente carga la skill, pide la dirección, la ubica y ofrece los turnos de visita. Necesita conexión a internet para consultar Georef.

**Otras consultas:** «¿Cuánto sale un hemograma y una TSH?», «¿Atienden OSDE?», «Quiero hablar con una persona».

## Evaluación

**Tests automáticos.** Cubren las herramientas, la skill, la revisión humana y el recorrido completo de la foto al archivo con un modelo simulado. No gastan créditos:

```bash
docker compose -f docker-compose.demo.yml up -d --wait db
TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5544/labo_agent_test uv run --group test pytest -q
```

**Evaluación con el modelo real.** [evals/dataset.json](evals/dataset.json) define 10 conversaciones con el resultado y las herramientas esperadas. El resultado se comprueba en la base de datos y en los mensajes enviados. La lectura de la foto está simulada, para medir la conversación por separado. Consume créditos:

```bash
export ANTHROPIC_API_KEY=tu-clave
sh scripts/run_eval.sh
```

**Resultados** (21/12/2026, commit `54036a2`, `claude-sonnet-5`, una corrida):

| Métrica | Resultado |
|---|---|
| Tareas resueltas | 10 de 10 |
| Selección de las herramientas esperadas | 10 de 10 |
| Llamadas a herramientas con error | 0 |
| Llamadas al modelo | 34 |
| Tiempo medio por conversación | 4,4 s |
| Costo total | USD 0,10 |

El detalle por caso está en [evals/resultados/resultados.md](evals/resultados/resultados.md). El saludo figura con 0 pasos porque lo responde el código, sin llamar al modelo.

La suite automática da 382 tests aprobados y 1 omitido.

## Limitaciones

- LabWin no ofrece una integración directa que podamos usar: el archivo lo importa una persona.
- La lectura de órdenes manuscritas puede fallar. Lo que no se lee con certeza pasa a una persona.
- Una corrección puede quitar estudios, no agregarlos.
- Rechazar una orden no avisa al paciente: el operador le escribe desde la conversación.
- No envía resultados, no interpreta estudios y no cobra.
- La evaluación es chica (10 casos, una corrida) y usa datos ficticios; no reemplaza una prueba con pacientes.
- La demo no tiene autenticación en el chat: solo existe en modo local y escucha en la propia máquina.
