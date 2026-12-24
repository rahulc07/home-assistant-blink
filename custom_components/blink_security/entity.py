"""Blink entities grouped by physical device, not mutable display name."""

from blinkpy import api
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import BaseCoordinatorEntity

from .const import DOMAIN
from .coordinator import BlinkCoordinator
from .devices import MODELS, Device


class BlinkEntity(BaseCoordinatorEntity[BlinkCoordinator]):
    _attr_has_entity_name = True
    _attr_name = None

    def __init__(self, coordinator: BlinkCoordinator, device: Device, key: str):
        super().__init__(coordinator)
        self.device = device
        row = self.row
        account = coordinator.blink.account_id
        identifier = f"{account}_{device.key}"
        self._attr_unique_id = f"{identifier}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, identifier)},
            name=row.get("name") or MODELS[device.group],
            manufacturer="Blink",
            model=row.get("type") or MODELS[device.group],
            sw_version=row.get("fw_version"),
        )

    def _read_state(self):
        """Apply device values before writing HA state."""

    @callback
    def _handle_coordinator_update(self) -> None:
        self._apply_update()
        super()._handle_coordinator_update()

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self._apply_update()

    def _apply_update(self):
        self._attr_available = self.coordinator.last_update_success and bool(self.row)
        self._read_state()

    async def async_update(self) -> None:
        if self.enabled:
            await self.coordinator.async_request_refresh()

    @property
    def row(self):
        return self.device.lookup(self.coordinator.data)

    @property
    def motion_enabled(self):
        enabled = self.row.get("enabled")
        return enabled if isinstance(enabled, bool) else None

    async def async_motion(self, enabled: bool):
        request = (
            api.request_motion_detection_enable
            if enabled
            else api.request_motion_detection_disable
        )
        await self.coordinator.command(
            request,
            self.device.network,
            self.device.id,
            camera_type=self.device.camera_type,
        )
        if self.motion_enabled is not enabled:
            raise HomeAssistantError(
                "Blink did not confirm the motion setting. Check the Blink app."
            )
