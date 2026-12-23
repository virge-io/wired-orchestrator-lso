"""Push the configuration that follows from NetBox to a switch: dry run, confirm, commit."""

from orchestrator.core.forms import FormPage
from orchestrator.core.workflow import StepList, begin, step
from orchestrator.core.workflows.utils import modify_workflow

from products.product_types.switch import Switch
from pydantic_forms.types import FormGenerator, State, UUIDstr
from services.campus_config import target
from workflows.campus_lso import lso_enabled, push_config


def initial_input_form_generator(subscription_id: UUIDstr) -> FormGenerator:
    if not lso_enabled():
        raise ValueError("LSO is off, so there is nothing to push to")

    class SyncForm(FormPage):
        pass

    user_input = yield SyncForm
    return user_input.model_dump()


@step("Select the switch")
def select_switch(subscription: Switch) -> State:
    return {"switches": [target(subscription.switch)]}


@modify_workflow(initial_input_form=initial_input_form_generator)
def modify_switch_sync() -> StepList:
    return begin >> select_switch >> push_config()
