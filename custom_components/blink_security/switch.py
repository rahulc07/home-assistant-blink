"""Per-camera motion detection (independent of system arm state)."""

from homeassistant.components.switch import SwitchEntity

from .devices import devices
from .entity import BlinkEntity


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    async_add_entities(
        MotionSwitch(coordinator, d, "motion") for d in devices(coordinator.data)
    )


class MotionSwitch(BlinkEntity, SwitchEntity):
    _attr_name = "Motion detection"
    _attr_icon = "mdi:motion-sensor"

    def _read_state(self):
        self._attr_is_on = self.motion_enabled

    async def async_turn_on(self, **kwargs):
        await self.async_motion(True)

    async def async_turn_off(self, **kwargs):
        await self.async_motion(False)
