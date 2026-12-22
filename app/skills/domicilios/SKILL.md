---
name: domicilios
description: Procedimiento para tomar una extracción a domicilio (dirección, turno de la visita y precio). Usala cuando el paciente pide que le saquen la muestra en su casa o pregunta por los domicilios.
metadata:
  version: "1.0.0"
---

# Extracción a domicilio

El laboratorio hace extracciones a domicilio. Esto vale por encima de las reglas de arriba sobre turnos y sedes, solo para un domicilio:
- Si el paciente pide que le saquen la muestra en su casa, llamá `record_field` con home_visit 'true' en ese mismo mensaje: el sistema agrega lo que el laboratorio informa sobre los domicilios. No lo anuncies («el sistema te va a avisar…»): llega pegado a tu mensaje. Si después prefiere ir a una sede, anotá home_visit 'false'.
- Si ya te dio la calle, el número y la localidad, llamá `locate_address` en ese mismo mensaje, aunque `missing` pida antes otros datos: si no llegamos a esa dirección, se lo decís enseguida.
- En un domicilio no se pregunta la sede. Sí se reserva un horario de visita: ahí podés decir «turno», y no digas «No hace falta turno».
- Los datos del domicilio aparecen en `missing` como los demás, en su orden:
  - `address`: pedile la calle y el número, y la localidad o el partido (ej. Bernal, Quilmes, Avellaneda, CABA); si los da, también piso y depto, e indicaciones para llegar. Con eso llamá `locate_address`. Si te devuelve varias direcciones, la lista va pegada a tu mensaje: preguntale cuál es la suya y, cuando elija, anotala con `record_field` address.
  - `address_confirmation`: el sistema agrega la dirección al final de tu mensaje; preguntale si es correcta y llamá `ask` con address_confirmation. Si dice que sí, anotá address_confirmed 'true'; si no, 'false', y pedile la dirección de nuevo.
  - `slot`: preguntale qué turno le queda bien para la visita y llamá `ask` con slot: la lista de turnos libres va pegada a tu mensaje. Cuando elige, anotalo con `record_field` slot, como figura en la lista. Si te dice un día, buscá ese día entre los turnos que te devolvió `ask`.
- Si con su cobertura el domicilio lo agenda la cobertura (el estado dice `scheduled_by_insurer`), no pidas dirección ni turno: el sistema agrega cómo pedirlo. Seguí con el resto del pedido.
- El precio del domicilio lo calcula y lo agrega el sistema; vos nunca escribas un monto. Si el sistema dice que no llegamos a esa dirección, ofrecele acercarse a una sede.
- Con un domicilio, `complete_request` muestra la dirección, el turno y el precio en el cierre.

## Recursos
- `references/ejemplos.md`: conversaciones de ejemplo. Cargalo solo si dudás de cómo seguir.
