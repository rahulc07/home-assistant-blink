"""Events from new recordings when push is not configured."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest


def ago(seconds):
    return (datetime.now(UTC) - timedelta(seconds=seconds)).isoformat()


@pytest.fixture
async def watch(hass, entry, home, homescreen):
    home.update(
        sync_modules=[{"id": 2, "network_id": 1, "local_storage_status": "active"}],
        owls=[{"id": 5, "network_id": 1, "name": "Front Desk"}],
        doorbells=[{"id": 6, "network_id": 1, "name": "Door"}],
    )
    events = []
    hass.bus.async_listen("blink_security_event", lambda e: events.append(e.data))
    manifest = {"manifest_id": "9", "clips": []}
    cloud = {"media": []}
    with (
        patch("blinkpy.api.request_doorbell_config", return_value={}),
        patch("blinkpy.api.request_get_config", return_value={}),
        patch(
            "blinkpy.api.request_local_storage_manifest", return_value={"id": 4}
        ) as request,
        patch("blinkpy.api.get_local_storage_manifest", return_value=manifest),
        patch("blinkpy.api.request_clips", return_value=cloud),
        patch("custom_components.blink_security.poll.time.time") as clock,
    ):
        now = datetime.now(UTC).timestamp()
        clock.return_value = now - 200  # The integration started 200 s ago.
        assert await hass.config_entries.async_setup(entry.entry_id)
        clock.return_value = now

        async def poll():
            events.clear()
            await entry.runtime_data.async_refresh()
            await hass.async_block_till_done(wait_background_tasks=True)
            return [(e["camera_key"], e["event_type"], e["source"]) for e in events]

        yield SimpleNamespace(
            poll=poll, usb=manifest["clips"], cloud=cloud["media"], request=request
        )
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_usb_motion_once(hass, watch):
    watch.usb += [
        {"id": 1, "camera_name": "FrontDesk", "created_at": ago(250)},  # Pre-start
        {"id": 2, "camera_name": "FrontDesk", "created_at": ago(20)},
        {"id": 3, "camera_name": "Unknown", "created_at": ago(20)},
    ]
    assert await watch.poll() == [("1_owls_5", "motion", "usb")]
    state = hass.states.get("event.front_desk_motion")
    assert state.attributes["event_type"] == "motion"
    assert await watch.poll() == []


async def test_cloud_sources(watch):
    row = {"network_id": 1, "created_at": ago(10)}
    watch.cloud += [
        {**row, "id": 1, "device_id": 6, "source": "button_press"},
        {**row, "id": 2, "device_id": 5, "source": "pir"},
        {**row, "id": 3, "device_id": 5, "source": "liveview"},
        {**row, "id": 4, "device_id": 5, "source": "pir", "deleted": True},
    ]
    assert await watch.poll() == [
        ("1_doorbells_6", "ring", "cloud"),
        ("1_owls_5", "motion", "cloud"),
    ]


async def test_no_usb_requests_when_disarmed_or_push_delivering(entry, watch, home):
    watch.request.reset_mock()
    home["networks"][0]["armed"] = False
    await watch.poll()
    watch.request.assert_not_called()
    home["networks"][0]["armed"] = True
    with patch("custom_components.blink_security.push.ActivityFeed.delivering", True):
        await watch.poll()
        watch.request.assert_not_called()
    await watch.poll()
    watch.request.assert_called_once()


async def test_silent_push_connection_keeps_polling(entry, watch):
    feed = entry.runtime_data.activity
    feed.receiver = Mock(is_started=Mock(return_value=True), stop=AsyncMock())
    feed.receiver.tasks = []
    watch.usb.append({"id": 2, "camera_name": "FrontDesk", "created_at": ago(20)})
    assert await watch.poll() == [("1_owls_5", "motion", "usb")]
    # A real alert proves delivery, and its recording is not reported twice.
    with patch("custom_components.blink_security.push.time.time") as clock:
        clock.return_value = datetime.now(UTC).timestamp()
        feed.receive({"event_type": "pir", "camera": 5, "network": 1}, "alert")
    assert feed.delivering
    feed.receiver.is_started.return_value = False  # Connection lost again.
    watch.usb.append({"id": 3, "camera_name": "FrontDesk", "created_at": ago(5)})
    assert await watch.poll() == []
