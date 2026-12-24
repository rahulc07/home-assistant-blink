"""Send only the changed field and require a fresh read before reporting success."""

import json

from blinkpy import api
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError

from .devices import devices
from .entity import BlinkEntity


def configurable(coordinator, field):
    for device in devices(coordinator.data, "owls", "doorbells"):
        if field in coordinator._details.get(device, (None, {}))[1]:
            yield device


async def _update(blink, device, field, value):
    body = json.dumps({field: value})
    if device.group == "owls":
        response = await api.request_update_config(
            blink, device.network, device.id, data=body
        )
    else:
        url = (
            f"{blink.urls.base_url}/api/v1/accounts/{blink.account_id}"
            f"/networks/{device.network}/doorbells/{device.id}/config"
        )
        response = await api.http_post(blink, url, json=False, data=body)
    if response is None:
        return None
    async with response:
        if not 200 <= response.status < 300:
            # Blink explains refusals, such as being busy, in the body.
            result = await response.json(content_type=None)
            return result if isinstance(result, dict) and "code" in result else None
        if response.status == 204:
            return {}
        result = await response.json(content_type=None)
    if (
        isinstance(result, dict)
        and result.get("id")
        and result.get("network_id")
        and not result.get("error")
    ):
        await api.wait_for_command(blink, result)
    return result


class Setting(BlinkEntity):
    _attr_entity_category = EntityCategory.CONFIG
    field: str
    write_field: str | None = None

    def __init__(self, coordinator, device):
        super().__init__(coordinator, device, self.field)

    async def change(self, value):
        details = self.coordinator._details

        def confirmed():
            known = details.get(self.device, (None, {}))[1]
            if known.get(self.field) == value:
                return True
            # Expire the values so they are read again, but keep them meanwhile.
            details[self.device] = (None, known)
            return False

        confirmed()
        if not await self.coordinator.command(
            _update,
            self.device,
            self.write_field or self.field,
            value,
            confirm=confirmed,
        ):
            raise HomeAssistantError(
                "Blink did not confirm the setting. Check the camera in the app."
            )
