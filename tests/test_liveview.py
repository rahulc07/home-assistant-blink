"""Simulate Blink's REST and IMMI relay; the local HA-facing HTTP hop is real."""

import asyncio
import io
import json
import ssl
import struct
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import aiohttp
import av
import pytest
from av.container import InputContainer

from custom_components.blink_security.devices import Device
from custom_components.blink_security.liveview import LiveViewError, media, open_session
from custom_components.blink_security.relay import CameraRelay

BLINK = SimpleNamespace(
    urls=SimpleNamespace(base_url="https://rest.example"), account_id=1
)
SESSION = {
    "server": "immis://relay.example:443/conn__test?client_id=12",
    "command_id": 42,
    "liveview_token": "test-only-token",
    "polling_interval": 15,
}


def packet(kind, payload):
    return struct.pack(">BII", kind, 1, len(payload)) + payload


@pytest.fixture
async def upstream():
    reader = asyncio.StreamReader()
    writer = Mock(is_closing=Mock(return_value=False), drain=AsyncMock())
    with (
        patch("blinkpy.api.http_post", return_value=SESSION.copy()) as post,
        patch(
            "blinkpy.api.request_command_status", return_value={"status_code": 908}
        ) as poll,
        patch("blinkpy.api.request_command_done") as done,
        patch(
            "custom_components.blink_security.liveview.asyncio.open_connection",
            return_value=(reader, writer),
        ) as tls,
    ):
        yield SimpleNamespace(
            reader=reader, writer=writer, post=post, poll=poll, done=done, tls=tls
        )


@pytest.mark.parametrize("group", ["doorbells", "owls"])
async def test_handshake_and_shutdown(hass, upstream, group, caplog):
    caplog.set_level("DEBUG", logger="blinkpy.livestream")
    stream = await open_session(BLINK, Device(group, 7, 2), "test-serial")
    assert (
        upstream.post.call_args.args[1]
        == f"https://rest.example/api/v2/accounts/1/networks/7/{group}/2/liveview"
    )
    assert json.loads(upstream.post.call_args.kwargs["data"])["intent"] == "liveview"
    ts = b"G" + bytes(187)
    upstream.reader.feed_data(
        packet(1, b"control") + packet(0, b"not TS") + packet(0, ts)
    )
    chunks = media(stream)
    assert await anext(chunks) == ts
    await asyncio.sleep(0)
    kwargs = upstream.tls.call_args.kwargs
    assert kwargs["server_hostname"] == "relay.example"
    assert (
        kwargs["ssl"].check_hostname and kwargs["ssl"].verify_mode == ssl.CERT_REQUIRED
    )
    writes = upstream.writer.write.call_args_list
    header = writes[0].args[0]
    assert len(header) == 122 and header[8:24].rstrip(b"\0") == b"test-serial"
    assert header[24:30] == b"\0\0\0\x0c\x01\x08"
    assert header[34:98].rstrip(b"\0") == b"test-only-token"
    assert [call.args[0][0] for call in writes[1:]] == [10, 18]
    upstream.poll.assert_awaited_once_with(BLINK, 7, 42)
    await chunks.aclose()
    await stream.aclose()
    upstream.done.assert_awaited_once_with(BLINK, 7, 42)
    assert upstream.writer.close.called
    assert "test-only-token" not in caplog.text and "test-serial" not in caplog.text


@pytest.mark.parametrize(
    "fault", ["oversize", "certificate", "endpoint", "missing_token"]
)
async def test_reject_bad_media(hass, upstream, fault):
    if fault == "certificate":
        upstream.tls.side_effect = ssl.SSLCertVerificationError()
    elif fault == "endpoint":
        upstream.post.return_value["server"] = "http://example:443/"
    elif fault == "missing_token":
        upstream.post.return_value.pop("liveview_token")
    else:
        upstream.reader.feed_data(struct.pack(">BII", 0, 0, 2**32 - 1))
    stream = await open_session(BLINK, Device("owls", 7, 2), "test")
    with pytest.raises((LiveViewError, ssl.SSLCertVerificationError)):
        await anext(media(stream))
    upstream.done.assert_awaited_once_with(BLINK, 7, 42)
    if fault != "oversize":
        upstream.writer.write.assert_not_called()


@pytest.fixture
async def relay(hass, upstream, socket_enabled):
    async def start():
        return await open_session(BLINK, Device("doorbells", 7, 2), "test")

    instance = CameraRelay(hass, start)
    try:
        yield instance
    finally:
        await instance.close()


async def test_fanout_and_idle_stop(upstream, relay):
    url = await relay.source()
    assert url
    async with aiohttp.ClientSession() as client, asyncio.timeout(5):
        async with client.get(url.replace("stream.ts", "unknown")) as bad:
            assert bad.status == 404
        upstream.post.assert_not_called()
        joined = asyncio.Event()
        stopped = asyncio.Event()
        upstream.done.side_effect = lambda *args: stopped.set()

        class Subscribers(set):
            def add(self, item):
                super().add(item)
                if len(self) == 2:
                    joined.set()

        relay._queues = Subscribers()
        ts = b"G" + bytes(187)
        upstream.reader.feed_data(packet(0, ts))
        with patch("custom_components.blink_security.relay._IDLE_SECONDS", 0.01):
            async with client.get(url) as first:
                assert first.content_type == "video/mp2t"
                assert await first.content.readexactly(188) == ts
                second = asyncio.ensure_future(client.get(url))
                await joined.wait()
                upstream.reader.feed_data(packet(0, ts))
                async with await second as other:
                    assert await other.content.readexactly(188) == ts
                    assert await first.content.readexactly(188) == ts
                upstream.post.assert_awaited_once()
            await stopped.wait()
        upstream.done.assert_awaited_once()
        await relay.close()
        assert await relay.source() is None


async def test_busy_cooldown(upstream, relay):
    url = await relay.source()
    assert url
    upstream.post.return_value = {}
    async with aiohttp.ClientSession() as client, asyncio.timeout(5):
        for status in (502, 503):
            async with client.get(url) as response:
                assert response.status == status
    upstream.post.assert_awaited_once()


def make_ts():
    """Synthetic black frames; no camera captures, microphone or files."""
    output = io.BytesIO()
    with av.open(output, mode="w", format="mpegts") as container:
        stream = container.add_stream("libx264", rate=10)
        stream.width, stream.height = 64, 48
        for _ in range(100):
            frame = av.VideoFrame(64, 48, "yuv420p")
            for plane, color in zip(frame.planes, (16, 128, 128), strict=True):
                plane.update(bytes([color]) * plane.buffer_size)
            container.mux(stream.encode(frame))
        container.mux(stream.encode())
    return output.getvalue()


def decode(url: str):
    with av.open(url, mode="r", timeout=4) as video:
        assert isinstance(video, InputContainer)
        frames = video.decode(video=0)
        return [
            (frame.width, frame.height) for frame in (next(frames) for _ in range(20))
        ]


async def test_pyav_reads_loopback(hass, upstream, relay):
    url = await relay.source()
    upstream.reader.feed_data(packet(0, await hass.async_add_executor_job(make_ts)))
    # A live viewer should start decoding before the relay reaches EOF.
    assert await hass.async_add_executor_job(decode, url) == [(64, 48)] * 20
    await relay.close()
    upstream.done.assert_awaited_once()


@pytest.mark.parametrize("valid", [True, False])
async def test_numeric_relay_pin_before_auth(hass, upstream, valid):
    from pathlib import Path

    cert = (
        Path(__file__).parents[1] / "custom_components/blink_security/blink-immis.pem"
    )
    der = ssl.PEM_cert_to_DER_cert(cert.read_text())
    upstream.post.return_value["server"] = SESSION["server"].replace(
        "relay.example", "192.0.2.1"
    )
    upstream.writer.get_extra_info.return_value.getpeercert.return_value = (
        der if valid else b"wrong"
    )
    stream = await open_session(BLINK, Device("owls", 7, 2), "test-serial")
    ts = b"G" + bytes(187)
    upstream.reader.feed_data(packet(0, ts))
    chunks = media(stream)
    if valid:
        assert await anext(chunks) == ts
        await chunks.aclose()
    else:
        with pytest.raises(LiveViewError, match="certificate"):
            await anext(chunks)
        upstream.writer.write.assert_not_called()
    kwargs = upstream.tls.call_args.kwargs
    assert kwargs["server_hostname"] == "*.immedia-semi.com"
    assert kwargs["ssl"].verify_mode == ssl.CERT_REQUIRED
    assert kwargs["ssl"].check_hostname
    assert kwargs["ssl"].get_ca_certs(binary_form=True) == [der]
    upstream.done.assert_awaited_once()


async def test_reopen_right_after_closing(upstream, relay):
    """Closing the player and opening it again must not be refused."""
    url = await relay.source()
    ts = b"G" + bytes(187)
    releasing, release = asyncio.Event(), asyncio.Event()

    async def slow_release(*args):
        releasing.set()
        await release.wait()

    upstream.done.side_effect = slow_release
    with patch("custom_components.blink_security.relay._IDLE_SECONDS", 0.01):
        async with aiohttp.ClientSession() as client, asyncio.timeout(5):
            upstream.reader.feed_data(packet(0, ts))
            async with client.get(url) as first:
                assert await first.content.readexactly(188) == ts
            await releasing.wait()
            # A new session needs its own connection to Blink.
            reader = asyncio.StreamReader()
            reader.feed_data(packet(0, ts))
            upstream.tls.return_value = (reader, upstream.writer)
            upstream.done.side_effect = None
            again = asyncio.ensure_future(client.get(url))
            await asyncio.sleep(0.05)
            release.set()
            async with await again as second:
                assert second.status == 200
                assert await second.content.readexactly(188) == ts
    assert upstream.post.await_count == 2


@pytest.mark.parametrize("recovers", [True, False])
async def test_retry_when_blink_sends_no_video(upstream, relay, recovers, caplog):
    """Seen on a real Mini: the session opens, then closes before any media."""
    ts = b"G" + bytes(187)

    def connect(*args, **kwargs):
        reader = asyncio.StreamReader()
        if recovers and upstream.tls.await_count == 3:
            reader.feed_data(packet(0, ts))
        else:
            reader.feed_eof()
        return reader, upstream.writer

    upstream.tls.side_effect = connect
    url = await relay.source()
    with patch("custom_components.blink_security.relay._RETRY_SECONDS", 0):
        async with aiohttp.ClientSession() as client, asyncio.timeout(5):
            async with client.get(url) as response:
                if recovers:
                    assert await response.content.readexactly(188) == ts
                else:
                    assert response.status == 502
    assert upstream.post.await_count == (3 if recovers else 4)
    assert ("without sending video" in caplog.text) is not recovers


async def test_release_a_session_created_after_leaving(upstream):
    """Closing the player while Blink is still answering must not leak it."""
    answer, released = asyncio.Event(), asyncio.Event()

    async def post(*args, **kwargs):
        await answer.wait()
        return SESSION.copy()

    upstream.post.side_effect = post
    upstream.done.side_effect = lambda *args: released.set()
    opening = asyncio.ensure_future(open_session(BLINK, Device("owls", 7, 2), "s"))
    await asyncio.sleep(0)
    opening.cancel()
    with pytest.raises(asyncio.CancelledError):
        await opening
    upstream.done.assert_not_called()
    answer.set()
    await asyncio.wait_for(released.wait(), 2)
    upstream.done.assert_awaited_once_with(BLINK, 7, 42)
