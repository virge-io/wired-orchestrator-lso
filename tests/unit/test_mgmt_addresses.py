"""Management addresses: NetBox decides them. Runs against an in-memory fake."""

from ipaddress import IPv4Network
from types import SimpleNamespace as NS

import pytest

from services import campus_ipam, netbox
from settings import settings


class FakeIp(NS):
    def update(self, data):
        # NetBox refuses this for the primary IP of a device; the fake refuses it always
        assert not self.assigned_object_id, "Cannot reassign IP address"
        self.__dict__.update(data)


class FakeIpam:
    """The parts of NetBox IPAM that campus_ipam uses."""

    def __init__(self):
        self.ips: dict[int, FakeIp] = {}
        self.last_id = 0
        self.ip_addresses = self.available_ips = self

    def create(self, data=None, **kwargs):
        fields = {"assigned_object_id": None, **(data or {}), **kwargs}
        if "address" not in fields:
            used = {ip.address for ip in self.ips.values()}
            hosts = (f"{h}/24" for h in IPv4Network(settings.CAMPUS_MGMT_PREFIX).hosts())
            fields["address"] = next(h for h in hosts if h not in used)
        self.last_id += 1
        ip = FakeIp(id=self.last_id, **fields)
        self.ips[ip.id] = ip
        return ip

    def get(self, **lookup):
        return next((ip for ip in self.ips.values() if all(getattr(ip, k) == v for k, v in lookup.items())), None)


@pytest.fixture
def ipam(monkeypatch):
    fake = FakeIpam()
    monkeypatch.setattr(netbox, "api", NS(ipam=fake))
    monkeypatch.setattr(netbox, "get_ip_address", fake.get)
    monkeypatch.setattr(netbox, "get_ip_prefix", lambda **kw: fake)
    monkeypatch.setattr(netbox, "delete_ip_address", lambda id: fake.ips.pop(id))
    return fake


def test_fixed_addresses_are_reserved_once(ipam):
    assert campus_ipam.reserve_fixed_addresses() == [f"10.100.0.{i}/24" for i in range(1, 6)]
    assert campus_ipam.reserve_fixed_addresses() == []
    assert ipam.get(address="10.100.0.1/24").role == "vrrp"


def test_gateway_in_use_is_reported(ipam):
    ipam.create(address="10.100.0.1/24", assigned_object_id=3)
    with pytest.raises(ValueError, match="VRRP gateway"):
        campus_ipam.reserve_fixed_addresses()


def test_allocation_per_role(ipam):
    campus_ipam.reserve_fixed_addresses()
    got = [campus_ipam.allocate_mgmt_ip(role, 10 + i, f"sw{i}").address for i, role in enumerate(["dist", "core"] * 2)]
    assert got == ["10.100.0.6/24", "10.100.0.2/24", "10.100.0.7/24", "10.100.0.3/24"]


def test_allocation_needs_bootstrap(ipam):
    with pytest.raises(ValueError, match="task_bootstrap_campus"):
        campus_ipam.allocate_mgmt_ip("dist", 1, "sw1")


def test_core_addresses_run_out(ipam):
    campus_ipam.reserve_fixed_addresses()
    for i in range(4):
        campus_ipam.allocate_mgmt_ip("core", 10 + i, f"core{i}")
    with pytest.raises(ValueError, match="No management address left"):
        campus_ipam.allocate_mgmt_ip("core", 20, "core5")


def test_released_core_address_stays_reserved(ipam):
    campus_ipam.reserve_fixed_addresses()
    core, dist = (campus_ipam.allocate_mgmt_ip(role, 1, role) for role in ("core", "dist"))
    campus_ipam.release_mgmt_ip(core.id)
    campus_ipam.release_mgmt_ip(dist.id)
    released = ipam.get(address=core.address)
    assert (released.status, released.assigned_object_id) == ("reserved", None)
    assert dist.id not in ipam.ips
