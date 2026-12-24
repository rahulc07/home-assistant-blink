"""Events from new recordings when push is not configured."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.core import callback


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
    hass.bus.async_listen(
        "blink_security_event", callback(lambda e: events.append(e.data))
    )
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


async def test_disarming_keeps_the_last_events(entry, watch, home):
    """Coming home: recorded while armed, listed after disarming."""
    home["networks"][0]["armed"] = False
    watch.usb.append({"id": 2, "camera_name": "FrontDesk", "created_at": ago(60)})
    assert await watch.poll() == [("1_owls_5", "motion", "usb")]
    # Once that window has passed, a disarmed system is left alone.
    watch.request.reset_mock()
    with patch("custom_components.blink_security.poll.MAX_AGE", -1):
        await watch.poll()
    watch.request.assert_not_called()


@pytest.fixture
def feed(entry, watch):
    feed = entry.runtime_data.activity
    feed.receiver = Mock(is_started=Mock(return_value=True), stop=AsyncMock())
    feed.receiver.tasks = []
    feed.wanted = True
    return feed


def alert(feed, seconds, message, kind="pir", camera=5):
    """An alert Blink sent `seconds` ago, whenever it reaches us."""
    category = "media" if kind == "button_press" else "motion"
    payload = {"category": category, "event_type": kind, "camera": camera}
    sent = datetime.now(UTC).timestamp() - seconds
    feed.receive({**payload, "network": 1}, message, sent)


async def test_silent_push_connection_keeps_polling(watch, feed):
    watch.usb.append({"id": 2, "camera_name": "FrontDesk", "created_at": ago(20)})
    assert await watch.poll() == [("1_owls_5", "motion", "usb")]


async def test_working_push_polls_less_without_duplicates(watch, feed):
    alert(feed, 150, "one")
    alert(feed, 20, "two")
    assert feed.delivering
    for clip, age in ((2, 148), (3, 18)):
        watch.usb.append(
            {"id": clip, "camera_name": "FrontDesk", "created_at": ago(age)}
        )
    watch.request.reset_mock()
    for _ in range(3):
        assert await watch.poll() == []
    watch.request.assert_called_once()
    assert feed.delivering


async def test_missed_alert_restores_frequent_polling(watch, feed):
    alert(feed, 150, "one")
    watch.usb.append({"id": 4, "camera_name": "FrontDesk", "created_at": ago(5)})
    found = [await watch.poll() for _ in range(3)]
    assert found.count([("1_owls_5", "motion", "usb")]) == 1
    assert not feed.delivering


async def test_register_again_after_google_ends_connection(entry, watch, feed):
    dead = feed.receiver
    dead.do_listen = False
    with patch.object(feed, "start") as start:
        await watch.poll()
        start.assert_awaited_once()
        dead.stop.assert_awaited_once()
        feed.receiver = dead
        await watch.poll()  # Not again within the hour.
        start.assert_awaited_once()
        feed.receiver = None  # The new start failed, for example offline.
        await watch.poll()
        start.assert_awaited_once()
        feed.retry_after = 0
        await watch.poll()
        assert start.await_count == 2


async def test_late_alert_does_not_repeat_a_recording(hass, watch, feed):
    watch.usb.append({"id": 2, "camera_name": "FrontDesk", "created_at": ago(100)})
    assert await watch.poll() == [("1_owls_5", "motion", "usb")]
    seen = []
    hass.bus.async_listen("blink_security_event", callback(lambda e: seen.append(e)))
    alert(feed, 98, "late")
    await hass.async_block_till_done()
    assert seen == []


async def test_ring_is_not_hidden_by_usb_motion(hass, watch, feed):
    watch.usb.append({"id": 2, "camera_name": "Door", "created_at": ago(30)})
    assert await watch.poll() == [("1_doorbells_6", "motion", "usb")]
    seen = []
    hass.bus.async_listen(
        "blink_security_event", callback(lambda e: seen.append(e.data["event_type"]))
    )
    alert(feed, 28, "ring", "button_press", 6)
    await hass.async_block_till_done()
    assert seen == ["ring"]


async def test_two_recordings_close_together_are_both_reported(watch):
    for clip, age in ((2, 40), (3, 24)):
        watch.usb.append(
            {"id": clip, "camera_name": "FrontDesk", "created_at": ago(age)}
        )
    assert await watch.poll() == [("1_owls_5", "motion", "usb")] * 2


async def test_busy_hub_does_not_hide_another(entry, watch, home):
    home["sync_modules"].insert(
        0, {"id": 1, "network_id": 1, "local_storage_status": "active"}
    )
    watch.request.side_effect = lambda blink, net, hub: {"id": 4} if hub == 2 else None
    watch.usb.append({"id": 2, "camera_name": "FrontDesk", "created_at": ago(20)})
    assert await watch.poll() == [("1_owls_5", "motion", "usb")]


async def test_register_again_after_silent_connection_failure(watch, feed):
    feed.receiver.do_listen = True
    finished = asyncio.ensure_future(asyncio.sleep(0))
    await finished
    feed.receiver.tasks = [finished]
    with patch.object(feed, "start") as start:
        await watch.poll()
        start.assert_awaited_once()
    feed.receiver = None


@pytest.mark.parametrize(("account", "expected"), [("123", 1), ("999", 0)])
async def test_receipt_only_for_own_account(hass, watch, feed, account, expected):
    """Field names as seen in real alerts from a Mini."""
    alerted = {
        "category": "media",
        "event_type": "pir",
        "camera": "5",
        "network": "1",
        "account_id": account,
        "return_receipt": "true",
        "unique_id": "transaction",
    }
    auth = feed.coordinator.blink.auth
    with patch.object(auth, "query", return_value=Mock(status=200)) as query:
        feed.receive(alerted, "real", datetime.now(UTC).timestamp())
        await hass.async_block_till_done(wait_background_tasks=True)
    assert feed.delivered is bool(expected)
    assert query.await_count == expected
    if expected:
        assert query.call_args.kwargs["url"].endswith("/api/v2/notification")
        assert "transaction" in query.call_args.kwargs["data"]
