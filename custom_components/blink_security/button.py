"""A new thumbnail requires an explicit camera wakeup."""

from functools import partial

from blinkpy import api
from homeassistant.components.button import ButtonEntity
from homeassistant.exceptions import HomeAssistantError

from .devices import devices
from .entity import BlinkEntity, add_when_reported


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data

    def candidates():
        for device in devices(coordinator.data):
            yield device, partial(SnapshotButton, coordinator, device, "snapshot")

    add_when_reported(entry, async_add_entities, candidates)


class SnapshotButton(BlinkEntity, ButtonEntity):
    _attr_name = "Refresh snapshot"
    _attr_icon = "mdi:camera-plus"

    async def async_press(self):
        if self.private:
            raise HomeAssistantError("Turn off privacy mode for this camera first.")
        if self.device.group == "doorbells" and self.motion_enabled is False:
            raise HomeAssistantError(
                "Enable doorbell motion detection before requesting a snapshot."
            )
        await self.coordinator.command(
            api.request_new_image,
            self.device.network,
            self.device.id,
            camera_type=self.device.camera_type,
        )
