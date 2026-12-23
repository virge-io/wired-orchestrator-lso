from orchestrator.core.testing import (
    assert_complete,
    assert_failed,
    run_workflow,
)

from products.product_types.corelink import Corelink

CORE, DIST = "campus-core-01", "campus-dist-01"


def members(campus, hostname):
    interfaces = campus.api.dcim.interfaces.filter(device_id=campus.device(hostname).id)
    return sorted(i.name for i in interfaces if i.lag and i.lag.name == "ae0")


def modify(corelink, **changes):
    return run_workflow("modify_corelink", [{"subscription_id": corelink}, changes])


def test_create_corelink(campus, corelink):
    assert members(campus, CORE) == members(campus, DIST) == ["xe-0/2/0", "xe-0/2/1"]
    assert campus.api.dcim.cables.count() == 2


def test_modify_corelink_replaces_a_member(campus, corelink):
    first = Corelink.from_subscription(corelink).corelink.members[0]
    result, _, _ = modify(
        corelink,
        remove_members=[str(first.subscription_instance_id)],
        add_a_ports=["xe-0/2/2"],
        add_b_ports=["xe-0/2/2"],
    )
    assert_complete(result)
    expected = sorted({"xe-0/2/0", "xe-0/2/1", "xe-0/2/2"} - {first.a_port_name})
    assert members(campus, CORE) == members(campus, DIST) == expected
    assert campus.api.dcim.cables.count() == 2


def test_validate_corelink(campus, corelink):
    result, _, _ = run_workflow("validate_corelink", {"subscription_id": corelink})
    assert_complete(result)

    interface = campus.api.dcim.interfaces.get(device_id=campus.device(DIST).id, name="xe-0/2/1")
    interface.lag = None
    interface.save()
    result, _, _ = run_workflow("validate_corelink", {"subscription_id": corelink})
    assert_failed(result)


def test_terminate_corelink(campus, corelink):
    result, _, _ = run_workflow("terminate_corelink", [{"subscription_id": corelink}, {}])
    assert_complete(result)
    assert members(campus, CORE) == members(campus, DIST) == []
    assert campus.api.dcim.cables.count() == 0
    assert campus.api.dcim.interfaces.get(device_id=campus.device(CORE).id, name="ae0") is None
