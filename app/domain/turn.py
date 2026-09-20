"""One turn, read once: what the patient is doing in *this* message.

`TurnProposal` is what the interpreter (Haiku, `LLMProvider.interpret_turn`)
returns for every patient text turn: the intent, the entities it heard, and
the action it would propose. A proposal is all it is — deciding what the
conversation does with it belongs to app/services/inbound.py alone (AGENTS.md
principle 1). Nothing here calls an external service or touches state.

This is the *turn* (this message only), not the *request*: the durable
request object, with its own status FSM, is a later phase of the mostrador
redesign and this module does not start it.

The intent catalog is closed and always includes `other`. Jev's Choice catalog
(ADR 0038) answers the same *question* (kind of message) with different
identifiers — `estudio_sin_orden` is not a Jev option; agreement maps Haiku
labels onto Choice before comparing (ADR 0029 still: Jev stays in shadow).
"""

import re
from enum import StrEnum

from pydantic import BaseModel, Field


class TurnIntent(StrEnum):
    FAQ_HOURS = "faq_hours"
    FAQ_COVERAGE = "faq_coverage"
    FAQ_PREP = "faq_prep"
    ORDER_PHOTO = "order_photo"
    ESTUDIO_SIN_ORDEN = "estudio_sin_orden"
    FILL_SLOT = "fill_slot"
    CONFIRM = "confirm"
    HUMAN = "human"
    OUT_OF_SCOPE = "out_of_scope"
    OTHER = "other"


class ProposedAction(StrEnum):
    """What the interpreter would do about the turn. A *proposal*: the router
    still decides, and in this phase it only reads `entities.has_order`."""

    ANSWER_FAQ = "answer_faq"
    INVITE_PHOTO = "invite_photo"
    ASK_SLOT = "ask_slot"
    CONFIRM = "confirm"
    HANDOFF = "handoff"
    NONE = "none"


class TurnEntities(BaseModel):
    """Everything the turn says about the request, as the patient said it.

    Raw on purpose: no normalization, no matching against the tenant's sedes,
    the coverage sheet or the nomenclator. Validating and merging these is
    deterministic code's job in a later phase; a mention here is a claim,
    never a fact.

    Field descriptions reach the model through the output schema, so they are
    written for it and in Spanish, like the other structured prompts.
    """

    practices: list[str] = Field(
        default_factory=list,
        description="Estudios con nombre propio que el paciente nombra en este mensaje, tal "
        "como los escribió (por ejemplo 'hemograma', 'glucemia', 'TSH'). Lista vacía si no "
        "nombra ninguno, si solo dice una categoría ('análisis de sangre', 'un análisis') "
        "o si solo dice que no tiene orden/pedido. No inventes ni completes estudios.",
    )
    sede_mention: str | None = Field(
        default=None,
        description="Sede o barrio que menciona, tal como lo escribió; null si no menciona "
        "ninguna. Si duda entre dos sedes, null.",
    )
    dni_candidate: str | None = Field(
        default=None,
        description="Número que el paciente presenta como su DNI, solo los dígitos; null si no "
        "dice ninguno. No pongas acá un teléfono, un número de afiliado ni un horario.",
    )
    insurer_mention: str | None = Field(
        default=None,
        description="Obra social o prepaga que menciona, tal como la escribió; null si no "
        "menciona ninguna.",
    )
    has_order: bool | None = Field(
        default=None,
        description="true si dice que tiene una orden médica o pedido, false si dice que no "
        "la tiene, que no tiene pedido o que se lo quiere hacer por su cuenta, null si no "
        "habla del tema. 'no tengo orden' y 'no tengo pedido' van acá, nunca en practices.",
    )
    particular: bool | None = Field(
        default=None,
        description="true si dice que se atiende como particular o que paga de su bolsillo, "
        "false si dice que va con obra social o prepaga, null si no habla del tema.",
    )
    correction: bool = Field(
        default=False,
        description="true si está corrigiendo algo que ya había dicho o que le mostramos mal "
        "('no, mejor en Quilmes', 'me equivoqué'), false si no.",
    )


class TurnProposal(BaseModel):
    """One structured read of one patient text turn.

    The interpreter returns **data**, never the sentence the patient will
    read: patient-facing copy stays with `compose_reply` and the facts packet.
    """

    # No Field(...) metadata here on purpose: a description or a default next
    # to a `$ref` makes Pydantic emit `allOf`, which Anthropic's structured
    # outputs reject (ADR 0026, one keyword family over). What each field
    # means is in app/prompts/turn.py, which the model reads in full anyway.
    intent: TurnIntent
    entities: TurnEntities
    proposed_action: ProposedAction

    def masked_fields(self) -> dict:
        """A structlog-safe view of this proposal: every digit run replaced,
        so a DNI, a phone number or an affiliate number never reaches the
        logs (PHI rule of the mostrador plan; same rule that redacts the text
        sent to the shadow classifier)."""
        entities = self.entities
        return {
            "intent": self.intent.value,
            "proposed_action": self.proposed_action.value,
            "practices": [mask_digit_runs(name) for name in entities.practices],
            "sede_mention": _mask_optional(entities.sede_mention),
            "dni_candidate": _mask_optional(entities.dni_candidate),
            "insurer_mention": _mask_optional(entities.insurer_mention),
            "has_order": entities.has_order,
            "particular": entities.particular,
            "correction": entities.correction,
        }


# One run of digits, tolerating the dots/spaces Argentines write as thousand
# separators inside a single number ("30.111.222") — the same shape as
# `_DIGIT_RUN_RE` in app/services/inbound.py and app/providers/typesafe.py, so
# a document number is masked whole rather than leaking most of its digits
# around a separator.
_DIGIT_RUN_RE = re.compile(r"\d+(?:[. ]\d{3})+|\d+")
_DIGITS_PLACEHOLDER = "[digitos]"


def mask_digit_runs(text: str) -> str:
    """Replace every contiguous digit run with a fixed placeholder.

    Deliberately coarse: it is cheaper to over-mask a phone number or a time
    than to under-mask a document number, and a log line reading a turn back
    never needs the exact digits.
    """
    return _DIGIT_RUN_RE.sub(_DIGITS_PLACEHOLDER, text or "")


def _mask_optional(text: str | None) -> str | None:
    return None if text is None else mask_digit_runs(text)
