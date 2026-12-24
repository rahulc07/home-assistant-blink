"""Camera motion sensitivity."""

from functools import partial

from homeassistant.components.number import NumberEntity
from homeassistant.exceptions import ServiceValidationError

from .entity import add_when_reported
from .settings import Setting, configurable


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data

    def candidates():
        for device in configurable(coordinator, Sensitivity.field):
            if device.lookup(coordinator.data)[Sensitivity.field] in range(1, 10):
                yield device, partial(Sensitivity, coordinator, device)

    add_when_reported(entry, async_add_entities, candidates)


class Sensitivity(Setting, NumberEntity):
    field = "motion_sensitivity"
    _attr_name = "Motion sensitivity"
    _attr_native_min_value = 1
    _attr_native_max_value = 9
    _attr_native_step = 1

    def _read_state(self):
        self._attr_native_value = self.row.get(self.field)

    async def async_set_native_value(self, value):
        if value not in range(1, 10):
            raise ServiceValidationError(
                "Motion sensitivity must be an integer from 1 to 9."
            )
        await self.change(int(value))
