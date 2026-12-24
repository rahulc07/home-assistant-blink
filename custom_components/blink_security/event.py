"""Map camera activity to HA event entities and an automation bus event."""

from functools import partial

from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .devices import devices
from .entity import BlinkEntity, add_when_reported


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data

    def candidates():
        for device in devices(coordinator.data):
            for kind in (
                ("motion", "ring") if device.group == "doorbells" else ("motion",)
            ):
                yield (device, kind), partial(Activity, coordinator, device, kind)

    add_when_reported(entry, async_add_entities, candidates)


class Activity(BlinkEntity, EventEntity):
    def __init__(self, coordinator, camera, kind):
        super().__init__(coordinator, camera, kind + "_event")
        self._attr_event_types = [kind]
        self._attr_device_class = (
            EventDeviceClass.DOORBELL if kind == "ring" else EventDeviceClass.MOTION
        )
        self._attr_name = "Doorbell" if kind == "ring" else "Motion"

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, self.coordinator.activity.signal, self._receive
            )
        )

    @callback
    def _receive(self, camera, kind, source):
        if camera == self.device and kind in self.event_types:
            self._trigger_event(kind, {"source": source})
            self.async_write_ha_state()
