"""Blink OAuth login, with an isolated cookie jar for each flow."""

from typing import TYPE_CHECKING, Any

import aiohttp

if TYPE_CHECKING:
    import probatio as vol
else:
    try:
        import probatio as vol
    except ImportError:  # Older Home Assistant releases
        import voluptuous as vol
from blinkpy.auth import Auth, BlinkTwoFARequiredError, LoginError, UnauthorizedError
from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .auth import ANDROID, AndroidAuth
from .const import DOMAIN

LOGIN = vol.Schema(
    {
        vol.Required(CONF_USERNAME): selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.EMAIL)
        ),
        vol.Required(CONF_PASSWORD): selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
        ),
    }
)
PIN = vol.Schema({vol.Required("pin"): str})


class BlinkFlow(ConfigFlow, domain=DOMAIN):
    """Use the same login path for first install and expired refresh tokens."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return PushOptions()

    _auth: Auth | None = None

    @callback
    def async_remove(self) -> None:
        if self._auth is not None:
            self._auth.session.detach()
            self._auth = None

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        return await self.async_step_user()

    async def async_step_reconfigure(self, user_input=None) -> ConfigFlowResult:
        """Sign in again, for example to switch an older entry to push alerts."""
        return await self.async_step_user()

    def _existing_entry(self):
        if self.source == "reauth":
            return self._get_reauth_entry()
        if self.source == "reconfigure":
            return self._get_reconfigure_entry()
        return None

    async def async_step_user(self, user_input=None) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            self.async_remove()
            data = dict(user_input)
            entry = self._existing_entry()
            # Keep the device identity, unless the entry belongs to the older
            # iPhone-style sign-in: Blink ties an identity to one app type.
            if entry and entry.data.get("oauth_client") == ANDROID:
                data["hardware_id"] = entry.data["hardware_id"]
            self._auth = AndroidAuth(
                data,
                no_prompt=True,
                session=async_create_clientsession(
                    self.hass,
                    auto_cleanup=False,
                    timeout=aiohttp.ClientTimeout(total=30),
                ),
            )
            try:
                await self._auth.startup()
            except BlinkTwoFARequiredError:
                return await self.async_step_pin()
            except (LoginError, UnauthorizedError):
                errors["base"] = "invalid_auth"
            except (aiohttp.ClientError, TimeoutError, ValueError):
                errors["base"] = "cannot_connect"
            else:
                return await self._finish()
            finally:
                data.pop(CONF_PASSWORD, None)
        return self.async_show_form(step_id="user", data_schema=LOGIN, errors=errors)

    async def async_step_pin(self, user_input=None) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            assert self._auth is not None
            pin = user_input["pin"].strip()
            if len(pin) != 6 or not pin.isascii() or not pin.isdecimal():
                return self.async_show_form(
                    step_id="pin", data_schema=PIN, errors={"base": "invalid_pin"}
                )
            try:
                if await self._auth.complete_2fa_login(pin):
                    return await self._finish()
                errors["base"] = "invalid_pin"
            except (aiohttp.ClientError, TimeoutError, ValueError):
                errors["base"] = "cannot_connect"
        return self.async_show_form(step_id="pin", data_schema=PIN, errors=errors)

    async def _finish(self) -> ConfigFlowResult:
        auth = self._auth
        assert auth is not None
        if not (
            auth.account_id and auth.region_id and auth.token and auth.refresh_token
        ):
            return self.async_abort(reason="incomplete_login")
        await self.async_set_unique_id(str(auth.account_id))
        # blinkpy's login_attributes also contains the login form. Never store it.
        data = {
            key: getattr(auth, key)
            for key in (
                "account_id",
                "region_id",
                "hardware_id",
                "token",
                "refresh_token",
                "expiration_date",
                "expires_in",
            )
        }
        data["oauth_client"] = ANDROID
        if entry := self._existing_entry():
            self._abort_if_unique_id_mismatch(reason="wrong_account")
            data["private"] = entry.data.get("private", [])
            return self.async_update_reload_and_abort(entry, data=data)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title="Blink Security", data=data)


class PushOptions(OptionsFlowWithReload):
    async def async_step_init(self, user_input=None):
        if user_input is not None:
            key = user_input.get("firebase_api_key", "").strip()
            return self.async_create_entry(
                title="", data={"firebase_api_key": key} if key else {}
            )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Optional("firebase_api_key"): selector.TextSelector(
                            selector.TextSelectorConfig(
                                type=selector.TextSelectorType.PASSWORD
                            )
                        )
                    }
                ),
                self.config_entry.options,
            ),
        )
