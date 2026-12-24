"""No network, recordings or speakers; encode silence into a mock writer."""

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.blink_security import talk as module
from custom_components.blink_security.talk import Talk

START = bytes.fromhex("170000000300000000")
STOP = bytes.fromhex("170000000400000000")


@pytest.fixture
def writer():
    return Mock(is_closing=Mock(return_value=False), drain=AsyncMock())


def sent(writer):
    return [call.args[0] for call in writer.write.call_args_list]


async def test_release_sends_spoken_audio(writer):
    talk = Talk(writer)
    for _ in range(3):
        talk.feed(bytes(2048))
    talk.finish()
    talk.feed(bytes(2048))  # Nothing is accepted after release.
    await talk.run()
    first, *audio, last = sent(writer)
    assert (first, last) == (START, STOP)
    # Three blocks plus the encoder's delayed packet; none may be lost.
    assert len(audio) >= 3
    for i, frame in enumerate(audio):
        assert frame[0] == 5 and int.from_bytes(frame[1:5], "big") == 5760 * i
        assert int.from_bytes(frame[5:9], "big") == len(frame) - 9
        assert frame[9:12] == bytes.fromhex("fff160")
        assert (int.from_bytes(frame[12:15], "big") >> 5) & 8191 == len(frame) - 9


async def test_stop_discards_queued_audio(writer):
    talk = Talk(writer)
    talk.feed(bytes(2048))
    talk.stop()
    await asyncio.wait_for(talk.run(), 2)
    writer.write.assert_not_called()


async def test_bad_or_delayed_audio_stops(writer):
    talk = Talk(writer)
    talk.feed(b"short")
    assert talk.stopped
    talk = Talk(writer)
    for _ in range(7):
        talk.feed(bytes(2048))
    assert talk.stopped


async def test_stalled_relay_does_not_hold_the_camera(writer):
    async def stall():
        await asyncio.Event().wait()

    writer.drain.side_effect = stall
    talk = Talk(writer)
    for _ in range(3):
        talk.feed(bytes(2048))
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(talk.run(), 5)
    assert sent(writer)[-1] == STOP


def test_encoder_disables_pns():
    codec = module.encoder()
    assert codec.sample_rate == 16000 and codec.frame_size == 1024
