"""A LabWin practice the laboratory does not do (PPD, the biochemist
2026-10-24): marked «no se hace» on its catalog row (ADR 0103). The bot says
so for the practice and its synonyms, never loads it, and a catalog re-import
keeps the mark."""

import uuid
from datetime import UTC, datetime

import pytest
from conftest import login, make_operator
from sqlalchemy import select

from app.domain.form import IntakeForm
from app.domain.order import ExtractedPractice
from app.domain.tenant import Sede
from app.domain.tenant import Tenant as TenantConfig
from app.models import PracticeRecord
from app.services.desk import templates
from app.services.desk.engine import DeskEngine
from app.services.desk.tools import DeskTools, DeskTurn
from app.services.gates import GateTables, alias_key, check_practices

NOMEN = [
    {"Abrev": "GLU", "Nombre": "GLUCEMIA", "Codigo": ""},
    {"Abrev": "PPD", "Nombre": "MANTOUX INTRADERMORREACCION", "Codigo": ""},
]
OBRASOC = [{"Numero": "1", "Nombre": "PARTICULAR"}]
ALIASES = {alias_key("tuberculina"): ("PPD",)}


class FakeTables:
    def __init__(self, not_done: frozenset[str] = frozenset({"PPD"})):
        self._not_done = not_done

    async def get(self, tenant_slug: str) -> GateTables:
        return GateTables(
            nomen=NOMEN, obrasoc=OBRASOC, medicos=[], aliases=ALIASES, not_done=self._not_done
        )


def _turn(tables: FakeTables | None = None, form: IntakeForm | None = None) -> DeskTurn:
    return DeskTurn(
        tenant=TenantConfig(
            id="labdemo",
            name="LAB DEMO",
            sedes=[Sede(id="centro", name="Centro", labwin_base_url="http://localhost")],
        ),
        form=form or IntakeForm(),
        knowledge=None,
        tables=tables or FakeTables(),
        extraction=None,
        patient_text="",
        now=datetime.now(UTC),
    )


async def test_asking_for_a_practice_marked_not_done_says_we_do_not():
    turn = _turn()

    result, is_error = await DeskTools(turn).run(
        "lookup_coverage", {"insurer": None, "practice": "PPD"}
    )

    assert is_error is False
    assert result["not_offered"] == ["PPD"]
    assert "practice_known" not in result
    assert turn.not_offered == ["En el laboratorio no hacemos PPD."]
    assert turn.citations == []


async def test_its_synonyms_are_not_done_either():
    turn = _turn()

    result, _ = await DeskTools(turn).run(
        "lookup_coverage", {"insurer": None, "practice": "tuberculina"}
    )

    assert result["not_offered"] == ["tuberculina"]


async def test_unmarked_the_practice_is_known_as_before():
    turn = _turn(FakeTables(frozenset()))

    result, is_error = await DeskTools(turn).run(
        "lookup_coverage", {"insurer": None, "practice": "PPD"}
    )

    # «PPD» alone is a LabWin abbreviation: a candidate a person confirms (ADR 0071).
    assert is_error is False
    assert result["practice_known"] is True
    assert result["several_variants"] is True
    assert "not_offered" not in result
    assert turn.citations == []


async def test_a_walk_in_keeps_the_rest():
    form = IntakeForm()
    form.record("has_order", False)
    turn = _turn(form=form)

    result, is_error = await DeskTools(turn).run("record_practices", {"names": ["PPD", "glucemia"]})

    assert is_error is False
    assert result["not_offered"] == ["PPD"]
    assert [p.abbreviation for p in form.practice_list()] == ["GLU"]


def test_an_order_line_marked_not_done_is_never_loaded():
    checked = check_practices(
        [
            ExtractedPractice(name="Mantoux", abbreviation="PPD"),
            ExtractedPractice(name="Glucemia", abbreviation="GLU"),
        ],
        NOMEN,
        ALIASES,
        not_done=frozenset({"PPD"}),
    )

    assert checked.practices[0] == {
        "as_written": "Mantoux",
        "abbreviation": None,
        "codigo": None,
        "name": None,
        "status": "not_offered",
        "kind": "Mantoux",
    }
    assert checked.practices[1]["abbreviation"] == "GLU"
    assert checked.not_offered() == ["Mantoux"]
    assert not checked.critical


def test_a_candidate_list_only_partly_marked_keeps_the_other_candidates():
    nomen = [*NOMEN, {"Abrev": "PPD2", "Nombre": "MANTOUX 2 UT", "Codigo": ""}]

    checked = check_practices(
        [ExtractedPractice(name="Mantoux", abbreviation=None)],
        nomen,
        ALIASES,
        not_done=frozenset({"PPD"}),
    )

    assert checked.practices[0]["status"] == "ambiguous"
    assert checked.practices[0]["candidates"] == [{"abbreviation": "PPD2", "name": "MANTOUX 2 UT"}]
    assert checked.not_offered() == []


async def test_an_order_read_hand_off_for_an_unknown_line_still_names_what_we_do_not_do():
    engine = DeskEngine(None, llm=None, knowledge_for=None, tables=FakeTables(), tenants_by_slug={})

    outcome, checked = await engine._unknown_practices(
        "labdemo",
        [
            ExtractedPractice(name="Mantoux", abbreviation="PPD"),
            ExtractedPractice(name="Zzyzx", abbreviation=None),
        ],
    )

    assert outcome is not None and outcome.derive
    assert outcome.reply == (
        "En el laboratorio no hacemos Mantoux.\n\n"
        + templates.handoff_practices_to_review(["Zzyzx"], from_order=True)
    )
    assert [r["status"] for r in checked["practices"]] == ["not_offered", "unknown"]


# --- the panel and a re-import (Postgres) -------------------------------------

BASE = "/admin/config/practices"


@pytest.fixture
def tables(app):
    class Invalidating:
        def invalidate(self, tenant_slug: str) -> None:
            pass

    app.state.tables = Invalidating()
    return app.state.tables


async def _admin(client_factory, sessionmaker, tenant):
    await make_operator(sessionmaker, tenant, "admin.lab", role="admin")
    client = client_factory()
    await login(client, "admin.lab")
    return client


async def _not_done(sessionmaker, tenant) -> dict[str, bool]:
    async with sessionmaker() as session:
        rows = await session.execute(
            select(PracticeRecord.abrev, PracticeRecord.not_done).where(
                PracticeRecord.tenant_id == tenant.id
            )
        )
    return dict(rows.all())


async def _seed(sessionmaker, tenant) -> None:
    async with sessionmaker() as session, session.begin():
        for position, row in enumerate(NOMEN):
            session.add(
                PracticeRecord(
                    id=uuid.uuid4(),
                    tenant_id=tenant.id,
                    abrev=row["Abrev"],
                    nombre=row["Nombre"],
                    name_key=row["Nombre"].lower(),
                    position=position,
                )
            )


async def test_an_admin_marks_a_practice_and_a_re_import_keeps_the_mark(
    client_factory, sessionmaker, tenant, tables
):
    await _seed(sessionmaker, tenant)
    admin = await _admin(client_factory, sessionmaker, tenant)
    marked = {
        "abrev": "PPD",
        "nombre": "MANTOUX INTRADERMORREACCION",
        "realization_days": [],
        "turnaround_days": 0,
        "not_done": True,
    }

    response = await admin.put(f"{BASE}/PPD", json=marked)

    assert response.status_code == 200, response.text
    assert await _not_done(sessionmaker, tenant) == {"GLU": False, "PPD": True}
    listed = (await admin.get(BASE)).json()["rows"]
    assert [r["not_done"] for r in listed] == [False, True]

    # LabWin's export has no such column: the file brings every practice unmarked.
    imported = [
        {"abrev": r["Abrev"], "nombre": r["Nombre"], "realization_days": [], "turnaround_days": 0}
        for r in NOMEN
    ]
    preview = await admin.post(
        f"{BASE}/import/preview?format=csv",
        content="Abreviación;Denominación\nGLU;GLUCEMIA\nPPD;MANTOUX INTRADERMORREACCION\n".encode(),
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["changed"] == []
    response = await admin.post(f"{BASE}/import/apply", json={"entries": imported})

    assert response.status_code == 200, response.text
    assert await _not_done(sessionmaker, tenant) == {"GLU": False, "PPD": True}


async def test_an_edit_that_does_not_send_the_mark_keeps_it(
    client_factory, sessionmaker, tenant, tables
):
    """A stale panel bundle or a script PUTs the row without `not_done`: the
    mark stays as it was (review of #219)."""
    await _seed(sessionmaker, tenant)
    admin = await _admin(client_factory, sessionmaker, tenant)
    row = {
        "abrev": "PPD",
        "nombre": "MANTOUX INTRADERMORREACCION",
        "realization_days": [0],
        "turnaround_days": 2,
    }
    marked = await admin.put(f"{BASE}/PPD", json={**row, "not_done": True})
    assert marked.status_code == 200, marked.text

    response = await admin.put(f"{BASE}/PPD", json=row)

    assert response.status_code == 200, response.text
    assert response.json()["not_done"] is True
    assert await _not_done(sessionmaker, tenant) == {"GLU": False, "PPD": True}
    listed = {r["abrev"]: r for r in (await admin.get(BASE)).json()["rows"]}
    assert listed["PPD"]["turnaround_days"] == 2


async def test_an_edit_that_sends_the_mark_off_clears_it(
    client_factory, sessionmaker, tenant, tables
):
    await _seed(sessionmaker, tenant)
    admin = await _admin(client_factory, sessionmaker, tenant)
    row = {
        "abrev": "PPD",
        "nombre": "MANTOUX INTRADERMORREACCION",
        "realization_days": [],
        "turnaround_days": 0,
    }
    await admin.put(f"{BASE}/PPD", json={**row, "not_done": True})

    response = await admin.put(f"{BASE}/PPD", json={**row, "not_done": False})

    assert response.status_code == 200, response.text
    assert await _not_done(sessionmaker, tenant) == {"GLU": False, "PPD": False}
