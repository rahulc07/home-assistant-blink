"""Per-camera motion detection (independent of system arm state)."""

from homeassistant.components.switch import SwitchEntity

from .devices import devices
from .entity import BlinkEntity
from .settings import Setting, configurable


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    async_add_entities(
        RecordAudio(coordinator, d)
        for d in configurable(coordinator, RecordAudio.field)
        if isinstance(d.lookup(coordinator.data)[RecordAudio.field], bool)
    )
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


class RecordAudio(Setting, SwitchEntity):
    field = "record_audio_enable"
    _attr_name = "Record audio"

    def _read_state(self):
        self._attr_is_on = self.row.get(self.field)

    async def async_turn_on(self, **kwargs):
        await self.change(True)

    async def async_turn_off(self, **kwargs):
        await self.change(False)
