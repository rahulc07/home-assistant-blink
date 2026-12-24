"""Verify single-field writes, stale reads and unsupported camera settings."""

import json
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError


@pytest.fixture
async def camera(hass, entry, home, homescreen):
    home.update(
        doorbells=[dict(id=4, network_id=1, name="Door")],
        owls=[dict(id=5, network_id=1, name="Desk")],
    )
    door = {
        "motion_sensitivity": 4,
        "night_vision_control": "unknown",
        "illuminator_enable_v2": "auto",
    }
    desk = {"night_vision_control": "unknown", "record_audio_enable": False}
    with (
        patch("blinkpy.api.request_doorbell_config", return_value=door),
        patch("blinkpy.api.request_get_config", return_value=desk),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        yield door, desk
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_camera_settings(hass, camera):
    door, desk = camera
    assert hass.states.get("select.desk_night_vision") is None
    assert hass.states.get("number.desk_motion_sensitivity") is None
    for entity, service, values, field, new in [
        (
            "number.door_motion_sensitivity",
            "set_value",
            {"value": 7},
            "motion_sensitivity",
            7,
        ),
        (
            "select.door_night_vision",
            "select_option",
            {"option": "on"},
            "illuminator_enable_v2",
            "on",
        ),
        ("switch.desk_record_audio", "turn_on", {}, "record_audio_enable", True),
    ]:

        async def write(blink, url, *, json, data, field=field, new=new):
            assert not json
            if "/doorbells/4/config" in url:
                door.update({field: new})
            else:
                assert "/owls/5/config" in url
                desk.update({field: new})
            return AsyncMock(status=204)

        with patch("blinkpy.api.http_post", side_effect=write) as post:
            await hass.services.async_call(
                entity.split(".")[0],
                service,
                {"entity_id": entity, **values},
                blocking=True,
            )
            assert json.loads(post.call_args.kwargs["data"]) == {field: new}
            assert hass.states.get(entity).state == ("on" if new is True else str(new))


async def test_not_confirmed(hass, camera):
    with (
        patch("blinkpy.api.http_post", return_value=AsyncMock(status=204)),
        pytest.raises(HomeAssistantError, match="did not confirm"),
    ):
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": "select.door_night_vision", "option": "off"},
            blocking=True,
        )
    assert hass.states.get("select.door_night_vision").state == "auto"


async def test_failed_read_keeps_settings_and_is_retried(hass, camera, entry):
    door, _ = camera
    coordinator = entry.runtime_data
    for device, (_, details) in list(coordinator._details.items()):
        coordinator._details[device] = (None, details)
    with patch("blinkpy.api.request_doorbell_config", return_value=None):
        await coordinator.async_refresh()
    assert hass.states.get("number.door_motion_sensitivity").state == "4"
    door["motion_sensitivity"] = 8
    await coordinator.async_refresh()
    assert hass.states.get("number.door_motion_sensitivity").state == "8"


async def test_night_vision_uses_the_field_blink_acts_on(hass, camera, entry):
    _, desk = camera
    desk.update(illuminator_enable="auto", illuminator_enable_v2="auto")
    coordinator = entry.runtime_data
    for device, (_, details) in list(coordinator._details.items()):
        coordinator._details[device] = (None, details)
    await coordinator.async_refresh()
    await hass.async_block_till_done()  # The setting appears once reported.

    async def write(blink, url, *, json, data):
        desk["illuminator_enable_v2"] = "off"
        return AsyncMock(status=204)

    with patch("blinkpy.api.http_post", side_effect=write) as post:
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": "select.desk_night_vision", "option": "off"},
            blocking=True,
        )
    assert json.loads(post.call_args.kwargs["data"]) == {"illuminator_enable": "off"}
    assert hass.states.get("select.desk_night_vision").state == "off"
