"""Render docs/flow/flow.json as the agent's flow tree.

Reads only the exported JSON — never the source — so the page and what the
exporter found cannot drift. Run `python -m scripts.export_flow` first.

    python -m scripts.render_flow

Two things here are written by hand, and both fail loudly rather than quietly:

- `STEPS` groups the decision functions into the steps of the flow. Every leaf
  must land in exactly one step; any that does not is rendered in a visible
  "sin ubicar" block instead of disappearing.
- `LABELS` glosses each branch in Spanish, keyed by (function, position) and
  validated against the guard that was there when it was written. A branch
  whose guard changed shows the raw guard and a stale marker, because the gloss
  may now be describing something else.
"""

import html
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
INPUT_PATH = REPO / "docs" / "flow" / "flow.json"
OUTPUT_PATH = REPO / "docs" / "flow" / "index.html"

# The flow, in the order it happens. Each step owns the decision functions
# whose branches belong to it.
STEPS: tuple[dict[str, Any], ...] = (
    {
        "title": "El paciente escribe",
        "lead": "Cualquier mensaje de texto, antes de que haya una orden en juego.",
        "functions": ("handle", "_decide", "_decide_text"),
    },
    {
        "title": "El paciente pregunta algo en el medio",
        "lead": "Vale en los cinco pasos de recolección. Antes, cualquier texto que no fuera "
        "la respuesta esperada gastaba un intento: dos preguntas razonables y el flujo "
        "derivaba sin contestar ninguna. El modelo clasifica y contesta; el código vuelve a "
        "preguntar lo que faltaba, textual, y no gasta intento. Tope de 3 por paso.",
        "functions": ("_answer_deviation",),
    },
    {
        "title": "Se lee la foto",
        "lead": "Corre en el worker, segundos después del acuse. Sonnet interpreta la orden. "
        "Una lectura sirve si hay al menos una práctica; DNI u obra social ilegibles no "
        "piden otra foto (ADR 0024).",
        "functions": ("process_order_extraction", "_route_extraction"),
    },
    {
        "title": "Se resuelve la obra social",
        "lead": "Cuando la orden no la trae, o trae una que da varias opciones.",
        "functions": ("_decide_verifying_text", "_settle_coverage_with_stored_order"),
    },
    {
        "title": "Compuertas previas a la escritura",
        "lead": "Las prácticas contra Nomen, la obra social contra ObraSoc, el médico contra "
        "NumMedico. Con DRY_RUN=true son informativas y no derivan.",
        "functions": ("_settle_coverage",),
    },
    {
        "title": "La cadena pregunta lo que falta",
        "lead": "Un paso por mensaje: sede, después DNI, después la confirmación.",
        "functions": ("_advance_flow", "_after_dni"),
    },
    {
        "title": "Se elige la sede",
        "lead": "Estado ELIGIENDO_SEDE.",
        "functions": ("_decide_sede_text",),
    },
    {
        "title": "Se pide el DNI",
        "lead": "Estado PIDIENDO_DATOS.",
        "functions": ("_decide_datos_text",),
    },
    {
        "title": "Se confirma el alta",
        "lead": "Estado CONFIRMANDO_ALTA. Es la última compuerta antes de escribir. "
        "El paciente ve la lista de prácticas leídas; nombre, sello y diagnóstico "
        "no se recitan. Un renglón no leído se confirma en el mostrador (ADR 0025).",
        "functions": ("_decide_confirmation_text",),
    },
    {
        "title": "Corrige un dato",
        "lead": "Estado CORRIGIENDO_DATOS. Decir que no a la confirmación ya no deriva: "
        "se le ofrecen los dos datos que él nos dio. La obra social queda afuera a propósito "
        "— cambiarla rehace la cobertura y las compuertas.",
        "functions": ("_decide_correccion_text",),
    },
    {
        "title": "Se escribe en LabWin",
        "lead": "Corre en el worker. Del otro lado hay una escritura real.",
        "functions": ("process_labwin_create",),
    },
)

# (function, position within that function) -> (guard when written, gloss).
LABELS: dict[tuple[str, int], tuple[str, str]] = {
    ("handle", 0): (
        "except Exception",
        "algo rompió al decidir: deriva en vez de dejar al paciente sin respuesta",
    ),
    ("_decide", 0): (
        "message.type == 'image' && message.media_id and self._extraction is not None",
        "manda una foto",
    ),
    ("_decide", 1): ("message.type == 'image'", "manda una foto pero no hay bucket configurado"),
    ("_decide", 2): (
        "message.type != 'text' or not message.text",
        "manda un audio, un video o algo que no es texto",
    ),
    ("_decide", 3): ("injected", "el texto parece un intento de manipular al agente"),
    ("_decide", 4): (
        "state == ConversationState.EXTRAYENDO",
        "escribe mientras se está leyendo su foto",
    ),
    ("_decide", 5): (
        "state == ConversationState.CARGANDO_LABWIN",
        "escribe mientras se está cargando el alta",
    ),
    ("_decide", 6): (
        "state in (ConversationState.INICIO, ConversationState.CONSULTA_GENERAL) and "
        "detect_order_intent(message.text)",
        "anuncia que tiene una orden",
    ),
    ("_decide", 7): ("state not in LLM_STATES", "estado sin cablear (solo los de pago, F4)"),
    ("_decide_text", 0): (
        "self._llm is None or tenant_config is None",
        "el modelo no está configurado",
    ),
    ("_decide_text", 1): (
        "proposal.intent == 'pedir_humano'",
        "el modelo dice que corresponde una persona",
    ),
    ("_decide_text", 2): (
        "proposal.intent == 'fuera_de_alcance'",
        "el tema no es del laboratorio: declina y sigue esperando, sin derivar",
    ),
    ("_decide_text", 3): ("", "el modelo contesta la consulta"),
    ("_decide_text", 4): ("except Exception", "falló la llamada al modelo"),
    ("_answer_deviation", 0): (
        "",
        "era una pregunta: la contesta y vuelve a preguntar lo que faltaba, sin gastar intento",
    ),
    ("_decide_correccion_text", 0): (
        "field is None && attempts < MAX_ATTEMPTS['corregir']",
        "no dijo cuál de los dos quiere cambiar: repregunta",
    ),
    ("_decide_correccion_text", 1): (
        "field is None",
        "sigue sin quedar claro qué quiere cambiar, tercer intento",
    ),
    ("process_order_extraction", 0): ("except Exception", "falló el pipeline de lectura"),
    ("_route_extraction", 0): (
        "unreadable && attempts < MAX_ATTEMPTS['foto']",
        "no es una orden o no hay prácticas: pide otra foto",
    ),
    ("_route_extraction", 1): (
        "unreadable",
        "sigue sin prácticas o no es una orden, segundo intento",
    ),
    ("_route_extraction", 2): ("not insurer", "la orden no menciona obra social: la pregunta"),
    ("_route_extraction", 3): (
        "match is not None and match.candidates",
        "la sigla da varias opciones: pide elegir",
    ),
    ("_route_extraction", 4): ("", "la obra social no figura en la planilla"),
    ("_decide_verifying_text", 0): (
        "candidates && except Exception",
        "está eligiendo entre opciones y se cayó la planilla",
    ),
    ("_decide_verifying_text", 1): (
        "candidates && attempts < MAX_ATTEMPTS['obra_social']",
        "no se reconoce cuál eligió: vuelve a mostrarle las opciones",
    ),
    ("_decide_verifying_text", 2): (
        "candidates",
        "sigue sin reconocerse cuál eligió, tercer intento",
    ),
    ("_decide_verifying_text", 3): ("_is_particular_reply(text)", "dice que es particular"),
    ("_decide_verifying_text", 4): ("except Exception", "se cayó la planilla de coberturas"),
    ("_decide_verifying_text", 5): (
        "match is not None and match.candidates",
        "lo que dijo da varias opciones: pide elegir",
    ),
    ("_decide_verifying_text", 6): ("", "lo que dijo no figura entre las coberturas"),
    ("_settle_coverage_with_stored_order", 0): (
        "extraction is None",
        "no hay extracción guardada contra la cual validar",
    ),
    ("_settle_coverage", 0): (
        "except GatesUnavailable && not self._gates_report_only",
        "las tablas de LabWin no responden",
    ),
    ("_settle_coverage", 1): (
        "report is not None and report.critical && not self._gates_report_only",
        "una compuerta encontró algo crítico",
    ),
    ("_settle_coverage", 2): ("", "valida todo: sigue la cadena"),
    ("_advance_flow", 0): ("sede_id is None", "falta la sede: la pregunta"),
    ("_advance_flow", 1): ("dni is None", "falta el DNI: lo pide"),
    ("_after_dni", 0): (
        "self._write_order is not None",
        "está todo: muestra las prácticas y pide la confirmación",
    ),
    ("_after_dni", 1): ("", "está todo pero la escritura no está cableada: cierra sin escribir"),
    ("_decide_sede_text", 0): (
        "sede is None && attempts < MAX_ATTEMPTS['sede']",
        "no se reconoce la sede: repregunta",
    ),
    ("_decide_sede_text", 1): ("sede is None", "sigue sin reconocerse, tercer intento"),
    ("_decide_datos_text", 0): (
        "dni is None && attempts < MAX_ATTEMPTS['dni']",
        "no aparece un DNI en el texto: repregunta",
    ),
    ("_decide_datos_text", 1): ("dni is None", "sigue sin aparecer, tercer intento"),
    ("_decide_confirmation_text", 0): (
        "q in _CONFIRM_YES && order_id is None or sede_id is None",
        "dice que sí, pero falta la orden o la sede",
    ),
    ("_decide_confirmation_text", 1): ("q in _CONFIRM_YES", "confirma: se encola la escritura"),
    ("_decide_confirmation_text", 2): (
        "q in _CONFIRM_NO",
        "dice que no: le pregunta qué quiere cambiar, ya no deriva",
    ),
    ("_decide_confirmation_text", 3): (
        "attempts < MAX_ATTEMPTS['confirmar']",
        "no se entiende si es sí o no: repregunta",
    ),
    ("_decide_confirmation_text", 4): ("", "sigue sin entenderse, tercer intento"),
    ("process_labwin_create", 0): (
        "order is None or conversation is None or sede is None or (not order.extraction)",
        "no se encuentra la orden, la conversación o la sede",
    ),
    ("process_labwin_create", 1): ("except Exception", "la extracción guardada no es válida"),
    ("process_labwin_create", 2): (
        "dry_run",
        "DRY_RUN: no escribe, y el cierre no lo dice al revés",
    ),
    ("process_labwin_create", 3): ("except LabWinError", "LabWin rechazó la escritura"),
    ("process_labwin_create", 4): ("except Exception", "error inesperado al escribir"),
    ("process_labwin_create", 5): ("", "la orden queda creada"),
}

# What each outcome means for the patient, which is what the colour encodes.
ADVANCES = {
    "EXTRAYENDO",
    "VERIFICANDO_COBERTURA",
    "ELIGIENDO_SEDE",
    "PIDIENDO_DATOS",
    "CONFIRMANDO_ALTA",
    "CARGANDO_LABWIN",
    "CONFIRMADA",
    "ESPERANDO_ORDEN",
}


def e(value: Any) -> str:
    return html.escape(str(value), quote=True)


# -- the tree -----------------------------------------------------------------


def _outcome(leaf: dict) -> tuple[str, str, str]:
    """(css class, label, tooltip) for where a branch leaves the patient."""
    if leaf["derive"]:
        return "out out-derive", "deriva a una persona", leaf["reason"] or ""
    target = leaf["target_state"]
    if target and target in ADVANCES:
        return "out out-go", target, "avanza el flujo"
    if target:
        return "out out-back", target, "vuelve a la charla general"
    return "out out-stay", "sigue esperando", "no cambia de estado"


def _branch(leaf: dict, key: tuple[str, int]) -> str:
    known = LABELS.get(key)
    guard_now = " && ".join(leaf["guards"])
    stale = ""
    if known is None:
        label = guard_now or "si no aplicó ninguna de las anteriores"
        stale = '<span class="flag">sin glosa</span>'
    else:
        guard_then, label = known
        if guard_then != guard_now:
            stale = f'<span class="flag">la condición cambió: <code>{e(guard_now)}</code></span>'

    if leaf["reply_kind"] == "unknown":
        # A gap in the exporter has to look like a gap on the page, the same way
        # an unglossed branch does. It used to pass as a branch with no message.
        stale += '<span class="flag">el exportador no reconoció esta respuesta</span>'

    css, out_label, tip = _outcome(leaf)
    say = ""
    if leaf["reply"]:
        text = leaf["reply"]
        if len(text) > 190:
            text = text[:190].rstrip() + "…"
        say = f'<p class="say">{e(text)}</p>'
        if leaf["reply_kind"] == "llm_or_fixed":
            say += '<p class="say say-llm">Ese texto sale solo si el modelo no escribe nada.</p>'
    elif leaf["reply_kind"] == "runtime":
        say = '<p class="say say-llm">Lo que escriba el modelo.</p>'
    elif leaf["reply_kind"] == "composed":
        say = '<p class="say say-llm">El cierre, armado con la cobertura y la sede.</p>'

    return f"""<li class="branch">
  <div class="branch-head">
    <span class="cond">{e(label)}</span>{stale}
    <span class="{css}" title="{e(tip)}">{e(out_label)}</span>
  </div>
  {say}
</li>"""


def _step(index: int, step: dict, by_function: dict[str, list[dict]]) -> str:
    branches = []
    for name in step["functions"]:
        for position, leaf in enumerate(by_function.get(name, [])):
            branches.append(_branch(leaf, (name, position)))
    derive_count = sum(
        1 for name in step["functions"] for leaf in by_function.get(name, []) if leaf["derive"]
    )
    total = len(branches)
    tally = f"{total} salidas"
    if derive_count:
        tally += f" · <strong>{derive_count} derivan</strong>"
    return f"""<li class="step">
  <div class="step-mark" aria-hidden="true">{index}</div>
  <div class="step-body">
    <h2>{e(step["title"])}</h2>
    <p class="lead">{e(step["lead"])}</p>
    <p class="tally">{tally}</p>
    <ul class="branches">{"".join(branches)}</ul>
  </div>
</li>"""


def _unplaced(doc: dict, by_function: dict[str, list[dict]]) -> str:
    claimed = {name for step in STEPS for name in step["functions"]}
    missing = sorted(set(by_function) - claimed)
    if not missing:
        return ""
    rows = "".join(
        f"<li><code>{e(name)}</code> — {len(by_function[name])} salidas</li>" for name in missing
    )
    return f"""<section class="unplaced">
  <h2>Sin ubicar en el árbol</h2>
  <p>Estas funciones deciden cosas y ningún paso de arriba las reclama. Es un hueco de esta
  página, no del agente: hay que agregarlas a <code>STEPS</code>.</p>
  <ul>{rows}</ul>
</section>"""


# -- the journey figure -------------------------------------------------------

JOURNEY = (
    ("Llega la foto", "EXTRAYENDO"),
    ("¿Cuál es tu obra social?", "VERIFICANDO_COBERTURA"),
    ("¿En qué sede te atendés?", "ELIGIENDO_SEDE"),
    ("¿Me pasás tu DNI?", "PIDIENDO_DATOS"),
    ("¿Confirmo el alta?", "CONFIRMANDO_ALTA"),
    ("Se escribe en LabWin", "CARGANDO_LABWIN"),
    ("Orden registrada", "CONFIRMADA"),
)


def _journey_svg() -> str:
    box_w, gap, box_h, top = 150, 30, 70, 92
    highlight = {"ELIGIENDO_SEDE", "PIDIENDO_DATOS"}

    boxes, arrows, marks = [], [], []
    for i, (question, state) in enumerate(JOURNEY):
        x = 15 + i * (box_w + gap)
        emphasis = ' class="hl"' if state in highlight else ""
        boxes.append(
            f"<g{emphasis}>"
            f'<rect x="{x}" y="{top}" width="{box_w}" height="{box_h}" rx="3"/>'
            f'<text class="q" x="{x + box_w / 2}" y="{top + 28}">{e(question)}</text>'
            f'<text class="st" x="{x + box_w / 2}" y="{top + 50}">{e(state)}</text>'
            "</g>"
        )
        if i:
            arrows.append(
                f'<line x1="{x - gap + 4}" y1="{top + box_h / 2}" x2="{x - 6}" '
                f'y2="{top + box_h / 2}" marker-end="url(#tip)"/>'
            )
        if state in highlight:
            marks.append(x + box_w / 2)

    a, b = marks[0], marks[1]
    tie = (
        f'<path class="tie" d="M{a} {top + box_h + 6} V{top + box_h + 24} H{b} '
        f'V{top + box_h + 6}"/>'
        f'<text class="tie-label" x="{(a + b) / 2}" y="{top + box_h + 44}">'
        "la sede se pregunta antes que el DNI, al revés de lo que sugieren los nombres</text>"
    )

    return f"""<figure class="fig">
<svg viewBox="0 0 1260 225" role="img" preserveAspectRatio="xMidYMid meet"
     aria-label="El recorrido de una orden: siete pasos, cada uno en su propio estado.
     La sede se pregunta en el tercer paso y el DNI en el cuarto, aunque el estado
     PIDIENDO_DATOS suene previo a ELIGIENDO_SEDE.">
  <defs>
    <marker id="tip" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6"
            markerHeight="6" orient="auto-start-reverse">
      <path d="M0 0 L10 5 L0 10 z" fill="currentColor"/>
    </marker>
  </defs>
  <text class="cap" x="15" y="28">Si todo sale bien</text>
  <text class="cap2" x="15" y="50">Un paso, un estado, una pregunta.</text>
  {"".join(boxes)}
  {"".join(arrows)}
  {tie}
</svg>
<figcaption>El camino sin tropiezos. Todo lo que puede desviarlo está en el árbol de
abajo.</figcaption>
</figure>"""


# -- page ---------------------------------------------------------------------

CSS = """
:root{
  --ground:#eef2f1; --surface:#fbfdfc; --sunk:#e4eae8;
  --ink:#0e1719; --ink-soft:#3d4d4e; --muted:#65787a;
  --line:#cfdad8; --line-soft:#dfe7e5;
  --accent:#0a6159; --accent-soft:#d7e8e5;
  --derive:#9d4420; --derive-soft:#f4e2d8;
  --warn:#8a6414; --warn-soft:#f6ecd4;
}
@media (prefers-color-scheme:dark){
  :root:not([data-theme="light"]){
    --ground:#0d1314; --surface:#141d1f; --sunk:#101819;
    --ink:#e2eae9; --ink-soft:#b3c2c1; --muted:#889b9a;
    --line:#27383a; --line-soft:#1e2c2e;
    --accent:#4fb3a5; --accent-soft:#12302d;
    --derive:#e08c60; --derive-soft:#341f14;
    --warn:#d3ab5a; --warn-soft:#2b2413;
  }
}
:root[data-theme="dark"]{
  --ground:#0d1314; --surface:#141d1f; --sunk:#101819;
  --ink:#e2eae9; --ink-soft:#b3c2c1; --muted:#889b9a;
  --line:#27383a; --line-soft:#1e2c2e;
  --accent:#4fb3a5; --accent-soft:#12302d;
  --derive:#e08c60; --derive-soft:#341f14;
  --warn:#d3ab5a; --warn-soft:#2b2413;
}

*{box-sizing:border-box}
body{margin:0; background:var(--ground); color:var(--ink);
  font-family:"IBM Plex Sans","Helvetica Neue",Arial,sans-serif; font-size:16px; line-height:1.55}
code{font-family:"IBM Plex Mono",ui-monospace,Menlo,monospace; font-size:.88em}
h1,h2{font-family:"IBM Plex Sans Condensed","IBM Plex Sans",sans-serif; font-weight:600;
  text-wrap:balance; line-height:1.2; margin:0}
:focus-visible{outline:2px solid var(--accent); outline-offset:2px}

.wrapper{max-width:960px; margin:0 auto; padding:0 22px 90px}
header.top{padding:52px 0 28px}
header.top h1{font-size:clamp(27px,4vw,40px); letter-spacing:-.01em}
header.top .sub{color:var(--ink-soft); max-width:62ch; margin:12px 0 0}
header.top .stamp{margin:18px 0 0; font-size:13px; color:var(--muted)}

.headline{display:flex; gap:20px; align-items:baseline; flex-wrap:wrap;
  background:var(--derive-soft); border-left:3px solid var(--derive);
  padding:16px 20px; margin:26px 0 0}
.headline .big{font-family:"IBM Plex Sans Condensed",sans-serif; font-size:38px; font-weight:600;
  color:var(--derive); margin:0; white-space:nowrap; font-variant-numeric:tabular-nums}
.headline p{margin:0; max-width:56ch}

.fig{margin:30px 0 6px; padding:0}
.fig svg{width:100%; height:auto; color:var(--ink); display:block}
.fig rect{fill:var(--surface); stroke:var(--line); stroke-width:1.5}
.fig .hl rect{fill:var(--accent-soft); stroke:var(--accent); stroke-width:2}
.fig line{stroke:currentColor; stroke-width:1.5}
.fig text{fill:currentColor}
.fig .q{font-size:13px; text-anchor:middle}
.fig .st{font-size:10.5px; text-anchor:middle; fill:var(--muted);
  font-family:"IBM Plex Mono",monospace}
.fig .cap{font-size:16px; font-weight:600; font-family:"IBM Plex Sans Condensed",sans-serif}
.fig .cap2{font-size:12.5px; fill:var(--muted)}
.fig .tie{fill:none; stroke:var(--accent); stroke-width:1.5; stroke-dasharray:4 3}
.fig .tie-label{font-size:12px; text-anchor:middle; fill:var(--accent)}
.fig figcaption{font-size:14px; color:var(--muted); max-width:70ch; margin-top:8px}

ol.tree{list-style:none; margin:34px 0 0; padding:0}
.step{display:grid; grid-template-columns:36px 1fr; gap:16px; position:relative;
  padding-bottom:30px}
.step:not(:last-child)::before{content:""; position:absolute; left:17px; top:36px; bottom:0;
  width:2px; background:var(--line)}
.step-mark{width:36px; height:36px; border-radius:50%; background:var(--accent);
  color:var(--ground); display:grid; place-items:center; font-weight:600; font-size:15px;
  font-family:"IBM Plex Mono",monospace; position:relative; z-index:1}
.step-body{min-width:0; padding-top:4px}
.step-body h2{font-size:21px}
.lead{margin:5px 0 0; color:var(--ink-soft); font-size:14.5px; max-width:64ch}
.tally{margin:8px 0 10px; font-size:12px; text-transform:uppercase; letter-spacing:.06em;
  color:var(--muted)}
.tally strong{color:var(--derive); font-weight:600}

ul.branches{list-style:none; margin:0; padding:0; display:flex; flex-direction:column; gap:2px}
.branch{position:relative; padding:9px 0 9px 20px; border-top:1px solid var(--line-soft)}
.branch::before{content:""; position:absolute; left:0; top:19px; width:12px; height:2px;
  background:var(--line)}
.branch-head{display:flex; gap:10px; align-items:baseline; flex-wrap:wrap}
.cond{flex:1 1 260px; min-width:0; font-size:15px}
.out{font-size:12.5px; padding:2px 10px; border-radius:2px; white-space:nowrap;
  font-family:"IBM Plex Mono",monospace}
.out-go{background:var(--accent-soft); color:var(--accent)}
.out-derive{background:var(--derive-soft); color:var(--derive)}
.out-back{background:var(--sunk); color:var(--ink-soft)}
.out-stay{background:var(--sunk); color:var(--muted)}
.say{margin:6px 0 0; padding:7px 12px; background:var(--sunk); border-left:2px solid var(--line);
  font-size:14px; color:var(--ink-soft); max-width:66ch; white-space:pre-wrap}
.say-llm{font-style:italic; color:var(--muted)}
.flag{font-size:11.5px; padding:1px 8px; background:var(--warn-soft); color:var(--warn);
  border-radius:2px}

.unplaced{margin-top:30px; padding:18px 20px; background:var(--warn-soft);
  border-left:3px solid var(--warn)}
.unplaced h2{font-size:18px}
.unplaced ul{margin:8px 0 0; padding-left:20px}

footer{margin-top:46px; padding-top:18px; border-top:1px solid var(--line);
  font-size:13.5px; color:var(--muted)}
footer p{max-width:70ch}
@media (prefers-reduced-motion:reduce){*{animation:none!important; transition:none!important}}
@media (max-width:620px){
  .step{grid-template-columns:26px 1fr; gap:12px}
  .step:not(:last-child)::before{left:12px; top:28px}
  .step-mark{width:26px; height:26px; font-size:13px}
  .headline{flex-direction:column; gap:6px}
}
"""


def render(doc: dict) -> str:
    by_function: dict[str, list[dict]] = defaultdict(list)
    for leaf in doc["leaves"]:
        by_function[leaf["function"]].append(leaf)
    for leaves in by_function.values():
        leaves.sort(key=lambda leaf: leaf["order"])

    steps = "".join(_step(i, step, by_function) for i, step in enumerate(STEPS, start=1))
    counts = doc["counts"]
    percent = round(100 * counts["derivations"] / counts["leaves"])
    sha = doc["generated_from"]["sha"]

    return f"""<title>Árbol de decisiones del agente</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500&family=IBM+Plex+Sans+Condensed:wght@600&family=IBM+Plex+Sans:wght@400;500&display=swap">
<style>{CSS}</style>
<div class="wrapper">
  <header class="top">
    <h1>Árbol de decisiones del agente</h1>
    <p class="sub">Todo lo que el agente puede decidir con un paciente, paso por paso.
    Generado desde el código, no dibujado a mano.</p>
    <p class="stamp">Commit <code>{e(sha)}</code> · se regenera con
    <code>export_flow</code> + <code>render_flow</code>.</p>
    <div class="headline">
      <p class="big">{counts["derivations"]} de {counts["leaves"]}</p>
      <p>salidas terminan derivando a una persona — el {percent}%. En el árbol son las
      marcadas en naranja.</p>
    </div>
  </header>
  {_journey_svg()}
  <ol class="tree">{steps}</ol>
  {_unplaced(doc, by_function)}
  <footer>
    <p>Esta página es un espejo del código en <code>{e(sha)}</code>. Si algo acá no coincide
    con lo que hace el agente, el bug está en el exportador y se arregla ahí. El detalle
    completo de cada salida —guarda en Python, línea, efectos sobre el contexto— vive en
    <code>docs/flow/flow.json</code>.</p>
  </footer>
</div>"""


def main() -> None:
    doc = json.loads(INPUT_PATH.read_text(encoding="utf-8"))
    OUTPUT_PATH.write_text(render(doc), encoding="utf-8")
    print(f"wrote {OUTPUT_PATH.relative_to(REPO)} ({OUTPUT_PATH.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
