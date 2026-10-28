"""«¿Cuándo puedo ir?» opens with the fixed no-turno line (2026-10-28).

Golden «when_and_insurer_both_answered» was flaky: asked «cuándo podría ser»,
the model sometimes added «no hace falta sacar turno» in its own words, which
the prompt forbids («turno» only inside the fixed line). The question is about
a visit the patient may think needs a booking, so the prompt now asks for the
fixed line there too."""

from app.domain.tenant import Sede
from app.domain.tenant import Tenant as TenantConfig
from app.prompts.desk import build_desk_system

SEDES = [
    Sede(id="centro", name="Sede Centro", labwin_base_url="http://localhost"),
    Sede(id="norte", name="Sede Norte", labwin_base_url="http://localhost"),
]


def test_the_when_to_come_rule_opens_with_the_fixed_line():
    prompt = build_desk_system(TenantConfig(id="lab", name="Lab", sedes=SEDES))
    rule = prompt[prompt.index("Si pregunta cuándo puede ir") :]
    rule = rule[: rule.index("\n\n")]

    assert "«No hace falta turno: te acercás a la sede en el horario de atención.»" in rule
