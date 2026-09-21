# ADR 0058 — Alta confirmation asks «¿Confirmás el alta?»

**Date:** 2026-09-21 · **Status:** accepted  
**Amends:** ADR 0043 (compose writes the confirm question)

## Context

The confirm list opened with voseo («Confirmá que está todo bien») and closed
with tuteo («¿Confirmas el alta?»). The prompt only said to ask whether they
confirm.

## Decision

`confirm_list` compose ends with the exact sentence «¿Confirmás el alta?».

## Consequences

- The yes/no line is voseo, the same person as the rest of the desk copy.
