"""Blink Security integration."""

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import BlinkCoordinator, BlinkEntry

PLATFORMS = (
    Platform.ALARM_CONTROL_PANEL,
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CAMERA,
    Platform.EVENT,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
)


async def async_setup(hass: HomeAssistant, config) -> bool:
    from .media_source import ClipView

    hass.http.register_view(ClipView())
    return True


async def async_setup_entry(hass: HomeAssistant, entry: BlinkEntry) -> bool:
    coordinator = BlinkCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await coordinator.activity.start()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: BlinkEntry) -> bool:
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    entry.runtime_data.library.close()
    await entry.runtime_data.activity.stop()
    return True
