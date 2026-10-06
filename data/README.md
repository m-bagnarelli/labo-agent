# Datos locales

Sin planilla de preparación (ayuno, indicaciones): `studies_mock.csv` se
borró el 2026-10-06 hasta que el laboratorio defina de dónde sale esa
información (ADR 0077). Mientras tanto, si un paciente pregunta cómo
prepararse, el bot deriva a una persona.

## `nomenclador_labdemo.csv` — nomenclador de LabWin

Export «Listado de Nomenclador base (ordenado por Denominación)» del LabWin de
LAB DEMO (2026-10-05, 1553 prácticas; CSV latin-1 con `;`). Es la fuente del
catálogo de prácticas (ADR 0071): `python -m scripts.seed_practices` lo
importa al tenant local, igual que «Importar» en el panel. La columna
«Sección» solo se usa para dejar afuera lo marcado «NO USAR»; no se guarda.
