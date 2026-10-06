# Datos locales

## `studies_mock.csv` — requisitos preanalíticos

Fuente de reserva de `KnowledgeProvider.get_study`. Se usa mientras
`STUDIES_SHEET_ID` esté vacío; en cuanto el laboratorio publique su planilla,
la planilla gana y este archivo deja de leerse (ver `_studies_entries`).

> ⚠️ **Pendiente de validación del bioquímico.** La columna
> `preanalytic_requirements` es lo que el agente le dice textualmente a un
> paciente antes de que se saque sangre. Los valores de acá son requisitos
> estándar de laboratorio escritos por Claude el 2026-08-22 para poder probar
> el flujo end to end — **nadie del laboratorio los revisó todavía**. Antes de
> que esto llegue a un paciente real, alguien del laboratorio tiene que leer
> fila por fila: los tiempos de ayuno y las restricciones varían entre
> laboratorios y entre métodos.
>
> El agente solo habla de preparación cuando reconoce **todas** las prácticas
> de la orden. Si falta una, no dice nada — un ayuno informado a medias es
> peor que no informarlo, porque suena completo.

Columnas, en el mismo orden que la planilla real:

| columna | qué es |
|---|---|
| `labwin_abbreviation` | abreviatura de LabWin (`Nomen.Abrev`); alineada al nomenclador del mock (`HEM`, `TRI`, `ORI`, `UROC`), **no** al catálogo real de LabWin (`nomenclador_labdemo.csv`: triglicéridos es `TGL`, creatinina `ECRE`/`CRE`); con el catálogo importado, un estudio cuya abreviatura cambió queda sin preparación hasta realinear esta columna. No inventar preparación clínica para "arreglar" un código |
| `alternative_names` | cómo puede aparecer escrito en una orden, separado por comas |
| `fasting_hours` | número; gana el más estricto de la orden (ADR 0022). **Sin firma del bioquímico** |
| `preanalytic_requirements` | **lo que lee el paciente**, textual |
| `required_data` | dato que hay que pedirle al paciente (peso, medicación) |

## `nomenclador_labdemo.csv` — nomenclador de LabWin

Export «Listado de Nomenclador base (ordenado por Denominación)» del LabWin de
LAB DEMO (2026-10-05, 1553 prácticas; CSV latin-1 con `;`). Es la fuente del
catálogo de prácticas (ADR 0071): `python -m scripts.seed_practices` lo
importa al tenant local, igual que «Importar» en el panel. La columna
«Sección» solo se usa para dejar afuera lo marcado «NO USAR»; no se guarda.
