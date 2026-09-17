# Explaining and configuring rules

Explain React Doctor rules and edit `doctor.config.*` safely. Use this when a user
wants to understand a rule or change which rules run — not for fixing diagnostics
(that is the main `react-doctor` skill / `/doctor`).

Pass `-c admin-ui` on every command so the scan stays on the operator SPA.

## Workflow

1. Identify the rule key from the diagnostic (e.g. `react-doctor/no-array-index-as-key`).
2. Explain it before changing anything:

```bash
npx --yes react-doctor@latest rules explain react-doctor/no-array-index-as-key -c admin-ui
```

3. Pick the narrowest control that matches the user's intent.
4. Apply it with a `rules` subcommand (edits `admin-ui/doctor.config.*` or `admin-ui/package.json#reactDoctor`).
5. Validate:

```bash
npx --yes react-doctor@latest --verbose --diff -c admin-ui
```

## Commands

```bash
npx --yes react-doctor@latest rules list -c admin-ui
npx --yes react-doctor@latest rules explain <rule> -c admin-ui
npx --yes react-doctor@latest rules disable <rule> -c admin-ui
npx --yes react-doctor@latest rules set <rule> warn -c admin-ui
```

Prefer disabling one rule over silencing a whole category. Do not add a root
`package.json` just for this scanner — config lives under `admin-ui/`.
