"""Report camera connectivity independently of camera availability."""

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.binary_sensor.const import BinarySensorDeviceClass
from homeassistant.const import EntityCategory

from .devices import connectivity, devices
from .entity import BlinkEntity


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    async_add_entities(
        Connectivity(coordinator, camera, "connectivity")
        for camera in devices(coordinator.data)
    )


class Connectivity(BlinkEntity, BinarySensorEntity):
    _requires_connection = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_name = "Connectivity"

    def _read_state(self):
        self._attr_is_on = connectivity(self.row)
