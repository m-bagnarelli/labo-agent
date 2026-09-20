# Jev shadow agreement report

**Date:** 2026-09-20 · **Phase 6 of the mostrador redesign** (ADR 0035) · **Catalog:** ADR 0038  
**Status:** script shipped; **live percentages pending staging traffic**.  
This document does not promote Jev. Nothing here is wired into `decide()`.

## What is being compared

Every inbound text turn that is not in a human-owned state logs two labels
side by side (ADR 0029, ADR 0030, ADR 0038):

- `turn.proposal` / `turn_intent` — Haiku `interpret_turn` (`TurnProposal.intent`).
  Still the increment-0 names (`faq_hours`, `estudio_sin_orden`, …).
- `jev.shadow` / `jev_choice` — TypeSafe Jev Choice catalog (message kind):
  `horarios_request`, `cobertura_request`, `prep_request`, `orden_request`,
  `estudio_request`, `fill_slot`, `confirm`, `human`, `out_of_scope`, `other`.
- `agrees` — both labels name the same message kind after canonicalization
  (`estudio_sin_orden` → `estudio_request`, `faq_hours` → `horarios_request`,
  …), or `null` when there was no interpretation to compare (no key,
  in-flight state, injection, failed call)

`estudio_sin_orden` is not a Choice option. “No tengo orden” is the Noul
(`jev_no_order`) / `has_order` slot, not a kind of message.

Jev also answers that Noul, “the patient states they have no medical order”
(`jev_no_order`). That field is in the log; the aggregator does not score
it. A later promotion ticket that wants Jev as a **guard** would start
there: Noul on inviting a photo after the patient said they have no order.
Low confidence must never silence the patient — code overrides the act.

`jev_confidence` is how concentrated Jev's distribution is, **not** whether
the label is right. Agreement rate is the signal; do not treat a high
confidence band as a green light on its own.

The aggregator ignores logged `agrees` and recomputes on canonical labels,
so increment-0 lines (`faq_hours` vs `faq_hours`) still count as agreement.

## How to run

The aggregator reads structlog JSON (one object per line). Digit runs are
redacted in the printed output. It never writes, never calls TypeSafe, and
never touches Postgres.

```bash
# From a file of already-exported lines
python -m scripts.jev_agreement --file /tmp/jev-shadow.jsonl

# Piped
python -m scripts.jev_agreement < /tmp/jev-shadow.jsonl
```

### From Railway (staging)

This Cloud Agent VM can list the Railway project, but the latest staging
`api` deploy stream (container boot after Phase 5 #27) had no `jev.shadow`
lines. From a laptop logged into the LAB DEMO project, pull a longer
window:

```bash
# Staging API service is named `api` (project `labo-agent`).
railway logs --service api --environment staging --since 7d --raw \
  | python -m scripts.jev_agreement
```

If `--raw` is unavailable, export JSON from the Railway dashboard (filter
`jev.shadow`) and pass `--file`. The parser accepts a timestamp prefix
before the `{` and one wrapping object (`log` / `payload` / `record`).

The line itself looks like this (fields from `InboundService._jev_shadow`):

```json
{
  "message": "jev.shadow",
  "level": "info",
  "conversation_id": "…",
  "state": "COLLECTING",
  "pending_slot": "dni",
  "code_path": "haiku_converse",
  "jev_choice": "fill_slot",
  "jev_probabilities": {"fill_slot": 0.81, "other": 0.09},
  "jev_confidence": 0.81,
  "jev_no_order": 0.02,
  "turn_intent": "fill_slot",
  "agrees": true
}
```

After ADR 0038 a study-without-order turn looks like `jev_choice:
"estudio_request"` next to `turn_intent: "estudio_sin_orden"` with
`agrees: true` (mapped) and a separate `jev_no_order` close to 1.

`TYPESAFE_API_KEY` must be set on staging for any `jev.shadow` lines to
exist. Empty key → shadow off, nothing to count.

## Numbers pending live traffic

**Do not invent percentages.** This VM listed the Railway project and pulled
the latest staging `api` deploy logs (container boot after Phase 5 #27,
2026-09-20 ~02:08Z). That stream had **no** `jev.shadow` lines yet — either
`TYPESAFE_API_KEY` is unset, or no text turns have landed on this container.
Historical logs from earlier deploys were not in that stream. Fill the table
after a real export that actually contains `jev.shadow`.

| Metric | Value |
|---|---|
| n (`jev.shadow` lines) | — |
| compared (both labels present) | — |
| uncompared (`turn_intent` or `jev_choice` missing) | — |
| agreement rate vs `turn_intent` (canonicalized) | — |
| confusion by label (canonical Choice names) | — |
| agreement in `jev_confidence` < 0.50 | — |
| agreement in 0.50–0.80 | — |
| agreement in >= 0.80 | — |

Command that produces the table, once logs exist:

```bash
railway logs --service api --environment staging --since 7d --raw \
  | python -m scripts.jev_agreement
```

Paste the script's stdout into this section. Until then the cells stay blank.

## What this is not

- Not a reason to let Jev pick a `DialogueAct`.
- Not a reason to skip the photo-invite negation veto in code
  (`detect_order_negation` still wins).
- Not auto-resume after `DERIVADO_HUMANO`.
- Not a rename of Haiku `TurnIntent` or of `requests.kind`.
