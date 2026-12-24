"""Arm or disarm one Blink network at a time."""

from functools import partial

from blinkpy import api
from homeassistant.components.alarm_control_panel import AlarmControlPanelEntity
from homeassistant.components.alarm_control_panel.const import (
    AlarmControlPanelEntityFeature,
    AlarmControlPanelState,
)
from homeassistant.exceptions import HomeAssistantError

from .devices import devices
from .entity import BlinkEntity, add_when_reported


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data

    def candidates():
        for device in devices(coordinator.data, "networks"):
            yield device, partial(BlinkAlarm, coordinator, device, "alarm")

    add_when_reported(entry, async_add_entities, candidates)


class BlinkAlarm(BlinkEntity, AlarmControlPanelEntity):
    _attr_supported_features = AlarmControlPanelEntityFeature.ARM_AWAY
    _attr_code_arm_required = False

    def _read_state(self):
        armed = self.row.get("armed")
        if not isinstance(armed, bool):
            self._attr_alarm_state = None
            return
        self._attr_alarm_state = (
            AlarmControlPanelState.ARMED_AWAY
            if armed
            else AlarmControlPanelState.DISARMED
        )

    async def _set_armed(self, armed):
        request = api.request_system_arm if armed else api.request_system_disarm
        if not await self.coordinator.command(
            request,
            self.device.network,
            confirm=lambda: self.row.get("armed") is armed,
        ):
            raise HomeAssistantError(
                "Blink did not confirm the new alarm state. Check the Blink app."
            )

    async def async_alarm_arm_away(self, code=None):
        await self._set_armed(True)

    async def async_alarm_disarm(self, code=None):
        await self._set_armed(False)
