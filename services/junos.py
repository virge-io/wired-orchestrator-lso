"""Turn the answers of a Junos switch, as the playbook campus_facts.yaml reports them, into plain data."""

from typing import Any


def _value(node: dict, *names: str) -> str | None:
    """Junos writes every value as ``[{"data": "..."}]``. Takes the first name that is present."""
    for name in names:
        if node.get(name):
            return str(node[name][0].get("data", "")).strip() or None
    return None


def _entries(answer: dict, container: str, item: str) -> list[dict]:
    return [entry for part in answer.get(container, []) for entry in part.get(item, [])]


def interfaces(answer: dict) -> list[dict[str, Any]]:
    return [
        {
            "name": _value(entry, "name"),
            "admin_status": _value(entry, "admin-status"),
            "oper_status": _value(entry, "oper-status"),
            "description": _value(entry, "description"),
            "speed": _value(entry, "speed"),
        }
        for entry in _entries(answer, "interface-information", "physical-interface")
    ]


def neighbors(answer: dict) -> dict[str, list[dict[str, str | None]]]:
    """LLDP neighbours per local interface. The hostname comes without domain."""
    result: dict[str, list[dict[str, str | None]]] = {}
    for entry in _entries(answer, "lldp-neighbors-information", "lldp-neighbor-information"):
        local = _value(entry, "lldp-local-port-id", "lldp-local-interface") or "unknown"
        system = _value(entry, "lldp-remote-system-name")
        result.setdefault(local.removesuffix(".0"), []).append(
            {
                "hostname": system.split(".")[0] if system else None,
                "port": _value(entry, "lldp-remote-port-description", "lldp-remote-port-id"),
            }
        )
    return result


def facts(report: dict) -> dict[str, str | None]:
    junos = report["facts"]
    return {
        "hostname": junos.get("hostname"),
        "model": junos.get("model"),
        "os_version": junos.get("version"),
        "serial": junos.get("serialnumber"),
    }
