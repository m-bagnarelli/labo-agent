# ADR 0034 — Request form, collapsed FSM, sin-orden write

**Date:** 2026-09-20 · **Status:** accepted · **Phase 5 of the mostrador redesign**  
**Supersedes:** wizard conversation states (`ESPERANDO_ORDEN`, `EXTRAYENDO`,
`VERIFICANDO_COBERTURA`, `ELIGIENDO_SEDE`, `PIDIENDO_DATOS`,
`CONFIRMANDO_ALTA`, `CORRIGIENDO_DATOS`, `CARGANDO_LABWIN`, `CONFIRMADA`,
`CONSULTA_GENERAL`).  
**Amended by:** ADR 0060 (sin orden does not write LabWin; walk-in close after sede)  
**Amends:** ADR 0017 (boot gate is now `ALLOWED_ACTS` / `assert_acts_declared`).

## Context

Phase 4 put policy in `decide()` and copy in `render()`. The durable object
was still the wizard: seven question states, an order row that only exists
after a photo, and "no tengo orden" still a handoff. The approved plan's
next cut is the request form — one paper per conversation, conversation
state = request status, and a study named in chat that writes LabWin.

Product locks (propuesta, 2026-09-20):

- Sin-orden **writes**, including **particular**. Doctor is not required for
  `kind=estudio_sin_orden` (skip the NumMedico gate for that kind only).
- Unmatched practice names → `Handoff` with a dossier, no POST.
- One open request per conversation. After `DERIVADO_HUMANO`, silence as
  today.
- Confirmation copy from Phase 4 (practices + sede + DNI last 4) stays.

## Decision

**1. `requests` table.** One row is one intake. Columns: `id`,
`conversation_id`, `tenant_id`, `status`, `kind` (`order_photo` |
`estudio_sin_orden`), `slots` JSONB (each field `{value, source, at}`),
`needed` text[], `confirm` (`pending` | `yes` | `no`), `order_id` nullable
FK to `orders`. A partial unique index (`ux_requests_one_open`) allows only
one non-DONE/NONE/HUMAN row per conversation.

Scratchpad facts copy onto the form when a request opens
(`RequestForm.merge_scratchpad`). The scratchpad key stays for facts said
before there is a request; `/reset` still clears it.

**In-flight staging chats are not reconstructed slot-by-slot.** The
migration maps wizard states onto the collapsed set and inserts an empty
request row for conversations already mid-intake so the dossier is not
blank. Testers `/reset` those threads (ADR 0016 still exists). That is
accepted rather than a lossy backfill of `ELIGIENDO_SEDE` vs
`PIDIENDO_DATOS`.

**2. Collapsed `ConversationState`.** Request status plus the human and
reserved payment states:

`INICIO`, `COLLECTING`, `EXTRACTING`, `READY`, `WRITING`, `DONE`,
`DERIVADO_HUMANO`, `CONTROLADO_POR_HUMANO`, `ESPERANDO_PAGO`,
`PAGO_CONFIRMADO`.

General chat is `INICIO` (no open request) or `DONE` (a write already
landed). `CONSULTA_GENERAL` maps to `INICIO` on upgrade.

`return_control` used to land on `INICIO`. **ADR 0035** resumes
`COLLECTING` / `READY` / `EXTRACTING` / `WRITING` from the open request.

**3. `ALLOWED_ACTS[status]` + `assert_acts_declared()` at `create_app`.**
Replaces `ROUTER_ROUTES` / `assert_router_edges_are_declared` (ADR 0017
spirit: refuse to boot when the policy can emit an act the status table
does not allow). `_apply_decision` fails closed (derive) on a disallowed
act or an undeclared transition. The alias
`assert_router_edges_are_declared` still exists so old imports boot the
same gate.

**4. Sin-orden write.** `kind=estudio_sin_orden`. Practices from chat are
matched to Nomen (`validators.match_practices`); unmatched → `Handoff`
(`unmatched_practice`). Coverage or particular, sede, DNI, `ConfirmList`.
On yes: gates (Nomen ✓, ObraSoc ✓ if not particular, **doctor skipped for
this kind**, photo-order check skipped for this kind and for particular).
`intake.build_pacientes_payload(..., include_doctor=False)` omits
Medico/NumMedico. A synthetic `OrderExtraction` / `orders` row (keyed
`sin-orden:{request_id}`) is created in the same transaction as the
`labwin_create_order` outbox item. Verify-then-create and `labwin_writes`
are unchanged. `DRY_RUN` is unchanged: staging still writes `mock_labwin`.

**5. Particular always writes** once seats, DNI, practices and confirm are
there. Photo-path particular is aligned in `decide()` (`_settle_particular`
no longer hands off). Photo practices still come from Sonnet; sin-orden
practices from chat↔Nomen.

**6. Second photo while `EXTRACTING`:** `AckPhoto` only, logged
(`inbound.extracting_photo_ignored`), no second `order_extract`.

**7. Admin dossier** exposes request status, kind, slots with sources, and
`needed`. Queue filters use the collapsed names. No redesign.

## Consequences

- `/reset` purge order is outbox → labwin_writes → **requests** → orders →
  messages (no `ON DELETE CASCADE` anywhere).
- Replay `--fixture --llm off` loads
  `scripts/replay/fixtures/proposals_reference.json` by default and stubs
  Nomen (ADN, Glucemia, Hemograma) plus PARTICULAR/OSDE. It cannot POST
  `mock_labwin`; a sin-orden write is asserted as a `labwin_create_order`
  effect on the confirm turn.
- Wizard names remain in historical ADRs, Archify maps, and closed phase
  notes. Runtime code uses the collapsed set.

## Alternatives considered

**Split 5a (table+FSM) and 5b (sin-orden write).** Rejected: the write is
the reason the table exists, and the diff stayed reviewable as one PR.

**Backfill slots from `orders.extraction` + `context`.** Rejected for
in-flight chats: reconstructing "were they on sede or DNI?" from a
collapsed `COLLECTING` is guesswork. `/reset` is the recovery.

**Keep photo-path particular as a handoff.** Rejected: a small change in
`decide()` (`_settle_particular`) aligned both paths, which the assignment
preferred.

**Skip the doctor gate on the photo path too.** Rejected: the stamp is
there; only `estudio_sin_orden` has no referring physician.
