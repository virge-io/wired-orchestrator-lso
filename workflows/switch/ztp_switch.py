"""Take a planned campus switch into management.

The switch is pre-staged by hand: it answers on the management address that NetBox reserved for it. The name of the
workflow is that of the CNaaS flavour, so that zero touch provisioning can be added here later.

With LSO: read the facts of the switch -> serial number equals the plan -> show and push the configuration.
"""

from orchestrator.core.forms import FormPage
from orchestrator.core.types import SubscriptionLifecycle
from orchestrator.core.workflow import StepList, begin, conditional, step
from orchestrator.core.workflows.steps import set_status
from orchestrator.core.workflows.utils import modify_workflow
from pydantic import ConfigDict

from products.product_types.switch import Switch, SwitchProvisioning
from pydantic_forms.types import FormGenerator, State, UUIDstr
from services import netbox
from services.campus_config import target
from workflows.campus_lso import lso_enabled, push_config, read_facts


def initial_input_form_generator(subscription_id: UUIDstr) -> FormGenerator:
    subscription = SwitchProvisioning.from_subscription(subscription_id)

    class ZtpForm(FormPage):
        model_config = ConfigDict(title=f"Take {subscription.switch.hostname} into management")

        serial: str | None = subscription.switch.serial

    user_input = yield ZtpForm
    serial = (user_input.serial or "").strip().upper()
    if not serial and not lso_enabled():
        raise ValueError("Fill in the serial number of the switch")
    return {"serial": serial}


with_lso = conditional(lambda _: lso_enabled())


@step("Check the plan")
def check_plan(subscription: SwitchProvisioning) -> State:
    block = subscription.switch
    if block.mgmt_ipv4_ipam_id is None:
        raise ValueError(f"{block.hostname} has no management IP in NetBox, terminate it and run create_switch again")
    return {"switches": [target(block)]}


@step("Check the serial number")
def check_serial(subscription: SwitchProvisioning, serial: str, switch_facts: dict) -> State:
    """The switch that answers on the planned address has to be the planned switch."""
    facts = switch_facts[subscription.switch.hostname]
    found = (facts["serial"] or "").upper()
    if not found:
        raise ValueError("The switch reports no serial number")
    if serial and found != serial:
        raise ValueError(f"Serial mismatch: planned {serial}, the switch on this address has {found}")
    return {"serial": found, "os_version": facts["os_version"]}


@step("Activate device in NetBox")
def update_netbox(subscription: SwitchProvisioning, serial: str, os_version: str | None = None) -> State:
    block = subscription.switch
    block.serial = serial
    device = netbox.get_device(id=block.netbox_device_id)
    device.status = "active"
    device.primary_ip4 = block.mgmt_ipv4_ipam_id
    device.serial = serial
    if os_version:
        device.custom_fields["os_version"] = os_version
    device.save()
    return {"subscription": subscription}


@step("Activate subscription")
def activate(subscription: SwitchProvisioning) -> State:
    return {"subscription": Switch.from_other_lifecycle(subscription, SubscriptionLifecycle.ACTIVE)}


@modify_workflow(initial_input_form=initial_input_form_generator)
def ztp_switch() -> StepList:
    return (
        begin
        >> check_plan
        >> read_facts
        >> with_lso(check_serial)
        >> push_config()
        >> update_netbox
        >> activate
        >> set_status(SubscriptionLifecycle.ACTIVE)
    )
