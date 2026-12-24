"""HA entity and service behavior for a synthetic Sync Module 2 network."""

from copy import deepcopy
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components.camera import async_get_image, async_get_stream_source
from homeassistant.exceptions import HomeAssistantError


@pytest.fixture
async def setup(hass, entry, homescreen, home):
    home.update(
        sync_modules=[
            {
                "id": 3,
                "network_id": 1,
                "name": "Hub",
                "status": "online",
                "wifi_strength": 4,
                "local_storage_status": "active",
            }
        ],
        doorbells=[
            {
                "name": "Porch",
                "serial": "fake-lotus",
                "id": 5,
                "type": "lotus",
                "network_id": 1,
                "enabled": True,
                "thumbnail": "12345",
                "battery": "ok",
                "signals": {"wifi": 4, "lfr": 2},
            }
        ],
        owls=[
            {
                "name": "Desk",
                "serial": "fake-owl",
                "id": 5,
                "type": "owl",
                "network_id": 1,
                "enabled": False,
                "thumbnail": "/thumb/example",
            }
        ],
    )
    homescreen.return_value.json.side_effect = lambda: deepcopy(home)
    with (
        patch(
            "blinkpy.api.request_doorbell_config",
            return_value={"temp": 68, "wifi_rssi": -65},
        ),
        patch("blinkpy.api.request_get_config", return_value={"wifi_rssi": -60}),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        yield entry.runtime_data
        assert await hass.config_entries.async_unload(entry.entry_id)


async def call(hass, entity_id, service):
    await hass.services.async_call(
        entity_id.split(".")[0], service, {"entity_id": entity_id}, blocking=True
    )
    await hass.async_block_till_done()


async def test_entities(hass, setup, home):
    assert hass.states.get("camera.porch").state == "idle"
    assert hass.states.get("camera.desk").state == "idle"
    assert hass.states.get("switch.porch_motion_detection").state == "on"
    assert hass.states.get("switch.desk_motion_detection").state == "off"
    assert hass.states.get("sensor.porch_battery_status").state == "ok"
    assert hass.states.get("sensor.porch_wi_fi_rssi").state == "-65"
    assert hass.states.get("sensor.porch_temperature") is not None
    assert hass.states.get("sensor.hub_local_storage").state == "active"
    assert hass.states.get("sensor.hub_status").state == "online"
    home["owls"].clear()
    await setup.async_refresh()
    assert hass.states.get("camera.desk").state == "unavailable"
    assert hass.states.get("camera.porch").state == "idle"


async def test_alarm(hass, setup, home):
    alarm = "alarm_control_panel.home"
    assert hass.states.get(alarm).state == "armed_away"
    for armed, service, action in [
        (False, "alarm_disarm", "disarm"),
        (True, "alarm_arm_away", "arm"),
    ]:
        home["networks"][0]["armed"] = armed
        with patch(
            "blinkpy.api.request_system_" + action, return_value={"id": 5}
        ) as command:
            await call(hass, alarm, service)
        command.assert_awaited_once_with(setup.blink, 1)
        assert hass.states.get(alarm).state == ("armed_away" if armed else "disarmed")
    with (
        patch("blinkpy.api.request_system_disarm", return_value={"id": 5}),
        pytest.raises(HomeAssistantError, match="did not confirm"),
    ):
        await call(hass, alarm, "alarm_disarm")


async def test_motion(hass, setup, home):
    with patch(
        "blinkpy.api.request_motion_detection_enable", return_value={"id": 6}
    ) as command:
        home["owls"][0]["enabled"] = True
        await call(hass, "switch.desk_motion_detection", "turn_on")
    command.assert_awaited_once_with(setup.blink, 1, 5, camera_type="mini")
    with patch(
        "blinkpy.api.request_motion_detection_disable", return_value={"id": 7}
    ) as command:
        home["doorbells"][0]["enabled"] = False
        await call(hass, "camera.porch", "disable_motion_detection")
    command.assert_awaited_once_with(setup.blink, 1, 5, camera_type="doorbell")
    assert hass.states.get("switch.porch_motion_detection").state == "off"
    with pytest.raises(HomeAssistantError, match="motion detection"):
        await call(hass, "button.porch_refresh_snapshot", "press")


async def test_thumbnails(hass, setup, home):
    image = AsyncMock(status=200)
    image.read.return_value = b"\xff\xd8test"
    with (
        patch("blinkpy.api.http_get", return_value=image) as get,
        patch("blinkpy.api.request_new_image", return_value={"id": 1}) as capture,
    ):
        for _ in range(2):
            assert (
                await async_get_image(hass, "camera.porch")
            ).content == image.read.return_value
        capture.assert_not_called()
        assert get.await_count == 1
        assert get.call_args.args[1].endswith(
            "/lotus/5/thumbnail/thumbnail.jpg?ts=12345&ext="
        )
        home["doorbells"][0]["thumbnail"] = "12346"
        await call(hass, "button.porch_refresh_snapshot", "press")
        capture.assert_awaited_once_with(setup.blink, 1, 5, camera_type="doorbell")
        await async_get_image(hass, "camera.porch")
        assert get.await_count == 2
        await async_get_image(hass, "camera.desk")
        assert get.call_args.args[1].endswith("/thumb/example.jpg")
        home["owls"][0]["thumbnail"] = "https://example.org/private"
        await setup.async_refresh()
        with pytest.raises(HomeAssistantError):
            await async_get_image(hass, "camera.desk")
        assert get.await_count == 3


async def test_stream_discovery(hass, setup, socket_enabled):
    with patch("blinkpy.api.http_post") as post:
        urls = [
            await async_get_stream_source(hass, f"camera.{name}")
            for name in ("porch", "desk")
        ]
        assert all(url and url.startswith("http://127.0.0.1:") for url in urls)
        assert urls[0] != urls[1]
        assert urls[0] == await async_get_stream_source(hass, "camera.porch")
        post.assert_not_called()


async def test_activity_routing(hass, setup, entry):
    events = []
    hass.bus.async_listen("blink_security_event", events.append)
    receive = setup.activity.receive
    ring = {
        "category": "media",
        "event_type": "button_press",
        "network": "1",
        "camera": "5",
        "title": "private",
    }
    receive(ring, "one")
    receive(ring, "one")
    receive(dict(ring, network="99"), "other")
    receive(dict(ring, account="99"), "unknown")
    receive(dict(ring, event_type="pir"), "ambiguous")
    receive(dict(ring, event_type="pir", camera_name="Desk"), "two")
    receive(
        {
            "category": "motion",
            "event_type": "cam2sm_motion",
            "target_id": "5",
            "camera_name": "Porch",
        },
        "three",
    )
    await hass.async_block_till_done()
    assert [e.data for e in events] == [
        {
            "config_entry_id": entry.entry_id,
            "event_type": kind,
            "camera_key": f"1_{group}_5",
            "source": "push",
        }
        for group, kind in [
            ("doorbells", "ring"),
            ("owls", "motion"),
            ("doorbells", "motion"),
        ]
    ]
    for entity, kind in [
        ("porch_doorbell", "ring"),
        ("desk_motion", "motion"),
        ("porch_motion", "motion"),
    ]:
        state = hass.states.get(f"event.{entity}")
        assert state.attributes["event_type"] == kind
        assert "private" not in str(state.attributes)
    assert hass.states.get("event.desk_doorbell") is None


async def test_offline_camera_recovers(hass, setup, home):
    assert hass.states.get("binary_sensor.porch_connectivity").state == "unknown"
    home["doorbells"][0]["status"] = "offline"
    home["owls"][0]["status"] = "online"
    await setup.async_refresh()
    assert hass.states.get("binary_sensor.porch_connectivity").state == "off"
    assert hass.states.get("binary_sensor.desk_connectivity").state == "on"
    assert hass.states.get("camera.porch").state == "unavailable"
    assert hass.states.get("switch.porch_motion_detection").state == "unavailable"
    assert hass.states.get("sensor.porch_battery_status").state == "ok"
    assert hass.states.get("camera.desk").state == "idle"
    home["doorbells"][0]["status"] = "online"
    await setup.async_refresh()
    assert hass.states.get("camera.porch").state == "idle"
    assert hass.states.get("binary_sensor.porch_connectivity").state == "on"
