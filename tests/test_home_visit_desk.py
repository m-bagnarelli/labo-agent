"""A home visit in the patient conversation (ADR 0107, S5–S7), driven through
the desk tools without the model.

The biochemist: «Domicilios de Lunes a Sabados de 7am a 12 del mediodia. Los
pacientes de "Metodo" no pagan absolutamente nada.» Mariano: «El paciente dira
la direccion de su domicilio, para que la extraccionista luego sepa a donde
ir.» Code locates the address, reads it back, offers only free slots and
prices it by distance band; the model never writes an address, slot or
amount."""

import json
import uuid
from datetime import UTC, datetime

from app.domain.agenda import DistanceBand, HomeVisit, InsurerScheduled, Place
from app.domain.form import FormStatus, IntakeForm, Practice
from app.domain.tenant import Sede
from app.domain.tenant import Tenant as TenantConfig
from app.prompts.desk import build_desk_system
from app.providers.georef import Area, GeorefUnavailable, Located
from app.services.agendas import Slot
from app.services.desk import templates
from app.services.desk.engine import terminal_reply
from app.services.desk.home_visit import HomeVisitAgenda, HomeVisitLines, slot_label
from app.services.desk.tools import DeskTools, DeskTurn
from app.services.order_date import ARGENTINA

ORIGIN = Place(
    written="Av. Calchaquí 4666",
    locality="Quilmes Oeste",
    normalized="AV CALCHAQUI 4666, Quilmes, Buenos Aires",
    lat=-34.76656889077906,
    lon=-58.27344615340555,
    exact=True,
)
BANDS = [
    DistanceBand(up_to_km=4, amount=5000),
    DistanceBand(up_to_km=8, amount=10000),
    DistanceBand(up_to_km=16, amount=30000),
    DistanceBand(up_to_km=25, amount=64800),
]
TUESDAY = Slot(
    datetime(2026, 11, 3, 7, tzinfo=ARGENTINA), datetime(2026, 11, 3, 12, tzinfo=ARGENTINA), None
)
WEDNESDAY = Slot(
    datetime(2026, 11, 4, 7, tzinfo=ARGENTINA), datetime(2026, 11, 4, 12, tzinfo=ARGENTINA), None
)
TEXT = "Domicilios de lunes a sábados de 7 a 12."
AVELLANEDA = Area("Avellaneda", "06035", "06", -34.678, -58.341)
MITRE = Located("AV BARTOLOME MITRE 1000, Avellaneda, Buenos Aires", -34.6655, -58.3622)


class FakeGeoref:
    """Knows Avellaneda (one Mitre 1000, two San Martín 300), Bernal (no
    street) and La Plata (out of reach)."""

    def __init__(self, down: bool = False):
        self.down = down

    async def areas(self, locality: str, near=None):
        if self.down:
            raise GeorefUnavailable("areas")
        return {
            "avellaneda": [AVELLANEDA],
            "bernal": [Area("Bernal", "06658", "06", -34.7109, -58.2834)],
            "la plata": [Area("La Plata", "06441", "06", -34.9214, -57.9545)],
        }.get(locality.lower(), [])

    async def addresses(self, address: str, area: Area):
        if area.name == "Avellaneda" and address.lower().startswith("mitre"):
            return [MITRE]
        if area.name == "Avellaneda" and address.lower().startswith("san martin"):
            return [
                Located("140 SAN MARTIN 300, Avellaneda, Buenos Aires", -34.67, -58.35),
                Located("52 SAN MARTIN 300, Avellaneda, Buenos Aires", -34.68, -58.36),
            ]
        return []


def _turn(
    *, agenda: bool = True, bands=BANDS, georef=None, slots=(TUESDAY, WEDNESDAY), sedes=None
) -> DeskTurn:
    form = IntakeForm()
    form.status = FormStatus.COLLECTING
    form.record("has_order", False)
    form.record(
        "practices",
        [Practice(as_written="glucemia", name="GLUCEMIA", abbreviation="GLU").model_dump()],
    )
    form.record("particular", True)
    sedes = sedes or [
        Sede(id="quilmes", name="Sede Quilmes Oeste", labwin_base_url="http://localhost"),
        Sede(id="bernal", name="Sede Bernal", labwin_base_url="http://localhost"),
    ]
    home = (
        HomeVisitAgenda(
            agenda_id=uuid.uuid4(),
            sede_id="quilmes",
            patient_text=TEXT,
            settings=HomeVisit(
                origin=ORIGIN, bands=bands, exempt_insurers=["unidad coronaria (metodo)"]
            ),
            slots=list(slots),
        )
        if agenda
        else None
    )
    return DeskTurn(
        tenant=TenantConfig(id="labdemo", name="LAB DEMO", sedes=sedes),
        form=form,
        knowledge=None,
        tables=None,
        extraction=None,
        patient_text="",
        now=datetime(2026, 11, 2, 20, tzinfo=ARGENTINA).astimezone(UTC),
        home_visit=home,
        georef=georef if georef is not None else FakeGeoref(),
    )


async def _run(turn: DeskTurn, name: str, **args):
    return await DeskTools(turn).run(name, args)


async def _located(turn: DeskTurn, street="Mitre 1000", locality="Avellaneda"):
    await _run(turn, "record_field", field="home_visit", value="true")
    return await _run(
        turn,
        "locate_address",
        street=street,
        locality=locality,
        floor_apartment="3° B",
        directions="timbre roto",
    )


async def test_a_home_visit_starts_with_the_agenda_text_and_its_sede():
    turn = _turn()

    result, is_error = await _run(turn, "record_field", field="home_visit", value="true")

    assert not is_error
    assert turn.form.value("sede_id") == "quilmes"
    assert TEXT in turn.citations
    assert result["missing"] == ["address"]


async def test_without_an_agenda_it_is_handed_to_a_person():
    turn = _turn(agenda=False)

    result, is_error = await _run(turn, "record_field", field="home_visit", value="true")

    assert is_error and result["error"] == "no_home_visits"
    assert "hand_off" in result["hint"]
    assert not turn.form.is_home_visit


async def test_the_address_is_read_back_priced_then_confirmed():
    turn = _turn()

    result, _ = await _located(turn)

    assert result["missing"] == ["address_confirmation"]
    assert "Dirección: AV BARTOLOME MITRE 1000, Avellaneda, Buenos Aires (3° B)" in turn.citations
    assert "La extracción a domicilio sale $30.000." in turn.citations

    asked, _ = await _run(turn, "ask", field="address_confirmation")
    assert asked == {"ok": True}
    assert [o.reply for o in turn.choices.options] == ["Sí, es esa", "No, es otra"]
    confirmed, _ = await _run(turn, "record_field", field="address_confirmed", value="Sí, es esa")
    assert confirmed["missing"] == ["slot"]


async def test_several_streets_are_a_list_and_picking_one_confirms_it():
    turn = _turn()

    result, is_error = await _located(turn, street="San Martin 300")

    assert is_error and result["error"] == "several_addresses"
    replies = [o.reply for o in turn.choices.options]
    assert replies == [
        "140 SAN MARTIN 300, Avellaneda, Buenos Aires",
        "52 SAN MARTIN 300, Avellaneda, Buenos Aires",
    ]
    picked, _ = await _run(turn, "record_field", field="address", value=replies[1])
    assert picked["missing"] == ["slot"]
    assert "ya está confirmada" in picked["hint"]
    assert turn.form.address_confirmed


async def test_picking_one_written_short_still_picks_it():
    """Golden «home_visit_two_streets» (2026-10-28): the patient tapped «52 SAN
    MARTIN 300, Avellaneda, Buenos Aires», the model recorded «52 SAN MARTIN
    300», and the list came back again: the start of one listed address is it."""
    turn = _turn()
    await _located(turn, street="San Martin 300")

    picked, is_error = await _run(turn, "record_field", field="address", value="52 SAN MARTIN 300")

    assert not is_error
    assert picked["missing"] == ["slot"]
    assert turn.form.value("address")["place"]["normalized"].startswith("52 SAN MARTIN")


async def test_a_start_that_fits_no_listed_address_is_not_a_pick():
    turn = _turn()
    await _located(turn, street="San Martin 300")

    result, is_error = await _run(turn, "record_field", field="address", value="San Martin 300")

    assert is_error and result["error"] == "unknown_address"


async def test_a_street_georef_lacks_uses_the_locality_and_keeps_what_was_written():
    turn = _turn()

    await _located(turn, street="Zapiola 100", locality="Bernal")

    place = turn.form.value("address")["place"]
    assert (place["exact"], place["written"], place["locality"]) == (False, "Zapiola 100", "Bernal")
    assert "Dirección: Zapiola 100, Bernal (3° B)" in turn.citations
    assert "La extracción a domicilio sale $10.000." in turn.citations


async def test_beyond_the_last_band_the_laboratory_does_not_go():
    turn = _turn()

    result, _ = await _located(turn, street="Calle 7 100", locality="La Plata")

    assert result["reached"] is False
    assert turn.citations == [templates.home_visit_out_of_reach("La Plata")]
    assert not turn.form.is_home_visit
    assert turn.form.value("address") is None


async def test_an_unknown_locality_is_asked_again_and_georef_down_hands_off():
    turn = _turn()
    result, is_error = await _located(turn, locality="Narnia")
    assert is_error and result["error"] == "unknown_locality"
    assert turn.terminal is None

    down = _turn(georef=FakeGeoref(down=True))
    result, _ = await _located(down)
    assert result["handed_off"] is True
    assert down.terminal.kind == "handoff"


async def test_no_bands_means_a_person_quotes_it():
    turn = _turn(bands=[])

    result, _ = await _located(turn)

    assert result["handed_off"] is True
    assert turn.terminal.reason == "home visit without a price"


async def test_only_free_slots_are_offered_and_one_is_picked_by_its_label():
    turn = _turn()
    await _located(turn)
    await _run(turn, "record_field", field="address_confirmed", value="true")

    asked, _ = await _run(turn, "ask", field="slot")

    assert asked["slots"] == ["martes 3/11, de 7:00 a 12:00", "miércoles 4/11, de 7:00 a 12:00"]
    assert [o.title for o in turn.choices.options] == ["mar 3/11 · 7:00", "mié 4/11 · 7:00"]
    picked, _ = await _run(turn, "record_field", field="slot", value=asked["slots"][1])
    assert picked["missing"] == []
    unknown, is_error = await _run(turn, "record_field", field="slot", value="domingo")
    assert is_error and unknown["error"] == "unknown_slot"


async def _ready(turn: DeskTurn, slot: Slot = WEDNESDAY):
    await _located(turn)
    await _run(turn, "record_field", field="address_confirmed", value="true")
    await _run(turn, "record_field", field="slot", value=slot_label(slot))


async def test_a_walk_in_home_visit_closes_with_where_when_and_the_price():
    turn = _turn()
    await _ready(turn)

    result, _ = await _run(turn, "complete_request")

    assert result == {"ok": True, "closed": "walk_in"}
    assert turn.book_home_visit is True
    reply = terminal_reply(turn.terminal, turn.citations, turn.not_offered)
    assert reply.startswith("Listo, te visitamos en tu domicilio para hacerte el estudio.")
    assert "• Domicilio: AV BARTOLOME MITRE 1000, Avellaneda, Buenos Aires (3° B)" in reply
    assert "• Indicaciones: timbre roto" in reply
    assert "• Visita: miércoles 4/11, de 7:00 a 12:00" in reply
    assert "• Extracción a domicilio: $30.000" in reply
    assert "Acercate" not in reply and "Dirección:" not in reply.split("\n\n")[1]


async def test_a_slot_taken_meanwhile_is_asked_again():
    turn = _turn()
    await _ready(turn)
    # The agenda as loaded this turn no longer has Wednesday free.
    turn.home_visit = HomeVisitAgenda(
        agenda_id=turn.home_visit.agenda_id,
        sede_id="quilmes",
        patient_text=TEXT,
        settings=turn.home_visit.settings,
        slots=[TUESDAY],
    )

    result, is_error = await _run(turn, "complete_request")

    assert is_error and result["error"] == "slot_taken"
    assert result["missing"] == ["slot"]
    assert turn.terminal is None


async def test_an_exempt_insurer_hears_no_charge():
    turn = _turn()
    turn.form.record("insurer", "Unidad Coronaria (Método)")
    await _ready(turn)

    await _run(turn, "complete_request")

    reply = terminal_reply(turn.terminal, turn.citations, turn.not_offered)
    assert "• Extracción a domicilio: sin cargo" in reply


async def test_changing_to_a_sede_drops_the_visit():
    turn = _turn()
    await _ready(turn)

    await _run(turn, "record_field", field="home_visit", value="false")

    form = turn.form
    assert (form.is_home_visit, form.value("address"), form.value("slot")) == (False, None, None)
    # Two sedes: the agenda's sede was code's choice, so it is asked again.
    assert form.missing() == ["sede_id"]


def test_the_summary_shows_the_visit_instead_of_the_sede():
    summary = templates.confirmation_summary(
        practices=["glucemia"],
        sede=Sede(
            id="quilmes",
            name="Sede Quilmes Oeste",
            address="Av. Calchaquí 4666",
            labwin_base_url="http://localhost",
        ),
        coverage="Particular",
        dni=None,
        home_visit=HomeVisitLines(
            address="AV X 1, Avellaneda",
            directions="",
            slot="martes 3/11, de 7:00 a 12:00",
            amount=30000,
            exempt=False,
        ),
    )

    assert "Dirección:" not in summary
    assert "• Domicilio: AV X 1, Avellaneda" in summary
    assert "• Visita: martes 3/11, de 7:00 a 12:00" in summary


def test_the_prompt_is_unchanged_without_home_visits():
    tenant = TenantConfig(id="labdemo", name="LAB DEMO", sedes=[])

    plain = build_desk_system(tenant)

    assert "domicilio" not in plain.lower()
    assert build_desk_system(tenant, home_visits=True).startswith(plain)


def test_a_form_without_a_visit_keeps_its_fingerprint():
    form = IntakeForm()
    form.record("has_order", False)
    before = form.fingerprint()
    form.record("home_visit", False)

    assert form.fingerprint() == before


async def test_the_engine_books_the_slot_or_says_it_cannot(sessionmaker, tenant):
    from datetime import timedelta

    from sqlalchemy import select

    from app.models import Agenda, AgendaBooking, Conversation, Request
    from app.services.desk.engine import DeskEngine

    tomorrow = datetime.now(UTC).astimezone(ARGENTINA).date() + timedelta(days=1)
    starts = datetime.combine(tomorrow, datetime.min.time().replace(hour=7), ARGENTINA)
    slot = Slot(starts, starts + timedelta(hours=5), 1)
    async with sessionmaker() as session, session.begin():
        agenda = Agenda(
            id=uuid.uuid4(),
            tenant_id=tenant.id,
            name="Domicilios",
            kind="home_visit",
            active=True,
            slot_minutes=300,
            notice_days=1,
            window_days=7,
            hours=[
                {"weekday": d, "first": "07:00", "last": "07:00", "places": 1} for d in range(7)
            ],
            home_visit=HomeVisit(origin=ORIGIN, bands=BANDS).model_dump(mode="json"),
        )
        session.add(agenda)
        forms = []
        for n in range(2):
            conversation = Conversation(id=uuid.uuid4(), tenant_id=tenant.id, wa_phone=f"54911{n}")
            session.add(conversation)
            await session.flush()
            row = Request(id=uuid.uuid4(), conversation_id=conversation.id, tenant_id=tenant.id)
            session.add(row)
            form = IntakeForm(id=row.id, conversation_id=conversation.id, tenant_id=tenant.id)
            form.record("home_visit", True)
            form.record("address", {"place": MITRE_PLACE, "confirmed": True})
            form.record("slot", {"starts_at": slot.starts_at.isoformat(), "label": "x"})
            forms.append(form)

    results = []
    for form in forms:
        async with sessionmaker() as session, session.begin():
            results.append(
                await DeskEngine._book_home_visit(session, form, form.conversation_id, tenant.id)
            )

    assert results == [True, False]
    async with sessionmaker() as session:
        [booking] = (await session.execute(select(AgendaBooking))).scalars().all()
    assert (booking.details["amount"], booking.details["km"]) == (30000, 13.9)


MITRE_PLACE = {
    "written": "Mitre 1000",
    "locality": "Avellaneda",
    "normalized": MITRE.normalized,
    "lat": MITRE.lat,
    "lon": MITRE.lon,
    "exact": True,
}


async def test_the_sede_cannot_change_during_a_visit():
    turn = _turn()
    await _ready(turn)

    result, is_error = await _run(turn, "record_field", field="sede", value="bernal")

    assert is_error and result["error"] == "home_visit_sede"
    assert turn.form.value("sede_id") == "quilmes"


def test_without_an_agenda_the_tools_have_no_home_visit():
    from app.services.desk.tools import TOOL_DEFINITIONS, tool_definitions

    plain = tool_definitions(home_visits=False)
    assert plain is TOOL_DEFINITIONS
    names = [t["name"] for t in plain]
    assert "locate_address" not in names
    record = next(t for t in plain if t["name"] == "record_field")
    assert "home_visit" not in record["input_schema"]["properties"]["field"]["enum"]
    assert "domicilio" not in json.dumps(plain, ensure_ascii=False).lower()
    home = tool_definitions(home_visits=True)
    assert "locate_address" in [t["name"] for t in home]


METODO_TEXT = "Con Método el domicilio lo pedís llamando al 3754-7777."


def _scheduled_turn() -> DeskTurn:
    turn = _turn()
    settings = turn.home_visit.settings.model_copy(
        update={
            "insurer_scheduled": [
                InsurerScheduled(key="unidad coronaria (metodo)", text=METODO_TEXT)
            ]
        }
    )
    turn.home_visit = HomeVisitAgenda(
        agenda_id=turn.home_visit.agenda_id,
        sede_id="quilmes",
        patient_text=TEXT,
        settings=settings,
        slots=turn.home_visit.slots,
    )
    turn.form.record("insurer", "UNIDAD CORONARIA (MÉTODO)")
    return turn


async def test_an_insurer_that_schedules_the_visit_gets_its_text_and_no_booking():
    """S11: Método books its own visits; the bot asks no address nor slot."""
    turn = _scheduled_turn()

    result, _ = await _run(turn, "record_field", field="home_visit", value="true")

    assert result["missing"] == []
    assert METODO_TEXT in turn.citations
    closed, _ = await _run(turn, "complete_request")
    assert closed == {"ok": True, "closed": "walk_in"}
    assert turn.book_home_visit is False
    reply = terminal_reply(turn.terminal, turn.citations, turn.not_offered)
    assert reply.count(METODO_TEXT) == 1
    # Método books the visit; the window is still the laboratory's.
    assert TEXT in reply
    assert "Visita:" not in reply and "Extracción a domicilio" not in reply


async def test_an_insurer_named_after_the_address_was_asked_stops_the_booking():
    turn = _scheduled_turn()
    turn.form.insurer = None
    turn.form.record("particular", True)
    await _run(turn, "record_field", field="home_visit", value="true")
    assert turn.form.missing() == ["address"]

    turn.form.record("insurer", "UNIDAD CORONARIA (MÉTODO)")
    result, _ = await _run(turn, "record_field", field="particular", value="false")

    assert "address" not in result["missing"]
