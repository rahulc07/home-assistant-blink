"""Blink sessions: safe token refresh, and an Android variant of the login.

blinkpy signs in as the iPhone app. Blink appears to use Android push tokens
only for Android sign-ins, so AndroidAuth changes what identifies the app and
reuses blinkpy for the sign-in page, password and verification code.
"""

import asyncio
import hmac
import logging
import re
import secrets
from urllib.parse import parse_qs, urlsplit

import aiohttp
from blinkpy import api
from blinkpy.auth import Auth, BlinkTwoFARequiredError, UnauthorizedError
from blinkpy.helpers import constants
from blinkpy.helpers.pkce import generate_pkce_pair

ANDROID = "android"
CALLBACK = "https://applinks.blink.com/signin/callback"


class _Redact(logging.Filter):
    """Keep account and device IDs in blinkpy's messages out of HA's log."""

    BODIES = ("Got text for JSON", "Malformed login", "homescreen =")

    def filter(self, record):
        text = record.getMessage()
        if text.startswith(self.BODIES):
            text = f"{text[:18]}... <hidden>"
        text = re.sub(r"(https?://[^\s?]+)\?\S*", r"\1", text)
        record.msg, record.args = re.sub(r"/[0-9]{2,}\b", "/<id>", text), ()
        return True


for _name in ("blinkpy.auth", "blinkpy.api", "blinkpy.blinkpy"):
    logging.getLogger(_name).addFilter(_Redact())


class AndroidAuth(Auth):
    """Interactive login that identifies as the Android app."""

    _flow: tuple[str, str, str] | None = None

    async def _oauth_login_flow(self):
        verifier, challenge = generate_pkce_pair()
        state = secrets.token_urlsafe(32)
        async with await self.session.get(
            constants.OAUTH_AUTHORIZE_URL,
            params={
                "client_id": ANDROID,
                "redirect_uri": CALLBACK,
                "response_type": "code",
                "scope": constants.OAUTH_SCOPE,
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "prompt": "login",
                "hardware_id": str(self.hardware_id),
                "app_brand": "blink",
                "app_version": "Version 60.0",
                "device_brand": "Home Assistant",
                "device_model": "Home Assistant",
                "device_os_version": "Android 14",
                "dark_mode": "false",
            },
        ) as response:
            # An outage or rate limit is not a wrong password.
            response.raise_for_status()
        csrf = await api.oauth_get_signin_page(self)
        if not csrf:
            raise aiohttp.ClientError("Blink sign-in page unavailable")
        self._flow = (csrf, verifier, state)
        result = await api.oauth_signin(
            self, self.data.get("username"), self.data.get("password"), csrf
        )
        if result == "2FA_REQUIRED":
            raise BlinkTwoFARequiredError
        return result == "SUCCESS" and await self._finish_flow()

    async def complete_2fa_login(self, twofa_code):
        if not self._flow or not await api.oauth_verify_2fa(
            self, self._flow[0], twofa_code
        ):
            return False
        return await self._finish_flow()

    async def _finish_flow(self):
        assert self._flow is not None
        _, verifier, state = self._flow
        async with await self.session.get(
            constants.OAUTH_AUTHORIZE_URL,
            headers={"Referer": constants.OAUTH_SIGNIN_URL},
            allow_redirects=False,
        ) as response:
            target = urlsplit(response.headers.get("Location", ""))
        query = parse_qs(target.query)
        code, returned = query.get("code"), query.get("state", [""])[0]
        # Only accept the answer to this sign-in, addressed to Blink's app.
        if (
            f"{target.scheme}://{target.netloc}{target.path}" != CALLBACK
            or not code
            or not hmac.compare_digest(returned.encode(), state.encode())
        ):
            return False
        async with await self.session.post(
            constants.OAUTH_TOKEN_URL,
            headers={"Accept": "application/json"},
            data={
                "grant_type": "authorization_code",
                "redirect_uri": CALLBACK,
                "code": code[0],
                "code_verifier": verifier,
                "client_id": ANDROID,
            },
        ) as response:
            response.raise_for_status()
            tokens = await response.json(content_type=None)
        if not isinstance(tokens, dict) or not tokens.get("access_token"):
            return False
        self._flow = None
        await self._process_token_data(tokens)
        return True


async def _refresh_android(auth):
    async with await auth.session.post(
        constants.OAUTH_TOKEN_URL,
        headers={"Accept": "application/json"},
        data={
            "grant_type": "refresh_token",
            "refresh_token": auth.refresh_token,
            "client_id": ANDROID,
            "scope": constants.OAUTH_SCOPE,
        },
    ) as response:
        if response.status in (400, 401):
            raise UnauthorizedError
        response.raise_for_status()
        return await response.json(content_type=None)


class SessionAuth(Auth):
    """Use blinkpy's OAuth v2 refresh, never a fallback password login."""

    _refresh: asyncio.Task | None = None

    async def refresh_tokens(self, refresh=False):
        # Auth.query calls this before every request near expiry. All callers
        # share one refresh, which finishes and saves even if a caller times
        # out: a rotated refresh token that is lost means signing in again.
        if not self.need_refresh():
            return True
        if self._refresh is None or self._refresh.done():
            self._refresh = asyncio.create_task(self._rotate())
            self._refresh.add_done_callback(lambda t: t.cancelled() or t.exception())
        await asyncio.shield(self._refresh)
        return True

    async def _rotate(self):
        async with asyncio.timeout(30):
            # A refresh token only works for the app that signed in.
            if self.data.get("oauth_client") == ANDROID:
                tokens = await _refresh_android(self)
            else:
                tokens = await api.oauth_refresh_token(
                    self, self.refresh_token, self.hardware_id
                )
        if not tokens or not tokens.get("access_token"):
            raise UnauthorizedError
        self.login_response = {"refresh_token": self.refresh_token, **tokens}
        self.extract_login_info()
        if self.callback:
            self.callback()
