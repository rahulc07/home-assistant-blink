"""Infrared night vision control."""

from homeassistant.components.select import SelectEntity
from homeassistant.exceptions import ServiceValidationError

from .settings import Setting, configurable

MODES = ["off", "auto", "on"]


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    async_add_entities(
        NightVision(coordinator, d)
        for d in configurable(coordinator, NightVision.field)
        if d.lookup(coordinator.data)[NightVision.field] in MODES
    )


class NightVision(Setting, SelectEntity):
    field = "night_vision_control"
    _attr_name = "Night vision"
    _attr_options = MODES

    def _read_state(self):
        self._attr_current_option = self.row.get(self.field)

    async def async_select_option(self, option):
        if option not in MODES:
            raise ServiceValidationError("Unknown night vision mode.")
        await self.change(option)
