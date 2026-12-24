"""The Junos configuration that LSO renders, and the answers of a switch.

The files in ``junos/`` hold the complete expected configuration, so that somebody who knows Junos can review it. After
a deliberate change: ``UPDATE_JUNOS=1 uv run pytest tests/unit/test_junos.py`` and read the difference in git.
"""

import os
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jinja2 import Environment, FileSystemLoader, StrictUndefined

from services import campus_config, junos, lso_reports
from settings import settings

PLAYBOOKS = Path(__file__).parents[2] / "ansible" / "plays_and_roles"
EXPECTED = Path(__file__).parent / "junos"

SYSTEM = {
    "domain_name": "campus.example.org",
    "login_message": 'Authorised use only\nSee "policy"',
    "users": [{"username": "ops", "password_hash": "$6$salt$hash", "ssh_key": "ssh-ed25519 AAAAexample ops"}],
    "dns_servers": [{"host": "192.0.2.53"}],
    "ntp_servers": [{"host": "192.0.2.123"}],
    "syslog_servers": [{"host": "192.0.2.14", "port": 5514}, {"host": "192.0.2.15"}],
    "core_next_hop": "10.100.0.254",
}
BASE = {"mgmt_vlan": 100, "gateway": "10.100.0.1", "vlans": [{"name": "staff", "id": 200}], "system": SYSTEM}
CORE = BASE | {
    "hostname": "campus-core-01",
    "is_core": True,
    "mgmt_address": "10.100.0.2/24",
    "loopback": "10.100.255.1",
}
DIST = BASE | {"hostname": "campus-dist-01", "is_core": False, "mgmt_address": "10.100.0.6/24", "loopback": None}
LINK = {"name": "ae0", "description": "corelink to campus-core-01:ae1", "members": ["xe-0/2/0", "xe-0/2/1"]}


def render(template: str = "config", **campus) -> str:
    # Ansible sets trim_blocks and leaves lstrip_blocks off
    environment = Environment(loader=FileSystemLoader(PLAYBOOKS), trim_blocks=True, undefined=StrictUndefined)
    campus = {"base": None, "corelinks": [], "remove": []} | campus
    return environment.get_template(f"campus/{template}.j2").render(campus=campus).strip() + "\n"


@pytest.mark.parametrize(
    "name, template, campus",
    [
        ("core", "config", {"base": CORE}),
        ("distribution", "config", {"base": DIST, "corelinks": [LINK]}),
        ("corelink", "config", {"corelinks": [LINK]}),
        ("remove_corelink", "remove", {"remove": ["ae0"]}),
    ],
)
def test_configuration(name, template, campus):
    file = EXPECTED / f"{name}.conf"
    text = render(template, **campus)
    if os.environ.get("UPDATE_JUNOS"):
        file.write_text(text)
    assert text == file.read_text()


def test_optional_settings_leave_nothing_behind():
    text = render(base=CORE | {"system": {}})
    for word in ("login {", "ntp", "name-server", "domain-name", "routing-options"):
        assert word not in text


def test_the_first_core_switch_is_the_spanning_tree_root():
    for address, priority in (("10.100.0.2/24", "4k"), ("10.100.0.3/24", "8k"), ("10.100.0.5/24", "16k")):
        assert f"bridge-priority {priority};" in render(base=CORE | {"mgmt_address": address})
    assert "bridge-priority" not in render(base=DIST)


def test_a_cleartext_password_is_refused(monkeypatch):
    context = type(
        "Context", (), {"data": {"campus_base_system": {"users": [{"username": "x", "password_hash": "x"}]}}}
    )
    contexts = type("Endpoint", (), {"filter": lambda **kw: [context]})
    extras = type("Extras", (), {"config_contexts": contexts})
    monkeypatch.setattr(campus_config.netbox, "api", type("Api", (), {"extras": extras}))
    monkeypatch.setattr(campus_config.netbox, "get_site", lambda **kw: type("Site", (), {"id": 1}))
    with pytest.raises(ValueError, match="not a hash"):
        campus_config._system()


# --- answers of a switch -----------------------------------------------------------------------------


def data(value):
    return [{"data": value}]


def test_interfaces_and_neighbours_are_read():
    port = {"name": data("\nge-0/0/1\n"), "admin-status": data("\nup\n"), "oper-status": data("\ndown\n")}
    answer = {"interface-information": [{"physical-interface": [port]}]}
    assert junos.interfaces(answer) == [
        {"name": "ge-0/0/1", "admin_status": "up", "oper_status": "down", "description": None, "speed": None}
    ]

    neighbour = {"lldp-local-port-id": data("xe-0/2/0"), "lldp-remote-system-name": data("campus-core-01.example.org")}
    silent = {"lldp-local-interface": data("xe-0/2/1.0"), "lldp-remote-port-id": data("7")}
    answer = {"lldp-neighbors-information": [{"lldp-neighbor-information": [neighbour, silent]}]}
    assert junos.neighbors(answer) == {
        "xe-0/2/0": [{"hostname": "campus-core-01", "port": None}],
        "xe-0/2/1": [{"hostname": None, "port": "7"}],
    }
    assert junos.neighbors({}) == {} and junos.interfaces({}) == []


# --- the endpoint for reports ------------------------------------------------------------------------


@pytest.mark.parametrize("configured, sent", [("secret", "wrong"), ("secret", ""), ("", "")])
def test_a_report_needs_the_token(monkeypatch, configured, sent):
    monkeypatch.setattr(settings, "LSO_REPORT_TOKEN", configured)
    monkeypatch.setattr(lso_reports, "_store", lambda *args: pytest.fail("stored without a valid token"))
    app = FastAPI()
    app.include_router(lso_reports.router)
    url = "/lso/reports/00000000-0000-0000-0000-000000000000/campus-dist-01"
    assert TestClient(app).post(url, json={}, headers={"X-Report-Token": sent}).status_code == 403
