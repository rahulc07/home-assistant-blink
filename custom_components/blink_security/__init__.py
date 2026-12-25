"""Blink Security integration."""

from pathlib import Path

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN
from .coordinator import BlinkCoordinator, BlinkEntry
from .poll import ClipWatcher

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
CARDS = ("blink-talk.js", "blink-zones.js")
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
    from homeassistant.components import frontend, websocket_api
    from homeassistant.components.http.server import StaticPathConfig

    from .media_source import ClipView
    from .talk import handle_talk
    from .zones import handle_zones

    websocket_api.async_register_command(hass, handle_talk)
    websocket_api.async_register_command(hass, handle_zones)
    hass.http.register_view(ClipView())
    await hass.http.async_register_static_paths(
        [
            StaticPathConfig(
                f"/blink_security/{name}", str(Path(__file__).with_name(name)), False
            )
            for name in CARDS
        ]
    )
    # Load the dashboard cards everywhere, so nobody has to add resources.
    if "frontend" in hass.config.components:
        for name in CARDS:
            frontend.add_extra_js_url(hass, f"/blink_security/{name}")
    return True


async def async_setup_entry(hass: HomeAssistant, entry: BlinkEntry) -> bool:
    coordinator = BlinkCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await coordinator.activity.start()
    entry.async_on_unload(ClipWatcher(coordinator, entry).start())
    return True


async def async_unload_entry(hass: HomeAssistant, entry: BlinkEntry) -> bool:
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    entry.runtime_data.library.close()
    await entry.runtime_data.activity.stop()
    return True
