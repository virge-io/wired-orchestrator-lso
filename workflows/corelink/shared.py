"""NetBox helpers for campus corelinks (LAG + members + one cable per member)."""

from products.product_blocks.corelink import CorelinkAggregateBlockProvisioning, CorelinkMemberBlockProvisioning
from services import netbox


def next_ae(device_id: int) -> str:
    used = {
        int(i.name.removeprefix("ae"))
        for i in netbox.get_interfaces(device_id=device_id, type="lag")
        if i.name.removeprefix("ae").isdigit()
    }
    return f"ae{next(n for n in range(0, 128) if n not in used)}"


def create_lag(agg: CorelinkAggregateBlockProvisioning, description: str) -> None:
    agg.lag_ims_id = netbox.create(
        netbox.InterfacePayload(
            device=agg.switch.netbox_device_id, name=agg.lag_name, type="lag", enabled=True, description=description
        )
    )


def interface(device_id: int, name: str):
    iface = netbox.get_interface(device_id=device_id, name=name)
    if iface is None:
        raise ValueError(f"Interface {name} not found on NetBox device {device_id}")
    return iface


def add_member(
    a: CorelinkAggregateBlockProvisioning,
    b: CorelinkAggregateBlockProvisioning,
    member: CorelinkMemberBlockProvisioning,
) -> None:
    a_if = interface(a.switch.netbox_device_id, member.a_port_name)
    b_if = interface(b.switch.netbox_device_id, member.b_port_name)
    for iface, agg in ((a_if, a), (b_if, b)):
        iface.lag = agg.lag_ims_id
        iface.description = f"corelink member {agg.lag_name}"
        iface.save()
    cable = netbox.api.dcim.cables.create(
        a_terminations=[{"object_type": "dcim.interface", "object_id": a_if.id}],
        b_terminations=[{"object_type": "dcim.interface", "object_id": b_if.id}],
        status="connected",
        label=f"{a.switch.hostname}:{member.a_port_name}-{b.switch.hostname}:{member.b_port_name}",
    )
    member.a_port_ims_id, member.b_port_ims_id, member.cable_ims_id = a_if.id, b_if.id, cable.id


def remove_member(member) -> None:
    if member.cable_ims_id:
        cable = netbox.get_cable(id=member.cable_ims_id)
        if cable:
            cable.delete()
    for if_id in (member.a_port_ims_id, member.b_port_ims_id):
        if if_id and (iface := netbox.get_interface(id=if_id)):
            iface.lag = None
            iface.description = ""
            iface.save()
