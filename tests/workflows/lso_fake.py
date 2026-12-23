"""LSO with Juniper switches behind it: renders the real templates and keeps the configuration groups of each switch.

It does not run Ansible and it cannot tell whether Junos accepts the configuration.
"""

import re
from pathlib import Path
from types import SimpleNamespace as NS
from typing import Any

import requests
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jinja2 import Environment, FileSystemLoader, StrictUndefined
from orchestrator.core.testing import assert_awaiting_callback, resume_workflow

from services.lso_reports import router


def junos(value: Any) -> list[dict]:
    return [{"data": value}]


class FakeSwitch:
    def __init__(self, serial: str) -> None:
        self.serial = serial
        self.groups: dict[str, str] = {}
        self.neighbors: dict[str, str] = {}  # local interface -> hostname


class FakeLso:
    def __init__(self, playbooks: Path) -> None:
        # Ansible sets trim_blocks and leaves lstrip_blocks off
        self.templates = Environment(loader=FileSystemLoader(playbooks), trim_blocks=True, undefined=StrictUndefined)
        self.switches: dict[str, FakeSwitch] = {}
        self.runs: list[NS] = []
        self.down = False
        self.fail_next = False
        app = FastAPI()
        app.include_router(router, prefix="/api")
        self.orchestrator = TestClient(app)

    def add(self, hostname: str, serial: str) -> FakeSwitch:
        self.switches[hostname] = FakeSwitch(serial)
        return self.switches[hostname]

    def post(self, url: str, json: dict, timeout: int) -> NS:
        if self.down:
            raise requests.ConnectionError("LSO does not answer")
        assert url == "http://lso/api/playbook"
        self.runs.append(NS(**json, hosts=json["inventory"]["all"]["hosts"], vars=json["extra_vars"]))
        return NS(raise_for_status=lambda: None)

    def commits(self) -> list[list[str]]:
        return [list(run.hosts) for run in self.runs if run.vars.get("commit")]

    # --- running a playbook ---------------------------------------------------------------------------

    def _groups(self, text: str) -> dict[str, str]:
        found = re.findall(r"^    replace:\n    (\S+) \{\n(.*?)^    \}\n", text, flags=re.S | re.M)
        assert {name for name, _ in found} == set(re.findall(r"^apply-groups (\S+);$", text, flags=re.M))
        assert text.count("{") == text.count("}")
        return dict(found)

    def _configure(self, switch: FakeSwitch, campus: dict, commit: bool) -> dict:
        groups = dict(switch.groups)
        if campus["remove"]:
            for line in self.templates.get_template("campus/remove.j2").render(campus=campus).splitlines():
                groups.pop(line.split()[-1], None)
        else:
            groups |= self._groups(self.templates.get_template("campus/config.j2").render(campus=campus))
        changed = [n for n in sorted(groups | switch.groups) if groups.get(n) != switch.groups.get(n)]
        if commit:
            switch.groups = groups
        return {"diff": "\n".join(f"{'+' if n in groups else '-'} {n}" for n in changed)}

    def _facts(self, hostname: str, switch: FakeSwitch) -> dict:
        lldp = [
            {"lldp-local-port-id": junos(port), "lldp-remote-system-name": junos(f"{peer}.campus.local")}
            for port, peer in switch.neighbors.items()
        ]
        return {
            "facts": {
                "hostname": hostname,
                "model": "EX4400-48T",
                "version": "23.4R2",
                "serialnumber": switch.serial,
            },
            "interfaces": {"interface-information": [{"physical-interface": []}]},
            "lldp": {"lldp-neighbors-information": [{"lldp-neighbor-information": lldp}]},
        }

    def execute(self) -> dict:
        """Run the last playbook. Returns the callback."""
        run = self.runs[-1]
        if self.fail_next:
            self.fail_next = False
            return {"status": "failed", "job_id": "1", "output": ["unreachable"], "return_code": 2}
        for hostname, host in run.hosts.items():
            switch = self.switches[hostname]
            if run.playbook_name == "campus_facts.yaml":
                report = self._facts(hostname, switch)
            else:
                assert run.playbook_name == "campus_config.yaml"
                report = self._configure(switch, host["campus"], run.vars["commit"])
            path = run.vars["report_url"].removeprefix("http://orchestrator:8080")
            answer = self.orchestrator.post(f"{path}/{hostname}", json=report, headers={"X-Report-Token": "secret"})
            assert answer.status_code == 204, answer.text
        return {"status": "successful", "job_id": "1", "output": [], "return_code": 0}

    def callback(self, result: Any, process: Any, log: Any) -> Any:
        """Let LSO finish the playbook that the workflow waits for."""
        assert_awaiting_callback(result)
        answer = {"callback_result": self.execute()}
        # The test helpers only take input for a form, so put the callback in the state like orchestrator-core does
        name, waiting = log[-1]
        log[-1] = (name, waiting.map(lambda state: state | answer))
        result, _ = resume_workflow(process, log, {})
        return result

    def finish(self, result: Any, process: Any, log: Any) -> Any:
        """Go on until the workflow ends, and confirm every difference."""
        for _ in range(10):
            if result.isawaitingcallback():
                result = self.callback(result, process, log)
            elif result.issuspend():
                result, _ = resume_workflow(process, log, {"confirm": True})
            else:
                return result
        raise AssertionError("The workflow does not end")
