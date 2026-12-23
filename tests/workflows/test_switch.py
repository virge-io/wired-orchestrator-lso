import pytest
from orchestrator.core.testing import (
    assert_complete,
    assert_failed,
    extract_error,
    run_workflow,
)

from pydantic_forms.exceptions import FormValidationError
from settings import settings

# --- create_switch -----------------------------------------------------------------------------------


def test_create_distribution_switch(campus):
    subscription_id = campus.create("campus-dist-01", "dist", "SER1")

    assert campus.status(subscription_id) == "provisioning"
    device = campus.device("campus-dist-01")
    assert (device.status.value, device.role.slug, device.serial) == ("planned", "distribution", "SER1")
    assert device.custom_fields["subscription_id"] == subscription_id
    assert [t.slug for t in device.tags] == ["lso-managed"]
    ip = campus.api.ipam.ip_addresses.get(dns_name="campus-dist-01")
    assert str(ip.address) == "10.100.0.6/24"  # .1 to .5 are reserved


def test_create_core_switch_gets_a_reserved_address_and_a_loopback(campus):
    campus.create("campus-core-01", "core", "SER1")
    addresses = {str(ip.address) for ip in campus.api.ipam.ip_addresses.filter(dns_name="campus-core-01")}
    assert addresses == {"10.100.0.2/24", "10.100.255.1/24"}


def test_create_switch_in_a_rack(campus):
    if campus.fake:
        pytest.skip("the fake has no rack elevation, test_switch_forms covers the form")
    site = campus.api.dcim.sites.get(slug=settings.CAMPUS_SITE_SLUG)
    rack = campus.api.dcim.racks.create(name="R1", site=site.id, u_height=42)
    product, form, summary = campus.create_input("campus-dist-01", "dist", "SER1", rack_id=str(rack.id))
    result, _, _ = run_workflow("create_switch", [product, form, {"position": "10"}, summary])
    assert_complete(result)
    device = campus.device("campus-dist-01")
    assert (device.rack.id, device.position, device.face.value) == (rack.id, 10.0, "front")


@pytest.mark.parametrize("hostname, role", [("switch1", "dist"), ("campus-core-01", "dist"), ("campus-dist-1", "dist")])
def test_create_switch_rejects_a_hostname_outside_the_convention(campus, hostname, role):
    with pytest.raises(FormValidationError, match="Hostname must look like campus-dist-01"):
        run_workflow("create_switch", campus.create_input(hostname, role, "SER1"))


def test_create_switch_rejects_a_hostname_in_use(campus):
    campus.create("campus-dist-01", "dist", "SER1")
    with pytest.raises(FormValidationError, match="already exists in NetBox with status planned"):
        run_workflow("create_switch", campus.create_input("campus-dist-01", "dist", "SER2"))


# --- ztp_switch --------------------------------------------------------------------------------------


@pytest.mark.parametrize("planned, form", [("SER1", {}), (None, {"serial": " ser1 "})])
def test_ztp_activates_a_switch(campus, planned, form):
    subscription_id = campus.create("campus-dist-01", "dist", planned)
    result, _, _ = run_workflow("ztp_switch", [{"subscription_id": subscription_id}, form])
    assert_complete(result)

    assert campus.status(subscription_id) == "active"
    device = campus.device("campus-dist-01")
    assert (device.status.value, device.serial) == ("active", "SER1")
    assert str(device.primary_ip4.address) == "10.100.0.6/24"
    assert campus.switch(subscription_id).serial == "SER1"


def test_ztp_needs_a_serial(campus):
    subscription_id = campus.create("campus-dist-01", "dist", None)
    with pytest.raises(ValueError, match="serial number"):
        run_workflow("ztp_switch", [{"subscription_id": subscription_id}, {}])


# --- validate_switch, terminate_switch ------------------------------------------------------------------


def test_validate_switch(campus):
    subscription_id = campus.adopt("campus-dist-01", "SER1")
    result, _, _ = run_workflow("validate_switch", {"subscription_id": subscription_id})
    assert_complete(result)

    device = campus.device("campus-dist-01")
    device.serial = "OTHER"
    device.save()
    result, _, _ = run_workflow("validate_switch", {"subscription_id": subscription_id})
    assert_failed(result)
    assert "serial OTHER != SER1" in extract_error(result)


def test_terminate_releases_the_address_and_keeps_the_device(campus):
    subscription_id = campus.adopt("campus-dist-01", "SER1")
    result, _, _ = run_workflow("terminate_switch", [{"subscription_id": subscription_id}, {}])
    assert_complete(result)

    assert campus.status(subscription_id) == "terminated"
    device = campus.device("campus-dist-01")
    assert device.status.value == "decommissioning" and device.tags == []
    assert not campus.api.ipam.ip_addresses.get(dns_name="campus-dist-01")


def test_terminate_a_core_switch_reserves_its_address_again(campus):
    subscription_id = campus.adopt("campus-core-01", "SER1", "core")
    result, _, _ = run_workflow("terminate_switch", [{"subscription_id": subscription_id}, {}])
    assert_complete(result)
    ip = campus.api.ipam.ip_addresses.get(address="10.100.0.2/24")
    assert ip.status.value == "reserved" and ip.assigned_object_id is None


def test_terminate_a_switch_that_never_came_up(campus):
    subscription_id = campus.create("campus-dist-01", "dist", None)
    result, _, _ = run_workflow("terminate_switch", [{"subscription_id": subscription_id}, {}])
    assert_complete(result)
    assert campus.status(subscription_id) == "terminated"
