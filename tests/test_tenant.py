"""Per-tenant `has_labwin_api` flag, the `writes_paused` brake and the write
decision (ADR 0100, ADR 0101).

Pure domain, no database: a laboratory without LabWin's API module does the
preingreso and reception loads the order by hand, and an operator can pause every
write at once or per laboratory while an incident is resolved.
"""

from app.config import Settings
from app.domain.tenant import Tenant


def _tenant(**kwargs) -> Tenant:
    return Tenant(id="lab", name="Lab", **kwargs)


def _settings(**kwargs) -> Settings:
    return Settings(_env_file=None, **kwargs)


def test_has_labwin_api_defaults_true() -> None:
    # A config that does not mention the flag keeps today's behavior (the lab
    # has the API), so existing tenants are unchanged.
    assert _tenant().has_labwin_api is True


def test_has_labwin_api_parsed_false() -> None:
    assert _tenant(has_labwin_api=False).has_labwin_api is False


def test_will_write_only_with_api_and_not_paused() -> None:
    with_api = _tenant(has_labwin_api=True)
    no_api = _tenant(has_labwin_api=False)
    # The write happens only when the lab has the API AND writes are not paused.
    assert with_api.will_write(paused=False) is True
    assert with_api.will_write(paused=True) is False
    assert no_api.will_write(paused=False) is False
    assert no_api.will_write(paused=True) is False


def test_writes_paused_defaults_to_not_paused() -> None:
    settings = _settings()
    assert settings.writes_paused is False
    assert settings.writes_paused_for("dralorenzatti") is False


def test_global_pause_pauses_every_laboratory() -> None:
    settings = _settings(writes_paused=True)
    assert settings.writes_paused_for("dralorenzatti") is True
    assert settings.writes_paused_for("labdemo") is True


def test_per_laboratory_pause_names_exactly_those() -> None:
    settings = _settings(writes_paused_tenants=" dralorenzatti , labdemo ,,")
    # Spaces and empty items are tolerated: an operator types this in a hurry.
    assert settings.writes_paused_for("dralorenzatti") is True
    assert settings.writes_paused_for("labdemo") is True
    assert settings.writes_paused_for("otro") is False
