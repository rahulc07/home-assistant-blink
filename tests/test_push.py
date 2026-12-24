"""Exercise Android push without using real credentials or connecting to Google."""

import json
import time
from unittest.mock import AsyncMock, Mock, patch

import pytest
from firebase_messaging.proto.mcs_pb2 import DataMessageStanza
from homeassistant.data_entry_flow import FlowResultType

from custom_components.blink_security import push


async def test_registration():
    session = Mock()
    responses = [AsyncMock() for _ in range(3)]
    for response in responses:
        response.raise_for_status = Mock()
        response.__aenter__.return_value = response
    session.post.side_effect = responses
    responses[0].json.return_value = {"authToken": {"token": "installation"}}
    responses[1].read.return_value = push.AndroidCheckinResponse(
        stats_ok=True, android_id=42, security_token=7
    ).SerializeToString()
    responses[2].text.return_value = "token=test-registration\n"
    state = await push.register(session, "sample")
    assert state == {
        "android_id": "42",
        "security_token": "7",
        "token": "test-registration",
    }
    install, checkin, register = session.post.call_args_list
    assert install.kwargs["headers"]["x-goog-api-key"] == "sample"
    assert (
        push.AndroidCheckinRequest.FromString(checkin.kwargs["data"]).checkin.type == 1
    )
    assert (
        register.kwargs["data"]["X-Goog-Firebase-Installations-Auth"] == "installation"
    )
    assert register.kwargs["headers"]["Authorization"] == "AidLogin 42:7"


async def test_messages():
    callback = Mock()
    client = push.Receiver(callback, Mock())
    msg = DataMessageStanza(
        category=push.PACKAGE, persistent_id="synthetic", sent=int(time.time() * 1000)
    )
    setattr(msg, "from", push.SENDER)
    msg.app_data.add(key="payload", value='{"event_type":"pir"}')
    msg.app_data.add(key="network", value="1")
    client._handle_data_message(msg)
    assert callback.call_args.args[0]["event_type"] == "pir"
    assert callback.call_args.args[0]["network"] == "1"
    msg.sent = 1
    client._handle_data_message(msg)
    msg.sent = 0
    setattr(msg, "from", "wrong")
    client._handle_data_message(msg)
    callback.assert_called_once()


@pytest.mark.parametrize("reject", [False, True])
async def test_options_registration(hass, entry, homescreen, caplog, reject):
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "oauth_client": "android"}
    )
    homescreen.return_value.headers = {"Client-Id": "11"}
    assert await hass.config_entries.async_setup(entry.entry_id)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    assert flow["type"] == FlowResultType.FORM
    state = {"token": "fake-push"}
    with (
        patch.object(push, "register", return_value=state) as registration,
        patch(
            "blinkpy.auth.Auth.query", return_value=Mock(status=403 if reject else 200)
        ) as update,
        patch.object(push.Receiver, "start") as start,
        patch.object(push.Receiver, "stop") as stop,
    ):
        result = await hass.config_entries.options.async_configure(
            flow["flow_id"], user_input={"firebase_api_key": "sample"}
        )
        assert result["type"] == FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        assert entry.data["push"] == state
        assert update.call_args.kwargs["url"].endswith("/clients/11/update")
        assert (
            json.loads(update.call_args.kwargs["data"])["notification_key"]
            == "fake-push"
        )
        assert start.await_count == int(not reject)
        assert await hass.config_entries.async_reload(entry.entry_id)
        registration.assert_awaited_once()
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert stop.await_count == 2 * int(not reject)
        assert "fake-push" not in caplog.text


async def test_client_id_when_header_holds_hardware_uuid():
    blink = Mock(account_id=123)
    blink.urls.base_url = "https://rest.example"
    blink.auth.client_id = "11111111-1111-4111-8111-111111111111"
    with patch("blinkpy.api.http_get") as get:
        get.return_value = {"account_id": 123, "client_id": 77}
        assert await push.client_id(blink) == "77"
        assert get.call_args.args[1].endswith("/api/v2/users/info")
        for bad in (None, {"account_id": 9, "client_id": 77}, {"account_id": 123}):
            get.return_value = bad
            with pytest.raises(ValueError):
                await push.client_id(blink)


async def test_iphone_style_entry_does_not_register(hass, entry, homescreen, caplog):
    hass.config_entries.async_update_entry(entry, options={"firebase_api_key": "k"})
    with patch.object(push, "register") as register:
        assert await hass.config_entries.async_setup(entry.entry_id)
        register.assert_not_called()
    assert "Reconfigure" in caplog.text
    assert await hass.config_entries.async_unload(entry.entry_id)
