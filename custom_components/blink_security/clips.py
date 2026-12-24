"""On-demand Blink clip inventory. Keep upstream paths out of HA media IDs."""

import asyncio
import re
import secrets
import time
from dataclasses import dataclass
from string import Template

from blinkpy import api
from homeassistant.components.media_source import Unresolvable
from homeassistant.util import dt as dt_util
from yarl import URL

from .devices import Device, devices

MAX_SIZE = 32 * 1024 * 1024


@dataclass(frozen=True)
class Clip:
    title: str
    path: str
    timestamp: float
    prepare: tuple | None = None


def _id(value):
    if value is None or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", str(value)):
        raise ValueError("Invalid storage identifier")
    return str(value)


def _clip(blink, row, hub: Device | None, manifest):
    if not isinstance(row, dict) or row.get("deleted"):
        return None
    date = dt_util.parse_datetime(str(row.get("created_at", "")))
    if not date:
        return None
    title = f"{dt_util.as_local(date):%Y-%m-%d %H:%M:%S} · {row.get('camera_name') or 'Camera'}"
    if hub:
        clip_id = _id(row.get("id"))
        path = Template(api.local_storage_clip_url_template()).substitute(
            account_id=blink.account_id,
            network_id=hub.network,
            sync_id=hub.id,
            manifest_id=manifest,
            clip_id=clip_id,
        )
        return Clip(
            title, path, date.timestamp(), (hub.network, hub.id, manifest, clip_id)
        )
    path = row.get("media")
    if (
        not isinstance(path, str)
        or not path.startswith("/")
        or path.startswith("//")
        or URL(path).host
    ):
        return None
    return Clip(title, path, date.timestamp())


class Library:
    def __init__(self, coordinator):
        self.coordinator = coordinator
        self.lock = asyncio.Lock()
        self.closed = False
        self.timer = None
        self.pages = {}
        self.cache = None

    def folders(self):
        data = self.coordinator.data
        yield "cloud", "Cloud recordings", None
        for hub in devices(data, "sync_modules"):
            row = hub.lookup(data)
            if (
                row.get("local_storage_enabled")
                or row.get("local_storage_status") == "active"
            ):
                yield hub.key, f"USB · {row.get('name') or 'Sync Module'}", hub

    async def list_clips(self, folder):
        async with self.lock:
            if folder in self.pages:
                expiry, clips = self.pages[folder]
                if expiry > time.monotonic():
                    return clips
            try:
                async with asyncio.timeout(45):
                    rows = await self._inventory(folder)
            except Exception as err:
                raise Unresolvable(
                    "Blink recording list unavailable. Try again later."
                ) from err
            clips = {
                secrets.token_urlsafe(18): c
                for c in sorted(rows, key=lambda c: c.timestamp, reverse=True)
            }
            self.pages[folder] = (time.monotonic() + 90, clips)
            return clips

    async def usb_rows(self, hub):
        """Read the Sync Module's clip list. This does not wake cameras."""
        blink = self.coordinator.blink
        request = await api.request_local_storage_manifest(blink, hub.network, hub.id)
        request_id = _id(request["id"])
        for delay in (0, 2, 4):
            if delay:
                await asyncio.sleep(delay)
            result = await api.get_local_storage_manifest(
                blink, hub.network, hub.id, request_id
            )
            if isinstance(result, dict) and isinstance(result.get("clips"), list):
                return _id(result["manifest_id"]), result["clips"]
        raise ValueError("Sync Module busy")

    async def _inventory(self, folder):
        blink = self.coordinator.blink
        hub = next(h for key, _, h in self.folders() if key == folder)
        manifest = None
        if hub:
            manifest, rows = await self.usb_rows(hub)
        else:
            rows = []
            cursor = None
            since = time.time() - 60 * 86400
            for _ in range(3):
                page = await api.request_clips(blink, time=since, pagination_key=cursor)
                if not isinstance(page, dict):
                    raise ValueError("Cloud list unavailable")
                rows.extend(page["media"])
                if not page.get("pagination_key") or page["pagination_key"] == cursor:
                    break
                cursor = page["pagination_key"]
        return [clip for row in rows if (clip := _clip(blink, row, hub, manifest))]

    def lookup(self, folder, handle):
        if folder in self.pages:
            return self.pages[folder][1].get(handle)
        return None

    async def download(self, clip):
        async with self.lock, asyncio.timeout(60):
            if self.closed:
                raise ValueError("Integration unloaded")
            if (
                self.cache
                and self.cache[0] == clip
                and self.cache[1] > time.monotonic()
            ):
                return self.cache[2]
            blink = self.coordinator.blink
            if clip.prepare:
                result = await api.request_local_storage_clip(blink, *clip.prepare)
                if not isinstance(result, dict) or result.get("error"):
                    raise ValueError("Sync Module unavailable")
            for delay in (0, 2, 4) if clip.prepare else (0,):
                if delay:
                    await asyncio.sleep(delay)
                result = await api.http_get(
                    blink, blink.urls.base_url + clip.path, json=False
                )
                if result is None:
                    break
                async with result:
                    if result.status in (202, 404):
                        continue
                    if result.status != 200 or (result.content_length or 0) > MAX_SIZE:
                        break
                    body = bytearray()
                    async for part in result.content.iter_chunked(65536):
                        if len(body) + len(part) > MAX_SIZE:
                            raise ValueError("Recording too large")
                        body.extend(part)
                    if body[4:8] != b"ftyp":
                        break
                    video = bytes(body)
                    if self.closed:
                        raise ValueError("Integration unloaded")
                    if self.timer:
                        self.timer.cancel()
                    self.cache = (clip, time.monotonic() + 60, video)
                    self.timer = self.coordinator.hass.loop.call_later(60, self._expire)
                    return video
            raise ValueError("Recording unavailable")

    def _expire(self):
        self.timer = None
        self.cache = None

    def close(self):
        self.closed = True
        if self.timer:
            self.timer.cancel()
        self._expire()
        self.pages.clear()
