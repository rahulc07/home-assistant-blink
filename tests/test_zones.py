"""Zone reads and writes against a synthetic v2 grid."""

import json
from copy import deepcopy
from unittest.mock import patch

import pytest

GET = {"type": "blink_security/zones", "entity_id": "camera.desk"}


@pytest.fixture
async def zones(hass, entry, home, homescreen):
    home["owls"] = [{"name": "Desk", "id": 5, "network_id": 1, "status": "online"}]
    stored = {
        "basic_zone_columns": 2,
        "basic_zone_rows": 1,
        "sub_zone_columns": 2,
        "sub_zone_rows": 2,
        "zone_mask": [1] * 8,
        "privacy_zones": [{"x": 1, "y": 2, "w": 3, "h": 4}],
    }

    async def post(blink, url, data):
        assert url.endswith("/api/v2/accounts/123/networks/1/owls/5/zones")
        stored.update(json.loads(data))
        return deepcopy(stored)

    with (
        patch("blinkpy.api.request_get_config", return_value={}),
        patch("blinkpy.api.http_get", side_effect=lambda *a: deepcopy(stored)),
        patch("blinkpy.api.http_post", side_effect=post) as write,
        patch("custom_components.blink_security.zones.asyncio.sleep"),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        yield stored, write
        assert await hass.config_entries.async_unload(entry.entry_id)


async def ask(client, **fields):
    await client.send_json_auto_id({**GET, **fields})
    return await client.receive_json()


async def test_read_and_save(hass_ws_client, zones):
    stored, write = zones
    client = await hass_ws_client()
    result = (await ask(client))["result"]
    assert result == {"columns": 4, "rows": 2, "mask": [1] * 8}
    write.assert_not_called()
    mask = [1, 0, 0, 0, 1, 1, 1, 1]
    assert (await ask(client, mask=mask))["result"]["mask"] == mask
    write.assert_awaited_once()
    assert stored["privacy_zones"] == [{"x": 1, "y": 2, "w": 3, "h": 4}]


async def test_refuse_bad_masks_and_layouts(hass_ws_client, zones):
    stored, write = zones
    client = await hass_ws_client()
    for mask in ([0] * 8, [1] * 7, [2] * 8):
        assert not (await ask(client, mask=mask))["success"]
    stored["zone_mask"] = [7] * 8
    assert not (await ask(client))["success"]
    write.assert_not_called()


async def test_unconfirmed_save_is_an_error(hass_ws_client, zones):
    _, write = zones
    write.side_effect = None
    write.return_value = {"message": "ok"}
    reply = await ask(await hass_ws_client(), mask=[1, 0, 0, 0, 1, 1, 1, 1])
    assert "did not confirm" in reply["error"]["message"]


async def test_admin_only_and_card(
    hass_ws_client, hass_client, zones, hass_read_only_access_token
):
    client = await hass_ws_client(access_token=hass_read_only_access_token)
    assert (await ask(client))["error"]["code"] == "unauthorized"
    card = await (await hass_client()).get("/blink_security/blink-zones.js")
    assert card.status == 200
