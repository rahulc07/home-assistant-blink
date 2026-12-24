"""Browser and protected playback against the actual HA HTTP stack."""

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components import media_source
from homeassistant.setup import async_setup_component

ROOT = "media-source://blink_security"
VIDEO = b"\x00\x00\x00\x14ftypisom" + bytes(8)


@pytest.fixture
async def browser(hass, entry, home, homescreen):
    home["sync_modules"] = [
        dict(id=2, name="Hub", network_id=1, local_storage_enabled=True)
    ]
    assert await async_setup_component(hass, "media_source", {})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    yield await media_source.async_browse_media(hass, ROOT)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_cloud_browser(hass, browser, entry):
    cloud, usb = browser.children
    assert usb.title == "USB · Hub"
    row = {
        "camera_name": "Porch",
        "created_at": "2026-08-02T02:04:05Z",
        "media": "/media/video.mp4?private=1",
    }
    pages = [
        {
            "media": [
                dict(row, deleted=True),
                dict(row, media="https://invalid.example/"),
            ],
            "pagination_key": "next",
        },
        {
            "media": [
                row,
                dict(row, created_at="2026-08-04T12:00:00Z", camera_name="Desk"),
            ]
        },
    ]
    with patch("blinkpy.api.request_clips", side_effect=pages) as fetch:
        folder = await media_source.async_browse_media(hass, cloud.media_content_id)
        assert folder.children
        latest, desk, porch = folder.children
        assert "Desk" in desk.title and "Porch" in porch.title
        assert "private" not in desk.media_content_id
        result = await media_source.async_resolve_media(
            hass, latest.media_content_id, None
        )
        assert (
            result.url
            == (
                await media_source.async_resolve_media(
                    hass, desk.media_content_id, None
                )
            ).url
        )
        assert "private" not in result.url
        assert fetch.await_count == 2
        with pytest.raises(media_source.Unresolvable):
            await media_source.async_resolve_media(
                hass, cloud.media_content_id + "/unknown", None
            )


async def test_usb_playback(hass, browser, entry, hass_client):
    usb = browser.children[1]
    row = {"id": 9, "camera_name": "Desk", "created_at": "2026-08-02T02:04:05Z"}
    manifest = {"manifest_id": "123", "clips": [row]}

    async def chunks(size):
        yield VIDEO

    response = AsyncMock(status=200, content_length=len(VIDEO))
    response.content.iter_chunked = chunks
    with (
        patch("blinkpy.api.request_local_storage_manifest", return_value={"id": 4}),
        patch("blinkpy.api.get_local_storage_manifest", return_value=manifest),
        patch(
            "blinkpy.api.request_local_storage_clip", return_value={"id": 5}
        ) as prepare,
        patch("blinkpy.api.http_get", return_value=response) as get,
    ):
        folder = await media_source.async_browse_media(hass, usb.media_content_id)
        assert folder.children
        video = await media_source.async_resolve_media(
            hass, folder.children[1].media_content_id, None
        )
        prepare.assert_not_awaited()
        client = await hass_client()
        assert (
            await client.get(video.url, headers={"Authorization": "Bearer invalid"})
        ).status == 401
        assert (await client.get(video.url.replace(".mp4", "x.mp4"))).status == 404
        prepare.assert_not_awaited()
        play = await client.get(video.url)
        assert play.status == 200
        assert await play.read() == VIDEO
        partial = await client.get(video.url, headers={"Range": "bytes=4-7"})
        assert partial.status == 206 and await partial.read() == b"ftyp"
        assert (
            await client.get(video.url, headers={"Range": "bytes=100-"})
        ).status == 416
        prepare.assert_awaited_once_with(entry.runtime_data.blink, 1, 2, "123", "9")
        get.assert_awaited_once()
        assert get.call_args.args[1].endswith(
            "/local_storage/manifest/123/clip/request/9"
        )
