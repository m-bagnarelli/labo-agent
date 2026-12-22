"""Confirmed orders to the LabWin InterChg TXT (ADR 0109).

A confirmed order is queued (`queue_order`, in the write's transaction). An
operator generates a sede's file (`export_sede`): in one transaction the
queued orders are locked, mapped to the laboratory's LabWin codes, numbered
from the sede's counter, rendered, stored in the bucket and marked exported.
An order whose practice or insurer has no LabWin code is held with the reason
and goes out once the mapping exists. If the upload fails nothing is
committed: no number is spent and no order is marked.
"""

import re
import uuid
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Literal

import structlog
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.labwin_txt import ExportHeader, ExportOrder, ExportPractice, held_reasons, render
from app.domain.order import OrderExtraction
from app.domain.tenant import LabwinTxt
from app.domain.tenant import Tenant as TenantConfig
from app.models import (
    Conversation,
    LabwinExport,
    LabwinExportItem,
    LabwinProtocolCounter,
    Order,
    Request,
    Sede,
)
from app.providers.knowledge import CoverageEntry, normalize
from app.repositories.coverage import CoverageRepository
from app.repositories.requests import to_form
from app.services.coverage import match_insurer
from app.services.desk.tools import export_practices
from app.services.order_date import ARGENTINA, parse_order_date

log = structlog.get_logger(__name__)

PENDING, HELD, EXPORTED = "pending", "held", "exported"
# The operator's review of a queued order (ADR 0111).
UNREVIEWED, APPROVED, REJECTED = "pending", "approved", "rejected"

_PARTICULAR = {"particular", "particulares"}


class ReviewConflict(RuntimeError):
    """The decision no longer applies: the order changed, was already decided
    or exported, or cannot go in a file yet."""


class ExportNotConfigured(RuntimeError):
    """The laboratory has no `labwin_txt` settings: its numbering is undecided."""


@dataclass(frozen=True)
class ExportResult:
    export: LabwinExport | None
    exported: int
    held: int


async def queue_order(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    sede_id: uuid.UUID,
    order_id: uuid.UUID,
    request_id: uuid.UUID,
) -> None:
    """Queue a confirmed order for the sede's next file; a second call for
    the same order (an at-least-once retry) changes nothing."""
    await session.execute(
        insert(LabwinExportItem)
        .values(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            sede_id=sede_id,
            order_id=order_id,
            request_id=request_id,
            status=PENDING,
            held_reasons=[],
        )
        .on_conflict_do_nothing(index_elements=["order_id"])
    )


async def allocate_numbers(
    session: AsyncSession, sede_id: uuid.UUID, sucursal: int, count: int, first_number: int
) -> list[int]:
    """`count` protocol numbers for the sede's sucursal, never handed out
    twice: the counter row is created once and advanced with `UPDATE …
    RETURNING`, which locks it until the caller's transaction ends. A
    `first_number` raised later (a new reserved range) is honored: numbering
    never goes below it."""
    await session.execute(
        insert(LabwinProtocolCounter)
        .values(sede_id=sede_id, sucursal=sucursal, next_numero=first_number)
        .on_conflict_do_nothing(index_elements=["sede_id", "sucursal"])
    )
    start = func.greatest(LabwinProtocolCounter.next_numero, first_number)
    end = (
        await session.execute(
            update(LabwinProtocolCounter)
            .where(
                LabwinProtocolCounter.sede_id == sede_id,
                LabwinProtocolCounter.sucursal == sucursal,
            )
            .values(next_numero=start + count)
            .returning(LabwinProtocolCounter.next_numero)
        )
    ).scalar_one()
    return list(range(end - count, end))


async def export_sede(
    sessionmaker: async_sessionmaker[AsyncSession],
    storage,
    *,
    tenant: TenantConfig,
    tenant_id: uuid.UUID,
    sede_id: uuid.UUID,
    created_by: str,
    now: datetime,
) -> ExportResult:
    """Generate the sede's file from its queued orders (pending and held)."""
    config = tenant.labwin_txt
    if config is None:
        raise ExportNotConfigured(tenant.id)
    async with sessionmaker() as session, session.begin():
        sede = await session.get(Sede, sede_id)
        items = list(
            (
                await session.execute(
                    select(LabwinExportItem)
                    .where(
                        LabwinExportItem.sede_id == sede_id,
                        LabwinExportItem.tenant_id == tenant_id,
                        LabwinExportItem.status.in_((PENDING, HELD)),
                    )
                    .order_by(LabwinExportItem.queued_at, LabwinExportItem.id)
                    .with_for_update(skip_locked=True)
                )
            ).scalars()
        )
        # Inside the lock: a decision taken while this waited is the one that counts.
        items = [item for item in items if _may_export(item, config)]
        entries = await CoverageRepository(session).list_entries(tenant_id)
        ready: list[tuple[LabwinExportItem, ExportOrder]] = []
        for item in items:
            order = await _export_order(session, item, config, entries)
            reasons = held_reasons(order)
            if reasons:
                item.status, item.held_reasons = HELD, reasons
            else:
                ready.append((item, order))
        held = len(items) - len(ready)
        if not ready:
            return ExportResult(None, 0, held)

        numbers = await allocate_numbers(
            session, sede_id, config.sucursal, len(ready), config.first_number
        )
        numbered = [
            (item, _with_number(order, numero, config.sucursal))
            for (item, order), numero in zip(ready, numbers, strict=True)
        ]
        orders = [order for _, order in numbered]
        header = ExportHeader(
            lab_lines=tuple(config.lab_lines),
            since=min(o.created_at for o in orders),
            until=max(o.created_at for o in orders),
            kind=config.kind,
            s=config.s,
        )
        data = render(header, orders, encoding=config.encoding)
        export_id = uuid.uuid4()
        local = now.astimezone(ARGENTINA)
        filename = f"labwin-{tenant.id}-{sede.slug}-{local:%Y%m%d-%H%M%S}.txt"
        key = f"{tenant.id}/labwin-exports/{export_id}.txt"
        # Before the commit: a failed upload rolls back the numbers and the marks.
        await storage.put(key, data, f"text/plain; charset={config.encoding}")
        export = LabwinExport(
            id=export_id,
            tenant_id=tenant_id,
            sede_id=sede_id,
            object_key=key,
            filename=filename,
            order_count=len(orders),
            created_by=created_by,
        )
        session.add(export)
        await session.flush()
        for item, order in numbered:
            item.status, item.held_reasons = EXPORTED, []
            item.export_id, item.exported_at = export_id, now
            item.numero, item.sucursal = order.numero, order.sucursal
            stored = await session.get(Order, item.order_id)
            stored.labwin_numero = _protocol(order)
            stored.labwin_sucursal = str(order.sucursal)
        log.info("labwin_export.generated", export_id=str(export_id), orders=len(orders), held=held)
        return ExportResult(export, len(orders), held)


def _may_export(item: LabwinExportItem, config: LabwinTxt) -> bool:
    if item.review == REJECTED:
        return False
    return item.review == APPROVED or not config.require_approval


async def review_order(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    order_id: uuid.UUID,
    config: LabwinTxt,
    action: Literal["approve", "correct", "reject"],
    version: int,
    operator: str,
    now: datetime,
    note: str | None = None,
    corrections: dict | None = None,
) -> LabwinExportItem | None:
    """One operator decision on a queued order (ADR 0111); None: no such order.

    The decision is bound to the version the operator read: a correction
    raises it and withdraws the approval, so what is approved is exactly what
    goes in the file. The row lock is the one `export_sede` takes."""
    item = (
        await session.execute(
            select(LabwinExportItem)
            .where(LabwinExportItem.order_id == order_id, LabwinExportItem.tenant_id == tenant_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if item is None:
        return None
    if item.status == EXPORTED:
        raise ReviewConflict("already_exported")
    if item.review == REJECTED:
        raise ReviewConflict("already_rejected")
    if item.version != version:
        raise ReviewConflict("changed")
    if action == "approve":
        entries = await CoverageRepository(session).list_entries(tenant_id)
        if held_reasons(await _export_order(session, item, config, entries)):
            raise ReviewConflict("held")
        item.review = APPROVED
    elif action == "reject":
        item.review = REJECTED
    else:
        changes = dict(corrections or {})
        if removed := changes.get("removed_practices"):
            earlier = item.corrections.get("removed_practices", [])
            changes["removed_practices"] = list(dict.fromkeys([*earlier, *removed]))
        item.corrections = {**item.corrections, **changes}
        item.version += 1
        item.review = UNREVIEWED
    item.reviewed_by, item.reviewed_at, item.review_note = operator, now, note
    log.info("labwin_export.reviewed", order_id=str(order_id), action=action, version=item.version)
    return item


async def order_preview(
    session: AsyncSession,
    item: LabwinExportItem,
    config: LabwinTxt | None,
    entries: list[CoverageEntry],
) -> tuple[ExportOrder, str]:
    """The order as it would go out, and its insurer's name, for the panel."""
    request = await session.get(Request, item.request_id)
    form = to_form(request)
    insurer = item.corrections.get("insurer") or (
        "Particular" if form.is_particular() else form.value("insurer") or ""
    )
    return await _export_order(session, item, config, entries), insurer


async def _export_order(
    session: AsyncSession,
    item: LabwinExportItem,
    config: LabwinTxt | None,
    entries: list[CoverageEntry],
) -> ExportOrder:
    """The order as the file needs it, with today's LabWin codes: a code
    mapped after the conversation lets a held order go out."""
    order = await session.get(Order, item.order_id)
    request = await session.get(Request, item.request_id)
    conversation = await session.get(Conversation, order.conversation_id)
    form = to_form(request)
    extraction = OrderExtraction.model_validate(order.extraction or {})
    fixed = item.corrections or {}
    full_name = fixed.get("full_name") or extraction.patient_full_name or ""
    surname, given = _split_name(full_name)
    today = item.queued_at.astimezone(ARGENTINA).date()
    practices: dict[str, ExportPractice] = {}
    for label, abbrev in export_practices(order.validated_data, form):
        # Each abbreviation once, like the closing (ADR 0079); an unmapped one by its name.
        if label in fixed.get("removed_practices", ()):
            continue
        practices.setdefault(abbrev or f"?{label}", ExportPractice(label, abbrev))
    return ExportOrder(
        numero=0,
        sucursal=config.sucursal if config else 0,
        created_at=item.queued_at.astimezone(ARGENTINA).replace(tzinfo=None),
        hclin=re.sub(
            r"\D", "", fixed.get("dni") or form.value("dni") or extraction.document_number or ""
        ),
        full_name=full_name,
        surname=surname,
        given_names=given,
        mutual=_mutual(form, entries, fixed.get("insurer")),
        practices=tuple(practices.values()),
        external_id=str(order.id),
        birth_date=_past_date(extraction.birth_date, today),
        credential=extraction.credential_number or "",
        phone=_local_phone(conversation.wa_phone),
        doctor=extraction.doctor_name or "",
        prescribed_on=parse_order_date(extraction.order_date, today),
        home_visit=form.is_home_visit,
        origin=config.origin if config else "",
    )


def _mutual(form, entries: list[CoverageEntry], corrected: str | None = None) -> str | None:
    """The insurer's LabWin code from the coverage list as it is now; a
    particular order takes the «Particular» row's code. None: no code."""
    if normalize(corrected) in _PARTICULAR if corrected else form.is_particular():
        entry = next((e for e in entries if normalize(e.name) in _PARTICULAR), None)
    else:
        match = match_insurer(entries, corrected or form.value("insurer") or "")
        entry = match.entry if match is not None else None
    return (entry.obrasoc_code or None) if entry is not None else None


def _split_name(full_name: str) -> tuple[str, str]:
    """«APELLIDO, NOMBRES» as written on the order; without a comma the
    split is unknown and both parts stay empty (Nombre carries it whole)."""
    surname, comma, given = full_name.partition(",")
    return (surname.strip(), given.strip()) if comma else ("", "")


def _past_date(text_value: str | None, today: date) -> date | None:
    """A birth date read day-first; anything doubtful stays empty."""
    return parse_order_date(text_value, today)


def _local_phone(wa_phone: str) -> str:
    """WhatsApp's 549 + area + number, as the lab writes it: area + number."""
    digits = re.sub(r"\D", "", wa_phone or "")
    for prefix in ("549", "54"):
        if digits.startswith(prefix) and len(digits) - len(prefix) == 10:
            return digits[len(prefix) :]
    return digits


def _with_number(order: ExportOrder, numero: int, sucursal: int) -> ExportOrder:
    return replace(order, numero=numero, sucursal=sucursal)


def _protocol(order: ExportOrder) -> str:
    return f"{order.sucursal}-{order.numero}" if order.sucursal else str(order.numero)
