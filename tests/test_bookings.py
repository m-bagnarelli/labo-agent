"""The panel's bookings (ADR 0107, S8): every operator of the laboratory lists
a day's bookings and cancels or moves one; another laboratory, the bearer and
a caller without a session do none of it. The conversation's detail carries
its request's booking."""

import uuid
from datetime import UTC, datetime, time, timedelta

from conftest import ADMIN_TOKEN, login, make_operator, make_tenant

from app.models import Agenda, AgendaBooking, Conversation, Request
from app.services.order_date import ARGENTINA

BASE = "/admin/bookings"
PLACE = {
    "written": "Av. Mitre 1000",
    "locality": "Avellaneda",
    "normalized": "AV BARTOLOME MITRE 1000, Avellaneda, Buenos Aires",
    "lat": -34.6655,
    "lon": -58.3622,
    "exact": True,
}


async def _seed(sessionmaker, tenant):
    """An agenda open every day 07:00–12:00, one place, and one booking
    tomorrow at 07:00 for a home visit."""
    tomorrow = datetime.now(UTC).astimezone(ARGENTINA).date() + timedelta(days=1)
    starts = datetime.combine(tomorrow, time(7), ARGENTINA)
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
        )
        conversation = Conversation(id=uuid.uuid4(), tenant_id=tenant.id, wa_phone="5491100000001")
        session.add_all([agenda, conversation])
        await session.flush()
        request = Request(id=uuid.uuid4(), conversation_id=conversation.id, tenant_id=tenant.id)
        session.add(request)
        await session.flush()
        booking = AgendaBooking(
            id=uuid.uuid4(),
            tenant_id=tenant.id,
            agenda_id=agenda.id,
            request_id=request.id,
            conversation_id=conversation.id,
            starts_at=starts,
            ends_at=starts + timedelta(hours=5),
            status="booked",
            details={
                "place": PLACE,
                "floor_apartment": "3° B",
                "directions": "timbre roto",
                "km": 14.1,
                "amount": 30000,
                "exempt": False,
            },
        )
        session.add(booking)
    return booking, conversation, tomorrow


async def _operator(client_factory, sessionmaker, tenant, username="ana.op"):
    await make_operator(sessionmaker, tenant, username)
    client = client_factory()
    await login(client, username)
    return client


async def test_an_operator_lists_a_day_and_sees_where_to_go(client_factory, sessionmaker, tenant):
    booking, conversation, tomorrow = await _seed(sessionmaker, tenant)
    operator = await _operator(client_factory, sessionmaker, tenant)

    listed = await operator.get(BASE, params={"day": tomorrow.isoformat()})

    assert listed.status_code == 200
    [row] = listed.json()
    assert row["id"] == str(booking.id)
    assert row["wa_phone"] == "5491100000001"
    visit = row["home_visit"]
    assert visit["place"]["normalized"] == PLACE["normalized"]
    assert (visit["floor_apartment"], visit["amount"]) == ("3° B", 30000)
    assert visit["map_url"] == "https://www.google.com/maps?q=-34.6655,-58.3622"
    other_day = (tomorrow + timedelta(days=1)).isoformat()
    assert (await operator.get(BASE, params={"day": other_day})).json() == []

    detail = (await operator.get(f"/admin/conversations/{conversation.id}")).json()
    assert detail["booking"]["id"] == str(booking.id)


async def test_an_operator_moves_and_cancels(client_factory, sessionmaker, tenant):
    booking, _, tomorrow = await _seed(sessionmaker, tenant)
    operator = await _operator(client_factory, sessionmaker, tenant)

    slots = (await operator.get(f"{BASE}/{booking.id}/slots")).json()
    # Tomorrow's only place is this booking's own.
    assert tomorrow.isoformat() not in [s["starts_at"][:10] for s in slots]
    target = slots[0]["starts_at"]
    moved = await operator.post(f"{BASE}/{booking.id}/move", json={"starts_at": target})
    assert moved.status_code == 200, moved.text
    assert moved.json()["starts_at"] == target

    assert (await operator.post(f"{BASE}/{booking.id}/cancel")).status_code == 204
    day = target[:10]
    assert (await operator.get(BASE, params={"day": day})).json() == []
    assert (await operator.post(f"{BASE}/{booking.id}/cancel")).status_code == 404


async def test_a_taken_slot_is_refused(client_factory, sessionmaker, tenant):
    booking, _, tomorrow = await _seed(sessionmaker, tenant)
    operator = await _operator(client_factory, sessionmaker, tenant)
    taken = datetime.combine(tomorrow, time(7), ARGENTINA).isoformat()

    refused = await operator.post(f"{BASE}/{booking.id}/move", json={"starts_at": taken})

    assert refused.status_code == 409
    assert refused.json()["detail"] == {"code": "slot_taken"}


async def test_another_laboratory_and_the_bearer_do_nothing(client_factory, sessionmaker, tenant):
    booking, _, tomorrow = await _seed(sessionmaker, tenant)
    other = await make_tenant(sessionmaker, "otrolab")
    stranger = await _operator(client_factory, sessionmaker, other, "otro.op")
    bearer = client_factory(Authorization=f"Bearer {ADMIN_TOKEN}")
    day = {"day": tomorrow.isoformat()}

    assert (await stranger.get(BASE, params=day)).json() == []
    assert (await stranger.post(f"{BASE}/{booking.id}/cancel")).status_code == 404
    assert (await stranger.get(f"{BASE}/{booking.id}/slots")).status_code == 404
    assert (await bearer.get(BASE, params=day)).status_code == 403
    assert (await client_factory().get(BASE, params=day)).status_code in (401, 403)


async def test_an_earlier_case_booking_is_not_shown(client_factory, sessionmaker, tenant):
    booking, conversation, _ = await _seed(sessionmaker, tenant)
    async with sessionmaker() as session, session.begin():
        request = await session.get(Request, booking.request_id)
        request.status = "DONE"
        row = await session.get(Conversation, conversation.id)
        # A new case began after that request closed (ADR 0090).
        row.case_started_at = datetime.now(UTC) + timedelta(minutes=1)
    operator = await _operator(client_factory, sessionmaker, tenant)

    detail = (await operator.get(f"/admin/conversations/{conversation.id}")).json()

    assert detail["request"] is None
    assert detail["booking"] is None
