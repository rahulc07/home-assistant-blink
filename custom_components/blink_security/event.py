"""Map camera activity to HA event entities and an automation bus event."""

from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .devices import devices
from .entity import BlinkEntity


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    entities = []
    for camera in devices(coordinator.data):
        entities.append(Activity(coordinator, camera, "motion"))
        if camera.group == "doorbells":
            entities.append(Activity(coordinator, camera, "ring"))
    async_add_entities(entities)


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
