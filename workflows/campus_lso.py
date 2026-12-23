"""Steps that let LSO read or configure campus switches.

Put the switches in the state under ``switches``, each made with ``campus_config.target``. The steps are skipped when that
list is empty or when LSO is off, so that every workflow also runs with only NetBox.
"""

import json
from hashlib import sha256
from os import getenv

from orchestrator.core.db import SubscriptionTable, db
from orchestrator.core.forms import FormPage
from orchestrator.core.types import SubscriptionLifecycle
from orchestrator.core.utils.errors import ProcessFailureError
from orchestrator.core.workflow import StepList, begin, callback_step, conditional, inputstep, step
from requests import HTTPError

from products.product_blocks.switch import SwitchBlockProvisioning
from pydantic_forms.types import FormGenerator, State
from pydantic_forms.validators import Label
from services import campus_config, junos, lso_reports
from services.lso_client import execute_playbook

CONFIG_PLAYBOOK = "campus_config.yaml"
FACTS_PLAYBOOK = "campus_facts.yaml"
TIMEOUT = 1800  # seconds to wait for LSO


def lso_enabled() -> bool:
    return getenv("LSO_ENABLED") == "True"


def is_active(block: SwitchBlockProvisioning) -> bool:
    """Only switches under management get configuration. Others get all of it from ztp_switch."""
    subscription = db.session.get(SubscriptionTable, block.owner_subscription_id)
    return subscription is not None and subscription.status == SubscriptionLifecycle.ACTIVE


def core_last(switches: list[dict]) -> list[dict]:
    """A new LAG first goes to the far end: once the core has it, the far end is only reachable through that LAG."""
    return sorted(switches, key=lambda s: s["role"] == "core")


def _start(playbook: str, inventory: dict, callback_route: str, **extra_vars) -> str:
    run_id = lso_reports.open_run(list(inventory["all"]["hosts"]))
    try:
        execute_playbook(playbook, callback_route, inventory, {"report_url": lso_reports.url(run_id), **extra_vars})
    except HTTPError as e:
        raise ProcessFailureError(message="LSO refused the playbook", details=e.response.text) from e
    return run_id


def _fingerprint(inventory: dict) -> str:
    return sha256(json.dumps(inventory, sort_keys=True).encode()).hexdigest()


def _check(callback_result: dict) -> None:
    if callback_result["return_code"] != 0:
        raise ProcessFailureError(message="The playbook failed on LSO", details=callback_result.get("output"))


@step("Start playbook")
def start_facts(switches: list[dict], callback_route: str) -> State:
    return {"lso_run": _start(FACTS_PLAYBOOK, campus_config.inventory(switches), callback_route)}


@step("Check result")
def collect_facts(callback_result: dict, lso_run: str) -> State:
    _check(callback_result)
    reports = lso_reports.collect(lso_run)
    return {
        "switch_facts": {name: junos.facts(report) for name, report in reports.items()},
        "switch_neighbors": {name: junos.neighbors(report["lldp"]) for name, report in reports.items()},
    }


@step("Start playbook")
def start_dry_run(switches: list[dict], callback_route: str) -> State:
    inventory = campus_config.inventory(switches)
    return {
        "lso_run": _start(CONFIG_PLAYBOOK, inventory, callback_route, commit=False),
        "config_fingerprint": _fingerprint(inventory),
    }


@step("Check result")
def collect_diff(callback_result: dict, lso_run: str) -> State:
    _check(callback_result)
    return {"config_diff": {name: report["diff"] for name, report in lso_reports.collect(lso_run).items()}}


@step("Start playbook")
def start_commit(
    switches: list[dict], callback_route: str, config_fingerprint: str, process_id: str, workflow_name: str
) -> State:
    inventory = campus_config.inventory(switches)
    if _fingerprint(inventory) != config_fingerprint:
        raise ValueError("NetBox changed after the dry run, so this is not the configuration that was confirmed")
    comment = f"WFO {workflow_name} {process_id}"
    return {"lso_run": _start(CONFIG_PLAYBOOK, inventory, callback_route, commit=True, comment=comment)}


@step("Check result")
def collect_commit(callback_result: dict, lso_run: str) -> State:
    _check(callback_result)
    return {"committed": sorted(lso_reports.collect(lso_run))}


@inputstep("Confirm config diff", assignee="SYSTEM")
def confirm_diff(state: State) -> FormGenerator:
    # Just after the callback of LSO, the API can ask for this form before the difference is in the state
    config_diff = state.get("config_diff")
    text = "The difference is not available yet, reload this page"
    if config_diff is not None:
        text = "\n".join(f"{h}:\n{d or '(no changes)'}" for h, d in config_diff.items())

    class ConfirmForm(FormPage):
        diff: Label = text  # type: ignore[assignment]
        confirm: bool = False

    user_input = yield ConfirmForm
    if config_diff is None or not user_input.confirm:
        raise ValueError("Config push not confirmed")
    return {}


has_switches = conditional(lambda state: lso_enabled() and bool(state.get("switches")))
has_changes = conditional(
    lambda state: lso_enabled() and bool(state.get("switches")) and any(state["config_diff"].values())
)

read_facts = has_switches(callback_step("Read facts from the switch", start_facts, collect_facts, timeout=TIMEOUT))
dry_run = has_switches(callback_step("Dry run on the switches", start_dry_run, collect_diff, timeout=TIMEOUT))
commit = has_changes(callback_step("Commit on the switches", start_commit, collect_commit, timeout=TIMEOUT))


def push_config() -> StepList:
    """Show the difference, ask for confirmation, commit. Without a difference it does nothing."""
    return begin >> dry_run >> has_changes(confirm_diff) >> commit
