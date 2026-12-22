# Ejemplos

## Pide el domicilio y ya da la dirección
Paciente: «Necesito que vengan a casa, Mitre 1000, Avellaneda»
1. `record_field` home_visit 'true' y `locate_address` («Mitre 1000», «Avellaneda») en el mismo mensaje.
2. Preguntá si la dirección es correcta y llamá `ask` con address_confirmation.

## Varias direcciones posibles
`locate_address` devuelve varias: preguntá cuál es la suya. Cuando elige, `record_field` address con el texto de la lista. Elegirla ya la confirma.

## La dirección queda fuera del alcance
Decile que no llegamos a esa dirección y ofrecele acercarse a una sede. Si acepta, `record_field` home_visit 'false' y seguí con lo que falte.

## Cambia de idea
Paciente: «Mejor voy yo» → `record_field` home_visit 'false'. Se pierden dirección y turno: preguntá la sede si aparece en `missing`.
