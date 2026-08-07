"""Increment 1 smoke tests: settings load and the app boots."""

import json

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def test_settings_defaults_are_safe():
    settings = Settings(_env_file=None)
    assert settings.dry_run is True
    assert settings.environment == "local"


def test_load_tenants_from_json(tmp_path):
    config = [
        {
            "id": "galizia",
            "name": "Laboratorio Galizia",
            "sedes": [
                {"id": "sede-1", "name": "Sede Centro", "labwin_base_url": "http://localhost:8078"}
            ],
        }
    ]
    path = tmp_path / "tenants.json"
    path.write_text(json.dumps(config))
    settings = Settings(_env_file=None, tenants_config_path=path)

    tenants = settings.load_tenants()

    assert len(tenants) == 1
    sede = tenants[0].get_sede("sede-1")
    assert sede is not None
    assert sede.labwin_base_url == "http://localhost:8078"
    assert tenants[0].get_sede("nope") is None


def test_health_endpoint():
    client = TestClient(create_app())
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
