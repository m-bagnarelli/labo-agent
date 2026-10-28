# Datos locales

Sin planilla de preparación (ayuno, indicaciones): `studies_mock.csv` se
borró el 2026-10-06 hasta que el laboratorio defina de dónde sale esa
información (ADR 0077). Mientras tanto, si un paciente pregunta cómo
prepararse, el bot deriva a una persona.

## `practice_aliases_labdemo.csv` — sinónimos de estudios (BORRADOR, sin validar)

Las formas en que los médicos escriben los estudios, del documento de
sinónimos del laboratorio (`instruccion_sinonimos_estudios.pdf`, 2026-10-18),
cada una con la práctica de LabWin que **nosotros** le asignamos: 1.305 formas
de 173 estudios y 36 pedidos agrupados. Ni el documento ni el NBU traen códigos
de LabWin; la columna `estado` dice «variante elegida por nosotros» donde
LabWin tiene varias filas para el mismo estudio (propia / Manlab, SOI/SOI2/SOI3,
T3R/T3-M…). Se carga en staging para probar; Mariano lo valida con el
laboratorio y se corrige acá. Quedan afuera las siglas que el documento marca
según contexto (HCG, TP, PCR, TG, ACE…): las elige una persona.

Las últimas 32 filas (2026-10-19) salen de leer 32 órdenes reales con
`scripts.order_eval`: lo que esas órdenes escriben y hoy va al operador (sobre
todo recetas digitales con redacción SNOMED, «medición de colesterol total»).
Para validar con el laboratorio: `~/Desktop/sinonimos_ordenes_reales_BORRADOR.xlsx`
(hoja «Preguntas»: TG, metanefrinas e IgE específica quedan afuera).

Las 24 siguientes (2026-10-19) salen de 50 órdenes recientes del portal del
laboratorio, leídas con `scripts.order_eval`: formas que el borrador no tenía
(«VitD3», «Vit B 12», «TIROTROFINA SERICA», «PSA libre y total»…). Para validar:
`~/Desktop/sinonimos_lote2_BORRADOR.xlsx` (hoja «Preguntas»: TG, PCR, sedimento
y microbiología quedan afuera).

La columna `estado` dice `validada por el laboratorio` en las filas que la
bioquímica confirmó (2026-10-20, página de validación consolidada de los lotes
1–3): las formas de órdenes reales de los lotes 1 y 2 y los nombres sueltos que
contestó (TSH, T3, T4, PSA, toxoplasmosis…). `elegida en el panel` marca los
que un operador cargó desde la consola y pasaron al archivo para que todos los
laboratorios los tengan (2026-10-21). El resto sigue siendo borrador.

La columna opcional `si_pide` hace condicional un sinónimo (ADR 0091): solo vale
cuando la misma orden pide alguna de esas prácticas, unidas por `+`. «TG» → TGL
si la orden pide COL, HDR, HDL o LDL (respuesta de la bioquímica, 2026-10-20);
sin eso, TG sigue yendo a una persona.

Formato `escrito;abrevs` (UTF-8, `;`, abreviaturas exactas unidas por `+`,
«UROCULTIVO;RDC+TIP+ATB»); las columnas `estudio` y `estado` son informativas.
`python -m scripts.seed_practice_aliases` lo carga como nombres recordados en
todos los laboratorios (los sinónimos son globales; `--tenant` carga uno solo),
después de verificar cada abreviatura contra el catálogo de cada uno. Nunca
pisa lo que una persona hizo en el panel (ADR 0098): un sinónimo agregado,
editado o quitado desde la consola queda como está, y el script lista los que
difieren de este archivo para alinearlo en un PR.

## `nomenclador_labdemo.csv` — nomenclador de LabWin

Export «Listado de Nomenclador base (ordenado por Denominación)» del LabWin de
LAB DEMO (2026-10-05, 1553 prácticas; CSV latin-1 con `;`). Es la fuente del
catálogo de prácticas (ADR 0071): `python -m scripts.seed_practices` lo
importa al tenant local, igual que «Importar» en el panel. La columna
«Sección» solo se usa para dejar afuera lo marcado «NO USAR»; no se guarda.
Una sola edición nuestra (2026-10-19): «AAA · ANALISIS DE PRUEBA», una práctica de
prueba del LabWin que aparecía como candidata de «pruebas de función hepática» o
«prueba de embarazo», está marcada «NO USAR» acá y se borró del catálogo de staging.

## `practice_prices_dralorenzatti.csv` — precios particulares

Lista de valores particulares del laboratorio `dralorenzatti` («VALORES
PARTICULARES MARZO 2026.xlsx», fechada 2026-03-07; la columna visible, que es la
vigente). Formato `estudio;abrevs;precio` (UTF-8, `;`, pesos enteros). `abrevs`
lleno: el matcher del bot resuelve ese nombre a esas prácticas y el precio se
carga (85). `abrevs` vacío: falta que la bioquímica confirme la práctica; la
columna `propuesta` tiene la nuestra y `nota` la duda (72, entre ellos PTH y
PARATHORMONA, que son la misma práctica con dos precios). `python -m
scripts.seed_practice_prices --tenant dralorenzatti --valid-from 2026-03-07`
hace solo la primera carga de un laboratorio sin lista (producción, un
laboratorio nuevo, una laptop); si ya tiene una, se niega sin escribir nada.
Después la lista se mantiene en «Configuración → Precios» (ADR 0097): este
archivo queda como registro de la lista de marzo 2026 y no se actualiza con lo
que se edita en el panel.

## `study_preparations_dralorenzatti.json`

Las 11 indicaciones de preparación que mandó la bioquímica (2026-10-28, archivos
Word), con el texto tal cual (solo se quitó el encabezado, que pasó a `title`).
`abrevs` es nuestra propuesta de prácticas, a validar por ella; `note` explica
cada propuesta o hueco. Sin `abrevs` (micológico de pies, calcemia/calciuria,
coprocultivo) la preparación queda pendiente y el bot no la manda. `python -m
scripts.seed_study_preparations --tenant dralorenzatti` hace solo la primera
carga de un laboratorio sin preparaciones; después se mantienen en
«Configuración → Preparaciones» (ADR 0108).
