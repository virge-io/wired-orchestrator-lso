# Workflow tests

`tests/workflows` runs the campus workflows from the first form to the last step. The orchestrator database is real; NetBox is an in-memory fake that answers over HTTP, so the real client code runs too. CI runs these tests on every pull request.

```bash
uv sync
uv run pytest tests/workflows
```

This starts temporary Postgres and Redis containers. To use your own, set both `DATABASE_URI` and `CACHE_URI`. The tests **drop** that database, so its name must contain `test`.

| Part | Where | Notes |
|---|---|---|
| Starting points: a bootstrapped campus, a planned or active switch | `conftest.py`, class `Campus` | `campus.create`, `campus.adopt` |
| NetBox | `netbox_fake.py` | Fails on an endpoint or filter it does not know. It has no rack elevation |
| LSO and the switches | `lso_fake.py` | Only with the fixture `lso`; without it LSO is off. Renders the real templates and keeps the configuration of each switch. Does not run Ansible. Use `lso.finish` to go through callbacks and confirmations, `down` and `fail_next` for problems |

## Against a real NetBox

Do this after a NetBox upgrade, or when you extend `netbox_fake.py`. The tests **wipe** this NetBox after every test and only accept one without data:

```bash
NETBOX_TEST_URL=http://localhost:8000 NETBOX_TEST_TOKEN=nbt_... uv run pytest tests/workflows
```
