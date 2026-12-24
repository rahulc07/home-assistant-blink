"""Account-wide Blink updates, without polling media or waking cameras."""

import asyncio
import logging
from datetime import timedelta

import aiohttp
from blinkpy import api
from blinkpy.auth import Auth, UnauthorizedError
from blinkpy.blinkpy import Blink, BlinkSetupError
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .clips import Library
from .const import DOMAIN, POLL_SECONDS
from .devices import devices
from .push import ActivityFeed

_LOGGER = logging.getLogger(__name__)


class SessionAuth(Auth):
    """Use blinkpy's OAuth v2 refresh, never a fallback password login."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._lock = asyncio.Lock()

    async def refresh_tokens(self, refresh=False):
        # Auth.query calls this before every request near expiry. A poll and
        # a button press must not rotate the same refresh token concurrently.
        async with self._lock:
            if not self.need_refresh():
                return True
            tokens = await api.oauth_refresh_token(
                self, self.refresh_token, self.hardware_id
            )
            if not tokens or not tokens.get("access_token"):
                raise UnauthorizedError
            self.login_response = {"refresh_token": self.refresh_token, **tokens}
            self.extract_login_info()
            return True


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
        self._details = {}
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

    async def command(self, request, *args, **kwargs):
        """Serialize commands, then re-read Blink rather than assuming success."""
        if self._command_lock.locked():
            raise HomeAssistantError(
                "Another Blink command is in progress. Try again shortly."
            )
        async with self._command_lock:
            try:
                async with asyncio.timeout(45):
                    result = await request(self.blink, *args, **kwargs)
                if not isinstance(result, dict) or result.get("error"):
                    raise HomeAssistantError("Blink did not accept the command.")
            except UnauthorizedError as err:
                assert self.config_entry is not None
                self.config_entry.async_start_reauth(self.hass)
                raise HomeAssistantError("Sign in to Blink again.") from err
            except (aiohttp.ClientError, TimeoutError, ValueError) as err:
                raise HomeAssistantError(
                    "Blink command failed. Check the Blink app."
                ) from err
            await self.async_refresh()
            if not self.last_update_success:
                raise HomeAssistantError(
                    "Could not confirm command. Check the Blink app."
                )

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
