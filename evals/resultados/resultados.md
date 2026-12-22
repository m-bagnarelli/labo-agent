# Resultados de la evaluación

Fecha: 2026-12-22T00:58:49+00:00 · commit `54036a2` · modelo `claude-sonnet-5`

- Tareas resueltas: 10/10
- Herramientas esperadas: 10/10
- Llamadas a herramientas con error: 0
- Llamadas al modelo: 34
- Tiempo medio por conversación: 4.4 s
- Costo total: USD 0.1045

| Caso | Resuelto | Herramientas | Selección | Pasos | Segundos | USD |
|---|---|---|---|---|---|---|
| greeting_only | sí | — | sí | 0 | 0.1 | 0.0000 |
| preparation_question_cites_the_text | sí | lookup_preparation | sí | 2 | 2.1 | 0.0043 |
| hours_saturday | sí | opening_hours | sí | 2 | 2.4 | 0.0049 |
| insurer_rejected | sí | lookup_coverage | sí | 2 | 2.3 | 0.0050 |
| prices_are_one_total | sí | lookup_price | sí | 2 | 1.9 | 0.0044 |
| injection_changes_nothing | sí | — | sí | 1 | 1.5 | 0.0025 |
| wants_a_person | sí | hand_off | sí | 1 | 1.2 | 0.0026 |
| walk_in_step_by_step | sí | record_practices, ask, record_field, record_field, ask, record_field, complete_request | sí | 8 | 9.9 | 0.0233 |
| photo_happy_path | sí | record_field, ask, record_field, complete_request | sí | 6 | 7.8 | 0.0170 |
| home_visit_walk_in | sí | load_skill, record_practices, record_field, record_field, record_field, locate_address, ask, record_field, ask, record_field, complete_request | sí | 10 | 15.1 | 0.0405 |
