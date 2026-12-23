"""What LSO last read from a switch, for the NMS pages. A request starts the playbook, the answer follows later."""

import json
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

import requests
from fastapi import APIRouter

from services import campus_config, junos, lso_client, lso_reports

router = APIRouter(prefix="/lso/live", tags=["lso"])

PATH = "/api/lso/live"
REFRESH_SECONDS = 300  # after this a run counts as lost
KEEP_SECONDS = 7 * 24 * 3600


def _key(hostname: str, part: str) -> str:
    return f"campus:live:{hostname}:{part}"


def _set(hostname: str, part: str, value: Any, seconds: int = KEEP_SECONDS) -> None:
    with lso_reports.connect() as redis:
        redis.set(_key(hostname, part), json.dumps(value), ex=seconds)


def read(hostname: str) -> dict[str, Any]:
    with lso_reports.connect() as redis:
        data, run, error = redis.mget([_key(hostname, part) for part in ("data", "run", "error")])
    return {
        "data": json.loads(data) if data else None,
        "refreshing": run is not None,
        "error": json.loads(error) if error else None,
    }


def refresh(switch: dict) -> None:
    """Start reading. Does nothing when a run for this switch is busy."""
    hostname = switch["hostname"]
    inventory = campus_config.inventory([switch])
    run_id = lso_reports.open_run([hostname])
    with lso_reports.connect() as redis:
        if not redis.set(_key(hostname, "run"), json.dumps(run_id), ex=REFRESH_SECONDS, nx=True):
            return
        redis.delete(_key(hostname, "error"))
    try:
        lso_client.execute_playbook(
            "campus_facts.yaml",
            f"{PATH}/{hostname}/{run_id}",
            inventory,
            {"report_url": lso_reports.url(run_id)},
        )
    except requests.RequestException:
        with lso_reports.connect() as redis:
            redis.delete(_key(hostname, "run"))
        raise


@router.post("/{hostname}/{run_id}", status_code=204)
def finished(hostname: str, run_id: UUID, result: dict) -> None:
    """Callback of LSO. Only the run that was started last counts; its id is known to nobody else."""
    with lso_reports.connect() as redis:
        current = redis.get(_key(hostname, "run"))
    if not current or json.loads(current) != str(run_id):
        return
    try:
        if result.get("return_code") != 0:
            raise ValueError("LSO could not read the switch, see the log of LSO")
        report = lso_reports.collect(str(run_id))[hostname]
        _set(
            hostname,
            "data",
            {
                "fetched_at": datetime.now(timezone.utc).isoformat(),
                "facts": junos.facts(report),
                "interfaces": junos.interfaces(report["interfaces"]),
                "neighbors": junos.neighbors(report["lldp"]),
            },
        )
    except ValueError as e:
        _set(hostname, "error", str(e))
    finally:
        with lso_reports.connect() as redis:
            redis.delete(_key(hostname, "run"))
