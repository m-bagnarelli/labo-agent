"""The local demo end to end with a scripted model, and the skill the agent
loads on demand (ADR 0110). The demo chat, the outbox worker, the desk engine
and its tools are the real ones; only the model's answers are fixed."""

import asyncio
import json
import uuid
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from conftest import ADMIN_TOKEN, login, make_operator
from test_home_visit_desk import _turn

from app.config import Settings
from app.domain.order import ExtractedPractice, OrderExtraction
from app.main import create_app
from app.prompts.desk import build_desk_system
from app.providers.knowledge import CoverageEntry
from app.providers.local import LocalStorage
from app.providers.storage import StorageError
from app.repositories.coverage import CoverageRepository
from app.repositories.practices import PracticeRepository
from app.repositories.tenants import TenantRepository
from app.services.desk import skills
from app.services.desk.tools import DeskTools
from app.services.order_date import ARGENTINA
from app.services.practice_catalog import PracticeEntry
from scripts.golden import report
from scripts.golden.scenarios import SCENARIOS

PHONE = "5490012345678"


def _tool(name, **values):
    return SimpleNamespace(type="tool_use", id=f"t{uuid.uuid4().hex}", name=name, input=values)


def _text(text):
    return SimpleNamespace(type="text", text=text)


def _step(*blocks):
    stop = "tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn"
    return SimpleNamespace(content=list(blocks), stop_reason=stop)


class ScriptedModel:
    def __init__(self, *steps):
        self.steps = list(steps)
        self.calls = []

    async def desk_turn(self, **kwargs):
        self.calls.append(kwargs)
        return self.steps.pop(0)

    async def extract_order(self, content, media_type, **_):
        assert content
        return OrderExtraction(
            is_medical_order=True,
            patient_full_name="PÉREZ, JUAN CARLOS",
            document_number="30123456",
            insurer_name="OSDE",
            order_date=f"{datetime.now(ARGENTINA):%d/%m/%Y}",
            practices=[ExtractedPractice(name="Hemograma")],
        )


async def test_the_skill_is_offered_by_name_and_loaded_on_demand():
    [skill] = skills.available(home_visits=True)
    system = build_desk_system(_turn().tenant, skills=(skill,))
    assert skill.description in system
    assert "locate_address" not in system  # the procedure itself is not there yet

    tools = DeskTools(_turn())
    body, error = await tools.run("load_skill", {"name": "domicilios", "resource": ""})
    assert not error and "locate_address" in body["content"]
    assert body["skill"] == {"name": "domicilios", "version": "1.0.0"}
    more, error = await tools.run(
        "load_skill", {"name": "domicilios", "resource": "references/ejemplos.md"}
    )
    assert not error and more["content"].startswith("# Ejemplos")
    assert "locate_address" in build_desk_system(_turn().tenant, skills=(skill,), active=(skill,))


async def test_a_skill_the_laboratory_has_not_or_a_path_outside_is_refused():
    without = DeskTools(_turn(agenda=False))
    result, error = await without.run("load_skill", {"name": "domicilios", "resource": ""})
    assert error and result == {"ok": False, "error": "unknown_skill", "available": []}
    result, error = await DeskTools(_turn()).run(
        "load_skill", {"name": "domicilios", "resource": "../../config.py"}
    )
    assert error and result["error"] == "unknown_resource"


async def test_folder_storage_keeps_files_inside_its_folder(tmp_path):
    storage = LocalStorage(tmp_path)
    await storage.put("lab/a.txt", b"x", "text/plain")
    assert await storage.exists("lab/a.txt")
    with pytest.raises(StorageError):
        storage.path("../outside.txt")


def _demo_settings(database_url, tmp_path, **more) -> Settings:
    return Settings(
        _env_file=None,
        **{
            "environment": "local",
            "demo_chat": True,
            "demo_storage_path": tmp_path,
            "tenants_config_path": "tenants.demo.json",
            "database_url": database_url,
            "anthropic_api_key": "scripted",
            "admin_api_token": ADMIN_TOKEN,
            "turn_debounce_seconds": 0.05,
            "outbox_poll_interval_seconds": 0.05,
            **more,
        },
    )


async def test_the_demo_does_not_exist_outside_local(database_url, tmp_path):
    app = create_app(_demo_settings(database_url, tmp_path, environment="staging"))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get("/demo")).status_code == 404
        assert (await client.post("/demo/messages", json={})).status_code == 404


async def _until(client, ready):
    """Poll the demo chat, as its page does, until `ready(conversation)`."""
    for _ in range(200):
        view = (await client.get("/demo/messages", params={"phone": PHONE})).json()
        if ready(view):
            return view
        await asyncio.sleep(0.05)
    raise AssertionError(f"never ready: {view}")


async def test_from_the_photo_to_the_approved_file(
    sessionmaker, database_url, tmp_path, monkeypatch
):
    """The whole path: chat → photo → tools → queue → operator → TXT."""
    settings = _demo_settings(database_url, tmp_path)
    model = ScriptedModel(
        _step(
            _tool("record_field", field="has_order", value="true"),
            _text("Mandame una foto de la orden."),
        ),
        _step(_text("Mandame una foto de la orden.")),
        _step(_text("Listo, ya leí tu orden. ¿En qué sede te lo vas a hacer?")),
        _step(
            _tool("record_field", field="sede", value="sede-centro"),
            _tool("complete_request"),
        ),
    )
    monkeypatch.setattr("app.main.LLMProvider", lambda **_: model)
    async with sessionmaker() as session, session.begin():
        [config] = settings.load_tenants()
        lab = await TenantRepository(session).sync_from_config(config)
        await TenantRepository(session).sync_numbers([config])
        await PracticeRepository(session).replace_all(
            lab.id, [PracticeEntry(abrev="HEM", nombre="HEMOGRAMA")]
        )
        await CoverageRepository(session).save(
            lab.id, [CoverageEntry(name="OSDE", labwin_code="69")], source="import"
        )
    await make_operator(sessionmaker, lab, "operador")
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=transport, base_url="http://test", headers={"Origin": "http://test"}
        ) as client,
    ):
        await client.post("/demo/messages", json={"phone": PHONE, "text": "Tengo una orden"})
        view = await _until(client, lambda v: v["turns"])
        assert view["turns"][0]["tools"][0]["name"] == "record_field"

        photo = (await client.get("/demo/sample-order.png")).content
        sent = await client.post(
            "/demo/photo",
            params={"phone": PHONE},
            content=photo,
            headers={"Content-Type": "image/png"},
        )
        assert sent.status_code == 202
        view = await _until(
            client, lambda v: any("ya leí" in (m["text"] or "") for m in v["messages"])
        )
        # The chat shows the photo that was sent; a text message has none.
        [shown] = [m["file"] for m in view["messages"] if m["file"]]
        assert (await client.get(shown)).content == photo
        await client.post("/demo/messages", json={"phone": PHONE, "text": "Centro"})
        view = await _until(client, lambda v: v["state"] == "PREINGRESO")
        assert [t["name"] for t in view["turns"][-1]["tools"]] == [
            "record_field",
            "complete_request",
        ]

        await login(client, "operador")
        listed = (await client.get("/admin/labwin-exports")).json()
        [order] = listed["queued"]
        assert (order["insurer"], order["held_reasons"]) == ("OSDE", [])
        sede = {"sede_id": next(s["id"] for s in listed["sedes"] if s["name"] == "Sede Centro")}
        assert (await client.post("/admin/labwin-exports", json=sede)).json()["exported"] == 0
        approved = await client.post(
            f"/admin/labwin-exports/orders/{order['order_id']}/review",
            json={"action": "approve", "version": order["version"]},
        )
        assert approved.status_code == 200, approved.text
        made = (await client.post("/admin/labwin-exports", json=sede)).json()
        assert made["exported"] == 1
        link = await client.get(f"/admin/labwin-exports/{made['file']['id']}/download")
        file = await client.get(link.headers["location"])
        assert file.status_code == 200
        assert "HEM" in file.content.decode("latin-1")
    assert not model.steps


def test_the_report_reads_tools_steps_and_cost(tmp_path):
    call = {"name": "lookup_price", "input": {}, "result": {}, "error": True}
    payload = {"transcript": [{"tools": [call]}], "followups": [{"transcript": [{"tools": []}]}]}
    assert report.tools_used([payload]) == (["lookup_price"], 1)
    assert [report.selection_ok(*case) for case in ([[], []], [["a"], []], [None, ["a"]])] == [
        True,
        False,
        None,
    ]
    million = {"input": 1_000_000, "cache_write": 0, "cache_read": 0, "output": 100_000}
    assert report.cost(million) == 3.0
    row = {
        "scenario": "x",
        "passed": False,
        "tool_selection": True,
        "tools": ["lookup_price"],
        "tool_errors": 1,
        "steps": 2,
        "seconds": 3.0,
        "cost_usd": 0.01,
        "failures": ["sin precio"],
    }
    report.write(tmp_path, [row], "claude-sonnet-5")
    assert "- x: sin precio" in (tmp_path / "resultados.md").read_text()


def test_every_dataset_scenario_exists():
    rows = json.loads(Path("evals/dataset.json").read_text())
    assert {r["scenario"] for r in rows} <= {s.name for s in SCENARIOS}
