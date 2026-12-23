"""Validate a campus switch against NetBox, and with LSO its configuration against the plan."""

from orchestrator.core.workflow import StepList, begin, conditional, step
from orchestrator.core.workflows.utils import validate_workflow

from products.product_types.switch import Switch
from pydantic_forms.types import State
from services import netbox
from services.campus_config import target
from workflows.campus_lso import dry_run, lso_enabled


@step("Validate switch in NetBox")
def validate_netbox(subscription: Switch) -> State:
    device = netbox.get_device(id=subscription.switch.netbox_device_id)
    errors = []
    if device is None:
        raise ValueError(f"NetBox device {subscription.switch.netbox_device_id} missing")
    if device.name != subscription.switch.hostname:
        errors.append(f"name {device.name} != {subscription.switch.hostname}")
    if device.status.value != "active":
        errors.append(f"status {device.status.value}")
    if device.serial != subscription.switch.serial:
        errors.append(f"serial {device.serial} != {subscription.switch.serial}")
    if errors:
        raise ValueError("NetBox mismatch: " + "; ".join(errors))
    return {"netbox": "ok"}


@step("Select the switch")
def select_switch(subscription: Switch) -> State:
    return {"switches": [target(subscription.switch)]}


@step("Check configuration drift")
def check_drift(config_diff: dict) -> State:
    drift = {name: diff for name, diff in config_diff.items() if diff}
    if drift:
        raise ValueError(f"Configuration drift detected:\n{drift}")
    return {"drift": "none"}


with_lso = conditional(lambda _: lso_enabled())


@validate_workflow()
def validate_switch() -> StepList:
    return begin >> validate_netbox >> select_switch >> dry_run >> with_lso(check_drift)
