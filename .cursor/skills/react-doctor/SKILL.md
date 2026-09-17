---
name: react-doctor
description: Scan the operator SPA (admin-ui) for React security, performance, correctness, and architecture issues. Use after React edits in admin-ui/, before finishing a feature or committing SPA code, or when the user types /doctor, asks to scan, triage, or clean up React diagnostics.
---

# React Doctor (admin-ui)

This repo's only React app is `admin-ui/`. Do not scan Python, mock_labwin, or docs.

## After making React code changes

From the repo root:

```bash
npx --yes react-doctor@latest --verbose --scope changed -c admin-ui
```

If the score dropped, fix the regressions before finishing. `error` first, then warnings.

## Full scan / cleanup

```bash
npx --yes react-doctor@latest --verbose -c admin-ui
```

## Focused UI design audit

```bash
npx --yes react-doctor@latest design --verbose -c admin-ui
```

## /doctor — full local triage

When the user types `/doctor`, says "run react doctor", or asks for a full triage (not just a regression check), fetch the canonical playbook and follow every step:

```bash
curl --fail --silent --show-error \
  --header 'Cache-Control: no-cache' \
  https://www.react.doctor/prompts/react-doctor-agent.md
```

The playbook edits the working tree directly (never commits, never opens PRs). Pair it with per-rule prompts at `https://www.react.doctor/prompts/rules/<rule>.md`.

## Configuring or explaining rules

When the user wants to understand a rule or disable / tune which rules run, read [references/explain.md](references/explain.md). Start with `npx --yes react-doctor@latest rules explain <rule> -c admin-ui`.

This scanner is not the deleted pytest suite. Do not write or run that suite unless Mariano asks.
