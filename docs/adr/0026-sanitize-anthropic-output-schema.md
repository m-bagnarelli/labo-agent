# ADR 0026 — Sanitize structured-output schemas before Anthropic

**Date:** 2026-08-30 · **Status:** accepted · **Amends:** nothing (implements the wire
side of ADR 0025)

## Context

Staging 2026-08-30, after PR #3: text turns (Haiku / `LLMReply`) returned 200.
An order photo downloaded and landed in S3, then `extract_order` POSTed to
`/v1/messages` and got **HTTP 400**. The pipeline exception derived the
conversation (ADR 0024). mock_labwin saw no writes.

`OrderExtraction` gained `unread_practice_count: int = Field(ge=0, …)`.
`_output_format` sent `model.model_json_schema()` as `output_config.format`.
Pydantic emits `"minimum": 0` for `ge=0`. Anthropic structured outputs
reject numerical constraints (`minimum`, `maximum`, `multipleOf`), string
length, and several sibling keywords, with a 400. `LLMReply` has no `ge=`,
so converse never hit it.

Deleting `ge=0` would unblock this field and leave the next `min_length` /
`le=` as another staging outage.

## Decision

`_output_format` sanitizes the exported schema in one place:

1. Strip keywords Anthropic rejects. Fold a meaningful constraint into
   `description` (Spanish, like the other field texts the model sees).
2. Keep `additionalProperties: false` on every object (`_strict_objects`).
3. Leave the Pydantic constraints on the model. They still run when the
   reply is parsed.

The vision model stays `claude-sonnet-4-5`. Unread lines are still counted,
not guessed (ADR 0025).

## Consequences

- A future `ge` / `min_length` / `pattern` on any structured-output model
  cannot 400 production the same way.
- The grammar no longer enforces those bounds; the description and
  `model_validate_json` do.
- `minItems` of 0 or 1 and the documented string `format` values are left
  on the wire (they are in the supported subset).
