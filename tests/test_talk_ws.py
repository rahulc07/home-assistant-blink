"""Exercise talk through HA's real WebSocket connection, without a camera."""

import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.components.camera.const import DATA_COMPONENT

TALK = {"type": "blink_security/talk", "entity_id": "camera.desk"}
START = bytes.fromhex("170000000300000000")
STOP = bytes.fromhex("170000000400000000")


@pytest.fixture
async def relay(hass, entry, home, homescreen):
    home["owls"] = [
        {"name": "Desk", "serial": "fake-owl", "id": 5, "network_id": 1, "type": "owl"}
    ]
    with patch("blinkpy.api.request_get_config", return_value={}):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        relay = hass.data[DATA_COMPONENT].get_entity("camera.desk")._relay
        writer = Mock(is_closing=Mock(return_value=False), drain=AsyncMock())
        relay.session = SimpleNamespace(target_writer=writer)
        yield relay
        assert await hass.config_entries.async_unload(entry.entry_id)


async def start(client):
    await client.send_json_auto_id(TALK)
    result = await client.receive_json()
    assert result["success"]
    event = await client.receive_json()
    return result["id"], event["event"]["handler"]


async def refused(client, message=TALK):
    await client.send_json_auto_id(message)
    return (await client.receive_json())["error"]["code"]


async def idle(relay):
    async with asyncio.timeout(3):
        while relay.talk:  # noqa: ASYNC110
            await asyncio.sleep(0.01)


async def test_refusals(hass_ws_client, relay, hass_read_only_access_token):
    reader = await hass_ws_client(access_token=hass_read_only_access_token)
    assert await refused(reader) == "unauthorized"
    admin = await hass_ws_client()
    assert await refused(admin, {**TALK, "entity_id": "camera.nope"}) == "not_found"
    relay.session.target_writer.is_closing.return_value = True
    assert await refused(admin) == "busy"
    relay.session = None
    assert await refused(admin) == "busy"
    assert relay.talk is None


@pytest.mark.parametrize("release", ["unsubscribe", "disconnect"])
async def test_release(hass_ws_client, relay, release, caplog):
    caplog.set_level(logging.DEBUG, logger="homeassistant.components.websocket_api")
    writer = relay.session.target_writer
    client, other = await hass_ws_client(), await hass_ws_client()
    subscription, handler = await start(client)
    assert await refused(other) == "busy"
    pcm = b"\x11\x22" * 1024
    for _ in range(3):
        await client.send_bytes(bytes([handler]) + pcm)
    if release == "unsubscribe":
        await client.send_json_auto_id(
            {"type": "unsubscribe_events", "subscription": subscription}
        )
        messages = [await client.receive_json(), await client.receive_json()]
        assert {"ended": True} in [m.get("event") for m in messages]
    else:
        await client.close()
    await idle(relay)
    frames = [call.args[0] for call in writer.write.call_args_list]
    assert frames[0] == START and frames[-1] == STOP and len(frames) > 2
    writer.close.assert_not_called()
    # Microphone audio must not reach the debug log.
    assert "\\x11" not in caplog.text and "ESIRIhEi" not in caplog.text
    # The camera is free again for the next speaker.
    await start(other)


async def test_invalid_audio_ends_talk(hass_ws_client, relay):
    client = await hass_ws_client()
    _, handler = await start(client)
    await client.send_bytes(bytes([handler]) + b"short")
    assert (await client.receive_json())["event"] == {"ended": True}
    assert relay.talk is None
    relay.session.target_writer.write.assert_not_called()


async def test_card_is_served(hass_client, relay):
    response = await (await hass_client()).get("/blink_security/blink-talk.js")
    assert response.status == 200
    assert "customElements.define('blink-talk'" in await response.text()


async def test_cards_load_without_adding_resources(hass, entry, homescreen):
    hass.config.components.add("frontend")
    with patch("homeassistant.components.frontend.add_extra_js_url") as add:
        assert await hass.config_entries.async_setup(entry.entry_id)
    assert [call.args[1] for call in add.call_args_list] == [
        "/blink_security/blink-talk.js",
        "/blink_security/blink-zones.js",
    ]
    assert await hass.config_entries.async_unload(entry.entry_id)
