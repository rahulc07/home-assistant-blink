"""Blink thumbnails. Never start a live view for a dashboard still."""

import asyncio

import aiohttp
from blinkpy import api
from blinkpy.auth import UnauthorizedError
from homeassistant.components.camera import Camera
from homeassistant.components.camera.const import CameraEntityFeature
from homeassistant.exceptions import HomeAssistantError
from yarl import URL

from .devices import devices
from .entity import BlinkEntity
from .liveview import LiveViewError, open_session
from .relay import CameraRelay


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    async_add_entities(BlinkCamera(coordinator, d) for d in devices(coordinator.data))


class BlinkCamera(BlinkEntity, Camera):
    def __init__(self, coordinator, device):
        Camera.__init__(self)
        BlinkEntity.__init__(self, coordinator, device, "camera")
        self._image = None
        self._last_url = None
        self._image_lock = asyncio.Lock()
        self._relay = CameraRelay(coordinator.hass, self._open_session)
        if device.group in ("doorbells", "owls") and self.row.get("serial"):
            self._attr_supported_features = CameraEntityFeature.STREAM

    async def _open_session(self):
        # HA caches the loopback URL, so guard the actual connection too.
        if not self.available:
            raise LiveViewError("Camera unavailable")
        return await open_session(
            self.coordinator.blink, self.device, self.row.get("serial")
        )

    async def stream_source(self) -> str | None:
        if (
            not self.available
            or not self.supported_features & CameraEntityFeature.STREAM
        ):
            return None
        return await self._relay.source()

    async def async_will_remove_from_hass(self):
        await self._relay.close()
        await super().async_will_remove_from_hass()

    def _read_state(self):
        self._attr_motion_detection_enabled = self.motion_enabled is True

    async def async_enable_motion_detection(self):
        await self.async_motion(True)

    async def async_disable_motion_detection(self):
        await self.async_motion(False)

    def _thumbnail_url(self):
        blink = self.coordinator.blink
        thumb = self.row.get("thumbnail")
        if not thumb:
            return None
        path = str(thumb)
        if path.isdecimal():
            product = self.row.get("type")
            if not product:
                return None
            path = (
                f"/api/v3/media/accounts/{blink.account_id}/networks/{self.device.network}/"
                f"{product}/{self.device.id}/thumbnail/thumbnail.jpg?ts={path}&ext="
            )
        assert blink.urls is not None
        base = URL(blink.urls.base_url)
        target = base.join(URL(path))
        # The Blink API attaches a bearer token. Never send it off-origin.
        if target.origin() != base.origin() or target.user is not None:
            raise HomeAssistantError("Unexpected Blink thumbnail host")
        if not target.path.endswith(".jpg") and not target.query_string:
            target = target.with_path(target.path + ".jpg")
        return str(target)

    async def async_camera_image(self, width=None, height=None):
        async with self._image_lock:
            url = self._thumbnail_url()
            if not url:
                return None
            if url == self._last_url:
                return self._image
            try:
                async with asyncio.timeout(15):
                    response = await api.http_get(
                        self.coordinator.blink, url, stream=True, json=False
                    )
                    if response is None:
                        return None
                    async with response:
                        if response.status != 200:
                            return None
                        image = await response.read()
            except (TimeoutError, aiohttp.ClientError, UnauthorizedError):
                return None
            if not image.startswith(b"\xff\xd8"):
                return None
            self._last_url, self._image = url, image
            return image
