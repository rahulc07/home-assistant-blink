"""The Android sign-in against a scripted Blink OAuth server."""

import asyncio
import logging
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from urllib.parse import urlencode

import aiohttp
import pytest
from blinkpy.auth import BlinkTwoFARequiredError, UnauthorizedError

from custom_components.blink_security.auth import CALLBACK, AndroidAuth, SessionAuth


def reply(status=200, headers=None, body=None):
    response = AsyncMock(status=status, headers=headers or {})
    response.raise_for_status = Mock()
    response.json.return_value = body
    response.__aenter__.return_value = response
    return response


@pytest.fixture
def server():
    """Echo back the state from the first request, as Blink does."""
    seen = SimpleNamespace(state=None, callback=CALLBACK, posts=[])

    async def get(url, params=None, headers=None, allow_redirects=True):
        if params:
            seen.params, seen.state = params, params["state"]
            return reply()
        query = urlencode({"code": "one-time", "state": seen.state})
        return reply(302, {"Location": f"{seen.callback}?{query}"})

    async def post(url, headers=None, data=None):
        seen.posts.append(data)
        return reply(
            body={"access_token": "a", "refresh_token": "r", "expires_in": 3600}
        )

    seen.session = SimpleNamespace(get=get, post=post)
    with (
        patch("blinkpy.api.oauth_get_signin_page", return_value="csrf"),
        patch("blinkpy.api.oauth_signin", return_value="2FA_REQUIRED"),
        patch("blinkpy.api.oauth_verify_2fa", return_value=True) as verify,
    ):
        seen.verify = verify
        yield seen


@pytest.fixture
def auth(server):
    login = {"username": "person@example.org", "password": "example"}
    known = {"host": "h", "region_id": "u001", "account_id": 1}
    return AndroidAuth({**login, **known}, no_prompt=True, session=server.session)


async def test_android_login(auth, server):
    with pytest.raises(BlinkTwoFARequiredError):
        await auth.startup()
    assert server.params["client_id"] == "android"
    server.verify.return_value = False
    assert not await auth.complete_2fa_login("000000")
    server.verify.return_value = True
    assert await auth.complete_2fa_login("123456")
    assert (auth.token, auth.refresh_token) == ("a", "r")
    assert server.posts[0]["client_id"] == "android"
    assert "password" not in server.posts[0]


@pytest.mark.parametrize("attack", ["state", "host"])
async def test_reject_foreign_callback(auth, server, attack):
    with pytest.raises(BlinkTwoFARequiredError):
        await auth.startup()
    if attack == "state":
        server.state = "other"
    else:
        server.callback = "https://example.org/signin/callback"
    assert not await auth.complete_2fa_login("123456")
    assert server.posts == [] and auth.token is None


@pytest.mark.parametrize("status", [200, 400])
async def test_android_refresh(status):
    body = {"access_token": "new", "refresh_token": "next", "expires_in": 3600}
    session = SimpleNamespace(post=AsyncMock(return_value=reply(status, body=body)))
    auth = SessionAuth(
        login_data={
            "oauth_client": "android",
            "token": "old",
            "refresh_token": "r",
            "expiration_date": time.time() - 1,
        },
        no_prompt=True,
        session=session,
    )
    with patch("blinkpy.api.oauth_refresh_token") as ios:
        if status == 400:
            with pytest.raises(UnauthorizedError):
                await auth.refresh_tokens()
        else:
            await auth.refresh_tokens()
            assert auth.token == "new"
            assert session.post.call_args.kwargs["data"]["client_id"] == "android"
        ios.assert_not_called()


async def test_outage_is_not_a_wrong_password(auth, server):
    with (
        patch("blinkpy.api.oauth_get_signin_page", return_value=None),
        pytest.raises(aiohttp.ClientError),
    ):
        await auth.startup()


async def test_refresh_survives_a_caller_that_gives_up():
    release, saved = asyncio.Event(), Mock()
    auth = SessionAuth(
        login_data={"token": "old", "refresh_token": "r", "expiration_date": 1},
        no_prompt=True,
        session=Mock(),
        callback=saved,
    )

    async def slow(*args):
        await release.wait()
        return {"access_token": "new", "refresh_token": "next", "expires_in": 3600}

    with patch("blinkpy.api.oauth_refresh_token", side_effect=slow) as refresh:
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.01):
                await auth.refresh_tokens()
        waiting = asyncio.ensure_future(auth.refresh_tokens())
        await asyncio.sleep(0)
        release.set()
        assert await waiting
        refresh.assert_awaited_once()
    assert auth.refresh_token == "next"
    saved.assert_called_once()


def test_ids_stay_out_of_the_log(caplog):
    url = "https://rest-u001.example/api/v1/accounts/123456/networks/7890/x?token=abc"
    logging.getLogger("blinkpy.auth").error("Connection error. Endpoint %s down", url)
    logging.getLogger("blinkpy.auth").warning("Got text for JSON response: %s", "me@x")
    assert "/api/v1/accounts/<id>/networks/<id>/x" in caplog.text
    for secret in ("123456", "7890", "abc", "me@x"):
        assert secret not in caplog.text
