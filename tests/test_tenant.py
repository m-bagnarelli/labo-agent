"""Per-tenant `has_labwin_api` flag and the write decision (ADR 0100).

Pure domain, no database: a laboratory without LabWin's API module does the
preingreso and reception loads the order by hand, so the bot never writes.
"""

from app.domain.tenant import Tenant


def _tenant(**kwargs) -> Tenant:
    return Tenant(id="lab", name="Lab", **kwargs)


def test_has_labwin_api_defaults_true() -> None:
    # A config that does not mention the flag keeps today's behavior (the lab
    # has the API), so staging and existing tenants are unchanged.
    assert _tenant().has_labwin_api is True


def test_has_labwin_api_parsed_false() -> None:
    assert _tenant(has_labwin_api=False).has_labwin_api is False


def test_will_write_only_with_api_and_not_dry_run() -> None:
    with_api = _tenant(has_labwin_api=True)
    no_api = _tenant(has_labwin_api=False)
    # The write happens only when the lab has the API AND writes are not
    # suppressed (DRY_RUN): `will_write = has_labwin_api AND NOT dry_run`.
    assert with_api.will_write(dry_run=False) is True
    assert with_api.will_write(dry_run=True) is False
    assert no_api.will_write(dry_run=False) is False
    assert no_api.will_write(dry_run=True) is False
