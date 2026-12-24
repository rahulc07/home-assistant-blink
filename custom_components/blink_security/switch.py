"""Per-camera motion detection (independent of system arm state)."""

from functools import partial

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory

from .devices import devices
from .entity import BlinkEntity, add_when_reported
from .settings import Setting, configurable


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data

    def candidates():
        for device in devices(coordinator.data):
            yield (
                (device, "motion"),
                partial(MotionSwitch, coordinator, device, "motion"),
            )
            yield (
                (device, "privacy"),
                partial(PrivacySwitch, coordinator, device, "privacy"),
            )
        for device in configurable(coordinator, RecordAudio.field):
            if isinstance(device.lookup(coordinator.data)[RecordAudio.field], bool):
                yield (device, "audio"), partial(RecordAudio, coordinator, device)

    add_when_reported(entry, async_add_entities, candidates)


class MotionSwitch(BlinkEntity, SwitchEntity):
    _attr_name = "Motion detection"
    _attr_icon = "mdi:motion-sensor"

    def _read_state(self):
        self._attr_is_on = self.motion_enabled

    async def async_turn_on(self, **kwargs):
        await self.async_motion(True)

    async def async_turn_off(self, **kwargs):
        await self.async_motion(False)


class PrivacySwitch(BlinkEntity, SwitchEntity):
    """Hide a camera inside Home Assistant. Blink itself is not changed."""

    _requires_connection = False
    _attr_name = "Privacy mode (Home Assistant only)"
    _attr_icon = "mdi:eye-off"
    _attr_entity_category = EntityCategory.CONFIG

    def _read_state(self):
        self._attr_is_on = self.private

    async def async_turn_on(self, **kwargs):
        self.coordinator.set_private(self.device, True)

    async def async_turn_off(self, **kwargs):
        self.coordinator.set_private(self.device, False)


class RecordAudio(Setting, SwitchEntity):
    field = "record_audio_enable"
    _attr_name = "Record audio"

    def _read_state(self):
        self._attr_is_on = self.row.get(self.field)

    async def async_turn_on(self, **kwargs):
        await self.change(True)

    async def async_turn_off(self, **kwargs):
        await self.change(False)
