"""The API of the NMS pages, with the fakes behind it."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from orchestrator.core.security import authenticate
from test_lso import CORE, DIST, adopt, link

from services import lso_live, nms_api


@pytest.fixture
def api():
    app = FastAPI()
    app.include_router(nms_api.router)
    app.include_router(lso_live.router, prefix="/api")
    app.dependency_overrides[authenticate] = lambda: None
    return TestClient(app)


def finish(api, lso):
    """Let LSO finish the playbook that the page started."""
    path = lso.runs[-1].callback.removeprefix("http://orchestrator:8080")
    assert api.post(path, json=lso.execute()).status_code == 204


def test_switches_without_lso(campus, api):
    campus.adopt(CORE, "SER1", "core")
    campus.create(DIST, "dist", "SER2")
    rows = api.get("/nms/switches").json()
    assert [(r["hostname"], r["status"], r["netbox_status"], r["mgmt_ip"]) for r in rows] == [
        (CORE, "active", "active", "10.100.0.2"),
        (DIST, "provisioning", "planned", None),
    ]
    assert api.get("/nms/switches/nope").status_code == 404
    answer = api.post(f"/nms/switches/{CORE}/live")
    assert (answer.status_code, answer.json()["detail"]) == (409, "LSO is off, so live data is not available")


def test_detail_shows_corelinks(campus, lso, api):
    link(campus, lso, adopt(campus, lso, CORE, "core", "SER1"), adopt(campus, lso, DIST, "dist", "SER2"))
    detail = api.get(f"/nms/switches/{DIST}").json()
    assert (detail["wfo"]["serial"], detail["netbox"]["status"]) == ("SER2", "active")
    assert [(c["a_side"], c["members"]) for c in detail["corelinks"]] == [(f"{CORE}:ae0", 2)]


def test_live_data_arrives_after_the_playbook(campus, lso, api):
    adopt(campus, lso, DIST, "dist", "SER1")
    lso.switches[DIST].neighbors["xe-0/2/0"] = CORE
    url = f"/nms/switches/{DIST}/live"
    assert api.get(url).json() == {"data": None, "refreshing": False, "error": None}

    runs = len(lso.runs)
    assert api.post(url).json()["refreshing"] and api.post(url).json()["refreshing"]
    assert len(lso.runs) == runs + 1  # the second request waits for the first
    finish(api, lso)
    live = api.get(url).json()
    assert not live["refreshing"] and live["error"] is None
    assert live["data"]["facts"]["serial"] == "SER1"
    assert live["data"]["neighbors"] == {"xe-0/2/0": [{"hostname": CORE, "port": None}]}

    lso.fail_next = True
    api.post(url)
    finish(api, lso)
    failed = api.get(url).json()
    assert "could not read the switch" in failed["error"] and not failed["refreshing"]
    assert failed["data"] == live["data"]  # the old data stays, with its age


def test_live_data_when_lso_is_down(campus, lso, api):
    adopt(campus, lso, DIST, "dist", "SER1")
    lso.down = True
    url = f"/nms/switches/{DIST}/live"
    answer = api.post(url)
    assert (answer.status_code, answer.json()["detail"]) == (502, "LSO does not answer")
    assert not api.get(url).json()["refreshing"]


def test_an_old_callback_is_ignored(campus, lso, api):
    adopt(campus, lso, DIST, "dist", "SER1")
    stranger = f"/api/lso/live/{DIST}/00000000-0000-0000-0000-000000000000"
    assert api.post(stranger, json={"return_code": 1}).status_code == 204
    assert api.get(f"/nms/switches/{DIST}/live").json()["error"] is None


def test_live_data_needs_management(campus, lso, api):
    campus.create(DIST, "dist", "SER1")
    answer = api.post(f"/nms/switches/{DIST}/live")
    assert answer.status_code == 409 and "ztp_switch" in answer.json()["detail"]
