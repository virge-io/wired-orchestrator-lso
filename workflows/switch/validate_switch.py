"""Validate a campus switch against NetBox."""

from orchestrator.core.workflow import StepList, begin, step
from orchestrator.core.workflows.utils import validate_workflow

from products.product_types.switch import Switch
from pydantic_forms.types import State
from services import netbox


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


@validate_workflow()
def validate_switch() -> StepList:
    return begin >> validate_netbox
