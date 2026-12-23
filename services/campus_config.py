"""What a campus switch should have configured, read from NetBox. LSO gets it as host variables and renders Junos.

LSO itself does not read NetBox: the dry run and the commit get the same data, and the tests can check it.
"""

import re
from typing import Any

from products.product_blocks.switch import SwitchBlockProvisioning
from services import campus_ipam, netbox
from settings import settings


def target(block: SwitchBlockProvisioning, *, corelinks: list[str] | None = None, remove: list[str] | None = None):
    """One switch to configure, as it is kept in the workflow state.

    By default the switch gets everything: the base configuration and all its corelinks. ``corelinks`` limits that to
    the named LAGs, ``remove`` only takes LAGs away.
    """
    return {
        "hostname": block.hostname,
        "role": block.role,
        "device_id": block.netbox_device_id,
        "mgmt_ip_id": block.mgmt_ipv4_ipam_id,
        "loopback_ip_id": block.loopback_ipam_id,
        "base": corelinks is None and remove is None,
        "corelinks": [] if remove else corelinks,
        "remove": remove or [],
    }


def _natural(name: str) -> list:
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", name)]


def corelinks_of(device_id: int) -> list[dict]:
    """The LAGs that corelink workflows made on this device, with their members."""
    interfaces = list(netbox.get_interfaces(device_id=device_id))
    lags = [i for i in interfaces if i.type.value == "lag" and re.fullmatch(r"ae\d+", i.name)]
    return [
        {
            "name": lag.name,
            "description": lag.description,
            "members": sorted((i.name for i in interfaces if i.lag and i.lag.id == lag.id), key=_natural),
        }
        for lag in sorted(lags, key=lambda i: _natural(i.name))
    ]


def _system() -> dict[str, Any]:
    """Config contexts with the key ``campus_base_system`` that apply to the campus site."""
    site = netbox.get_site(slug=settings.CAMPUS_SITE_SLUG)
    system: dict[str, Any] = {}
    for context in netbox.api.extras.config_contexts.filter(site_id=site.id):
        system |= context.data.get("campus_base_system", {})
    for user in system.get("users", []):
        if user.get("password_hash") and not user["password_hash"].startswith("$"):
            raise ValueError(f"password_hash of user {user.get('username')} in NetBox is not a hash")
    return system


def _vlans() -> list[dict]:
    """Campus VLANs without the management VLAN, which every switch gets anyway."""
    vlans: dict[str, int] = {"mgmt": settings.CAMPUS_MGMT_VLAN}
    for vlan in sorted(netbox.get_vlans(group=settings.CAMPUS_SITE_SLUG), key=lambda v: v.vid):
        if vlan.vid == settings.CAMPUS_MGMT_VLAN:
            continue
        name = re.sub(r"[^A-Za-z0-9_]", "_", vlan.name)[:32]
        if name in vlans:
            raise ValueError(f"VLANs {vlans[name]} and {vlan.vid} both get the name {name} on the switch, rename one")
        vlans[name] = vlan.vid
    return [{"name": name, "id": vid} for name, vid in vlans.items() if name != "mgmt"]


def _base(switch: dict) -> dict:
    return {
        "hostname": switch["hostname"],
        "is_core": switch["role"] == "core",
        "mgmt_vlan": settings.CAMPUS_MGMT_VLAN,
        "mgmt_address": str(netbox.get_ip_address(id=switch["mgmt_ip_id"]).address),
        "gateway": campus_ipam.gateway().split("/")[0],
        "loopback": campus_ipam.host_ip(switch["loopback_ip_id"]) if switch["loopback_ip_id"] else None,
        "vlans": _vlans(),
        "system": _system(),
    }


def host_vars(switch: dict) -> dict:
    corelinks = []
    if not switch["remove"]:
        wanted = switch["corelinks"]
        corelinks = [c for c in corelinks_of(switch["device_id"]) if wanted is None or c["name"] in wanted]
        if missing := set(wanted or []) - {c["name"] for c in corelinks}:
            raise ValueError(f"{switch['hostname']} has no {', '.join(sorted(missing))} in NetBox")
    return {
        "ansible_host": campus_ipam.host_ip(switch["mgmt_ip_id"]),
        "campus": {
            "base": _base(switch) if switch["base"] else None,
            "corelinks": corelinks,
            "remove": switch["remove"],
        },
    }


def inventory(switches: list[dict]) -> dict:
    """Ansible inventory. The order of the switches is the order in which they get their configuration."""
    return {"all": {"hosts": {switch["hostname"]: host_vars(switch) for switch in switches}}}
