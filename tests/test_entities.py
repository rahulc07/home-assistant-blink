"""HA entity and service behavior for a synthetic Sync Module 2 network."""

import asyncio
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
    home["cameras"] = [
        {
            "name": "Yard",
            "serial": "fake-catalina",
            "id": 8,
            "type": "catalina",
            "network_id": 1,
            "enabled": True,
            "status": "done",
            "thumbnail": "777",
            "battery": "ok",
        }
    ]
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
    receive(dict(ring, account_id="99"), "unknown")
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


async def test_older_camera_basics(hass, setup):
    assert hass.states.get("camera.yard").state == "idle"
    assert hass.states.get("switch.yard_motion_detection").state == "on"
    assert hass.states.get("event.yard_motion") is not None
    assert hass.states.get("binary_sensor.yard_connectivity").state == "on"
    assert await async_get_stream_source(hass, "camera.yard") is None


async def test_one_action_on_several_entities(hass, setup, home):
    """Home Assistant runs these together; none may be refused."""
    targets = ["switch.porch_motion_detection", "switch.yard_motion_detection"]
    done = []

    async def disable(blink, network, device, camera_type):
        done.append(device)
        group = "doorbells" if device == 5 else "cameras"
        home[group][0]["enabled"] = False
        return {"id": 1}

    with patch("blinkpy.api.request_motion_detection_disable", side_effect=disable):
        await hass.services.async_call(
            "switch", "turn_off", {"entity_id": targets}, blocking=True
        )
    assert sorted(done) == [5, 8]
    assert {hass.states.get(t).state for t in targets} == {"off"}


async def test_camera_added_later_appears_without_reload(hass, setup, home):
    home["owls"].append({"name": "Den", "id": 9, "type": "owl", "network_id": 1})
    await setup.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("camera.den") is not None
    assert hass.states.get("switch.den_motion_detection") is not None


async def test_privacy_mode(hass, entry, setup, socket_enabled):
    switch = "switch.desk_privacy_mode_home_assistant_only"
    assert hass.states.get(switch).state == "off"
    relay = hass.data["camera"].get_entity("camera.desk")._relay
    image = AsyncMock(status=200)
    image.read.return_value = b"\xff\xd8test"
    with (
        patch("blinkpy.api.http_get", return_value=image) as get,
        patch("blinkpy.api.request_new_image") as capture,
        patch.object(relay, "drop") as drop,
    ):
        await call(hass, switch, "turn_on")
        drop.assert_called()
        with pytest.raises(HomeAssistantError):
            await async_get_image(hass, "camera.desk")
        with pytest.raises(HomeAssistantError, match="privacy"):
            await call(hass, "button.desk_refresh_snapshot", "press")
        get.assert_not_called()
        capture.assert_not_called()
    with pytest.raises(HomeAssistantError, match="off"):
        await async_get_stream_source(hass, "camera.desk")
    assert await hass.data["camera"].get_entity("camera.desk").stream_source() is None
    assert await async_get_stream_source(hass, "camera.porch")
    assert entry.data["private"] == ["1_owls_5"]  # Survives a restart.
    await call(hass, switch, "turn_off")
    assert await async_get_stream_source(hass, "camera.desk")
    assert entry.data["private"] == []


BUSY = {"message": "System is busy, please wait", "code": 307}


async def test_change_during_live_view(hass, setup, home):
    """Blink refuses changes while streaming: pause ours, change, resume."""
    camera = hass.data["camera"].get_entity("camera.desk")
    streaming, opened = True, []

    def drop():
        nonlocal streaming
        streaming = False
        # A player that reconnects at once must wait for the change.
        opened.append(hass.async_create_task(camera._open_session()))

    async def enable(blink, network, device, camera_type):
        await asyncio.sleep(0)
        if streaming:
            return BUSY
        assert not opened[0].done()
        home["owls"][0]["enabled"] = True
        return {"state": "done"}

    with (
        patch.object(camera._relay, "drop", side_effect=drop),
        patch("blinkpy.api.request_motion_detection_enable", side_effect=enable),
        patch("custom_components.blink_security.camera.open_session") as session,
    ):
        await call(hass, "switch.desk_motion_detection", "turn_on")
        assert hass.states.get("switch.desk_motion_detection").state == "on"
        assert len(opened) == 1
        await opened[0]
        session.assert_awaited_once()


async def test_busy_elsewhere_is_explained(hass, setup):
    with (
        patch("blinkpy.api.request_motion_detection_enable", return_value=BUSY) as send,
        pytest.raises(HomeAssistantError, match="nothing was changed"),
    ):
        await call(hass, "switch.desk_motion_detection", "turn_on")
    assert send.await_count == 4
    await asyncio.wait_for(setup.wait_until_free(), 1)


async def test_slow_confirmation(hass, setup, home, homescreen):
    reads = 0

    def read():
        nonlocal reads
        reads += 1
        home["owls"][0]["enabled"] = reads > 1
        return deepcopy(home)

    homescreen.return_value.json.side_effect = read
    with patch(
        "blinkpy.api.request_motion_detection_enable", return_value={"state": "done"}
    ):
        await call(hass, "switch.desk_motion_detection", "turn_on")
    assert hass.states.get("switch.desk_motion_detection").state == "on"
