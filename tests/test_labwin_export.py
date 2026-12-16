"""Confirmed orders to the LabWin TXT: queue, hold, number, store (ADR 0109).

Against Postgres: the protocol counter and the export's locks are the point.
The bucket is a fake that keeps what it was given. Every patient is invented.
"""

import asyncio
import uuid
from datetime import UTC, datetime

import pytest
from conftest import ADMIN_TOKEN, login, make_operator, make_tenant
from sqlalchemy import select

from app.domain.form import FormStatus, IntakeForm
from app.domain.labwin_txt import PACIENTES_COLUMNS, parse
from app.domain.tenant import LabwinTxt
from app.domain.tenant import Tenant as TenantConfig
from app.models import (
    Conversation,
    LabwinExport,
    LabwinExportItem,
    LabwinProtocolCounter,
    LabwinWrite,
    Order,
    OutboxItem,
    Sede,
)
from app.providers.knowledge import CoverageEntry
from app.repositories.coverage import CoverageRepository
from app.repositories.outbox import OUTBOX_TYPE_SEND_TEXT
from app.repositories.requests import RequestRepository
from app.services.labwin_export import (
    ExportNotConfigured,
    allocate_numbers,
    export_sede,
    queue_order,
)

NOW = datetime(2026, 12, 16, 13, 0, tzinfo=UTC)


class Bucket:
    def __init__(self, fail: bool = False):
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.fail = fail

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        if self.fail:
            raise RuntimeError("bucket down")
        self.objects[key] = (data, content_type)


def _config(**overrides) -> TenantConfig:
    txt = dict(numbering="sucursal_virtual", sucursal=90, first_number=1, lab_lines=["LAB DEMO"])
    txt.update(overrides)
    return TenantConfig(id="labdemo", name="LAB DEMO", labwin_txt=LabwinTxt(**txt))


async def _sede(sessionmaker, tenant) -> Sede:
    async with sessionmaker() as session, session.begin():
        row = Sede(id=uuid.uuid4(), tenant_id=tenant.id, slug="centro", name="Centro")
        session.add(row)
    return row


async def _coverage(sessionmaker, tenant, **codes: str) -> None:
    async with sessionmaker() as session, session.begin():
        await CoverageRepository(session).save(
            tenant.id,
            [CoverageEntry(name=name, labwin_code=code) for name, code in codes.items()],
            source="import",
        )


async def _confirmed(
    sessionmaker,
    tenant,
    sede,
    *,
    insurer: str = "OSDE",
    practices: tuple[tuple[str, str | None], ...] = (("hemograma", "HEM"),),
    name: str = "Pérez, Juana",
    dni: str = "11222333",
    queue: bool = True,
) -> uuid.UUID:
    """A confirmed order queued for the TXT, as `process_write` leaves it."""
    async with sessionmaker() as session, session.begin():
        conversation = Conversation(
            id=uuid.uuid4(),
            tenant_id=tenant.id,
            sede_id=sede.id,
            wa_phone=f"54911{dni}",
            state="PREINGRESO",
        )
        session.add(conversation)
        await session.flush()
        order = Order(
            id=uuid.uuid4(),
            conversation_id=conversation.id,
            extraction={
                "is_medical_order": True,
                "patient_full_name": name,
                "document_number": dni,
            },
            validated_data={
                "practices": [
                    {"as_written": w, "name": w, "abbreviation": a, "status": "matched"}
                    for w, a in practices
                ]
            },
        )
        session.add(order)
        await session.flush()
        form = IntakeForm(conversation_id=conversation.id, tenant_id=tenant.id)
        form.record("insurer", insurer)
        form.order_id = order.id
        form.status = FormStatus.HUMAN
        request = await RequestRepository(session).save_form(form)
        if queue:
            await queue_order(
                session,
                tenant_id=tenant.id,
                sede_id=sede.id,
                order_id=order.id,
                request_id=request.id,
            )
    return order.id


async def _items(sessionmaker) -> dict[uuid.UUID, LabwinExportItem]:
    async with sessionmaker() as session:
        rows = (await session.execute(select(LabwinExportItem))).scalars()
        return {row.order_id: row for row in rows}


async def _export(sessionmaker, tenant, sede, bucket, config=None):
    return await export_sede(
        sessionmaker,
        bucket,
        tenant=config or _config(),
        tenant_id=tenant.id,
        sede_id=sede.id,
        created_by="recepcion",
        now=NOW,
    )


async def test_a_confirmed_order_goes_out_numbered_in_a_stored_file(sessionmaker, tenant) -> None:
    sede = await _sede(sessionmaker, tenant)
    await _coverage(sessionmaker, tenant, OSDE="52")
    order_id = await _confirmed(sessionmaker, tenant, sede)
    bucket = Bucket()

    result = await _export(sessionmaker, tenant, sede, bucket)

    assert (result.exported, result.held) == (1, 0)
    data, content_type = bucket.objects[result.export.object_key]
    assert content_type == "text/plain; charset=latin-1"
    parsed = parse(data)
    patient = next(fields for kind, fields in parsed.records if kind == "P")
    assert patient[0] == "90-1"
    assert patient[PACIENTES_COLUMNS.index("HClin")] == "11222333"
    assert patient[PACIENTES_COLUMNS.index("Nombre")] == "PÉREZ,JUANA"
    assert patient[PACIENTES_COLUMNS.index("Mutual")] == "52"
    assert patient[PACIENTES_COLUMNS.index("Telefono")] == "1111222333"
    assert patient[PACIENTES_COLUMNS.index("IDOtroSistema")] == str(order_id)
    assert [f[2] for kind, f in parsed.records if kind == "D"] == ["HEM"]
    item = (await _items(sessionmaker))[order_id]
    assert (item.status, item.numero, item.sucursal) == ("exported", 1, 90)
    assert item.export_id == result.export.id
    async with sessionmaker() as session:
        order = await session.get(Order, order_id)
        assert (order.labwin_numero, order.labwin_sucursal) == ("90-1", "90")


async def test_an_order_is_never_exported_twice(sessionmaker, tenant) -> None:
    sede = await _sede(sessionmaker, tenant)
    await _coverage(sessionmaker, tenant, OSDE="52")
    await _confirmed(sessionmaker, tenant, sede)
    bucket = Bucket()
    await _export(sessionmaker, tenant, sede, bucket)

    again = await _export(sessionmaker, tenant, sede, bucket)

    assert (again.export, again.exported) == (None, 0)
    assert len(bucket.objects) == 1


async def test_queueing_the_same_order_twice_keeps_one_item(sessionmaker, tenant) -> None:
    sede = await _sede(sessionmaker, tenant)
    order_id = await _confirmed(sessionmaker, tenant, sede)
    item = (await _items(sessionmaker))[order_id]
    async with sessionmaker() as session, session.begin():
        await queue_order(
            session,
            tenant_id=tenant.id,
            sede_id=sede.id,
            order_id=order_id,
            request_id=item.request_id,
        )
    assert len(await _items(sessionmaker)) == 1


async def test_a_practice_without_labwin_code_holds_the_order_with_the_reason(
    sessionmaker, tenant
) -> None:
    sede = await _sede(sessionmaker, tenant)
    await _coverage(sessionmaker, tenant, OSDE="52")
    held = await _confirmed(
        sessionmaker, tenant, sede, practices=(("hemograma", "HEM"), ("perfil raro", None))
    )
    fine = await _confirmed(sessionmaker, tenant, sede, dni="44555666")
    bucket = Bucket()

    result = await _export(sessionmaker, tenant, sede, bucket)

    assert (result.exported, result.held) == (1, 1)
    items = await _items(sessionmaker)
    assert items[held].status == "held"
    assert items[held].held_reasons == ["practice without LabWin code: perfil raro"]
    assert items[held].numero is None
    assert items[fine].numero == 1
    data, _ = bucket.objects[result.export.object_key]
    assert str(held).encode() not in data


async def test_an_insurer_without_labwin_code_holds_until_it_is_mapped(
    sessionmaker, tenant
) -> None:
    sede = await _sede(sessionmaker, tenant)
    await _coverage(sessionmaker, tenant, OSDE="")
    order_id = await _confirmed(sessionmaker, tenant, sede)
    bucket = Bucket()

    first = await _export(sessionmaker, tenant, sede, bucket)
    items = await _items(sessionmaker)
    assert (first.export, first.held) == (None, 1)
    assert items[order_id].held_reasons == ["insurer without LabWin code"]

    await _coverage(sessionmaker, tenant, OSDE="52")
    second = await _export(sessionmaker, tenant, sede, bucket)

    assert second.exported == 1
    assert (await _items(sessionmaker))[order_id].status == "exported"


async def test_a_failed_upload_spends_no_number_and_marks_nothing(sessionmaker, tenant) -> None:
    sede = await _sede(sessionmaker, tenant)
    await _coverage(sessionmaker, tenant, OSDE="52")
    order_id = await _confirmed(sessionmaker, tenant, sede)

    with pytest.raises(RuntimeError):
        await _export(sessionmaker, tenant, sede, Bucket(fail=True))

    item = (await _items(sessionmaker))[order_id]
    assert (item.status, item.numero) == ("pending", None)
    async with sessionmaker() as session:
        assert await session.get(LabwinProtocolCounter, (sede.id, 90)) is None
        assert (await session.execute(select(LabwinExport))).first() is None
    result = await _export(sessionmaker, tenant, sede, Bucket())
    assert (await _items(sessionmaker))[order_id].numero == 1
    assert result.exported == 1


async def test_reserved_range_numbers_from_the_base_without_prefix(sessionmaker, tenant) -> None:
    sede = await _sede(sessionmaker, tenant)
    await _coverage(sessionmaker, tenant, OSDE="52")
    await _confirmed(sessionmaker, tenant, sede)
    await _confirmed(sessionmaker, tenant, sede, dni="44555666")
    bucket = Bucket()
    config = _config(numbering="rango_reservado", sucursal=0, first_number=500000)

    result = await _export(sessionmaker, tenant, sede, bucket, config)

    data, _ = bucket.objects[result.export.object_key]
    numbers = [fields[0] for kind, fields in parse(data).records if kind == "P"]
    assert numbers == ["500000", "500001"]


async def test_without_settings_no_file_is_generated(sessionmaker, tenant) -> None:
    sede = await _sede(sessionmaker, tenant)
    with pytest.raises(ExportNotConfigured):
        await _export(
            sessionmaker, tenant, sede, Bucket(), TenantConfig(id="labdemo", name="LAB DEMO")
        )


async def test_concurrent_allocations_never_repeat_a_number(sessionmaker, tenant) -> None:
    sede = await _sede(sessionmaker, tenant)

    async def allocate() -> list[int]:
        async with sessionmaker() as session, session.begin():
            return await allocate_numbers(session, sede.id, 90, 3, 100)

    batches = await asyncio.gather(*(allocate() for _ in range(10)))

    numbers = [n for batch in batches for n in batch]
    assert sorted(numbers) == list(range(100, 130))


async def test_concurrent_exports_export_each_order_once(sessionmaker, tenant) -> None:
    sede = await _sede(sessionmaker, tenant)
    await _coverage(sessionmaker, tenant, OSDE="52")
    orders = [await _confirmed(sessionmaker, tenant, sede, dni=f"3000000{i}") for i in range(6)]
    bucket = Bucket()

    results = await asyncio.gather(*(_export(sessionmaker, tenant, sede, bucket) for _ in range(3)))

    assert sum(r.exported for r in results) == 6
    items = await _items(sessionmaker)
    assert sorted(items[o].numero for o in orders) == list(range(1, 7))
    exported = [
        fields[0]
        for data, _ in bucket.objects.values()
        for kind, fields in parse(data).records
        if kind == "P"
    ]
    assert sorted(exported) == [f"90-{n}" for n in range(1, 7)]


async def test_a_confirmed_order_takes_the_preingreso_path_and_is_queued(
    sessionmaker, tenant
) -> None:
    """A tenant config that never mentions an API (ADR 0109): the patient gets
    the preingreso closing, the case waits in PREINGRESO, one `preingreso`
    audit row is written and the order is queued once, a rerun changing
    nothing (at-least-once outbox)."""
    from app.domain.tenant import Sede as SedeConfig
    from app.services.desk.engine import DeskEngine

    sede = await _sede(sessionmaker, tenant)
    order_id = await _confirmed(sessionmaker, tenant, sede, queue=False)
    async with sessionmaker() as session, session.begin():
        order = await session.get(Order, order_id)
        conversation = await session.get(Conversation, order.conversation_id)
        conversation.state = "WRITING"
        request = await RequestRepository(session).latest_for_conversation(conversation.id)
        request.status = FormStatus.WRITING.value
        payload = {
            "conversation_id": str(conversation.id),
            "tenant_slug": "labdemo",
            "order_id": str(order_id),
            "request_id": str(request.id),
            "sede_id": "centro",
        }
    config = TenantConfig(
        id="labdemo",
        name="LAB DEMO",
        sedes=[SedeConfig(id="centro", name="Centro")],
    )
    engine = DeskEngine(
        sessionmaker,
        llm=None,
        knowledge_for=None,
        tables=None,
        tenants_by_slug={"labdemo": config},
    )

    await engine.process_write(payload, outbox_item_id=1)
    await engine.process_write(payload, outbox_item_id=1)

    items = await _items(sessionmaker)
    assert list(items) == [order_id]
    assert (items[order_id].status, items[order_id].sede_id) == ("pending", sede.id)
    async with sessionmaker() as session:
        conversation = await session.get(Conversation, uuid.UUID(payload["conversation_id"]))
        writes = (
            (await session.execute(select(LabwinWrite).where(LabwinWrite.order_id == order_id)))
            .scalars()
            .all()
        )
        replies = (
            (
                await session.execute(
                    select(OutboxItem).where(OutboxItem.type == OUTBOX_TYPE_SEND_TEXT)
                )
            )
            .scalars()
            .all()
        )
        request = await RequestRepository(session).latest_for_conversation(conversation.id)
    assert conversation.state == "PREINGRESO"
    assert request.status == FormStatus.HUMAN.value
    assert [w.status for w in writes] == ["preingreso"]
    bodies = [
        r.payload["body"]
        for r in replies
        if r.payload.get("conversation_id") == str(conversation.id)
    ]
    assert len(bodies) == 1
    assert bodies[0].startswith("Listo, ya tomé todos los datos de tu pedido.")
    assert "quedó registrada" not in bodies[0]


class LinkingBucket(Bucket):
    async def presigned_url(self, key: str, *, expires_in: int = 300, filename=None) -> str:
        return f"https://bucket.test/{key}?name={filename}"


async def _panel(app, client_factory, sessionmaker, tenant):
    app.state.tenants = {"labdemo": _config()}
    app.state.storage = LinkingBucket()
    await make_operator(sessionmaker, tenant, "recepcion.lab")
    operator = client_factory()
    await login(operator, "recepcion.lab")
    bearer = client_factory(Authorization=f"Bearer {ADMIN_TOKEN}")
    return operator, bearer


async def test_an_operator_generates_and_downloads_the_sedes_file(
    app, client_factory, sessionmaker, tenant
) -> None:
    operator, _ = await _panel(app, client_factory, sessionmaker, tenant)
    sede = await _sede(sessionmaker, tenant)
    await _coverage(sessionmaker, tenant, OSDE="52", IOMA="")
    await _confirmed(sessionmaker, tenant, sede)
    held = await _confirmed(sessionmaker, tenant, sede, insurer="IOMA", dni="44555666")

    listed = (await operator.get("/admin/labwin-exports")).json()
    assert listed["configured"] is True
    reasons = {q["order_id"]: q["held_reasons"] for q in listed["queued"]}
    assert reasons[str(held)] == ["insurer without LabWin code"]

    generated = await operator.post("/admin/labwin-exports", json={"sede_id": str(sede.id)})
    assert generated.status_code == 200, generated.text
    body = generated.json()
    assert (body["exported"], body["held"]) == (1, 1)
    file_id = body["file"]["id"]

    after = (await operator.get("/admin/labwin-exports")).json()
    assert [f["id"] for f in after["files"]] == [file_id]
    assert [q["order_id"] for q in after["queued"]] == [str(held)]

    download = await operator.get(f"/admin/labwin-exports/{file_id}/download")
    assert download.status_code == 307
    assert download.headers["location"].endswith(f"name={body['file']['filename']}")


async def test_the_bearer_and_other_laboratories_get_nothing(
    app, client_factory, sessionmaker, tenant
) -> None:
    operator, bearer = await _panel(app, client_factory, sessionmaker, tenant)
    other = await make_tenant(sessionmaker, "otrolab")
    their_sede = await _sede(sessionmaker, other)
    async with sessionmaker() as session, session.begin():
        theirs = LabwinExport(
            id=uuid.uuid4(),
            tenant_id=other.id,
            sede_id=their_sede.id,
            object_key="otrolab/x.txt",
            filename="x.txt",
            order_count=1,
            created_by="otro",
        )
        session.add(theirs)

    assert (await bearer.get("/admin/labwin-exports")).status_code == 403
    assert (await operator.get(f"/admin/labwin-exports/{theirs.id}/download")).status_code == 404
    posted = await operator.post("/admin/labwin-exports", json={"sede_id": str(their_sede.id)})
    assert posted.status_code == 404
    assert (await client_factory().get("/admin/labwin-exports")).status_code in (401, 403)


async def test_a_laboratory_without_settings_cannot_generate(
    app, client_factory, sessionmaker, tenant
) -> None:
    operator, _ = await _panel(app, client_factory, sessionmaker, tenant)
    app.state.tenants = {"labdemo": TenantConfig(id="labdemo", name="LAB DEMO")}
    sede = await _sede(sessionmaker, tenant)

    assert (await operator.get("/admin/labwin-exports")).json()["configured"] is False
    posted = await operator.post("/admin/labwin-exports", json={"sede_id": str(sede.id)})
    assert posted.status_code == 409


async def test_a_new_reserved_range_never_continues_the_old_numbers(sessionmaker, tenant) -> None:
    sede = await _sede(sessionmaker, tenant)
    await _coverage(sessionmaker, tenant, OSDE="52")
    await _confirmed(sessionmaker, tenant, sede)
    await _export(sessionmaker, tenant, sede, Bucket())
    later = await _confirmed(sessionmaker, tenant, sede, dni="44555666")
    renumbered = await _confirmed(sessionmaker, tenant, sede, dni="55666777")
    bucket = Bucket()

    await _export(
        sessionmaker,
        tenant,
        sede,
        bucket,
        _config(numbering="rango_reservado", sucursal=0, first_number=500000),
    )

    items = await _items(sessionmaker)
    assert [(items[o].sucursal, items[o].numero) for o in (later, renumbered)] == [
        (0, 500000),
        (0, 500001),
    ]


async def test_a_raised_first_number_moves_the_counter_up(sessionmaker, tenant) -> None:
    sede = await _sede(sessionmaker, tenant)
    async with sessionmaker() as session, session.begin():
        assert await allocate_numbers(session, sede.id, 0, 2, 10) == [10, 11]
    async with sessionmaker() as session, session.begin():
        assert await allocate_numbers(session, sede.id, 0, 1, 900) == [900]


async def test_the_birth_date_goes_in_fnacim(sessionmaker, tenant) -> None:
    sede = await _sede(sessionmaker, tenant)
    await _coverage(sessionmaker, tenant, OSDE="52")
    order_id = await _confirmed(sessionmaker, tenant, sede)
    async with sessionmaker() as session, session.begin():
        order = await session.get(Order, order_id)
        order.extraction = {**order.extraction, "birth_date": "17/05/1980"}
    bucket = Bucket()

    result = await _export(sessionmaker, tenant, sede, bucket)

    data, _ = bucket.objects[result.export.object_key]
    patient = next(fields for kind, fields in parse(data).records if kind == "P")
    assert patient[PACIENTES_COLUMNS.index("FNacim")] == "17-05-1980"


async def test_reset_drops_a_queued_order_with_the_conversation(sessionmaker, tenant) -> None:
    """`/reset` (ADR 0016) wipes a conversation whose order waits for the TXT:
    the queue item goes with its order and request, so the reset never trips on
    the item's foreign keys."""
    from app.services.reset import reset_conversation

    sede = await _sede(sessionmaker, tenant)
    order_id = await _confirmed(sessionmaker, tenant, sede)
    async with sessionmaker() as session, session.begin():
        conversation_id = (await session.get(Order, order_id)).conversation_id
        await reset_conversation(session, conversation_id)

    assert await _items(sessionmaker) == {}
    async with sessionmaker() as session:
        assert await session.get(Order, order_id) is None
        assert (await session.get(Conversation, conversation_id)).state == "INICIO"
