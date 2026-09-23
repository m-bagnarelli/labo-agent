# ADR 0064 — uv lockfile and Python 3.13

**Date:** 2026-09-23 · **Status:** accepted  
**Supersedes:** the `requirements.txt` note in ADR 0002

## Context

`requirements.txt` held only `-e .`, so every Railway build resolved the
newest release of every dependency. Nothing stopped a new major (langfuse,
SQLAlchemy) from reaching staging on an unrelated deploy — the same drift
that already hit ruff. Python drifted too: Railpack defaulted to 3.13.15,
laptops ran 3.12.0 and CI ran 3.12.

## Decision

- Dependencies are locked in `uv.lock`, generated from `pyproject.toml`.
  `requirements.txt` is deleted: Railpack prefers it over `uv.lock`, and
  with it gone Railpack runs `uv sync --locked --no-dev`.
- `.python-version` pins 3.13 for Railpack, uv and CI alike;
  `requires-python` is `>=3.13`.
- Dev tools live in the `dev` dependency group (ruff, pinned to the CI
  version). pytest is dropped until the test suite comes back.
- `langfuse` is bounded `>=4,<5`: the code uses the 4.x observation API.

## Consequences

- `uv` is a new development tool (not a runtime dependency). `uv sync`
  replaces `pip install -e ".[dev]"`.
- Upgrades are explicit: `uv lock --upgrade` (or `--upgrade-package X`) in
  a PR, reviewed like any other change.
- `--locked` fails the build when `pyproject.toml` changes without a
  matching `uv.lock` update.
