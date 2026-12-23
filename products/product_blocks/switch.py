"""Campus switch (Juniper) managed through NetBox + LSO."""

from orchestrator.core.domain.base import ProductBlockModel
from orchestrator.core.types import SubscriptionLifecycle
from pydantic import computed_field


class SwitchBlockInactive(ProductBlockModel, product_block_name="Switch"):
    hostname: str | None = None
    role: str | None = None  # core | dist | access
    site_id: int | None = None
    type_id: int | None = None
    serial: str | None = None
    netbox_device_id: int | None = None
    mgmt_ipv4_ipam_id: int | None = None
    loopback_ipam_id: int | None = None  # core only: not used for management


class SwitchBlockProvisioning(SwitchBlockInactive, lifecycle=[SubscriptionLifecycle.PROVISIONING]):
    hostname: str
    role: str
    site_id: int
    type_id: int
    serial: str | None = None
    netbox_device_id: int
    mgmt_ipv4_ipam_id: int | None = None  # reserved in NetBox by create_switch
    loopback_ipam_id: int | None = None

    @computed_field  # type: ignore[misc]
    @property
    def title(self) -> str:
        return f"{self.role} switch {self.hostname}"


class SwitchBlock(SwitchBlockProvisioning, lifecycle=[SubscriptionLifecycle.ACTIVE]):
    # orchestrator-core persists the fields declared on the concrete lifecycle class: redeclare them all.
    hostname: str
    role: str
    site_id: int
    type_id: int
    serial: str
    netbox_device_id: int
    mgmt_ipv4_ipam_id: int
    loopback_ipam_id: int | None = None
