"""TypeSafe Jev provider — shadow-mode turn classifier (increment 0).

Jev (TypeSafe's System One model) proposes a label for the *kind* of turn a
patient message is; this provider only calls the API and parses the answer.
The caller (`InboundService._jev_shadow`) has zero use for the result beyond
logging it next to what the code path actually did — the shadow call never
touches the reply or the FSM (docs/adr/0029-jev-shadow-and-order-negation-veto.md,
docs/typesafe-jev.md).

Direct HTTP against `POST https://api.typesafe.ai/v1/systemone` — no
`typesafe-sdk` (a new dependency this increment does not need), and never
`langchain_typesafe` (AGENTS.md: no LangChain/LangGraph anywhere).

Every method swallows its own failures (timeout, non-2xx, malformed body) and
returns a `JevShadowCall` with `result=None` instead of raising: this is a
shadow call, and it must never be able to delay or fail a patient reply. The
caller also bounds this with an `asyncio.create_task` it never awaits before
replying (AGENTS.md principle 3). The dossier (ADR 0039) needs the failed
attempt's prompt so a timeout is not mistaken for a Haiku miss.

Only redacted message text plus a coarse state name and pending-slot name
travel to TypeSafe — never photo bytes, the extraction JSON, `validated_data`
or a raw DNI (docs/typesafe-jev.md "Risks" §1).
"""

import re
from dataclasses import dataclass

import httpx
import structlog
from langfuse import propagate_attributes

log = structlog.get_logger(__name__)

DEFAULT_BASE_URL = "https://api.typesafe.ai"
DEFAULT_TIMEOUT_SECONDS = 2.0

# Mirrors app/services/inbound.py's `_DIGIT_RUN_RE`: one run of digits,
# tolerating the dots/spaces Argentines use as thousand separators. A DNI or
# phone number must never reach a third-party API, so every digit run is
# replaced before the message leaves the process.
_DIGIT_RUN_RE = re.compile(r"\d+(?:[. ]\d{3})+|\d+")
_DIGIT_PLACEHOLDER = "[num]"

# Closed Choice catalog (ADR 0038): *kind of message*, plus the mandatory
# `other`. Not whether they have a medical order (that is the Noul below /
# the has_order slot) and not a study type or category. `estudio_sin_orden`
# is not a Choice option. Adding a label here is a product decision
# coordinated with Mariano — this list is the contract with the
# shadow-agreement analysis.
_INTENT_CRITERIA: dict[str, str | None] = {
    "horarios_request": (
        "The patient is asking about opening hours, addresses, or how to get to a branch."
    ),
    "cobertura_request": (
        "The patient is asking whether the lab works with a given insurer or prepaga, "
        "or about coverage conditions. Not a request to have a study done."
    ),
    "prep_request": (
        "The patient is asking how to prepare for a study (fasting, water, prior "
        "instructions). Not a request to have the study done."
    ),
    "orden_request": (
        "The patient wants to send a medical order, says they have one, or is sending "
        "or about to send the order photo."
    ),
    "estudio_request": (
        "The patient wants to have a named study done. Having or not having a medical "
        "order does not change this label. Do not pick this only because they said they "
        "have no order. Do not treat a category phrase as a catalog study type."
    ),
    "fill_slot": (
        "The patient is answering a specific datum they were asked (insurer, branch, DNI)."
    ),
    "confirm": "The patient confirms or rejects something they were asked (yes/no).",
    "human": "The patient asks to talk to a person, or is upset.",
    "out_of_scope": "The message has nothing to do with the laboratory.",
    "other": "None of the above: a greeting, something unintelligible, or something else.",
}

_INTENT_INSTRUCTIONS = (
    "What kind of WhatsApp message is this, from a patient writing to a clinical "
    "laboratory in Argentina. Classify the speech act of THIS message. Do not "
    "classify whether they have a medical order — that is a separate question. "
    "Do not classify a study type or category: phrases like 'análisis de sangre' "
    "are not kinds of message, and 'no tengo orden' / 'sin orden' / 'por mi cuenta' "
    "are not kinds of message. If they are offering or sending the order photo, "
    "prefer orden_request over estudio_request."
)

_NO_ORDER_INSTRUCTIONS = (
    "Did the patient explicitly say they have no medical order? Yes if they deny "
    "having one, say they were not given one, or that they are going on their own "
    "('no tengo orden', 'sin orden', 'no me dieron orden', 'por mi cuenta'). This "
    "is independent of what kind of message it is — a study request, a slot answer, "
    "or anything else can still be a yes."
)

# Haiku TurnIntent (ADR 0030) still uses the increment-0 names and may still
# emit `estudio_sin_orden`. Agreement maps those onto this Choice catalog
# (ADR 0038). Identity is implied for labels already in the Jev catalog;
# old `jev.shadow` lines (faq_hours vs faq_hours) canonicalize on both sides.
HAIKU_INTENT_TO_JEV: dict[str, str] = {
    "faq_hours": "horarios_request",
    "faq_coverage": "cobertura_request",
    "faq_prep": "prep_request",
    "order_photo": "orden_request",
    "estudio_sin_orden": "estudio_request",
}


def canonical_jev_choice(label: str) -> str:
    """Map a Haiku TurnIntent (or an increment-0 Jev label) onto the current
    Choice catalog. Unknown labels pass through so a new name is not lost."""
    return HAIKU_INTENT_TO_JEV.get(label, label)


def choices_agree(jev_choice: str, turn_intent: str) -> bool:
    """True when both labels name the same message kind after canonicalization."""
    return canonical_jev_choice(jev_choice) == canonical_jev_choice(turn_intent)


def redact_digit_runs(text: str) -> str:
    """Replace every run of digits with a placeholder. A DNI or phone number
    is not something a turn classifier needs, and it must never reach a
    third-party API (docs/typesafe-jev.md "Risks" §1)."""
    return _DIGIT_RUN_RE.sub(_DIGIT_PLACEHOLDER, text)


@dataclass(frozen=True)
class JevShadowResult:
    """One shadow classification. Carries no decision — only what Jev
    answered, for the caller to log next to what the code path did."""

    intent_choice: str
    intent_probabilities: dict[str, float]
    intent_confidence: float
    no_order_probability: float


@dataclass(frozen=True)
class JevShadowCall:
    """One HTTP attempt, including failures (ADR 0039).

    `prompt` is the JSON body — never the bearer token. `result` is None
    when the call timed out or did not parse; `timed_out` distinguishes a
    shadow timeout from a malformed body so the dossier does not look like
    Haiku failed.
    """

    prompt: dict
    result: JevShadowResult | None
    timed_out: bool = False
    error: str | None = None


class TypeSafeProvider:
    """Thin client for the Jev System One evaluation endpoint."""

    def __init__(
        self,
        api_key: str,
        base_url: str = DEFAULT_BASE_URL,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        client: httpx.AsyncClient | None = None,
        langfuse=None,
    ):
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._timeout_seconds = timeout_seconds
        self._client = client
        self._langfuse = langfuse

    async def classify_turn(
        self,
        *,
        message_text: str,
        state: str,
        pending_slot: str | None,
        conversation_id: str | None = None,
    ) -> JevShadowCall:
        """One Choice (turn intent) + one Noul ("no order") over the
        redacted turn. Always returns a `JevShadowCall` — timeout, non-2xx
        and malformed body are logged once as a warning and never raised."""
        redacted = redact_digit_runs(message_text)
        span = self._start_span(redacted, state, pending_slot, conversation_id)
        body = {
            "state": {
                "message": redacted,
                "conversation_state": state,
                "pending_slot": pending_slot,
            },
            "model": "jev-latest",
            "questions": {
                "intent": {
                    "type": "choice",
                    "instructions": _INTENT_INSTRUCTIONS,
                    "criteria": _INTENT_CRITERIA,
                },
                "no_order": {
                    "type": "noul",
                    "instructions": _NO_ORDER_INSTRUCTIONS,
                },
            },
        }
        try:
            data = await self._post(body)
            result = JevShadowResult(
                intent_choice=data["answers"]["intent"]["choice"],
                intent_probabilities=data["answers"]["intent"]["probabilities"],
                intent_confidence=data["answers"]["intent"]["confidence"],
                no_order_probability=data["answers"]["no_order"]["noul"],
            )
        except httpx.TimeoutException as exc:
            log.warning("jev.shadow_call_failed", error=repr(exc))
            self._end_span(span, error=repr(exc))
            return JevShadowCall(prompt=body, result=None, timed_out=True, error=repr(exc))
        except Exception as exc:  # noqa: BLE001 — shadow call, must never raise or block
            log.warning("jev.shadow_call_failed", error=repr(exc))
            self._end_span(span, error=repr(exc))
            return JevShadowCall(prompt=body, result=None, error=repr(exc))
        self._end_span(span, result=result)
        return JevShadowCall(prompt=body, result=result)

    async def _post(self, body: dict) -> dict:
        client = self._client
        owns_client = client is None
        if owns_client:
            client = httpx.AsyncClient(timeout=self._timeout_seconds)
        try:
            response = await client.post(
                f"{self._base_url}/v1/systemone",
                headers={"Authorization": f"Bearer {self._api_key}"},
                json=body,
                timeout=self._timeout_seconds,
            )
            response.raise_for_status()
            return response.json()
        finally:
            if owns_client:
                await client.aclose()

    def _start_span(
        self,
        redacted_message: str,
        state: str,
        pending_slot: str | None,
        conversation_id: str | None,
    ):
        """Open a Langfuse span for one shadow call (None when no client is
        configured). Mirrors LLMProvider's tracing shape — see
        app/providers/llm.py `_start_generation` — but as a plain span: this
        is not a generation, Jev never produces text."""
        if self._langfuse is None:
            return None
        with propagate_attributes(session_id=conversation_id, tags=["jev-shadow"]):
            return self._langfuse.start_observation(
                name="jev-shadow",
                as_type="span",
                input={"message": redacted_message, "state": state, "pending_slot": pending_slot},
                metadata={"conversation_id": conversation_id},
            )

    @staticmethod
    def _end_span(span, *, result: JevShadowResult | None = None, error: str | None = None) -> None:
        if span is None:
            return
        if error is not None:
            span.update(level="WARNING", status_message=error)
        elif result is not None:
            span.update(
                output={
                    "choice": result.intent_choice,
                    "probabilities": result.intent_probabilities,
                    "confidence": result.intent_confidence,
                    "no_order": result.no_order_probability,
                }
            )
        span.end()
