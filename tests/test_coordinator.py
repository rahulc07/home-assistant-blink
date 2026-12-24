"""Exercise setup, refresh and reauthentication using HA's entry lifecycle."""

from unittest.mock import AsyncMock, patch

import pytest
from blinkpy.auth import UnauthorizedError
from homeassistant.config_entries import ConfigEntryState


async def test_setup(hass, entry, homescreen, home):
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.data == home
    homescreen.assert_awaited_once()
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (UnauthorizedError, ConfigEntryState.SETUP_ERROR),
        (TimeoutError, ConfigEntryState.SETUP_RETRY),
    ],
)
async def test_setup_error(hass, entry, homescreen, error, expected):
    homescreen.side_effect = error
    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is expected
    assert bool(hass.config_entries.flow.async_progress()) == (
        error is UnauthorizedError
    )


async def test_token_rotation(hass, entry, homescreen):
    assert await hass.config_entries.async_setup(entry.entry_id)
    auth = entry.runtime_data.blink.auth
    auth.expiration_date = 0
    response = {"access_token": "next", "refresh_token": "rotated", "expires_in": 3600}
    with (
        patch("blinkpy.api.oauth_refresh_token", return_value=response) as refresh,
        patch.object(
            auth.session,
            "get",
            new_callable=AsyncMock,
            return_value=homescreen.return_value,
        ),
    ):
        await auth.query(url="https://example.org", headers=auth.header)
        await auth.query(url="https://example.org", headers=auth.header)
    refresh.assert_awaited_once()
    assert entry.data["token"] == "next"
    assert entry.data["refresh_token"] == "rotated"
    assert "password" not in entry.data
    assert await hass.config_entries.async_unload(entry.entry_id)
