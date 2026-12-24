"""Loopback HTTP MPEG-TS source for HA stream and local go2rtc."""

import asyncio
import logging
import secrets
import ssl
from collections.abc import Awaitable, Callable
from contextlib import aclosing
from typing import TYPE_CHECKING

import aiohttp
from aiohttp import web
from blinkpy.auth import UnauthorizedError
from homeassistant.core import HomeAssistant

from .liveview import LiveSession, media

if TYPE_CHECKING:
    from .talk import Talk

_LOGGER = logging.getLogger(__name__)
_IDLE_SECONDS = 3
_MAX_VIEWERS = 6
_QUEUE_SIZE = 64
_ATTEMPTS = 4
_RETRY_SECONDS = 2


class CameraRelay:
    """The URL is stable for the entity lifetime; a GET wakes the camera."""

    def __init__(
        self, hass: HomeAssistant, start: Callable[[], Awaitable[LiveSession]]
    ):
        self.hass = hass
        self._start = start
        self._url: str | None = None
        self._runner: web.AppRunner | None = None
        self._lock = asyncio.Lock()
        self._queues: set[asyncio.Queue[bytes | None]] = set()
        self._task: asyncio.Task | None = None
        self._idle: asyncio.TimerHandle | None = None
        self._retry_after = 0.0
        self._stopping = False
        self._closed = False
        self.talk: Talk | None = None
        self.session: LiveSession | None = None

    async def source(self) -> str | None:
        # HA calls stream_source for provider discovery even without a viewer.
        async with self._lock:
            if self._closed:
                return None
            if self._url is None:
                path = f"/{secrets.token_urlsafe(32)}/stream.ts"
                app = web.Application()
                app.router.add_get(path, self._serve, allow_head=False)
                runner = web.AppRunner(
                    app, access_log=None, handler_cancellation=True, shutdown_timeout=2
                )
                await runner.setup()
                try:
                    await web.TCPSite(runner, "127.0.0.1", 0).start()
                except BaseException:
                    await runner.cleanup()
                    raise
                self._runner = runner
                port = runner.addresses[0][1]
                self._url = f"http://127.0.0.1:{port}{path}"
            return self._url

    async def _serve(self, request: web.Request) -> web.StreamResponse:
        if self._closed or len(self._queues) >= _MAX_VIEWERS:
            raise web.HTTPServiceUnavailable()
        if self._idle:
            self._idle.cancel()
            self._idle = None
        if self._stopping and self._task:
            # Reopened while the last session is being released: wait for it
            # rather than joining a stream that is about to end.
            await asyncio.wait({self._task}, timeout=10)
        if self._closed:
            raise web.HTTPServiceUnavailable()
        if self._task is None or self._task.done():
            self._stopping = False
            if self.hass.loop.time() < self._retry_after:
                raise web.HTTPServiceUnavailable()
            self._task = self.hass.async_create_background_task(
                self._pump(), "Blink live view", eager_start=False
            )
        queue: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=_QUEUE_SIZE)
        self._queues.add(queue)
        response = web.StreamResponse(
            headers={"Content-Type": "video/mp2t", "Cache-Control": "no-store"}
        )
        try:
            while (chunk := await queue.get()) is not None:
                async with asyncio.timeout(5):
                    if not response.prepared:
                        await response.prepare(request)
                    await response.write(chunk)
            if not response.prepared:
                raise web.HTTPBadGateway()
            return response
        except (ConnectionError, TimeoutError):
            response.force_close()
            return response
        finally:
            self._queues.discard(queue)
            if not self._closed and not self._queues and not self._idle:
                self._idle = self.hass.loop.call_later(_IDLE_SECONDS, self._stop_idle)

    def _stop_idle(self):
        self._idle = None
        if self._task and not self._task.done() and not self._queues:
            self._stopping = True
            self._task.cancel()

    def drop(self):
        """Disconnect every viewer and release the camera now."""
        for queue in self._queues:
            self._end(queue)
        self._queues.clear()
        if self._task and not self._task.done() and not self._stopping:
            self._stopping = True
            self._task.cancel()

    @staticmethod
    def _end(queue):
        if queue.full():
            while not queue.empty():
                queue.get_nowait()
        queue.put_nowait(None)

    async def _forward(self, session) -> bool:
        """Copy media to every viewer; return whether any arrived."""
        received = False
        async with aclosing(media(session)) as chunks:
            async for chunk in chunks:
                received = True
                for queue in tuple(self._queues):
                    if queue.full():
                        self._queues.remove(queue)
                        self._end(queue)
                    else:
                        queue.put_nowait(chunk)
                if not self._queues and not self._idle:
                    break
        return received

    async def _pump(self):
        try:
            for attempt in range(_ATTEMPTS):
                if attempt:
                    # A camera that was just released can accept a session and
                    # close it before any video. Players wait, so try again.
                    await asyncio.sleep(_RETRY_SECONDS)
                self.session = await self._start()
                if await self._forward(self.session) or not self._queues:
                    return
            _LOGGER.warning("Blink closed the live view without sending video")
            self._retry_after = self.hass.loop.time() + 10
        except ssl.SSLCertVerificationError:
            _LOGGER.warning(
                "Could not verify Blink media relay certificate; refused to send the live token"
            )
            self._retry_after = self.hass.loop.time() + 300
        except (aiohttp.ClientResponseError, UnauthorizedError):
            self._retry_after = self.hass.loop.time() + 90
            _LOGGER.warning("Blink refused live view; pausing retries")
        except Exception as err:
            # Avoid tight reconnect loops on a busy camera. Only failures wait:
            # closing and reopening the player must work immediately.
            self._retry_after = self.hass.loop.time() + 10
            # Never log upstream exception messages, which can contain URLs.
            _LOGGER.warning("Blink live view stopped (%s)", type(err).__name__)
        finally:
            if self.talk:
                self.talk.stop()
            self.session = None
            for queue in self._queues:
                self._end(queue)
            self._queues.clear()

    async def close(self):
        async with self._lock:
            self._closed = True
            if self._idle:
                self._idle.cancel()
            if self._task:
                # Do not interrupt a session that is already being released.
                if not self._stopping:
                    self._task.cancel()
                await asyncio.gather(self._task, return_exceptions=True)
            if self._runner:
                await self._runner.cleanup()
                self._runner = None
