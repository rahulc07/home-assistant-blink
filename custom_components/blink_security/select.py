"""Infrared night vision control."""

from functools import partial

from homeassistant.components.select import SelectEntity
from homeassistant.exceptions import ServiceValidationError

from .devices import devices
from .entity import add_when_reported
from .settings import Setting

MODES = ["off", "auto", "on"]
FIELDS = ("illuminator_enable_v2", "illuminator_enable", "night_vision_control")


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data

    def candidates():
        for device in devices(coordinator.data, "owls", "doorbells"):
            config = coordinator._details.get(device, (None, {}))[1]
            for field in FIELDS:
                if config.get(field) in MODES:
                    # Newer firmware reports the mode in the v2 field but is
                    # changed through the original one, where that exists.
                    write = FIELDS[1] if config.get(FIELDS[1]) in MODES else field
                    yield (
                        device,
                        partial(NightVision, coordinator, device, field, write),
                    )
                    break

    add_when_reported(entry, async_add_entities, candidates)


class NightVision(Setting, SelectEntity):
    def __init__(self, coordinator, device, field, write_field):
        # Keep the original entity ID stable across firmware field changes.
        self.field = "night_vision_control"
        super().__init__(coordinator, device)
        self.field = field
        self.write_field = write_field

    _attr_name = "Night vision"
    _attr_options = MODES

    def _read_state(self):
        self._attr_current_option = self.row.get(self.field)

    async def async_select_option(self, option):
        if option not in MODES:
            raise ServiceValidationError("Unknown night vision mode.")
        await self.change(option)
