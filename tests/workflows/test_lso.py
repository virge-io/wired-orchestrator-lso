"""The same workflows with LSO on. LSO and the switches behind it are a fake, see lso_fake.py."""

from uuid import uuid4

import pytest
from orchestrator.core.db import ProductTable, db
from orchestrator.core.testing import (
    assert_complete,
    assert_failed,
    assert_step_name,
    assert_suspended,
    extract_error,
    resume_workflow,
    run_workflow,
)
from sqlalchemy import select

from db.models import CustomerTable
from services import lso_reports
from workflows import campus_lso

CORE, DIST = "campus-core-01", "campus-dist-01"
PORTS = ["xe-0/2/0", "xe-0/2/1"]


def adopt(campus, lso, hostname, role, serial):
    """Active switch with its configuration."""
    if hostname not in lso.switches:
        lso.add(hostname, serial)
    subscription_id = campus.create(hostname, role, serial)
    result = lso.finish(*run_workflow("ztp_switch", [{"subscription_id": subscription_id}, {}]))
    assert_complete(result)
    return subscription_id


def link(campus, lso, a, b):
    product = db.session.scalars(select(ProductTable).where(ProductTable.name == "corelink")).one()
    customer = db.session.scalars(select(CustomerTable)).first()
    pages = [
        {"product": str(product.product_id)},
        {"customer_id": str(customer.customer_id), "side_a": a, "side_b": b},
        {"a_ports": PORTS, "b_ports": PORTS},
        {},
    ]
    result = lso.finish(*run_workflow("create_corelink", pages))
    assert_complete(result)
    return str(result.unwrap()["subscription_id"])


@pytest.fixture
def pair(campus, lso):
    return adopt(campus, lso, CORE, "core", "SER1"), adopt(campus, lso, DIST, "dist", "SER2")


# --- ztp_switch --------------------------------------------------------------------------------------


def test_ztp_reads_the_switch_and_configures_it(campus, lso):
    lso.add(DIST, "ser1")
    subscription_id = campus.create(DIST, "dist", None)
    result = lso.finish(*run_workflow("ztp_switch", [{"subscription_id": subscription_id}, {}]))
    assert_complete(result)

    assert [run.playbook_name for run in lso.runs] == ["campus_facts.yaml"] + 2 * ["campus_config.yaml"]
    assert lso.runs[0].hosts[DIST]["ansible_host"] == "10.100.0.6"
    assert "host-name campus-dist-01;" in lso.switches[DIST].groups["wfo-base"]
    device = campus.device(DIST)
    assert (device.serial, device.custom_fields["os_version"]) == ("SER1", "23.4R2")
    assert campus.status(subscription_id) == "active"


def test_ztp_stops_on_another_serial(campus, lso):
    lso.add(DIST, "OTHER")
    subscription_id = campus.create(DIST, "dist", "SER1")
    result, process, log = run_workflow("ztp_switch", [{"subscription_id": subscription_id}, {}])
    result = lso.callback(result, process, log)
    assert_failed(result)
    assert "Serial mismatch" in extract_error(result)
    assert lso.commits() == [] and campus.status(subscription_id) == "provisioning"


# --- push_config -------------------------------------------------------------------------------------


def start_sync(subscription_id):
    return run_workflow("modify_switch_sync", [{"subscription_id": subscription_id}, {}])


def test_sync_commits_only_after_confirmation(campus, lso):
    subscription_id = adopt(campus, lso, DIST, "dist", "SER1")
    before = len(lso.commits())
    lso.switches[DIST].groups["wfo-base"] = "changed by hand"
    result, process, log = start_sync(subscription_id)
    result = lso.callback(result, process, log)
    assert_suspended(result)
    assert result.unwrap()["config_diff"] == {DIST: "+ wfo-base"}
    with pytest.raises(ValueError, match="not confirmed"):
        resume_workflow(process, list(log), {"confirm": False})
    assert len(lso.commits()) == before

    assert_complete(lso.finish(result, process, log))
    assert len(lso.commits()) == before + 1
    assert "host-name" in lso.switches[DIST].groups["wfo-base"]


def test_nothing_can_be_confirmed_without_a_difference_to_read():
    form = campus_lso.confirm_diff.form({})
    page = next(form)
    assert "not available yet" in page.model_fields["diff"].default
    with pytest.raises(ValueError, match="not confirmed"):
        form.send(page(confirm=True))


def test_sync_without_difference_asks_nothing(campus, lso):
    subscription_id = adopt(campus, lso, DIST, "dist", "SER1")
    before = len(lso.commits())
    result, process, log = start_sync(subscription_id)
    assert_complete(lso.callback(result, process, log))
    assert len(lso.commits()) == before


def test_netbox_may_not_change_between_confirmation_and_commit(campus, lso):
    subscription_id = adopt(campus, lso, DIST, "dist", "SER1")
    lso.switches[DIST].groups.clear()
    result, process, log = start_sync(subscription_id)
    lso.callback(result, process, log)
    group = campus.api.ipam.vlan_groups.get(slug="campus")
    campus.api.ipam.vlans.create(vid=200, name="staff", group=group.id)
    result, _ = resume_workflow(process, log, {"confirm": True})
    assert_failed(result)
    assert "NetBox changed after the dry run" in extract_error(result)


@pytest.mark.parametrize("problem", ["down", "fail_next"])
def test_retry_after_a_problem_with_lso(campus, lso, problem):
    subscription_id = adopt(campus, lso, DIST, "dist", "SER1")
    setattr(lso, problem, True)
    result, process, log = start_sync(subscription_id)
    if problem == "fail_next":
        result = lso.callback(result, process, log)
    assert_failed(result)
    assert_step_name(log, "Dry run on the switches")

    lso.down = False
    runs = len(lso.runs)
    result, _ = resume_workflow(process, log, {})
    assert_complete(lso.finish(result, process, log))
    assert len(lso.runs) == runs + 1  # the playbook ran again


# --- validate_switch ---------------------------------------------------------------------------------


def test_validate_switch_finds_drift(campus, lso):
    subscription_id = adopt(campus, lso, DIST, "dist", "SER1")
    assert_complete(lso.finish(*run_workflow("validate_switch", {"subscription_id": subscription_id})))

    lso.switches[DIST].groups["wfo-base"] = "changed by hand"
    result = lso.finish(*run_workflow("validate_switch", {"subscription_id": subscription_id}))
    assert_failed(result)
    assert "drift" in extract_error(result)
    assert lso.switches[DIST].groups["wfo-base"] == "changed by hand"


# --- corelinks ---------------------------------------------------------------------------------------


def test_corelink_goes_to_the_far_end_first(campus, lso, pair):
    link(campus, lso, *pair)
    assert lso.commits()[-1] == [DIST, CORE]
    host = lso.runs[-1].hosts[DIST]["campus"]
    assert host["base"] is None and [c["members"] for c in host["corelinks"]] == [PORTS]
    assert "wfo-corelink-ae0" in lso.switches[DIST].groups and "wfo-corelink-ae0" in lso.switches[CORE].groups


def test_a_planned_switch_gets_its_corelink_during_ztp(campus, lso):
    core = adopt(campus, lso, CORE, "core", "SER1")
    dist = campus.create(DIST, "dist", "SER2")
    link(campus, lso, core, dist)
    assert lso.commits()[-1] == [CORE]

    lso.add(DIST, "SER2")
    assert_complete(lso.finish(*run_workflow("ztp_switch", [{"subscription_id": dist}, {}])))
    assert set(lso.switches[DIST].groups) == {"wfo-base", "wfo-corelink-ae0"}


def test_the_last_corelink_stays_on_the_far_end(campus, lso, pair):
    first = link(campus, lso, *pair)
    result = lso.finish(*run_workflow("terminate_corelink", [{"subscription_id": first}, {}]))
    assert_complete(result)
    assert result.unwrap()["keeps_configuration"] == [DIST]
    assert set(lso.switches[CORE].groups) == {"wfo-base"}
    assert "wfo-corelink-ae0" in lso.switches[DIST].groups
    assert campus.api.dcim.cables.count() == 0


def test_validate_corelink_checks_the_neighbours(campus, lso, pair):
    subscription_id = link(campus, lso, *pair)
    neighbors = lso.switches[CORE].neighbors
    neighbors |= dict.fromkeys(PORTS, DIST)
    assert_complete(lso.finish(*run_workflow("validate_corelink", {"subscription_id": subscription_id})))

    neighbors["xe-0/2/1"] = "campus-dist-09"
    result = lso.finish(*run_workflow("validate_corelink", {"subscription_id": subscription_id}))
    assert_failed(result)
    assert "xe-0/2/1 sees ['campus-dist-09']" in extract_error(result)


# --- the endpoint for reports ------------------------------------------------------------------------


def test_only_the_switches_of_a_run_can_report(lso):
    run_id = lso_reports.open_run([DIST])
    with pytest.raises(ValueError, match=f"without a report from {DIST}"):
        lso_reports.collect(run_id)
    for path, status in ((f"{run_id}/{CORE}", 404), (f"{uuid4()}/{DIST}", 404), (f"{run_id}/{DIST}", 204)):
        answer = lso.orchestrator.post(
            f"/api/lso/reports/{path}", json={"diff": ""}, headers={"X-Report-Token": "secret"}
        )
        assert answer.status_code == status
    assert lso_reports.collect(run_id) == {DIST: {"diff": ""}}
