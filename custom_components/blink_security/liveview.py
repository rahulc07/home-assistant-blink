"""One authenticated Blink IMMI session, independent of the number of viewers."""

import asyncio
import hashlib
import ipaddress
import json
import ssl
import struct
from collections.abc import AsyncGenerator
from contextlib import suppress
from functools import lru_cache, partial
from pathlib import Path
from types import SimpleNamespace
from typing import cast

from blinkpy import api
from blinkpy.livestream import BlinkLiveStream
from homeassistant.util.ssl import client_context

from .devices import Device

_HEADER = struct.Struct(">BII")
_MAX_PACKET = 1024 * 1024


class LiveViewError(Exception):
    """The camera did not supply usable live media."""


# Blink uses a private identity for numeric media relays. See docs/DESIGN.md.
_RELAY_PIN = "b1bfa71ba445f0de14172a1382db19e8848f93b850eb78bd13fdabc1be7e2481"


@lru_cache(maxsize=1)
def _relay_context() -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(
        cafile=str(Path(__file__).with_name("blink-immis.pem"))
    )
    return context


class LiveSession(BlinkLiveStream):
    """Use blinkpy's handshake, keepalive, polling and command cleanup."""

    def add_auth_header_string_field(self, auth_header, field_string, max_length):
        # blinkpy logs both the serial and the connection ID at debug level.
        auth_header.extend(
            struct.pack(f">I{max_length}s", max_length, field_string.encode())
        )

    async def poll(self):
        # Do not log raw account responses or mark the command done from two
        # tasks. Only aclose() owns the command, including on cancellation.
        reader = self.target_reader
        assert reader is not None
        while not reader.at_eof():
            result = await api.request_command_status(
                self.camera.sync.blink, self.camera.network_id, self.command_id
            )
            if not isinstance(result, dict) or result.get("status_code") != 908:
                return
            for row in result.get("commands") or []:
                if row.get("id") == self.command_id and row.get(
                    "state_condition"
                ) not in ("new", "running"):
                    return
            await asyncio.sleep(self.polling_interval)

    async def _mark_command_done(self):
        if self._command_done or not self.command_id:
            return
        self._command_done = True
        async with asyncio.timeout(5):
            await api.request_command_done(
                self.camera.sync.blink, self.camera.network_id, self.command_id
            )

    async def auth(self):
        # blinkpy 0.26 disables certificate verification in auth(). Require
        # a verified TLS connection before sending the session token instead.
        if (
            self.target.scheme != "immis"
            or not self.target.hostname
            or self.target.port != 443
            or not self.liveview_token
            or not self.command_id
            or self.target.username is not None
        ):
            raise LiveViewError("Invalid or unsupported Blink stream endpoint")
        header = self.get_auth_header()
        host = self.target.hostname
        try:
            ipaddress.ip_address(host)
        except ValueError:
            context, identity = client_context(), host
        else:
            context = await asyncio.to_thread(_relay_context)
            identity = "*.immedia-semi.com"
        self.target_reader, self.target_writer = await asyncio.open_connection(
            host,
            443,
            ssl=context,
            server_hostname=identity,
        )
        if identity != host:
            tls = self.target_writer.get_extra_info("ssl_object")
            peer = tls.getpeercert(binary_form=True) if tls else None
            if not peer or hashlib.sha256(peer).hexdigest() != _RELAY_PIN:
                self.target_writer.close()
                raise LiveViewError("Unexpected Blink relay certificate")
        self.target_writer.write(header)
        await self.target_writer.drain()

    async def _read_packet(self):
        # Avoid trusting a network-supplied uint32 as an allocation size.
        reader = self.target_reader
        assert reader is not None
        kind, _, size = _HEADER.unpack(await reader.readexactly(_HEADER.size))
        if size > _MAX_PACKET:
            raise LiveViewError("IMMI packet exceeds maximum size")
        return kind, await reader.readexactly(size)


_CLEANUPS: set[asyncio.Task] = set()


def _abandoned(blink, device, request: asyncio.Task):
    """Release a session that Blink created after the viewer had left."""
    if request.cancelled() or request.exception():
        return
    response = request.result()
    if not isinstance(response, dict) or not response.get("command_id"):
        return

    async def done():
        with suppress(Exception):
            async with asyncio.timeout(5):
                await api.request_command_done(
                    blink, device.network, response["command_id"]
                )

    task = asyncio.get_running_loop().create_task(done())
    _CLEANUPS.add(task)
    task.add_done_callback(_CLEANUPS.discard)


async def open_session(blink, device: Device, serial: str | None) -> LiveSession:
    """Create, but do not wait for completion of, a long-running live command."""
    if not serial:
        raise LiveViewError("Missing camera serial")
    version = 6 if device.group == "cameras" else 2
    url = (
        f"{blink.urls.base_url}/api/v{version}/accounts/{blink.account_id}"
        f"/networks/{device.network}/{device.group}/{device.id}/liveview"
    )
    body = json.dumps({"intent": "liveview", "motion_event_start_time": None})
    request = asyncio.ensure_future(api.http_post(blink, url, data=body))
    try:
        async with asyncio.timeout(15):
            response = await asyncio.shield(request)
    except (asyncio.CancelledError, TimeoutError):
        request.add_done_callback(partial(_abandoned, blink, device))
        raise
    if not isinstance(response, dict) or not response.get("server"):
        raise LiveViewError("Blink did not provide a stream")
    # Only the fields blinkpy needs for authentication and command lifecycle.
    camera = SimpleNamespace(
        serial=serial, network_id=device.network, sync=SimpleNamespace(blink=blink)
    )
    stream = LiveSession(camera, response)
    interval = stream.polling_interval
    stream.polling_interval = max(1, interval) if isinstance(interval, int) else 15
    return stream


async def media(stream: LiveSession) -> AsyncGenerator[bytes]:
    """Bound setup time and silent relays, including endless non-media frames."""
    async with stream:
        chunks = cast(AsyncGenerator[bytes], stream.iter_mpegts())
        try:
            while True:
                async with asyncio.timeout(20):
                    chunk = await anext(chunks, None)
                if chunk is None:
                    break
                yield chunk
        finally:
            await chunks.aclose()
