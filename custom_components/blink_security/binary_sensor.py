"""Report camera connectivity independently of camera availability."""

from functools import partial

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.binary_sensor.const import BinarySensorDeviceClass
from homeassistant.const import EntityCategory

from .devices import connectivity, devices
from .entity import BlinkEntity, add_when_reported


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data

    def candidates():
        for device in devices(coordinator.data):
            yield device, partial(Connectivity, coordinator, device, "connectivity")

    add_when_reported(entry, async_add_entities, candidates)


class Connectivity(BlinkEntity, BinarySensorEntity):
    _requires_connection = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_name = "Connectivity"

    def _read_state(self):
        self._attr_is_on = connectivity(self.row)
