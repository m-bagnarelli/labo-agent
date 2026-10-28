"""Agendas: free slots, the booking's capacity under concurrency and a home
visit's price by distance band (ADR 0107, S2, S3, S6)."""

import asyncio
import uuid
from datetime import date, datetime, time, timedelta

import pytest

from app.domain.agenda import AgendaHours, AgendaRules, DistanceBand, HomeVisit, Place
from app.models import Agenda, Conversation, Request
from app.services.agendas import SlotTaken, book, free_slots, quote
from app.services.order_date import ARGENTINA

# dralorenzatti (S10): Monday–Saturday, one slot 07:00–12:00, no limit, a day ahead.
LORENZATTI = AgendaRules(
    slot_minutes=300,
    notice_days=1,
    window_days=7,
    hours=[AgendaHours(weekday=d, first=time(7), last=time(7)) for d in range(6)],
)
MONDAY_EVENING = datetime(2026, 11, 2, 20, 0, tzinfo=ARGENTINA)


def _at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), ARGENTINA)


def test_a_day_ahead_from_tomorrow_whatever_the_hour_today():
    slots = free_slots(LORENZATTI, {}, MONDAY_EVENING)

    days = [s.starts_at.date() for s in slots]
    # Tuesday to next Monday; no Sunday.
    assert days == [date(2026, 11, d) for d in (3, 4, 5, 6, 7, 9)]
    first = slots[0]
    assert first.starts_at == _at(date(2026, 11, 3), 7)
    assert first.ends_at == _at(date(2026, 11, 3), 12)
    assert first.places_left is None


def test_slots_step_by_the_duration_up_to_the_last_one():
    rules = AgendaRules(
        slot_minutes=20,
        notice_days=0,
        window_days=1,
        hours=[AgendaHours(weekday=1, first=time(8), last=time(9))],
    )
    slots = free_slots(rules, {}, MONDAY_EVENING)

    tuesday = date(2026, 11, 3)
    assert [s.starts_at for s in slots] == [_at(tuesday, 8, m) for m in (0, 20, 40)] + [
        _at(tuesday, 9)
    ]


def test_without_notice_a_slot_already_started_is_not_offered():
    rules = AgendaRules(
        slot_minutes=60,
        notice_days=0,
        window_days=0,
        hours=[AgendaHours(weekday=0, first=time(19), last=time(21))],
    )
    slots = free_slots(rules, {}, MONDAY_EVENING)

    assert [s.starts_at.hour for s in slots] == [21]


def test_a_full_slot_is_not_offered_and_places_count_down():
    rules = AgendaRules(
        slot_minutes=60,
        notice_days=1,
        window_days=1,
        hours=[AgendaHours(weekday=1, first=time(8), last=time(9), places=2)],
    )
    tuesday = date(2026, 11, 3)
    booked = {_at(tuesday, 8): 2, _at(tuesday, 9): 1}
    slots = free_slots(rules, booked, MONDAY_EVENING)

    assert [(s.starts_at, s.places_left) for s in slots] == [(_at(tuesday, 9), 1)]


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
SETTINGS = HomeVisit(origin=ORIGIN, bands=BANDS, exempt_insurers=["unidad coronaria (metodo)"])


def _place(lat: float, lon: float) -> Place:
    return Place(written="x", locality="y", normalized="z", lat=lat, lon=lon, exact=True)


QUILMES_CENTRO = _place(-34.7200676236621, -58.254346982141)  # 5.5 km
AVELLANEDA = _place(-34.660214064754115, -58.36789189987381)  # 14.6 km
CABA = _place(-34.6144420654301, -58.4458763250916)  # 23.1 km
LA_PLATA = _place(-34.9214, -57.9545)  # ≈ 34 km


def test_the_first_band_that_reaches_the_distance_sets_the_price():
    assert quote(SETTINGS, QUILMES_CENTRO, None).amount == 10000
    assert quote(SETTINGS, AVELLANEDA, None).amount == 30000
    caba = quote(SETTINGS, CABA, None)
    assert (caba.km, caba.amount, caba.reached) == (23.1, 64800, True)


def test_beyond_the_last_band_the_laboratory_does_not_go():
    far = quote(SETTINGS, LA_PLATA, None)
    assert far.reached is False
    assert far.amount is None


def test_an_exempt_insurer_pays_nothing():
    metodo = quote(SETTINGS, AVELLANEDA, "unidad coronaria (metodo)")
    assert (metodo.amount, metodo.exempt) == (0, True)
    assert quote(SETTINGS, AVELLANEDA, "osde").amount == 30000


def test_no_bands_means_no_price_to_quote():
    unpriced = quote(HomeVisit(origin=ORIGIN), AVELLANEDA, None)
    assert unpriced.amount is None
    assert unpriced.reached is True


async def _agenda_with_requests(sessionmaker, tenant, places: int | None, requests: int):
    rules = AgendaRules(
        slot_minutes=300,
        notice_days=1,
        window_days=7,
        hours=[
            AgendaHours(weekday=d, first=time(7), last=time(7), places=places) for d in range(6)
        ],
    )
    async with sessionmaker() as session, session.begin():
        agenda = Agenda(
            id=uuid.uuid4(),
            tenant_id=tenant.id,
            name="Domicilios",
            kind="home_visit",
            active=True,
            slot_minutes=rules.slot_minutes,
            notice_days=rules.notice_days,
            window_days=rules.window_days,
            hours=[h.model_dump(mode="json") for h in rules.hours],
        )
        session.add(agenda)
        ids = []
        for n in range(requests):
            conversation = Conversation(
                id=uuid.uuid4(), tenant_id=tenant.id, wa_phone=f"54911000000{n:02d}"
            )
            session.add(conversation)
            await session.flush()
            row = Request(id=uuid.uuid4(), conversation_id=conversation.id, tenant_id=tenant.id)
            session.add(row)
            ids.append((row.id, conversation.id))
    return agenda.id, ids


async def _book(sessionmaker, agenda_id, request_id, conversation_id, starts_at):
    async with sessionmaker() as session, session.begin():
        agenda = await session.get(Agenda, agenda_id)
        return await book(
            session,
            agenda,
            request_id=request_id,
            conversation_id=conversation_id,
            starts_at=starts_at,
            details={},
            now=MONDAY_EVENING,
        )


TUESDAY_7 = datetime.combine(date(2026, 11, 3), time(7), ARGENTINA)


async def test_the_last_place_is_given_once_even_at_the_same_time(sessionmaker, tenant):
    agenda_id, ids = await _agenda_with_requests(sessionmaker, tenant, places=1, requests=2)

    results = await asyncio.gather(
        *(_book(sessionmaker, agenda_id, r, c, TUESDAY_7) for r, c in ids),
        return_exceptions=True,
    )

    booked = [r for r in results if not isinstance(r, BaseException)]
    refused = [r for r in results if isinstance(r, SlotTaken)]
    assert len(booked) == 1 and len(refused) == 1
    assert booked[0].ends_at - booked[0].starts_at == timedelta(hours=5)


async def test_a_slot_outside_the_agenda_is_refused(sessionmaker, tenant):
    agenda_id, [(r, c)] = await _agenda_with_requests(sessionmaker, tenant, None, requests=1)
    sunday = datetime.combine(date(2026, 11, 8), time(7), ARGENTINA)
    monday_now = datetime.combine(date(2026, 11, 2), time(7), ARGENTINA)

    with pytest.raises(SlotTaken):
        await _book(sessionmaker, agenda_id, r, c, sunday)
    # Notice: today is never bookable with a day ahead.
    with pytest.raises(SlotTaken):
        await _book(sessionmaker, agenda_id, r, c, monday_now)


async def test_booking_again_moves_the_request_to_the_new_slot(sessionmaker, tenant):
    agenda_id, [(r, c)] = await _agenda_with_requests(sessionmaker, tenant, None, requests=1)
    wednesday = TUESDAY_7 + timedelta(days=1)

    await _book(sessionmaker, agenda_id, r, c, TUESDAY_7)
    moved = await _book(sessionmaker, agenda_id, r, c, wednesday)

    assert moved.starts_at == wednesday
    async with sessionmaker() as session:
        from sqlalchemy import select

        from app.models import AgendaBooking

        rows = (await session.execute(select(AgendaBooking.status))).scalars().all()
    assert sorted(rows) == ["booked", "cancelled"]


async def test_booking_the_same_slot_again_keeps_the_booking(sessionmaker, tenant):
    agenda_id, [(r, c)] = await _agenda_with_requests(sessionmaker, tenant, places=1, requests=1)

    first = await _book(sessionmaker, agenda_id, r, c, TUESDAY_7)
    again = await _book(sessionmaker, agenda_id, r, c, TUESDAY_7)

    assert again.id == first.id


async def test_a_booking_cancelled_meanwhile_is_not_moved(sessionmaker, tenant):
    from app.models import AgendaBooking
    from app.services.agendas import cancel, move

    agenda_id, [(r, c)] = await _agenda_with_requests(sessionmaker, tenant, None, requests=1)
    booked = await _book(sessionmaker, agenda_id, r, c, TUESDAY_7)
    async with sessionmaker() as session, session.begin():
        cancel(await session.get(AgendaBooking, booked.id), now=MONDAY_EVENING, operator_id=None)

    async with sessionmaker() as session, session.begin():
        agenda = await session.get(Agenda, agenda_id)
        stale = await session.get(AgendaBooking, booked.id)
        stale.status = "booked"  # what a reader saw before the cancel committed
        session.expunge(stale)
        session.add(stale)
        with pytest.raises(SlotTaken):
            await move(
                session,
                agenda,
                stale,
                starts_at=TUESDAY_7 + timedelta(days=1),
                now=MONDAY_EVENING,
                operator_id=None,
            )


async def test_reset_deletes_a_conversation_with_a_booking(sessionmaker, tenant):
    from sqlalchemy import func, select

    from app.models import AgendaBooking
    from app.services.reset import reset_conversation

    agenda_id, [(r, c)] = await _agenda_with_requests(sessionmaker, tenant, None, requests=1)
    await _book(sessionmaker, agenda_id, r, c, TUESDAY_7)

    async with sessionmaker() as session, session.begin():
        counts = await reset_conversation(session, c)

    assert (counts.agenda_bookings, counts.requests) == (1, 1)
    async with sessionmaker() as session:
        left = await session.scalar(select(func.count()).select_from(AgendaBooking))
        assert left == 0
        assert await session.get(Agenda, agenda_id) is not None
