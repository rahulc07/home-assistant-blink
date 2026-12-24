"""Authenticated HA media browsing, playback and MP4 downloads."""

from aiohttp import web
from homeassistant.components.media_player.const import MediaClass
from homeassistant.components.media_source import (
    BrowseMediaSource,
    MediaSource,
    PlayMedia,
    Unresolvable,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers.http import KEY_HASS, HomeAssistantView

from .const import DOMAIN

PREFIX = f"/api/{DOMAIN}/clips"


async def async_get_media_source(hass):
    return BlinkMedia(hass)


def _entries(hass):
    return {
        e.entry_id: e
        for e in hass.config_entries.async_entries(DOMAIN)
        if e.state == ConfigEntryState.LOADED
    }


def _node(identifier, title, children=None, play=False):
    return BrowseMediaSource(
        domain=DOMAIN,
        identifier=identifier,
        title=title,
        media_class=MediaClass.VIDEO if play else MediaClass.DIRECTORY,
        media_content_type="video/mp4" if play else "directory",
        can_play=play,
        can_expand=not play,
        children=children,
    )


class BlinkMedia(MediaSource):
    name = "Blink Security"

    def __init__(self, hass):
        super().__init__(DOMAIN)
        self.hass = hass

    async def async_browse_media(self, item):
        entries = _entries(self.hass)
        if not item.identifier:
            children = []
            for eid, entry in entries.items():
                for folder, title, _ in entry.runtime_data.library.folders():
                    label = f"{entry.title} · {title}" if len(entries) > 1 else title
                    children.append(_node(f"{eid}/{folder}", label))
            return _node("", self.name, children)
        eid, _, folder = item.identifier.partition("/")
        if eid not in entries:
            raise Unresolvable("Blink account unavailable")
        library = entries[eid].runtime_data.library
        for key, title, _ in library.folders():
            if key == folder:
                clips = await library.list_clips(folder)
                children = [
                    _node(f"{eid}/{folder}/{handle}", clip.title, play=True)
                    for handle, clip in clips.items()
                ]
                if children:
                    children.insert(
                        0,
                        _node(f"{eid}/{folder}/latest", "Latest recording", play=True),
                    )
                return _node(item.identifier, title, children)
        raise Unresolvable("Unknown Blink folder")

    async def async_resolve_media(self, item):
        parts = item.identifier.split("/")
        if len(parts) != 3 or not (entry := _entries(self.hass).get(parts[0])):
            raise Unresolvable("Unknown Blink recording")
        eid, folder, handle = parts
        library = entry.runtime_data.library
        if handle == "latest" and any(key == folder for key, _, _ in library.folders()):
            handle = next(iter(await library.list_clips(folder)), "")
        if not library.lookup(folder, handle):
            raise Unresolvable("Recording expired. Browse again.")
        return PlayMedia(f"{PREFIX}/{eid}/{folder}/{handle}.mp4", "video/mp4")


class ClipView(HomeAssistantView):
    url = PREFIX + "/{eid}/{folder}/{handle}.mp4"
    name = "api:blink_security:clips"
    requires_auth = True

    async def get(self, request, eid, folder, handle):
        entry = _entries(request.app[KEY_HASS]).get(eid)
        if not entry or not (clip := entry.runtime_data.library.lookup(folder, handle)):
            raise web.HTTPNotFound()
        try:
            video = await entry.runtime_data.library.download(clip)
        except Exception:
            raise web.HTTPBadGateway(reason="Blink recording unavailable") from None
        headers = {
            "Cache-Control": "private, no-store",
            "Accept-Ranges": "bytes",
            "Content-Disposition": f'inline; filename="blink-{int(clip.timestamp)}.mp4"',
        }
        status = 200
        if "Range" in request.headers:
            size = len(video)
            try:
                start, end, _ = request.http_range.indices(size)
                if start >= end:
                    raise ValueError
            except ValueError:
                raise web.HTTPRequestRangeNotSatisfiable(
                    headers={"Content-Range": f"bytes */{size}"}
                ) from None
            headers["Content-Range"] = f"bytes {start}-{end - 1}/{size}"
            video = video[start:end]
            status = 206
        return web.Response(
            status=status, headers=headers, body=video, content_type="video/mp4"
        )
