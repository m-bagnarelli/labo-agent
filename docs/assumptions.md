# Assumptions to validate

Each item blocks only what it lists — everything else proceeds. Update status inline as answers arrive.

| # | Assumption / open question | Blocks | Status |
|---|---|---|---|
| 1 | Lab's nginx: does it route to all 3 sedes (which paths?) or just one? Is the Bearer active? Can it restrict by source IP? | Real reads in F2 (use mock meanwhile); sede fan-out in F5 | ⏳ pending |
| 2 | `POST /Pacientes` idempotency + LabWin error-code table (ask Biodata) | Switch to real writes in F3 | ⏳ pending — PDF confirmed neither is documented |
| 3 | Studies sheet migrated from AsisteClick by the client | Real studies knowledge (use mock sheet meanwhile) | ⏳ pending |
| 4 | Coverage ↔ `ObraSoc` code cross-reference (F2 script) | Insurer gate with real data | ⏳ pending — partially covered: the real coverage sheet (seen 2026-08-08) already carries a `Código LabWin` column, partially filled; `KnowledgeProvider` exposes it as `labwin_code`. F2 script validates/completes it |
| 5 | Message/media retention policy + exact identity-validation criterion for results | Automatic purge; F5 | ⏳ pending — proposed default: 90 days |
