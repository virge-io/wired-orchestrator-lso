"""Terminate a corelink: remove cables, members and LAGs from the switches and then from NetBox.

A switch whose only corelink this is keeps the configuration: removing it cuts the switch off, after which Junos would
restore it anyway.
"""

from typing import Annotated

from orchestrator.core.forms import FormPage
from orchestrator.core.workflow import StepList, begin, step
from orchestrator.core.workflows.utils import terminate_workflow
from pydantic import Field

from products.product_types.corelink import Corelink
from pydantic_forms.types import InputForm, State, UUIDstr
from pydantic_forms.validators import DisplaySubscription
from services import netbox
from workflows.campus_lso import push_config
from workflows.corelink.shared import remove_member, switches_to_clean


def terminate_initial_input_form_generator(subscription_id: UUIDstr) -> InputForm:
    SubscriptionId = Annotated[DisplaySubscription, Field(subscription_id)]

    class TerminateForm(FormPage):
        subscription_id: SubscriptionId

    return TerminateForm


@step("Select switches under management")
def select_switches(subscription: Corelink) -> State:
    clean, keep = switches_to_clean(subscription.corelink.aggregates)
    return {"switches": clean, "keeps_configuration": keep}


@step("Remove corelink from NetBox")
def remove_from_netbox(subscription: Corelink) -> State:
    for member in subscription.corelink.members:
        remove_member(member)
    for agg in subscription.corelink.aggregates:
        if agg.lag_ims_id and (lag := netbox.get_interface(id=agg.lag_ims_id)):
            lag.delete()
    return {}


@terminate_workflow(initial_input_form=terminate_initial_input_form_generator)
def terminate_corelink() -> StepList:
    return begin >> select_switches >> push_config() >> remove_from_netbox
