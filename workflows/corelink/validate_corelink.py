"""Validate a corelink against NetBox (LAGs, member lag= refs, cables), and with LSO against the LLDP neighbours."""

from orchestrator.core.workflow import StepList, begin, conditional, step
from orchestrator.core.workflows.utils import validate_workflow

from products.product_types.corelink import Corelink
from pydantic_forms.types import State
from services import netbox
from services.campus_config import target
from workflows.campus_lso import is_active, read_facts


@step("Validate corelink in NetBox")
def validate_netbox(subscription: Corelink) -> State:
    errors = []
    a, b = subscription.corelink.aggregates
    for member in subscription.corelink.members:
        for if_id, agg in ((member.a_port_ims_id, a), (member.b_port_ims_id, b)):
            iface = netbox.get_interface(id=if_id)
            if iface is None or iface.lag is None or iface.lag.id != agg.lag_ims_id:
                errors.append(f"{agg.switch.hostname} interface {if_id} not member of {agg.lag_name}")
        if not netbox.get_cable(id=member.cable_ims_id):
            errors.append(f"cable {member.cable_ims_id} missing")
    if errors:
        raise ValueError("; ".join(errors))
    return {"netbox": "ok"}


@step("Select a switch under management")
def select_switch(subscription: Corelink) -> State:
    a = subscription.corelink.aggregates[0].switch
    return {"switches": [target(a)] if is_active(a) else []}


@step("Validate LLDP neighbours")
def validate_lldp(subscription: Corelink, switch_neighbors: dict) -> State:
    a, b = subscription.corelink.aggregates
    neighbors = switch_neighbors[a.switch.hostname]
    errors = []
    for member in subscription.corelink.members:
        seen = [n["hostname"] for n in neighbors.get(member.a_port_name, [])]
        if b.switch.hostname not in seen:
            errors.append(f"{a.switch.hostname}:{member.a_port_name} sees {seen}, expected {b.switch.hostname}")
    if errors:
        raise ValueError("; ".join(errors))
    return {"lldp": "ok"}


have_neighbors = conditional(lambda state: "switch_neighbors" in state)


@validate_workflow()
def validate_corelink() -> StepList:
    return begin >> validate_netbox >> select_switch >> read_facts >> have_neighbors(validate_lldp)
