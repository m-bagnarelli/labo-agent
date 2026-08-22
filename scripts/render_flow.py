"""Render docs/flow/flow.json as the flow map page.

Reads only the exported JSON — never the source — so what the page shows and
what the exporter found cannot drift. Run `python -m scripts.export_flow`
first, then this.

    python -m scripts.render_flow
"""

import html
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
INPUT_PATH = REPO / "docs" / "flow" / "flow.json"
OUTPUT_PATH = REPO / "docs" / "flow" / "index.html"

# The three ways a turn can begin. Everything else in the tree is reached from
# one of these by delegation, which the exporter records, so the grouping below
# is the entry points only — the tree under each is derived.
ENTRY_POINTS = (
    {
        "id": "mensaje",
        "root": "_decide",
        "title": "Llega un mensaje del paciente",
        "trigger": "webhook de Meta → InboundService.handle()",
        "note": (
            "Antes de esto, handle() ya resolvió tres cosas sin consultar el árbol: "
            "descartó el mensaje si el wa_message_id ya estaba (dedupe), interceptó "
            "/reset, y cortó en silencio si la conversación está en manos de un "
            "operador."
        ),
    },
    {
        "id": "extraccion",
        "root": "process_order_extraction",
        "title": "Vuelve el resultado de leer la foto",
        "trigger": "worker del outbox → process_order_extraction()",
        "note": (
            "El paciente ya recibió el acuse cuando mandó la foto. Esta rama corre "
            "segundos después, fuera de la transacción, y aplica su resultado de "
            "forma atómica."
        ),
    },
    {
        "id": "alta",
        "root": "process_labwin_create",
        "title": "Vuelve el resultado del alta en LabWin",
        "trigger": "worker del outbox → process_labwin_create()",
        "note": (
            "Cuatro de sus seis salidas derivan a una persona: es el tramo donde "
            "fallar es más caro, porque del otro lado hay una escritura real."
        ),
    },
)

# The order in which the flow actually asks things, which is not the order the
# state names suggest. Each step is (question, state, pending_question).
JOURNEY = (
    ("Llega la foto", "EXTRAYENDO", None),
    ("¿Cuál es tu obra social?", "VERIFICANDO_COBERTURA", "obra_social"),
    ("¿En qué sede te atendés?", "CONFIRMACION_PACIENTE", "sede"),
    ("¿Me pasás tu DNI?", "PIDIENDO_DATOS", "dni"),
    ("¿Confirmo el alta?", "CONFIRMACION_PACIENTE", "confirmar"),
    ("Se escribe en LabWin", "CARGANDO_LABWIN", None),
    ("Orden registrada", "CONFIRMADA", None),
)

REPLY_KINDS = {
    "constant": ("texto fijo", "El literal exacto que sale, tal cual está en el código."),
    "template": ("plantilla", "Un literal con huecos que se completan al enviar."),
    "inline": ("f-string", "Se arma en la misma rama."),
    "composed": ("compuesto", "Lo arma una función auxiliar a partir de varios fragmentos."),
    "passthrough": ("heredado", "Reusa la respuesta de otra decisión."),
    "handoff": ("derivación", "El texto fijo de handoff.py."),
    "runtime": ("del LLM", "Lo escribe el modelo."),
    "unknown": ("sin clasificar", "El exportador no reconoció la forma. Es un hueco."),
}


def e(value: Any) -> str:
    return html.escape(str(value), quote=True)


# -- pieces -------------------------------------------------------------------


def _state_chip(name: str | None, *, derive: bool = False) -> str:
    if derive:
        return '<span class="chip chip-derive">DERIVADO_HUMANO</span>'
    if not name:
        return '<span class="chip chip-stay">sigue igual</span>'
    return f'<span class="chip chip-move">{e(name)}</span>'


def _guards(guards: list[str]) -> str:
    if not guards:
        return '<p class="guard guard-fallthrough">si no aplicó ninguna de las anteriores</p>'
    return "".join(f'<p class="guard"><code>{e(g)}</code></p>' for g in guards)


def _leaf(leaf: dict, index: int) -> str:
    kind_label, _ = REPLY_KINDS.get(leaf["reply_kind"], ("?", ""))
    classes = "leaf leaf-derive" if leaf["derive"] else "leaf"

    reply = ""
    if leaf["reply"]:
        reply = f'<blockquote class="say">{e(leaf["reply"])}</blockquote>'
    elif leaf["reply_kind"] == "runtime":
        reply = '<blockquote class="say say-llm">La respuesta que escriba el modelo.</blockquote>'
    if leaf["reply_parts"]:
        parts = "".join(f"<li>{e(p)}</li>" for p in leaf["reply_parts"])
        reply += f'<ul class="fragments">{parts}</ul>'

    meta = [f'<span class="k">a dónde va</span> {_state_chip(leaf["target_state"], derive=leaf["derive"])}']
    if leaf["reason"]:
        meta.append(f'<span class="k">motivo</span> <code>{e(leaf["reason"])}</code>')
    if leaf["context_updates"]:
        meta.append(f'<span class="k">context</span> <code>{e(leaf["context_updates"])}</code>')
    for item in leaf["outbox_items"]:
        meta.append(f'<span class="k">encola</span> <code>{e(item)}</code>')

    return f"""<li class="{classes}">
  <div class="leaf-order" aria-hidden="true">{index}</div>
  <div class="leaf-body">
    {_guards(leaf["guards"])}
    {reply}
    <dl class="meta">{"".join(f"<div>{m}</div>" for m in meta)}</dl>
    <p class="src"><code>inbound.py:{leaf["line"]}</code> · respuesta: {e(kind_label)}</p>
  </div>
</li>"""


def _function_block(name: str, leaves: list[dict], delegations: list[dict]) -> str:
    derive_count = sum(1 for leaf in leaves if leaf["derive"])
    tally = f"{len(leaves)} salidas"
    if derive_count:
        tally += f' · <span class="tally-derive">{derive_count} derivan</span>'

    onward = ""
    outgoing = [d for d in delegations if d["function"] == name]
    if outgoing:
        seen: dict[str, list[str]] = defaultdict(list)
        for d in outgoing:
            seen[d["to"]].append(" y ".join(d["guards"]) or "siempre")
        links = "".join(
            f'<li><code>{e(target)}</code> <span class="when">cuando {e(whens[0])}</span></li>'
            for target, whens in seen.items()
        )
        onward = f'<div class="onward"><p class="k">delega en</p><ul>{links}</ul></div>'

    items = "".join(_leaf(leaf, i) for i, leaf in enumerate(leaves, start=1))
    return f"""<section class="fn">
  <h3><code>{e(name)}</code></h3>
  <p class="tally">{tally}</p>
  {onward}
  <ol class="leaves">{items}</ol>
</section>"""


def _reachable(root: str, delegations: list[dict], have: set[str]) -> list[str]:
    """Functions reachable from an entry point, in discovery order."""
    order: list[str] = []
    stack = [root]
    while stack:
        current = stack.pop(0)
        if current in order or current not in have:
            continue
        order.append(current)
        stack.extend(d["to"] for d in delegations if d["function"] == current)
    return order


# -- the journey figure -------------------------------------------------------


def _journey_svg() -> str:
    box_w, gap, box_h, top = 150, 30, 78, 104
    shared = [i for i, (_, state, _) in enumerate(JOURNEY) if state == "CONFIRMACION_PACIENTE"]

    boxes, arrows = [], []
    for i, (question, state, pending) in enumerate(JOURNEY):
        x = 15 + i * (box_w + gap)
        emphasis = ' class="hl"' if i in shared else ""
        boxes.append(
            f'<g{emphasis}>'
            f'<rect x="{x}" y="{top}" width="{box_w}" height="{box_h}" rx="3"/>'
            f'<text class="q" x="{x + box_w / 2}" y="{top + 30}">{e(question)}</text>'
            f'<text class="st" x="{x + box_w / 2}" y="{top + 51}">{e(state)}</text>'
            + (
                f'<text class="pq" x="{x + box_w / 2}" y="{top + 68}">'
                f"pending_question={e(pending)}</text>"
                if pending
                else ""
            )
            + "</g>"
        )
        if i:
            prev = x - gap
            arrows.append(
                f'<line x1="{prev + 4}" y1="{top + box_h / 2}" x2="{x - 6}" '
                f'y2="{top + box_h / 2}" marker-end="url(#tip)"/>'
            )

    a = 15 + shared[0] * (box_w + gap) + box_w / 2
    b = 15 + shared[1] * (box_w + gap) + box_w / 2
    bracket = (
        f'<path class="tie" d="M{a} {top + box_h + 6} V{top + box_h + 30} H{b} '
        f'V{top + box_h + 6}"/>'
        f'<text class="tie-label" x="{(a + b) / 2}" y="{top + box_h + 50}">'
        "un mismo estado responde dos preguntas distintas</text>"
    )

    return f"""<figure class="fig">
<svg viewBox="0 0 1260 250" role="img" preserveAspectRatio="xMidYMid meet"
     aria-label="El recorrido de una orden: siete pasos, donde el tercero y el quinto
     ocurren en el mismo estado CONFIRMACION_PACIENTE y solo los distingue
     pending_question.">
  <defs>
    <marker id="tip" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6"
            markerHeight="6" orient="auto-start-reverse">
      <path d="M0 0 L10 5 L0 10 z" fill="currentColor"/>
    </marker>
  </defs>
  <text class="cap" x="15" y="30">Orden real de las preguntas</text>
  <text class="cap2" x="15" y="52">Los nombres de los estados sugieren otra secuencia.</text>
  {"".join(boxes)}
  {"".join(arrows)}
  {bracket}
</svg>
<figcaption>El paciente contesta sede <em>antes</em> que DNI, aunque
<code>PIDIENDO_DATOS</code> suene previo a <code>CONFIRMACION_PACIENTE</code>. Y ese
último estado atiende dos preguntas — la sede y la confirmación del alta — que solo se
distinguen por <code>context["pending_question"]</code>.</figcaption>
</figure>"""


# -- sections -----------------------------------------------------------------


def _summary(doc: dict) -> str:
    c = doc["counts"]
    pct = round(100 * c["derivations"] / c["leaves"])
    cards = [
        ("estados", c["states"], "de los cuales 2 son de F4 y no están cableados"),
        ("aristas en la FSM", c["fsm_edges"], "transiciones que la tabla declara válidas"),
        ("rutas del router", c["routes"], "cada una con su motivo declarado"),
        ("salidas del árbol", c["leaves"], "cada punto donde el código decide qué contestar"),
    ]
    tiles = "".join(
        f'<div class="tile"><span class="n">{v}</span>'
        f'<span class="l">{e(label)}</span><span class="d">{e(desc)}</span></div>'
        for label, v, desc in cards
    )
    warning = ""
    if c["unknown_replies"]:
        warning = (
            f'<p class="warn">{c["unknown_replies"]} respuestas quedaron sin clasificar: '
            "son huecos del exportador, no del agente.</p>"
        )
    return f"""<section id="resumen">
  <h2>Resumen</h2>
  <div class="headline">
    <p class="big">{c["derivations"]} de {c["leaves"]}</p>
    <p>salidas del árbol terminan derivando a una persona — el <strong>{pct}%</strong>.
    Es la primera cosa a mirar: la red de seguridad está haciendo de camino principal en
    varios tramos.</p>
  </div>
  <div class="tiles">{tiles}</div>
  {warning}
</section>"""


def _states_section(doc: dict) -> str:
    rows = []
    for state in doc["states"]:
        tags = []
        if state["unwired"]:
            tags.append('<span class="tag">sin cablear (F4)</span>')
        if state["human"]:
            tags.append('<span class="tag tag-human">en manos de una persona</span>')
        if state["llm"]:
            tags.append('<span class="tag tag-llm">el LLM contesta acá</span>')
        targets = " ".join(f'<span class="chip chip-move">{e(t)}</span>' for t in state["targets"])
        rows.append(
            f'<tr><th scope="row"><code>{e(state["name"])}</code>'
            f'<div class="tags">{"".join(tags)}</div></th>'
            f'<td>{targets or "—"}</td></tr>'
        )
    return f"""<section id="estados">
  <h2>Estados y transiciones</h2>
  <p>La tabla de <code>VALID_TRANSITIONS</code>, tal como está hoy. Desde la auditoría
  (ADR&nbsp;0017) una arista que no figure acá <strong>deriva</strong> en vez de saltearse en
  silencio, y la app no arranca si el router emite algo que esta tabla no declara.</p>
  <p class="aside">Además de lo listado, <code>DERIVADO_HUMANO</code> y
  <code>CONTROLADO_POR_HUMANO</code> son alcanzables desde cualquier estado — son
  transversales y por eso no aparecen en cada fila.</p>
  <div class="scroll">
    <table>
      <thead><tr><th scope="col">estado</th><th scope="col">puede pasar a</th></tr></thead>
      <tbody>{"".join(rows)}</tbody>
    </table>
  </div>
</section>"""


def _entry_points(doc: dict) -> str:
    by_function: dict[str, list[dict]] = defaultdict(list)
    for leaf in doc["leaves"]:
        by_function[leaf["function"]].append(leaf)
    for leaves in by_function.values():
        leaves.sort(key=lambda leaf: leaf["order"])

    blocks = []
    for entry in ENTRY_POINTS:
        names = _reachable(entry["root"], doc["delegations"], set(by_function))
        functions = "".join(
            _function_block(name, by_function[name], doc["delegations"]) for name in names
        )
        blocks.append(
            f"""<section id="{e(entry["id"])}">
  <h2>{e(entry["title"])}</h2>
  <p class="trigger"><code>{e(entry["trigger"])}</code></p>
  <p>{e(entry["note"])}</p>
  {functions}
</section>"""
        )
    return "".join(blocks)


def _layers(doc: dict) -> str:
    layers = doc["layers"]
    coverage = layers["coverage"]
    gates = layers["gates"]
    vocabulary = layers["vocabulary"]

    findings = "".join(
        f'<tr><td><code>{e(f.get("item"))}</code></td>'
        f'<td><span class="tag tag-{e(f.get("level"))}">{e(f.get("level"))}</span></td>'
        f'<td><code>{e(f.get("detail"))}</code></td>'
        f'<td class="num"><code>gates.py:{f["line"]}</code></td></tr>'
        for f in gates["findings"]
    )
    phrases = "".join(f"<li><code>{e(p)}</code></li>" for p in layers["order_intent"]["phrases"])
    categories = "".join(
        f'<li><code>{e(name)}</code> <span class="when">{len(patterns)} patrones</span></li>'
        for name, patterns in layers["injection"]["categories"].items()
    )
    yes = ", ".join(f"<code>{e(v)}</code>" for v in vocabulary["confirm_yes"])
    no = ", ".join(f"<code>{e(v)}</code>" for v in vocabulary["confirm_no"])

    return f"""<section id="capas">
  <h2>Lo que decide fuera del router</h2>
  <p>Estas capas no mueven de estado, pero eligen el resultado que el router después
  aplica. Están acá porque son parte del árbol aunque no figuren en la FSM.</p>

  <section class="fn">
    <h3>Cobertura: cómo se resuelve la obra social</h3>
    <p>Cadena determinística y ordenada. Se corta en el primer paso que resuelve.</p>
    <ol class="chain">
      <li><strong>Exacta</strong> sobre nombre o sigla. Si la sigla la comparten varias
      filas, no adivina: las ofrece como candidatas.</li>
      <li><strong>Prefijo</strong>, para nombres cortos. Consultas de menos de 3
      caracteres nunca entran acá.</li>
      <li><strong>Fuzzy</strong> con <code>difflib</code>, corte
      <code>{coverage["fuzzy_cutoff"]}</code>, hasta
      <code>{coverage["max_candidates"]}</code> candidatas.</li>
    </ol>
    <p class="aside">Sin coincidencia no se inventa cobertura: deriva.</p>
  </section>

  <section class="fn">
    <h3>Compuertas previas a la escritura</h3>
    <p>Un hallazgo <code>critical</code> manda la orden a una persona. Con
    <code>DRY_RUN=true</code> son informativas: se registran en
    <code>orders.validated_data</code> pero no derivan.</p>
    <div class="scroll">
      <table>
        <thead><tr><th scope="col">campo</th><th scope="col">nivel</th>
        <th scope="col">detalle</th><th scope="col">dónde</th></tr></thead>
        <tbody>{findings}</tbody>
      </table>
    </div>
  </section>

  <section class="fn">
    <h3>Detección de intención de orden</h3>
    <p>Frases curadas, no el modelo: un falso positivo secuestra una charla normal.</p>
    <ul class="wrap">{phrases}</ul>
  </section>

  <section class="fn">
    <h3>Refusal ante inyección de prompt</h3>
    <p>Corre antes del LLM y nunca escala (ADR&nbsp;0008).</p>
    <ul class="wrap">{categories}</ul>
  </section>

  <section class="fn">
    <h3>Vocabulario y reintentos</h3>
    <p><strong>{vocabulary["max_attempts"]} intentos</strong> antes de derivar, en foto
    ilegible, DNI y sede.</p>
    <p class="pair"><span class="k">sí</span> {yes}</p>
    <p class="pair"><span class="k">no</span> {no}</p>
  </section>
</section>"""


def _derivations(doc: dict) -> str:
    rows = "".join(
        f'<tr><td><code>{e(leaf["reason"])}</code></td>'
        f'<td><code>{e(leaf["function"])}</code></td>'
        f'<td class="num"><code>inbound.py:{leaf["line"]}</code></td></tr>'
        for leaf in doc["leaves"]
        if leaf["derive"]
    )
    return f"""<section id="derivaciones">
  <h2>Por dónde se cae un paciente</h2>
  <p>Las {doc["counts"]["derivations"]} salidas que terminan en <code>DERIVADO_HUMANO</code>,
  con el motivo que queda en el log. Ojo: hoy ese motivo <strong>solo se loguea</strong> —
  no se persiste, así que en el panel el operador no ve por qué llegó el caso.</p>
  <div class="scroll">
    <table>
      <thead><tr><th scope="col">motivo</th><th scope="col">función</th>
      <th scope="col">dónde</th></tr></thead>
      <tbody>{rows}</tbody>
    </table>
  </div>
</section>"""


def _texts(doc: dict) -> str:
    groups: dict[str, list[dict]] = defaultdict(list)
    for text in doc["patient_texts"]:
        groups[text["file"]].append(text)
    blocks = []
    for path, texts in groups.items():
        items = "".join(
            f'<div class="text-item"><code>{e(t["name"])}</code>'
            f'<blockquote class="say">{e(t["text"])}</blockquote></div>'
            for t in texts
        )
        blocks.append(f'<section class="fn"><h3><code>{e(path)}</code></h3>{items}</section>')
    return f"""<section id="textos">
  <h2>Todo lo que puede leer un paciente</h2>
  <p>Los literales, juntos. Es la superficie de producto del agente y hoy vive repartida
  en cuatro archivos.</p>
  {"".join(blocks)}
</section>"""


# -- page ---------------------------------------------------------------------

CSS = """
:root{
  --ground:#eef2f1; --surface:#fbfdfc; --sunk:#e4eae8;
  --ink:#0e1719; --ink-soft:#3d4d4e; --muted:#65787a;
  --line:#cfdad8; --line-soft:#dfe7e5;
  --accent:#0a6159; --accent-soft:#d7e8e5;
  --derive:#9d4420; --derive-soft:#f4e2d8;
  --warn:#8a6414;
}
@media (prefers-color-scheme:dark){
  :root:not([data-theme="light"]){
    --ground:#0d1314; --surface:#141d1f; --sunk:#101819;
    --ink:#e2eae9; --ink-soft:#b3c2c1; --muted:#889b9a;
    --line:#27383a; --line-soft:#1e2c2e;
    --accent:#4fb3a5; --accent-soft:#12302d;
    --derive:#e08c60; --derive-soft:#341f14;
    --warn:#d3ab5a;
  }
}
:root[data-theme="dark"]{
  --ground:#0d1314; --surface:#141d1f; --sunk:#101819;
  --ink:#e2eae9; --ink-soft:#b3c2c1; --muted:#889b9a;
  --line:#27383a; --line-soft:#1e2c2e;
  --accent:#4fb3a5; --accent-soft:#12302d;
  --derive:#e08c60; --derive-soft:#341f14;
  --warn:#d3ab5a;
}

*{box-sizing:border-box}
body{
  margin:0; background:var(--ground); color:var(--ink);
  font-family:"IBM Plex Sans","Helvetica Neue",Arial,sans-serif;
  font-size:16px; line-height:1.6;
}
code,.mono{font-family:"IBM Plex Mono",ui-monospace,SFMono-Regular,Menlo,monospace}
h1,h2,h3{font-family:"IBM Plex Sans Condensed","IBM Plex Sans",sans-serif;
  font-weight:600; text-wrap:balance; line-height:1.2; margin:0}
a{color:var(--accent)}
:focus-visible{outline:2px solid var(--accent); outline-offset:2px}

.wrapper{max-width:1180px; margin:0 auto; padding:0 24px 96px}
header.top{padding:56px 0 32px; border-bottom:1px solid var(--line)}
header.top h1{font-size:clamp(28px,4vw,42px); letter-spacing:-.01em}
header.top .sub{color:var(--muted); max-width:66ch; margin:12px 0 0}
header.top .stamp{margin:20px 0 0; font-size:13px; color:var(--muted)}

nav.toc{position:sticky; top:0; z-index:5; background:var(--ground);
  border-bottom:1px solid var(--line); padding:10px 0; margin-bottom:8px}
nav.toc ul{display:flex; flex-wrap:wrap; gap:6px 18px; list-style:none; margin:0; padding:0}
nav.toc a{font-size:13px; text-decoration:none; color:var(--ink-soft);
  text-transform:uppercase; letter-spacing:.06em}
nav.toc a:hover{color:var(--accent)}

section[id]{padding-top:44px; scroll-margin-top:60px}
section[id] > h2{font-size:26px; padding-bottom:10px; border-bottom:2px solid var(--ink);
  margin-bottom:18px}
section p{max-width:70ch}
.aside{color:var(--muted); font-size:14.5px}
.trigger{margin:0 0 4px}
.trigger code{background:var(--sunk); padding:3px 8px; border-radius:3px; font-size:13.5px}

.headline{display:flex; gap:24px; align-items:baseline; flex-wrap:wrap;
  background:var(--derive-soft); border-left:3px solid var(--derive);
  padding:20px 24px; margin-bottom:24px}
.headline .big{font-family:"IBM Plex Sans Condensed",sans-serif; font-size:44px;
  font-weight:600; color:var(--derive); margin:0; white-space:nowrap;
  font-variant-numeric:tabular-nums}
.headline p{margin:0}

.tiles{display:grid; grid-template-columns:repeat(auto-fit,minmax(190px,1fr)); gap:1px;
  background:var(--line); border:1px solid var(--line)}
.tile{background:var(--surface); padding:16px 18px; display:flex; flex-direction:column; gap:2px}
.tile .n{font-family:"IBM Plex Sans Condensed",sans-serif; font-size:30px; font-weight:600;
  font-variant-numeric:tabular-nums; line-height:1.1}
.tile .l{font-size:13px; text-transform:uppercase; letter-spacing:.06em; color:var(--ink-soft)}
.tile .d{font-size:13px; color:var(--muted); line-height:1.4}
.warn{color:var(--warn); font-weight:500}

.fig{margin:28px 0; padding:0}
.fig svg{width:100%; height:auto; color:var(--ink); display:block}
.fig rect{fill:var(--surface); stroke:var(--line); stroke-width:1.5}
.fig .hl rect{fill:var(--accent-soft); stroke:var(--accent); stroke-width:2}
.fig line{stroke:currentColor; stroke-width:1.5}
.fig text{fill:currentColor}
.fig .q{font-size:13px; text-anchor:middle; font-family:"IBM Plex Sans",sans-serif}
.fig .st{font-size:10.5px; text-anchor:middle; fill:var(--muted);
  font-family:"IBM Plex Mono",monospace}
.fig .pq{font-size:9.5px; text-anchor:middle; fill:var(--accent);
  font-family:"IBM Plex Mono",monospace}
.fig .cap{font-size:16px; font-weight:600; font-family:"IBM Plex Sans Condensed",sans-serif}
.fig .cap2{font-size:12.5px; fill:var(--muted)}
.fig .tie{fill:none; stroke:var(--accent); stroke-width:1.5; stroke-dasharray:4 3}
.fig .tie-label{font-size:12px; text-anchor:middle; fill:var(--accent)}
.fig figcaption{font-size:14px; color:var(--muted); max-width:76ch; margin-top:10px}

.fn{background:var(--surface); border:1px solid var(--line); padding:20px 22px; margin:18px 0}
.fn h3{font-size:18px; margin-bottom:6px}
.fn h3 code{font-size:16px}
.tally{font-size:13px; color:var(--muted); text-transform:uppercase; letter-spacing:.05em;
  margin:0 0 14px}
.tally-derive{color:var(--derive)}
.onward{background:var(--sunk); padding:12px 16px; margin-bottom:16px}
.onward ul{margin:4px 0 0; padding-left:18px}
.onward li{font-size:14px}
.when{color:var(--muted); font-size:13px}

ol.leaves{list-style:none; margin:0; padding:0; display:flex; flex-direction:column; gap:12px}
.leaf{display:grid; grid-template-columns:34px 1fr; gap:12px;
  border-left:2px solid var(--line); padding:10px 0 10px 12px}
.leaf-derive{border-left-color:var(--derive)}
.leaf-order{font-family:"IBM Plex Mono",monospace; font-size:12px; color:var(--muted);
  background:var(--sunk); width:26px; height:26px; display:grid; place-items:center;
  border-radius:50%; font-variant-numeric:tabular-nums}
.leaf-derive .leaf-order{background:var(--derive-soft); color:var(--derive)}
.leaf-body{min-width:0}
.guard{margin:0 0 6px; font-size:14px}
.guard code{background:var(--sunk); padding:2px 6px; word-break:break-word}
.guard-fallthrough{color:var(--muted); font-style:italic}
.say{margin:8px 0; padding:9px 14px; background:var(--sunk);
  border-left:2px solid var(--accent); font-size:14.5px; white-space:pre-wrap}
.say-llm{font-style:italic; color:var(--muted); border-left-color:var(--line)}
.fragments{margin:6px 0 0; padding-left:20px; font-size:13.5px; color:var(--ink-soft)}
.fragments li{margin-bottom:3px}
.meta{margin:8px 0 4px; display:flex; flex-direction:column; gap:4px; font-size:13.5px}
.meta > div{display:flex; gap:8px; align-items:baseline; flex-wrap:wrap}
.k{font-size:11px; text-transform:uppercase; letter-spacing:.07em; color:var(--muted);
  min-width:82px}
.pair{display:flex; gap:8px; align-items:baseline; flex-wrap:wrap; margin:4px 0}
.src{margin:6px 0 0; font-size:12.5px; color:var(--muted)}

.chip{display:inline-block; padding:2px 9px; font-size:12.5px; border-radius:2px;
  font-family:"IBM Plex Mono",monospace; white-space:nowrap}
.chip-move{background:var(--accent-soft); color:var(--accent)}
.chip-derive{background:var(--derive-soft); color:var(--derive)}
.chip-stay{background:var(--sunk); color:var(--muted)}
.tags{display:flex; flex-wrap:wrap; gap:4px; margin-top:4px}
.tag{font-size:11px; padding:1px 7px; background:var(--sunk); color:var(--muted);
  border-radius:2px; text-transform:uppercase; letter-spacing:.04em}
.tag-human{background:var(--derive-soft); color:var(--derive)}
.tag-llm{background:var(--accent-soft); color:var(--accent)}
.tag-critical{background:var(--derive-soft); color:var(--derive)}
.tag-warn{background:var(--sunk); color:var(--warn)}

.scroll{overflow-x:auto; border:1px solid var(--line); background:var(--surface)}
table{border-collapse:collapse; width:100%; font-size:14px}
th,td{text-align:left; padding:9px 14px; border-bottom:1px solid var(--line-soft);
  vertical-align:top}
thead th{font-size:11px; text-transform:uppercase; letter-spacing:.07em; color:var(--muted);
  background:var(--sunk); border-bottom:1px solid var(--line); white-space:nowrap}
tbody tr:last-child td, tbody tr:last-child th{border-bottom:none}
td.num{white-space:nowrap; font-variant-numeric:tabular-nums}
tbody th{font-weight:500}

ol.chain{padding-left:20px; max-width:70ch}
ol.chain li{margin-bottom:6px}
ul.wrap{list-style:none; display:flex; flex-wrap:wrap; gap:6px; padding:0; margin:10px 0 0}
ul.wrap li{background:var(--sunk); padding:3px 9px; font-size:13px}
.text-item{padding:10px 0; border-bottom:1px solid var(--line-soft)}
.text-item:last-child{border-bottom:none}
.text-item > code{font-size:12.5px; color:var(--muted)}

footer{margin-top:56px; padding-top:20px; border-top:1px solid var(--line);
  font-size:13.5px; color:var(--muted)}
@media (prefers-reduced-motion:reduce){*{animation:none!important; transition:none!important}}
@media (max-width:640px){
  .leaf{grid-template-columns:1fr}
  .leaf-order{display:none}
  .headline{flex-direction:column; gap:8px}
}
"""


def render(doc: dict) -> str:
    nav = [
        ("resumen", "Resumen"),
        ("estados", "Estados"),
        ("mensaje", "Mensaje entrante"),
        ("extraccion", "Resultado de la foto"),
        ("alta", "Resultado del alta"),
        ("capas", "Capas de decisión"),
        ("derivaciones", "Derivaciones"),
        ("textos", "Textos"),
    ]
    links = "".join(f'<li><a href="#{i}">{e(label)}</a></li>' for i, label in nav)
    sha = doc["generated_from"]["sha"]

    return f"""<title>Árbol de decisiones del agente</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500&family=IBM+Plex+Sans+Condensed:wght@600&family=IBM+Plex+Sans:wght@400;500;600&display=swap">
<style>{CSS}</style>
<div class="wrapper">
  <header class="top">
    <h1>Árbol de decisiones del agente</h1>
    <p class="sub">Todo lo que el agente puede decidir, leído del código. La FSM, el router
    y las {doc["counts"]["leaves"]} salidas de las funciones de decisión, cada una anclada a
    su línea.</p>
    <p class="stamp">Generado desde <code>{e(sha)}</code> por
    <code>scripts/export_flow.py</code> + <code>scripts/render_flow.py</code>.
    No se edita a mano: se regenera.</p>
  </header>
  <nav class="toc" aria-label="Secciones"><ul>{links}</ul></nav>
  {_summary(doc)}
  {_journey_svg()}
  {_states_section(doc)}
  {_entry_points(doc)}
  {_layers(doc)}
  {_derivations(doc)}
  {_texts(doc)}
  <footer>
    <p>Esta página es un espejo del código en <code>{e(sha)}</code>, no una decisión sobre
    él. Si algo acá no coincide con lo que hace el agente, el bug está en el exportador y
    hay que arreglarlo ahí.</p>
  </footer>
</div>"""


def main() -> None:
    doc = json.loads(INPUT_PATH.read_text(encoding="utf-8"))
    OUTPUT_PATH.write_text(render(doc), encoding="utf-8")
    size = OUTPUT_PATH.stat().st_size
    print(f"wrote {OUTPUT_PATH.relative_to(REPO)} ({size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
