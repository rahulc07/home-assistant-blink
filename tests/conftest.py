"""Home Assistant fixtures. All accounts and devices are synthetic."""

import time
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.blink_security.const import DOMAIN

pytest_plugins = ("pytest_homeassistant_custom_component",)


@pytest.fixture(autouse=True)
def enable_integration(enable_custom_integrations):
    yield


@pytest.fixture(autouse=True)
def no_command_delays():
    base = "custom_components.blink_security.coordinator."
    with (
        patch(base + "BUSY_DELAYS", (0,) * 4),
        patch(base + "CONFIRM_DELAYS", (0, 0)),
    ):
        yield


@pytest.fixture
def credentials():
    return {
        "hardware_id": "11111111-1111-4111-8111-111111111111",
        "token": "test-access",
        "refresh_token": "test-refresh",
        "expires_in": 3600,
        "expiration_date": time.time() + 3600,
        "region_id": "u001",
        "account_id": 123,
    }


@pytest.fixture
def entry(hass, credentials):
    entry = MockConfigEntry(domain=DOMAIN, data=dict(credentials), unique_id="123")
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
def home():
    return {"networks": [{"id": 1, "name": "Home", "armed": True}]}


@pytest.fixture
def homescreen(home):
    with (
        patch("blinkpy.api.request_homescreen") as request,
        # Recording checks follow each refresh; keep them out of other tests.
        patch("blinkpy.api.request_clips", return_value={"media": []}),
    ):
        request.return_value = AsyncMock(headers={}, status=200)
        request.return_value.json.return_value = home
        yield request
