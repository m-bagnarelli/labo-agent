# Datos locales

Sin planilla de preparación (ayuno, indicaciones): `studies_mock.csv` se
borró el 2026-10-06 hasta que el laboratorio defina de dónde sale esa
información (ADR 0077). Mientras tanto, si un paciente pregunta cómo
prepararse, el bot deriva a una persona.

## `practice_aliases_labdemo.csv` — sinónimos de estudios (pendiente)

Todavía no existe: se agrega cuando el laboratorio valide el borrador del mapeo
NBU → LabWin de su documento de sinónimos (roadmap «Study synonyms from the
laboratory»). Formato `escrito;abrevs` (UTF-8, abreviaturas exactas unidas por
`+`, «UROCULTIVO;RDC+TIP+ATB»). `python -m scripts.seed_practice_aliases` lo
carga como nombres recordados, después de verificar cada abreviatura contra el
catálogo.

## `nomenclador_labdemo.csv` — nomenclador de LabWin

Export «Listado de Nomenclador base (ordenado por Denominación)» del LabWin de
LAB DEMO (2026-10-05, 1553 prácticas; CSV latin-1 con `;`). Es la fuente del
catálogo de prácticas (ADR 0071): `python -m scripts.seed_practices` lo
importa al tenant local, igual que «Importar» en el panel. La columna
«Sección» solo se usa para dejar afuera lo marcado «NO USAR»; no se guarda.
