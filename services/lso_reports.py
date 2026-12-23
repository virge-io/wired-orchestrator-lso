"""Structured results of the campus playbooks.

LSO only returns the text that Ansible prints. The playbooks therefore post what they found to the endpoint below, and
the workflow picks it up after the callback of LSO.
"""

import json
from os import getenv
from secrets import compare_digest
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException
from orchestrator.core.settings import app_settings
from orchestrator.core.utils.redis_client import create_redis_client

from settings import settings

router = APIRouter(prefix="/lso/reports", tags=["lso"])

PATH = "/api/lso/reports"
KEEP_SECONDS = 24 * 3600  # a run that waits longer than this has failed


def connect():
    return create_redis_client(app_settings.CACHE_URI.get_secret_value())


def _key(run_id: UUID | str) -> str:
    return f"campus:lso-run:{run_id}"


def url(run_id: str) -> str:
    """Where a playbook posts its results, followed by the hostname."""
    return f"{getenv('ORCHESTRATOR_URL')}{PATH}/{run_id}"


def open_run(hostnames: list[str]) -> str:
    """Accept a report from these switches, and only from these."""
    if not settings.LSO_REPORT_TOKEN:
        raise ValueError("LSO_REPORT_TOKEN is not set, see docs/campus.md")
    run_id = str(uuid4())
    with connect() as redis:
        redis.hset(_key(run_id), mapping=dict.fromkeys(hostnames, ""))
        redis.expire(_key(run_id), KEEP_SECONDS)
    return run_id


def collect(run_id: str) -> dict[str, dict[str, Any]]:
    """The report of every switch in the run."""
    with connect() as redis:
        reports = {_text(k): _text(v) for k, v in redis.hgetall(_key(run_id)).items()}
    if not reports:
        raise ValueError("The results of this run are no longer available, retry the step")
    if missing := sorted(name for name, report in reports.items() if not report):
        raise ValueError(f"LSO finished without a report from {', '.join(missing)}")
    return {name: json.loads(report) for name, report in reports.items()}


def _text(value: bytes | str) -> str:
    return value.decode() if isinstance(value, bytes) else value


def _store(run_id: UUID, hostname: str, report: dict) -> None:
    with connect() as redis:
        if not redis.hexists(_key(run_id), hostname):
            raise HTTPException(404, "No run waits for a report from this switch")
        redis.hset(_key(run_id), hostname, json.dumps(report))


@router.post("/{run_id}/{hostname}", status_code=204)
def receive(run_id: UUID, hostname: str, report: dict, x_report_token: Annotated[str, Header()] = "") -> None:
    expected = settings.LSO_REPORT_TOKEN
    if not expected or not compare_digest(x_report_token.encode(), expected.encode()):
        raise HTTPException(403, "Wrong report token")
    _store(run_id, hostname, report)
