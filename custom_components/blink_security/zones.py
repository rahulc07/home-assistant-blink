"""Admin-only motion zone editing for cameras using Blink's v2 zone grid."""

import asyncio
import json

import probatio as vol
from blinkpy import api
from homeassistant.components.camera.const import DATA_COMPONENT
from homeassistant.components.websocket_api import decorators
from homeassistant.exceptions import HomeAssistantError

from .camera import BlinkCamera

GRID = ("basic_zone_columns", "sub_zone_columns", "basic_zone_rows", "sub_zone_rows")


def _url(blink, device):
    return (
        f"{blink.urls.base_url}/api/v2/accounts/{blink.account_id}"
        f"/networks/{device.network}/{device.group}/{device.id}/zones"
    )


def parse(document):
    """Return (columns, rows, mask), or fail on any layout we do not know."""
    if isinstance(document, dict):
        sizes = [v for key in GRID if isinstance(v := document.get(key), int)]
        mask = document.get("zone_mask")
        if len(sizes) == 4 and all(0 < size <= 32 for size in sizes):
            columns, rows = sizes[0] * sizes[1], sizes[2] * sizes[3]
            if (
                isinstance(mask, list)
                and len(mask) == columns * rows
                and all(type(cell) is int and cell in (0, 1) for cell in mask)
            ):
                return columns, rows, mask
    raise HomeAssistantError("This camera does not report editable motion zones.")


async def read(blink, device):
    async with asyncio.timeout(15):
        return await api.http_get(blink, _url(blink, device))


async def _write(blink, device, mask):
    # Send back Blink's own document, so privacy zones are preserved.
    document = await read(blink, device)
    if len(parse(document)[2]) != len(mask):
        raise HomeAssistantError("The zone grid changed. Reload and try again.")
    document["zone_mask"] = mask
    return await api.http_post(blink, _url(blink, device), data=json.dumps(document))


async def save(coordinator, device, mask):
    if any(cell not in (0, 1) for cell in mask) or not any(mask):
        raise HomeAssistantError(
            "Keep at least one zone on. To stop detection, use the motion switch."
        )
    await coordinator.command(_write, device, mask)
    for delay in (0, 2, 4):
        await asyncio.sleep(delay)
        if parse(await read(coordinator.blink, device))[2] == mask:
            return
    raise HomeAssistantError("Blink did not confirm the zones. Check the Blink app.")


@decorators.websocket_command(
    {
        vol.Required("type"): "blink_security/zones",
        vol.Required("entity_id"): str,
        vol.Optional("mask"): vol.All([int], vol.Length(max=1024)),
    }
)
@decorators.require_admin
@decorators.async_response
async def handle_zones(hass, connection, msg):
    """Read the motion grid, saving a new mask first when one is given."""
    component = hass.data.get(DATA_COMPONENT)
    camera = component.get_entity(msg["entity_id"]) if component else None
    if not isinstance(camera, BlinkCamera):
        connection.send_error(msg["id"], "not_found", "Unknown Blink camera")
        return
    if not camera.available:
        raise HomeAssistantError("The camera is offline.")
    coordinator, device = camera.coordinator, camera.device
    if "mask" in msg:
        await save(coordinator, device, msg["mask"])
    try:
        document = await read(coordinator.blink, device)
    except Exception as err:
        raise HomeAssistantError("Could not read zones from Blink.") from err
    columns, rows, mask = parse(document)
    connection.send_result(msg["id"], {"columns": columns, "rows": rows, "mask": mask})
