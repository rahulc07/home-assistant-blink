"""A new thumbnail requires an explicit camera wakeup."""

from blinkpy import api
from homeassistant.components.button import ButtonEntity
from homeassistant.exceptions import HomeAssistantError

from .devices import devices
from .entity import BlinkEntity


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    async_add_entities(
        SnapshotButton(coordinator, d, "snapshot") for d in devices(coordinator.data)
    )


class SnapshotButton(BlinkEntity, ButtonEntity):
    _attr_name = "Refresh snapshot"
    _attr_icon = "mdi:camera-plus"

    async def async_press(self):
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
