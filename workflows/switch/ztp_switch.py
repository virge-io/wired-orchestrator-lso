"""Take a planned campus switch into management.

The switch is pre-staged by hand: it answers on the management address that NetBox reserved for it. The name of the
workflow is that of the CNaaS flavour, so that zero touch provisioning can be added here later.
"""

from orchestrator.core.forms import FormPage
from orchestrator.core.types import SubscriptionLifecycle
from orchestrator.core.workflow import StepList, begin, step
from orchestrator.core.workflows.steps import set_status
from orchestrator.core.workflows.utils import modify_workflow
from pydantic import ConfigDict

from products.product_types.switch import Switch, SwitchProvisioning
from pydantic_forms.types import FormGenerator, State, UUIDstr
from services import netbox


def initial_input_form_generator(subscription_id: UUIDstr) -> FormGenerator:
    subscription = SwitchProvisioning.from_subscription(subscription_id)

    class ZtpForm(FormPage):
        model_config = ConfigDict(title=f"Take {subscription.switch.hostname} into management")

        serial: str | None = subscription.switch.serial

    user_input = yield ZtpForm
    serial = (user_input.serial or "").strip().upper()
    if not serial:
        raise ValueError("Fill in the serial number of the switch")
    return {"serial": serial}


@step("Activate device in NetBox")
def update_netbox(subscription: SwitchProvisioning, serial: str) -> State:
    block = subscription.switch
    if block.mgmt_ipv4_ipam_id is None:
        raise ValueError(f"{block.hostname} has no management IP in NetBox, terminate it and run create_switch again")
    block.serial = serial
    device = netbox.get_device(id=block.netbox_device_id)
    device.status = "active"
    device.primary_ip4 = block.mgmt_ipv4_ipam_id
    device.serial = serial
    device.save()
    return {"subscription": subscription}


@step("Activate subscription")
def activate(subscription: SwitchProvisioning) -> State:
    return {"subscription": Switch.from_other_lifecycle(subscription, SubscriptionLifecycle.ACTIVE)}


@modify_workflow(initial_input_form=initial_input_form_generator)
def ztp_switch() -> StepList:
    return begin >> update_netbox >> activate >> set_status(SubscriptionLifecycle.ACTIVE)
