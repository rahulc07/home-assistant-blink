"""Infrared night vision control."""

from homeassistant.components.select import SelectEntity
from homeassistant.exceptions import ServiceValidationError

from .devices import devices
from .settings import Setting

MODES = ["off", "auto", "on"]


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    entities = []
    for device in devices(coordinator.data, "owls", "doorbells"):
        config = coordinator._details.get(device, (None, {}))[1]
        for field in (
            "illuminator_enable_v2",
            "illuminator_enable",
            "night_vision_control",
        ):
            if config.get(field) in MODES:
                entities.append(NightVision(coordinator, device, field))
                break
    async_add_entities(entities)


class NightVision(Setting, SelectEntity):
    def __init__(self, coordinator, device, field):
        # Keep the original entity ID stable across firmware field changes.
        self.field = "night_vision_control"
        super().__init__(coordinator, device)
        self.field = field

    _attr_name = "Night vision"
    _attr_options = MODES

    def _read_state(self):
        self._attr_current_option = self.row.get(self.field)

    async def async_select_option(self, option):
        if option not in MODES:
            raise ServiceValidationError("Unknown night vision mode.")
        await self.change(option)
