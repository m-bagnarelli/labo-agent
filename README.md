# labo-agent

WhatsApp conversational agent for LabWin-based clinical laboratories (first tenant: Laboratorio Galizia). See [CLAUDE.md](CLAUDE.md) for the full project spec.

## Local setup (WIP — completed through F0 increment 1)

Requires Python 3.12+.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env          # fill in values
cp tenants.example.json tenants.json
```

Run the API:

```bash
uvicorn app.main:app --reload
```

Run tests:

```bash
pytest
```

Full local environment docs (Postgres, Meta test number, cloudflared, mock LabWin) land at the end of F0.
