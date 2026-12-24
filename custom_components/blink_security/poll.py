"""Derive events from new recordings, as a fallback for push alerts.

Slower than push: an event appears after the clip is saved and the next poll.
"""

import asyncio
import logging
import time
from collections import deque

from blinkpy import api
from homeassistant.core import callback
from homeassistant.util import dt as dt_util

from .devices import devices

_LOGGER = logging.getLogger(__name__)
# Older clips are history (for example after an outage), not current activity.
# Clips can take minutes to be listed, and checks can be minutes apart.
MAX_AGE = 600
# Anything else, such as a saved live view, is not camera activity.
SOURCES = {
    "button_press": "ring",
    "pir": "motion",
    "cv_motion": "motion",
    "cam_motion": "motion",
    "cloud_motion": "motion",
    "cam2sm_motion": "motion",
}


def _name(value):
    # USB manifests strip punctuation and spaces from camera names.
    return "".join(c for c in str(value or "") if c.isalnum() or c == "_")


class ClipWatcher:
    def __init__(self, coordinator, entry):
        self.coordinator = coordinator
        self.entry = entry
        self.started = time.time()
        self.seen = deque(maxlen=256)
        self.task = None
        self.skipped = 0
        self.armed = {}

    def _note_armed(self):
        for network in self.coordinator.data["networks"]:
            if network.get("armed") is not False:
                self.armed[str(network.get("id"))] = time.time()

    def start(self):
        self._note_armed()
        return self.coordinator.async_add_listener(self._updated)

    @callback
    def _updated(self):
        # Follows the homescreen poll, and never overlaps. While alerts arrive
        # this is only a safety net, still within MAX_AGE so nothing is missed.
        if not self.coordinator.last_update_success or (
            self.task and not self.task.done()
        ):
            return
        self._note_armed()
        self.skipped += 1
        if self.coordinator.activity.delivering and self.skipped < 3:
            return
        self.skipped = 0
        self.task = self.entry.async_create_background_task(
            self.coordinator.hass, self.check(), "Blink recording check"
        )

    async def check(self):
        await self.coordinator.activity.revive()
        library = self.coordinator.library
        if library.lock.locked():
            return  # Someone is browsing or playing; the Sync Module is busy.
        for source, read in (("cloud", self._cloud), ("usb", self._usb)):
            try:
                async with library.lock:
                    found = await read()
            except Exception as err:
                # Upstream messages can contain account URLs.
                _LOGGER.debug("No %s recording list (%s)", source, type(err).__name__)
                continue
            for key, created, camera, kind in found:
                self._report((source, *key), created, camera, kind, source)

    async def _usb(self):
        data = self.coordinator.data
        found = []
        for hub in devices(data, "sync_modules"):
            # Keep looking for a while after disarming: someone coming home is
            # recorded first and listed later.
            armed = self.armed.get(str(hub.network), 0)
            if (
                hub.lookup(data).get("local_storage_status") != "active"
                or time.time() - armed > MAX_AGE
            ):
                continue
            try:
                async with asyncio.timeout(30):
                    _, rows = await self.coordinator.library.usb_rows(hub)
            except Exception as err:
                # One busy Sync Module must not hide events from another.
                _LOGGER.debug("Sync Module list unavailable (%s)", type(err).__name__)
                continue
            for row in rows:
                cameras = [
                    d
                    for d in devices(data)
                    if d.network == hub.network
                    and _name(d.lookup(data).get("name")) == _name(row["camera_name"])
                ]
                if len(cameras) == 1:
                    key = (hub.id, str(row["id"]))
                    found.append((key, row["created_at"], cameras[0], "motion"))
        return found

    async def _cloud(self):
        async with asyncio.timeout(30):
            page = await api.request_clips(
                self.coordinator.blink, time=time.time() - MAX_AGE
            )
        found = []
        for row in (page or {}).get("media") or []:
            kind = SOURCES.get(row.get("source"))
            cameras = [
                d
                for d in devices(self.coordinator.data)
                if str(d.id) == str(row.get("device_id"))
                and str(d.network) == str(row.get("network_id"))
            ]
            if len(cameras) > 1:
                cameras = [
                    d
                    for d in cameras
                    if d.lookup(self.coordinator.data).get("name")
                    == row.get("device_name")
                ]
            if kind and len(cameras) == 1 and not row.get("deleted"):
                found.append(((str(row["id"]),), row["created_at"], cameras[0], kind))
        return found

    @callback
    def _report(self, key, created, camera, kind, source):
        date = dt_util.parse_datetime(str(created))
        if not date or key in self.seen:
            return
        if date.timestamp() < max(self.started, time.time() - MAX_AGE):
            return
        self.seen.append(key)
        activity = self.coordinator.activity
        if activity.report(camera, kind, source, date.timestamp()):
            # Blink recorded something it did not alert us to: check often again.
            activity.delivered = False
