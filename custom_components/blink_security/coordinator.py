"""Account-wide Blink updates, without polling media or waking cameras."""

import asyncio
import logging
from datetime import timedelta

import aiohttp
from blinkpy import api
from blinkpy.auth import UnauthorizedError
from blinkpy.blinkpy import Blink, BlinkSetupError
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .auth import SessionAuth
from .clips import Library
from .const import DOMAIN, POLL_SECONDS
from .devices import devices
from .push import ActivityFeed

_LOGGER = logging.getLogger(__name__)
BUSY = 307  # "System is busy, please wait"
BUSY_DELAYS = (0, 1, 2, 3, 4, 5, 5)
CONFIRM_DELAYS = (0, 2, 3)


async def _check_status(response: aiohttp.ClientResponse) -> None:
    # Do not trigger reauth for a temporary outage or a rate limit.
    if response.status == 401:
        response.release()
        raise UnauthorizedError
    if response.status == 429 or response.status >= 500:
        response.raise_for_status()


class BlinkCoordinator(DataUpdateCoordinator[dict]):
    """Keep one homescreen snapshot per account, indexed by IDs, not names."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry):
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=POLL_SECONDS),
        )
        session = async_create_clientsession(hass, raise_for_status=_check_status)
        self.blink = Blink(session=session)
        self.blink.auth = SessionAuth(
            login_data=dict(entry.data),
            no_prompt=True,
            session=session,
            callback=self._save_tokens,
        )
        self.blink.setup_urls()
        self._command_lock = asyncio.Lock()
        self._live_allowed = asyncio.Event()
        self._live_allowed.set()
        self.relays = set()
        self._details = {}
        self.private: set[str] = set(entry.data.get("private", ()))
        self.activity = ActivityFeed(self, entry)
        self.library = Library(self)

    @callback
    def _save_tokens(self):
        auth = self.blink.auth
        entry = self.config_entry
        assert entry is not None
        self.hass.config_entries.async_update_entry(
            entry,
            data={
                **entry.data,
                "token": auth.token,
                "refresh_token": auth.refresh_token,
                "expiration_date": auth.expiration_date,
                "expires_in": auth.expires_in,
            },
        )

    @callback
    def set_private(self, device, private: bool):
        """Remember privacy mode across restarts, and tell the entities."""
        (self.private.add if private else self.private.discard)(device.key)
        entry = self.config_entry
        assert entry is not None
        self.hass.config_entries.async_update_entry(
            entry, data={**entry.data, "private": sorted(self.private)}
        )
        self.async_update_listeners()

    async def wait_until_free(self):
        """Hold back a new live view while a change needs the camera."""
        await self._live_allowed.wait()

    async def _send(self, request, *args, **kwargs):
        """Send a change, making room for it if a live view is in the way.

        Blink refuses every change in a system while one of its cameras is
        streaming. Players reconnect by themselves, so end our own streams,
        and hold new ones back until the change is through.
        """
        try:
            for delay in BUSY_DELAYS:
                await asyncio.sleep(delay)
                async with asyncio.timeout(45):
                    result = await request(self.blink, *args, **kwargs)
                if not isinstance(result, dict) or result.get("code") != BUSY:
                    return result
                if self._live_allowed.is_set():
                    self._live_allowed.clear()
                    for relay in self.relays:
                        relay.drop()
        finally:
            self._live_allowed.set()
        raise HomeAssistantError(
            "Blink is busy, so nothing was changed. If live view is open in the "
            "Blink app, close it and try again."
        )

    async def command(self, request, *args, confirm=None, **kwargs):
        """Serialize commands, then re-read Blink rather than assuming success.

        `confirm` returns whether the new state is visible, which can take
        Blink a few seconds. The result is whether it was confirmed.
        """
        async with self._command_lock:
            try:
                result = await self._send(request, *args, **kwargs)
            except UnauthorizedError as err:
                assert self.config_entry is not None
                self.config_entry.async_start_reauth(self.hass)
                raise HomeAssistantError("Sign in to Blink again.") from err
            except (aiohttp.ClientError, TimeoutError, ValueError) as err:
                raise HomeAssistantError(
                    "Blink command failed. Check the Blink app."
                ) from err
            if not isinstance(result, dict) or result.get("error"):
                raise HomeAssistantError("Blink did not accept the command.")
            if result.get("code"):
                raise HomeAssistantError(f"Blink refused: {result.get('message')}")
            for delay in CONFIRM_DELAYS:
                await asyncio.sleep(delay)
                await self.async_refresh()
                if not self.last_update_success:
                    raise HomeAssistantError(
                        "Could not confirm command. Check the Blink app."
                    )
                if confirm is None or confirm():
                    return True
            return False

    async def _add_details(self, data: dict):
        """Supplement homescreen bars with temperature/RSSI from config, if present."""
        now = self.hass.loop.time()
        for device in devices(data, "owls", "doorbells"):
            row = device.lookup(data)
            timestamp, details = self._details.get(device, (None, {}))
            if timestamp is None or now - timestamp >= 600:
                request = (
                    api.request_doorbell_config
                    if device.group == "doorbells"
                    else api.request_get_config
                )
                try:
                    async with asyncio.timeout(5):
                        result = await request(self.blink, device.network, device.id)
                except aiohttp.ClientResponseError as err:
                    if err.status == 429:
                        raise
                    result = None
                except (TimeoutError, aiohttp.ClientError, ValueError):
                    result = None
                if isinstance(result, dict):
                    details = {
                        k: result[k]
                        for k in (
                            "wifi_rssi",
                            "temp",
                            "temperature",
                            "wifi",
                            "motion_sensitivity",
                            "night_vision_control",
                            "illuminator_enable_v2",
                            "illuminator_enable",
                            "record_audio_enable",
                        )
                        if k in result
                    }
                    self._details[device] = (now, details)
                else:
                    # Keep the last values and try again on the next poll.
                    self._details[device] = (None, details)
            for key, val in details.items():
                row[key] = val

    async def _async_update_data(self) -> dict:
        try:
            async with asyncio.timeout(30):
                await self.blink.get_homescreen()
                data = self.blink.homescreen
                if not isinstance(data, dict) or not isinstance(
                    data.get("networks"), list
                ):
                    raise UpdateFailed("Invalid Blink homescreen")
                await self._add_details(data)
                return data
        except UnauthorizedError as err:
            raise ConfigEntryAuthFailed("Blink session expired") from err
        except (aiohttp.ClientError, TimeoutError, BlinkSetupError, ValueError) as err:
            raise UpdateFailed("Could not reach Blink") from err


type BlinkEntry = ConfigEntry[BlinkCoordinator]
