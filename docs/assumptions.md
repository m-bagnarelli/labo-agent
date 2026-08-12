# Assumptions to validate

Each item blocks only what it lists — everything else proceeds. Update status inline as answers arrive.

| # | Assumption / open question | Blocks | Status |
|---|---|---|---|
| 1 | Lab's nginx: does it route to all 3 sedes (which paths?) or just one? Is the Bearer active? Can it restrict by source IP? | Real reads in F2 (use mock meanwhile); sede fan-out in F5 | ⏳ pending |
| 2 | `POST /Pacientes` idempotency + LabWin error-code table (ask Biodata) | Switch to real writes in F3 | ⏳ pending — PDF confirmed neither is documented |
| 3 | Studies sheet migrated from AsisteClick by the client | Real studies knowledge (use mock sheet meanwhile) | ⏳ pending |
| 4 | Coverage ↔ `ObraSoc` code cross-reference (script) | Insurer gate with real data | ⏳ pending — moved to F3 (2026-08-10); the real coverage sheet already carries a partial `Código LabWin` column, exposed as `labwin_code` by `KnowledgeProvider`. **Partial is the problem**: an insurer without a code cannot be written to LabWin, so the gate blocks it by design (ADR 0018). Every row the client leaves empty is an insurer whose orders always derive |
| 5 | Message/media retention policy + exact identity-validation criterion for results | Automatic purge; F5 | ⏳ pending — proposed default: 90 days |
| 6 | Does any coverage actually **reject** photo orders, and does the sheet have a column saying so? | Nothing — the default is permissive | ⏳ pending — ADR 0018 made "not stated" mean "no restriction" (it previously meant "prohibited", which blocked every order). If some insurer really refuses photo orders, the sheet must say "no" in an "acepta foto" column; ask the client |
| 7 | Whose order is it? A WhatsApp number is one line, but families share it (a mother sending her child's order) | Correct `HClin` in LabWin — today the DNI typed by whoever writes is paired with the name read off the photo, unchecked | ⏳ pending design — T2 in the audit next steps: compare LabWin's `Nombre` for that DNI against the order's, and ask when they differ (Mariano's call 2026-08-12) |
