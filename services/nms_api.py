"""Read-mostly BFF for the NMS pages in the WFO UI, mounted at /api/nms.

Combines the WFO database (subscriptions), NetBox (inventory) and what LSO last read from a switch, so the NetBox token
stays server side.
"""

from typing import Any

import requests
import structlog
from fastapi import APIRouter, Depends, HTTPException
from orchestrator.core.domain.base import SubscriptionModel
from orchestrator.core.security import authenticate
from orchestrator.core.types import SubscriptionLifecycle

from products.product_types.switch import SwitchProvisioning
from services import lso_live, netbox
from services.campus_config import target
from workflows.campus_lso import lso_enabled
from workflows.shared import subscriptions_by_product_type

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/nms", tags=["nms"], dependencies=[Depends(authenticate)])

LIFECYCLES = [SubscriptionLifecycle.PROVISIONING, SubscriptionLifecycle.ACTIVE]


def _switch_subscriptions() -> list[SwitchProvisioning]:
    result = []
    for s in subscriptions_by_product_type("Switch", LIFECYCLES):
        try:
            result.append(SubscriptionModel.from_subscription(s.subscription_id))
        except Exception as e:  # one broken subscription must not take the NMS down
            logger.warning(
                "Skipping unloadable switch subscription", subscription_id=str(s.subscription_id), reason=str(e)
            )
    return result


def _switch(hostname: str) -> SwitchProvisioning:
    sub = next((s for s in _switch_subscriptions() if s.switch.hostname == hostname), None)
    if sub is None:
        raise HTTPException(404, f"No switch subscription for {hostname}")
    return sub


def _row(sub: SwitchProvisioning, device) -> dict[str, Any]:
    block = sub.switch
    return {
        "subscription_id": str(sub.subscription_id),
        "status": str(sub.status),
        "hostname": block.hostname,
        "role": block.role,
        "site": device.site.name if device else None,
        "mgmt_ip": str(device.primary_ip4).split("/")[0] if device and device.primary_ip4 else None,
        "serial": block.serial,
        "model": device.device_type.model if device else None,
        "netbox_id": block.netbox_device_id,
        "netbox_status": device.status.value if device else None,
        "os_version": device.custom_fields.get("os_version") if device else None,
    }


def _corelinks(hostname: str) -> list[dict]:
    rows = []
    for s in subscriptions_by_product_type("Corelink", LIFECYCLES):
        link = SubscriptionModel.from_subscription(s.subscription_id).corelink
        a, b = link.aggregates
        if hostname in (a.switch.hostname, b.switch.hostname):
            rows.append(
                {
                    "subscription_id": str(s.subscription_id),
                    "description": s.description,
                    "a_side": f"{a.switch.hostname}:{a.lag_name}",
                    "b_side": f"{b.switch.hostname}:{b.lag_name}",
                    "members": len(link.members),
                }
            )
    return rows


@router.get("/switches")
def switches() -> list[dict]:
    subs = _switch_subscriptions()
    devices = {d.id: d for d in netbox.get_devices(id=[s.switch.netbox_device_id for s in subs])} if subs else {}
    return sorted((_row(s, devices.get(s.switch.netbox_device_id)) for s in subs), key=lambda r: r["hostname"])


@router.get("/switches/{hostname}")
def switch_detail(hostname: str) -> dict:
    sub = _switch(hostname)
    device = netbox.get_device(id=sub.switch.netbox_device_id)
    return {
        "wfo": {
            "subscription_id": str(sub.subscription_id),
            "description": sub.description,
            "status": str(sub.status),
            **sub.switch.model_dump(exclude={"title"}),
        },
        "netbox": {
            "id": device.id,
            "name": device.name,
            "status": device.status.value,
            "role": device.role.name,
            "site": device.site.name,
            "model": device.device_type.model,
            "serial": device.serial,
            "primary_ip4": str(device.primary_ip4) if device.primary_ip4 else None,
            "custom_fields": dict(device.custom_fields),
        }
        if device
        else None,
        "corelinks": _corelinks(hostname),
    }


@router.get("/switches/{hostname}/live")
def live(hostname: str) -> dict:
    return lso_live.read(hostname)


@router.post("/switches/{hostname}/live", status_code=202)
def refresh_live(hostname: str) -> dict:
    """Start reading the switch. The result shows up in the GET above."""
    sub = _switch(hostname)
    if not lso_enabled():
        raise HTTPException(409, "LSO is off, so live data is not available")
    if sub.status != SubscriptionLifecycle.ACTIVE:
        raise HTTPException(409, f"{hostname} is not under management yet, run ztp_switch first")
    try:
        lso_live.refresh(target(sub.switch, corelinks=[]))
    except requests.HTTPError as e:
        raise HTTPException(502, f"LSO refused the request: {e.response.text[:500]}")
    except requests.RequestException:
        logger.warning("LSO does not answer", exc_info=True)
        raise HTTPException(502, "LSO does not answer")
    except ValueError as e:  # for example no LSO_REPORT_TOKEN
        raise HTTPException(409, str(e))
    return lso_live.read(hostname)
