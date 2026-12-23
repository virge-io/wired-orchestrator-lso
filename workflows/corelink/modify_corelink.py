"""Add or remove corelink members (1..8), or toggle maintenance."""

from orchestrator.core.forms import FormPage
from orchestrator.core.workflow import StepList, begin, step
from orchestrator.core.workflows.utils import modify_workflow
from pydantic import model_validator

from products.product_blocks.corelink import CorelinkMemberBlock, CorelinkMemberBlockInactive
from products.product_types.corelink import Corelink
from pydantic_forms.types import FormGenerator, State, UUIDstr
from pydantic_forms.validators import Choice, choice_list
from workflows.campus_lso import push_config
from workflows.corelink.shared import (
    add_member,
    remove_member,
    switches_to_configure,
)
from workflows.switch.shared import free_interface_selector


def initial_input_form_generator(subscription_id: UUIDstr) -> FormGenerator:
    subscription = Corelink.from_subscription(subscription_id)
    a, b = subscription.corelink.aggregates
    current = {
        str(m.subscription_instance_id): f"{m.a_port_name} <-> {m.b_port_name}" for m in subscription.corelink.members
    }
    count = len(current)

    class ModifyCorelinkForm(FormPage):
        under_maintenance: bool = subscription.corelink.under_maintenance
        remove_members: choice_list(  # type: ignore[valid-type]
            Choice("RemoveEnum", zip(current.keys(), current.items())), min_items=0, max_items=count
        ) = []
        add_a_ports: choice_list(  # type: ignore[valid-type]
            free_interface_selector(a.switch.hostname, "AddAEnum"), min_items=0, max_items=8, unique_items=True
        ) = []
        add_b_ports: choice_list(  # type: ignore[valid-type]
            free_interface_selector(b.switch.hostname, "AddBEnum"), min_items=0, max_items=8, unique_items=True
        ) = []

        @model_validator(mode="after")
        def check_counts(self) -> "ModifyCorelinkForm":
            if len(self.add_a_ports) != len(self.add_b_ports):
                raise ValueError("Add the same number of ports on both sides")
            total = count - len(self.remove_members) + len(self.add_a_ports)
            if not 1 <= total <= 8:
                raise ValueError(f"A corelink needs 1..8 members, this change results in {total}")
            return self

    user_input = yield ModifyCorelinkForm
    return user_input.model_dump()


@step("Update members in NetBox")
def update_members(
    subscription: Corelink,
    under_maintenance: bool,
    remove_members: list[str],
    add_a_ports: list[str],
    add_b_ports: list[str],
) -> State:
    link = subscription.corelink
    a, b = link.aggregates
    link.under_maintenance = under_maintenance
    removed = [m for m in link.members if str(m.subscription_instance_id) in set(map(str, remove_members))]
    for member in removed:
        remove_member(member)
    link.members = [m for m in link.members if m not in removed]
    for a_port, b_port in zip(add_a_ports, add_b_ports):
        member = CorelinkMemberBlockInactive.new(
            subscription_id=subscription.subscription_id, a_port_name=str(a_port), b_port_name=str(b_port)
        )
        add_member(a, b, member)
        # An active subscription only takes members that are complete
        link.members.append(
            CorelinkMemberBlock.new(
                subscription_id=subscription.subscription_id,
                **{name: getattr(member, name) for name in CorelinkMemberBlock._non_product_block_fields_},
            )
        )
    return {"subscription": subscription, "members_removed": len(removed), "members_added": len(add_a_ports)}


@step("Select switches under management")
def select_switches(subscription: Corelink) -> State:
    return {"switches": switches_to_configure(subscription.corelink.aggregates)}


@modify_workflow(initial_input_form=initial_input_form_generator)
def modify_corelink() -> StepList:
    return begin >> update_members >> select_switches >> push_config()
