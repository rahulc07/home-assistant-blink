"""End-to-end HA flow tests with Blink HTTP operations mocked out."""

from unittest.mock import patch

import pytest
from blinkpy.auth import Auth, BlinkTwoFARequiredError, LoginError
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType

from custom_components.blink_security.auth import AndroidAuth
from custom_components.blink_security.const import DOMAIN

LOGIN = {"username": "person@example.org", "password": "example"}


@pytest.fixture
def sign_in(credentials):
    async def login(auth, *args):
        for key, value in credentials.items():
            setattr(auth, key, value)
        return True

    return login


async def start(hass):
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}, data=LOGIN
    )


async def test_pin(hass, sign_in, credentials):
    with patch.object(Auth, "startup", side_effect=BlinkTwoFARequiredError):
        result = await start(hass)
    assert result["step_id"] == "pin"
    flow_id = result["flow_id"]
    with patch.object(AndroidAuth, "complete_2fa_login", return_value=False):
        result = await hass.config_entries.flow.async_configure(
            flow_id, {"pin": "123456"}
        )
    assert result["errors"] == {"base": "invalid_pin"}
    with (
        patch.object(AndroidAuth, "complete_2fa_login", sign_in),
        patch("custom_components.blink_security.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_configure(
            flow_id, {"pin": "654321"}
        )
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == "123"
    assert result["data"] == {**credentials, "oauth_client": "android"}


@pytest.mark.parametrize(
    ("error", "message"),
    [(LoginError, "invalid_auth"), (TimeoutError, "cannot_connect")],
)
async def test_login_error(hass, error, message):
    with patch.object(Auth, "startup", side_effect=error):
        result = await start(hass)
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": message}
    hass.config_entries.flow.async_abort(result["flow_id"])


async def test_duplicate(hass, entry, sign_in):
    with patch.object(Auth, "startup", sign_in):
        result = await start(hass)
    assert result["reason"] == "already_configured"


@pytest.mark.parametrize("wrong_account", [False, True])
async def test_reauth(hass, entry, credentials, sign_in, wrong_account):
    credentials.update(account_id=999 if wrong_account else 123, token="new")
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "user"
    with (
        patch.object(Auth, "startup", sign_in),
        patch("custom_components.blink_security.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], LOGIN
        )
        await hass.async_block_till_done()
    assert result["reason"] == (
        "wrong_account" if wrong_account else "reauth_successful"
    )
    assert entry.data["token"] == ("test-access" if wrong_account else "new")


async def test_reconfigure_moves_old_entry_to_android(hass, entry, sign_in):
    old = entry.data["hardware_id"]
    seen = []

    async def startup(auth):
        seen.append(auth.hardware_id)
        await sign_in(auth)

    result = await entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "user"
    with (
        patch.object(Auth, "startup", startup),
        patch("custom_components.blink_security.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], LOGIN
        )
        await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["oauth_client"] == "android"
    assert seen[0] != old  # Not reused across app types.
    assert "password" not in entry.data
