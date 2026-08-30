"""Export the agent's decision tree as data, straight from the code.

The flow lives in three places that a reader has to hold in their head at once:
the FSM table (app/domain/conversation.py), the hand-written router
(app/services/inbound.py) and thirteen decision functions whose branches are
plain Python. This script reads all three and emits one JSON document, which
the flow map page renders.

It is generated rather than drawn on purpose. The worst bug this project has
had was a hand-maintained table drifting from the router for two phases
(ADR 0017), and a diagram maintained by hand would be the same disease wearing
a different face.

So it fails instead of lying, mirroring `assert_router_edges_are_declared`:

- an undeclared router edge aborts the export,
- a `_Decision(...)` site outside any function aborts the export,
- a reply whose shape it does not recognise is marked `unknown`, never dropped.

    python -m scripts.export_flow
"""

import ast
import json
import subprocess
from pathlib import Path
from typing import Any

from app.domain import conversation as conversation_mod
from app.services import coverage as coverage_mod
from app.services import gates as gates_mod
from app.services import handoff as handoff_mod
from app.services import inbound as inbound_mod
from app.services import order_intent as order_intent_mod
from app.services import reset as reset_mod
from app.services import security as security_mod

REPO = Path(__file__).resolve().parent.parent
INBOUND_PATH = REPO / "app" / "services" / "inbound.py"
GATES_PATH = REPO / "app" / "services" / "gates.py"
OUTPUT_PATH = REPO / "docs" / "flow" / "flow.json"

# Compound statements whose bodies carry the same guards as the statement itself.
_PASSTHROUGH_BODIES = (ast.Try, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith)


class ExportError(RuntimeError):
    """The code and the tables disagree, or a node could not be read."""


_INBOUND_TREE: ast.Module | None = None


def _inbound_tree() -> ast.Module:
    """The parsed router module, parsed once."""
    global _INBOUND_TREE
    if _INBOUND_TREE is None:
        _INBOUND_TREE = ast.parse(INBOUND_PATH.read_text(encoding="utf-8"))
    return _INBOUND_TREE


# -- the decision leaves ------------------------------------------------------


def _decision_calls(node: ast.AST) -> list[ast.Call]:
    """Every `_Decision(...)` construction inside one statement."""
    return [
        child
        for child in ast.walk(node)
        if isinstance(child, ast.Call)
        and isinstance(child.func, ast.Name)
        and child.func.id == "_Decision"
    ]


def _delegated_method(node: ast.AST) -> tuple[str, str] | None:
    """The `self.<method>` a statement hands the decision to, and how.

    These are the internal edges of the tree: `_decide` does not decide the
    coverage branch itself, it hands off to `_decide_verifying_text`. Without
    them the leaves read as thirteen unrelated lists.

    Both shapes count. `return await self._x(...)` is the common one, but
    `decision = await self._route_extraction(...)` delegates just as much —
    reading only returns loses the edge from the extraction pipeline into the
    routing that gives it meaning.
    """
    if isinstance(node, ast.Return):
        value, kind = node.value, "return"
    elif isinstance(node, ast.Assign):
        value, kind = node.value, "assign"
    elif isinstance(node, ast.AnnAssign):
        value, kind = node.value, "assign"
    else:
        return None
    if value is None:
        return None
    if isinstance(value, ast.Await):
        value = value.value
    if (
        isinstance(value, ast.Call)
        and isinstance(value.func, ast.Attribute)
        and isinstance(value.func.value, ast.Name)
        and value.func.value.id == "self"
    ):
        return value.func.attr, kind
    return None


class _LeafCollector:
    """Walks a function body tracking the `if` chain that guards each leaf.

    Source order is kept: in `_decide` the branches are sequential `if ...
    return`, so which one wins is decided by position, and that ordering is
    invisible in the code unless you read top to bottom.
    """

    def __init__(self) -> None:
        self.leaves: list[dict[str, Any]] = []
        self.delegations: list[dict[str, Any]] = []
        self._order = 0

    def collect_module(self, tree: ast.Module) -> None:
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                for member in node.body:
                    self._collect_function(member)
            else:
                self._collect_function(node)

    def _collect_function(self, node: ast.AST) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            self._walk(node.body, node.name, [])

    def _walk(self, body: list[ast.stmt], function: str, guards: list[str]) -> None:
        for statement in body:
            if isinstance(statement, ast.If):
                test = ast.unparse(statement.test)
                self._walk(statement.body, function, [*guards, test])
                if statement.orelse:
                    self._walk(statement.orelse, function, [*guards, f"si no: {test}"])
                continue
            if isinstance(statement, _PASSTHROUGH_BODIES):
                for sub_body in (
                    getattr(statement, "body", []),
                    getattr(statement, "orelse", []),
                    getattr(statement, "finalbody", []),
                ):
                    self._walk(sub_body, function, guards)
                for handler in getattr(statement, "handlers", []):
                    label = f"except {ast.unparse(handler.type)}" if handler.type else "except"
                    self._walk(handler.body, function, [*guards, label])
                continue

            delegate = _delegated_method(statement)
            if delegate is not None:
                target, kind = delegate
                self.delegations.append(
                    {
                        "function": function,
                        "to": target,
                        "kind": kind,
                        "line": statement.lineno,
                        "guards": list(guards),
                    }
                )
            for call in _decision_calls(statement):
                self._order += 1
                self.leaves.append(
                    {
                        "order": self._order,
                        "function": function,
                        "line": call.lineno,
                        "guards": list(guards),
                        **_leaf_fields(call),
                    }
                )


def _leaf_fields(call: ast.Call) -> dict[str, Any]:
    """The keyword arguments of one `_Decision(...)`, resolved where possible."""
    raw = {kw.arg: kw.value for kw in call.keywords if kw.arg}
    reply = _resolve_reply(raw.get("reply_body"))
    return {
        **reply,
        "target_state": _state_name(raw.get("target_state")),
        "derive": _is_true(raw.get("derive")),
        "reason": _literal_str(raw.get("reason")),
        "context_updates": (
            ast.unparse(raw["context_updates"]) if "context_updates" in raw else None
        ),
        "outbox_items": _outbox_types(raw.get("outbox_items")),
    }


def _resolve_reply(node: ast.AST | None) -> dict[str, Any]:
    """What the patient reads, and how the code arrives at it.

    Not every reply is a constant, and calling the rest "unresolved" would be
    the exporter blaming the code for its own shape. They are classified
    instead:

    - `constant`    a module string, quoted in full
    - `template`    a constant with `.format(...)` filled in at send time
    - `inline`      an f-string written at the branch
    - `composed`    built by a helper (`_closing_text`, `_candidate_question`),
                    whose own fragments are carried along
    - `passthrough` inherited from a decision this branch is re-wrapping
    - `runtime`     a local — today only the LLM's own text
    - `none`        no reply (a silent branch, or the fixed handoff copy)

    Anything the classifier does not recognise stays `unknown`, which the page
    shows as a gap. A gap in here must look like a gap, never like a branch
    that answers nothing.
    """
    if node is None:
        return {"reply": None, "reply_source": "", "reply_kind": "none", "reply_parts": []}
    source = ast.unparse(node)
    base: dict[str, Any] = {"reply": None, "reply_source": source, "reply_parts": []}

    if isinstance(node, ast.Constant):
        if isinstance(node.value, str):
            return {**base, "reply": node.value, "reply_kind": "constant"}
        if node.value is None:
            # Explicit None on a deriving branch: handoff.py supplies the copy.
            return {**base, "reply": handoff_mod.DERIVATION_REPLY, "reply_kind": "handoff"}
    if isinstance(node, ast.Name):
        value = getattr(inbound_mod, node.id, None)
        if isinstance(value, str):
            return {**base, "reply": value, "reply_kind": "constant"}
        return {**base, "reply_kind": "runtime"}
    if isinstance(node, ast.Attribute):
        return {**base, "reply_kind": "passthrough"}
    if isinstance(node, ast.JoinedStr):
        return {**base, "reply_kind": "inline"}
    # `proposal.reply_text or OUT_OF_SCOPE_REPLY`: the model writes it, and a
    # module constant is what the patient reads if the model writes nothing.
    # The fallback is the interesting half — it is the guaranteed text.
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or) and node.values:
        last = node.values[-1]
        if isinstance(last, ast.Name):
            value = getattr(inbound_mod, last.id, None)
            if isinstance(value, str):
                return {**base, "reply": value, "reply_kind": "llm_or_fixed"}
    if isinstance(node, ast.Call):
        function = node.func
        # ORDER_ASK_SEDE.format(...): the template is the message.
        if (
            isinstance(function, ast.Attribute)
            and function.attr == "format"
            and isinstance(function.value, ast.Name)
        ):
            value = getattr(inbound_mod, function.value.id, None)
            if isinstance(value, str):
                return {**base, "reply": value, "reply_kind": "template"}
        # _closing_text(...) / _candidate_question(...): a helper assembles it.
        if isinstance(function, ast.Name):
            parts = _helper_fragments(function.id)
            if parts:
                return {**base, "reply_kind": "composed", "reply_parts": parts}
    return {**base, "reply_kind": "unknown"}


def _helper_fragments(name: str) -> list[str]:
    """The literal pieces a reply-building helper stitches together.

    `_closing_text`, `_candidate_question` and `_confirmation_copy` never
    exist as one string, so without this the messages that matter most —
    the closing, the coverage disambiguation and the practice list — would
    be blanks on the page.

    Two kinds of string in these functions are *not* the message and are
    excluded: the docstring, and the dictionary keys they read the context
    with (`coverage.get("name")`), which would otherwise show up as fragments
    the patient supposedly reads.
    """
    for node in _inbound_tree().body:
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) or node.name != name:
            continue
        skip: set[int] = set()
        first = node.body[0] if node.body else None
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            skip.add(id(first.value))
        for child in ast.walk(node):
            if (
                isinstance(child, ast.Call)
                and isinstance(child.func, ast.Attribute)
                and child.func.attr == "get"
                and child.args
            ):
                skip.add(id(child.args[0]))
            elif isinstance(child, ast.Subscript):
                skip.add(id(child.slice))
            elif isinstance(child, ast.JoinedStr):
                # Its own pieces are reported as one f-string, not one by one.
                for piece in ast.walk(child):
                    if piece is not child:
                        skip.add(id(piece))

        fragments: list[str] = []
        for child in ast.walk(node):
            if id(child) in skip:
                continue
            if isinstance(child, ast.JoinedStr):
                fragments.append(ast.unparse(child))
            elif isinstance(child, ast.Constant) and isinstance(child.value, str):
                if child.value.strip():
                    fragments.append(child.value)
        return fragments
    return []


def _state_name(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _is_true(node: ast.AST | None) -> bool:
    return isinstance(node, ast.Constant) and node.value is True


def _literal_str(node: ast.AST | None) -> str | None:
    if node is None:
        return None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return ast.unparse(node)


def _outbox_types(node: ast.AST | None) -> list[str]:
    if node is None:
        return []
    return [
        child.id
        for child in ast.walk(node)
        if isinstance(child, ast.Name) and child.id.startswith("OUTBOX_TYPE_")
    ]


# -- the tables ---------------------------------------------------------------


def _states() -> list[dict[str, Any]]:
    unwired = {s.value for s in inbound_mod._UNWIRED_STATES}
    human = {s.value for s in inbound_mod.HUMAN_STATES}
    llm = {s.value for s in inbound_mod.LLM_STATES}
    return [
        {
            "name": state.value,
            "targets": sorted(
                t.value for t in conversation_mod.VALID_TRANSITIONS.get(state, frozenset())
            ),
            "cross_cutting": state in conversation_mod.CROSS_CUTTING_STATES,
            "human": state.value in human,
            "llm": state.value in llm,
            "unwired": state.value in unwired,
        }
        for state in conversation_mod.ConversationState
    ]


def _routes() -> list[dict[str, Any]]:
    return [
        {
            "label": label,
            "sources": sorted(s.value for s in sources),
            "targets": sorted(t.value for t in targets),
        }
        for label, sources, targets in inbound_mod.ROUTER_ROUTES
    ]


def _patient_texts() -> list[dict[str, str]]:
    """Every literal the patient can receive, wherever it is declared."""
    modules = {
        "app/services/inbound.py": inbound_mod,
        "app/services/handoff.py": handoff_mod,
        "app/services/security.py": security_mod,
        "app/services/reset.py": reset_mod,
    }
    texts = []
    for path, module in modules.items():
        for name in dir(module):
            if not name.isupper() or name.startswith("_"):
                continue
            value = getattr(module, name)
            if isinstance(value, str) and len(value) > 12:
                texts.append({"name": name, "file": path, "text": value})
    return sorted(texts, key=lambda t: (t["file"], t["name"]))


def _gate_findings() -> list[dict[str, Any]]:
    """The findings gates.py can raise, read off the dict literals it appends."""
    tree = ast.parse(GATES_PATH.read_text(encoding="utf-8"))
    findings = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        keys = {k.value for k in node.keys if isinstance(k, ast.Constant)}
        if not {"item", "level", "detail"} <= keys:
            continue
        entry: dict[str, Any] = {"line": node.lineno}
        for key, value in zip(node.keys, node.values, strict=True):
            if not isinstance(key, ast.Constant):
                continue
            entry[key.value] = (
                value.value if isinstance(value, ast.Constant) else ast.unparse(value)
            )
        findings.append(entry)
    return findings


def _decision_layers() -> dict[str, Any]:
    """The deciding that happens outside the router but changes the outcome."""
    return {
        "coverage": {
            "doc": (coverage_mod.__doc__ or "").strip(),
            "fuzzy_cutoff": coverage_mod.FUZZY_CUTOFF,
            "max_candidates": coverage_mod.MAX_CANDIDATES,
        },
        "gates": {
            "doc": (gates_mod.__doc__ or "").strip(),
            "findings": _gate_findings(),
        },
        "order_intent": {
            "doc": (order_intent_mod.__doc__ or "").strip(),
            "phrases": sorted(order_intent_mod._ORDER_PHRASES),
        },
        "injection": {
            "doc": (security_mod.__doc__ or "").strip(),
            "categories": {
                category: sorted(patterns)
                for category, patterns in security_mod._INJECTION_PATTERNS.items()
            },
        },
        "vocabulary": {
            "max_attempts": inbound_mod.MAX_ATTEMPTS,
            "confirm_yes": sorted(inbound_mod._CONFIRM_YES),
            "confirm_no": sorted(inbound_mod._CONFIRM_NO),
            "stop_tokens": sorted(inbound_mod._STOP_TOKENS),
        },
    }


# -- assembly -----------------------------------------------------------------


def _git_sha() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=REPO,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):  # pragma: no cover
        return "unknown"


def build() -> dict[str, Any]:
    undeclared = inbound_mod.undeclared_router_edges()
    if undeclared:
        detail = ", ".join(f"{s.value} -> {t.value} ({label})" for label, s, t in undeclared)
        raise ExportError(
            "the router emits transitions the FSM does not declare, so this export would "
            f"describe a flow that does not run: {detail}"
        )

    collector = _LeafCollector()
    collector.collect_module(_inbound_tree())
    if not collector.leaves:
        raise ExportError("no _Decision sites found — the exporter is reading the wrong file")
    orphans = [leaf for leaf in collector.leaves if not leaf["function"]]
    if orphans:
        raise ExportError(f"{len(orphans)} _Decision sites outside any function")

    functions = {leaf["function"] for leaf in collector.leaves}
    return {
        "generated_from": {"sha": _git_sha()},
        "states": _states(),
        "routes": _routes(),
        "leaves": collector.leaves,
        "delegations": [d for d in collector.delegations if d["to"] in functions],
        "layers": _decision_layers(),
        "patient_texts": _patient_texts(),
        "counts": {
            "states": len(list(conversation_mod.ConversationState)),
            "fsm_edges": sum(len(v) for v in conversation_mod.VALID_TRANSITIONS.values()),
            "routes": len(inbound_mod.ROUTER_ROUTES),
            "leaves": len(collector.leaves),
            "derivations": sum(1 for leaf in collector.leaves if leaf["derive"]),
            "with_target_state": sum(1 for leaf in collector.leaves if leaf["target_state"]),
            "unknown_replies": sum(
                1 for leaf in collector.leaves if leaf["reply_kind"] == "unknown"
            ),
        },
    }


def main() -> None:
    document = build()
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(
        json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    counts = document["counts"]
    print(f"wrote {OUTPUT_PATH.relative_to(REPO)} from {document['generated_from']['sha']}")
    for key, value in counts.items():
        print(f"  {key:22} {value}")


if __name__ == "__main__":
    main()
