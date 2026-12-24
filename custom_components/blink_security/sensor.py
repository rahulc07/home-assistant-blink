"""Diagnostics are exposed only when Blink supplies a value."""

from functools import partial

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import (
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfTemperature,
)

from .devices import CAMERA_TYPES, devices
from .entity import BlinkEntity, add_when_reported

# Blink's Wi-Fi bars and RSSI are different measurements; only the latter is dBm.
SENSORS = {
    "battery": ("Battery status", ("battery", "battery_state")),
    "temperature": ("Temperature", ("signals.temp", "temp", "temperature")),
    "wifi": ("Wi-Fi strength", ("signals.wifi", "wifi_strength", "wifi")),
    "rssi": ("Wi-Fi RSSI", ("wifi_rssi",)),
    "sync": ("Sync signal", ("signals.lfr",)),
    "status": ("Status", ("status",)),
    "storage": ("Local storage", ("local_storage_status",)),
}


def value(row, key):
    for path in SENSORS[key][1]:
        field = row
        for part in path.split("."):
            field = field.get(part) if isinstance(field, dict) else None
        if isinstance(field, (int, float, str)):
            return field
    return None


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data

    def candidates():
        for device in devices(coordinator.data, *CAMERA_TYPES, "sync_modules"):
            for key in SENSORS:
                if value(device.lookup(coordinator.data), key) is not None:
                    yield (device, key), partial(BlinkSensor, coordinator, device, key)

    add_when_reported(entry, async_add_entities, candidates)


class BlinkSensor(BlinkEntity, SensorEntity):
    _requires_connection = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, device, key):
        super().__init__(coordinator, device, key)
        self._key = key
        self._attr_name = SENSORS[key][0]
        if key == "temperature":
            self._attr_device_class = SensorDeviceClass.TEMPERATURE
            self._attr_native_unit_of_measurement = UnitOfTemperature.FAHRENHEIT
            self._attr_suggested_display_precision = 1
        if key == "rssi":
            self._attr_device_class = SensorDeviceClass.SIGNAL_STRENGTH
            self._attr_native_unit_of_measurement = SIGNAL_STRENGTH_DECIBELS_MILLIWATT

    def _read_state(self):
        self._attr_native_value = value(self.row, self._key)
