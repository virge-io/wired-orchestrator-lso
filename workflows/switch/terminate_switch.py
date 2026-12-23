"""Decommission a campus switch in NetBox. The switch itself keeps its configuration: without it, nobody can log in.

The NetBox device stays, because the hardware is still in the rack. An engineer deletes it after removing the switch.
"""

from typing import Annotated

from orchestrator.core.domain.base import SubscriptionModel
from orchestrator.core.forms import FormPage
from orchestrator.core.workflow import StepList, begin, step
from orchestrator.core.workflows.utils import terminate_workflow
from pydantic import Field

from pydantic_forms.types import InputForm, State, UUIDstr
from pydantic_forms.validators import DisplaySubscription
from services import campus_ipam, netbox
from workflows.switch.shared import lock_campus


def terminate_initial_input_form_generator(subscription_id: UUIDstr) -> InputForm:
    SubscriptionId = Annotated[DisplaySubscription, Field(subscription_id)]

    class TerminateForm(FormPage):
        subscription_id: SubscriptionId

    return TerminateForm


@step("Decommission device in NetBox")
def decommission_in_netbox(subscription_id: UUIDstr) -> State:
    # Load by id so both ACTIVE and PROVISIONING switches can be terminated
    subscription = SubscriptionModel.from_subscription(subscription_id)
    block = subscription.switch
    device = netbox.get_device(id=block.netbox_device_id)
    if device:
        device.status = "decommissioning"
        device.tags = [{"id": tag.id} for tag in device.tags if tag.slug != netbox.MANAGED_TAG]
        device.save()
    if block.mgmt_ipv4_ipam_id:
        lock_campus()
        campus_ipam.release_mgmt_ip(block.mgmt_ipv4_ipam_id)
    if block.loopback_ipam_id and block.loopback_ipam_id != block.mgmt_ipv4_ipam_id:
        netbox.delete_ip_address(id=block.loopback_ipam_id)
    return {
        "netbox_status": "decommissioning" if device else "missing",
        "switch_config": f"{block.hostname} keeps its configuration, erase it by hand",
    }


@terminate_workflow(initial_input_form=terminate_initial_input_form_generator)
def terminate_switch() -> StepList:
    return begin >> decommission_in_netbox
