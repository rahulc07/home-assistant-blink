"""Admin-only push-to-talk on an already active IMMI session."""

import asyncio
import logging
import struct

import av
import probatio as vol
from av.audio.codeccontext import AudioCodecContext
from av.error import FFmpegError
from homeassistant.components.camera.const import DATA_COMPONENT
from homeassistant.components.websocket_api import decorators
from homeassistant.components.websocket_api.messages import event_message
from homeassistant.core import callback

from .camera import BlinkCamera

_LOGGER = logging.getLogger(__name__)
BLOCK_BYTES = 2048  # 1024 mono s16le samples at 16 kHz


def encoder():
    codec = av.CodecContext.create("aac", "w")
    assert isinstance(codec, AudioCodecContext)
    codec.sample_rate = 16000
    codec.layout = "mono"
    codec.format = "fltp"
    codec.bit_rate = 40000
    codec.options = {"aac_pns": "0"}
    codec.open()
    if codec.options or codec.frame_size != 1024:
        raise ValueError("Unsupported AAC encoder")
    return codec


def adts(payload: bytes) -> bytes:
    # MPEG-4 AAC-LC, sample frequency index 8 (16 kHz), mono, no CRC.
    size = len(payload) + 7
    if size > 8191:
        raise ValueError("AAC packet too large")
    return (
        bytes(
            [
                0xFF,
                0xF1,
                0x60,
                0x40 | (size >> 11),
                (size >> 3) & 255,
                ((size & 7) << 5) | 31,
                0xFC,
            ]
        )
        + payload
    )


def encode(codec, pcm):
    """Encode one block, or flush the encoder's delayed packets with None."""
    frame = None
    if pcm is not None:
        frame = av.AudioFrame(format="s16", layout="mono", samples=1024)
        frame.sample_rate = 16000
        frame.planes[0].update(pcm)
    return [adts(bytes(packet)) for packet in codec.encode(frame)]


class Talk:
    def __init__(self, writer):
        self.writer = writer
        self.queue = asyncio.Queue(maxsize=6)
        self.stopped = False
        self.ending = False
        self._ticks = 0
        self._started = False

    @callback
    def finish(self):
        """Button released: send what was already spoken, then stop."""
        self.ending = True
        if self.queue.empty():
            self.queue.put_nowait(None)

    @callback
    def stop(self):
        """Discard queued audio and stop now."""
        self.stopped = True
        self.finish()

    @callback
    def feed(self, pcm: bytes):
        if self.stopped or self.ending:
            return
        if len(pcm) != BLOCK_BYTES or self.queue.full():
            self.stop()
            return
        self.queue.put_nowait(pcm)

    def write(self, kind, sequence, data=b""):
        self.writer.write(struct.pack(">BII", kind, sequence, len(data)) + data)

    async def _send(self, packets):
        for packet in packets:
            if self.stopped or self.writer.is_closing():
                self.stopped = True
                return
            if not self._started:
                self.write(0x17, 3)
                self._started = True
            self.write(5, self._ticks, packet)
            self._ticks += 5760  # 1024 samples at 16 kHz in the 90 kHz clock
            # A stalled relay must not hold the microphone after release.
            async with asyncio.timeout(1):
                await self.writer.drain()

    async def run(self):
        try:
            async with asyncio.timeout(30):
                codec = await asyncio.to_thread(encoder)
                while not self.stopped and not (self.ending and self.queue.empty()):
                    async with asyncio.timeout(2):
                        pcm = await self.queue.get()
                    if pcm is None:
                        break
                    await self._send(await asyncio.to_thread(encode, codec, pcm))
                if self._started and not self.stopped:
                    await self._send(await asyncio.to_thread(encode, codec, None))
        finally:
            self.stopped = True
            if self._started and not self.writer.is_closing():
                self.write(0x17, 4)


@decorators.websocket_command(
    {
        vol.Required("type"): "blink_security/talk",
        vol.Required("entity_id"): str,
    }
)
@decorators.require_admin
@callback
def handle_talk(hass, connection, msg):
    """Subscribe to talk; unsubscribing or disconnecting releases the button.

    PCM arrives as binary frames, because Home Assistant writes complete JSON
    messages to its debug log.
    """
    msg_id = msg["id"]
    component = hass.data.get(DATA_COMPONENT)
    camera = component.get_entity(msg["entity_id"]) if component else None
    if not isinstance(camera, BlinkCamera):
        connection.send_error(msg_id, "not_found", "Unknown Blink camera")
        return
    relay = camera._relay
    writer = relay.session.target_writer if relay.session else None
    if not camera.available or not writer or writer.is_closing() or relay.talk:
        connection.send_error(msg_id, "busy", "Open live view and wait for video first")
        return
    talk = relay.talk = Talk(writer)
    handler_id, unregister = connection.async_register_binary_handler(
        lambda _hass, _connection, data: talk.feed(data)
    )
    connection.subscriptions[msg_id] = talk.finish

    async def transmit():
        try:
            await talk.run()
        except (TimeoutError, ConnectionError, ValueError, FFmpegError) as err:
            _LOGGER.debug("Talk ended (%s)", type(err).__name__)
        finally:
            unregister()
            connection.subscriptions.pop(msg_id, None)
            if relay.talk is talk:
                relay.talk = None
            connection.send_message(event_message(msg_id, {"ended": True}))

    connection.send_result(msg_id)
    connection.send_message(event_message(msg_id, {"handler": handler_id}))
    hass.async_create_background_task(transmit(), "Blink microphone")
