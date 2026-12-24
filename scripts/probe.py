"""Inspect available Blink settings without changing devices.

Use .venv/bin/python -m scripts.probe --live to also wake one Mini and one
Doorbell briefly. Check transport only; never save or display media.

Run with .venv/bin/python -m scripts.probe. Use .secrets/creds (email and
password on separate lines) or BLINK_USERNAME and BLINK_PASSWORD. Write a
fresh PIN to .secrets/pin only when prompted. Tokens persist in .secrets/session.json.
"""

import argparse
import asyncio
import getpass
import json
import logging
import os
import ssl
import sys
from contextlib import aclosing
from pathlib import Path
from tempfile import NamedTemporaryFile

from aiohttp import ClientSession, ClientTimeout
from blinkpy.auth import BlinkTwoFARequiredError
from blinkpy.blinkpy import Blink

SECRETS = Path(__file__).resolve().parents[1] / ".secrets"
PIN = SECRETS / "pin"
SESSION = SECRETS / "session.json"


def save_session(auth):
    keys = (
        "account_id",
        "region_id",
        "hardware_id",
        "token",
        "refresh_token",
        "expiration_date",
        "expires_in",
    )
    data = {key: getattr(auth, key) for key in keys}
    if not all(data.values()):
        raise ValueError("Incomplete session")
    with NamedTemporaryFile("w", dir=SECRETS, delete=False) as tmp:
        json.dump(data, tmp)
    os.replace(tmp.name, SESSION)


def credentials():
    file = SECRETS / "creds"
    if file.exists():
        username, password = file.read_text().splitlines()
    else:
        username, password = os.environ["BLINK_USERNAME"], os.environ["BLINK_PASSWORD"]
    if not username or not password:
        raise ValueError("Missing credentials")
    return {"username": username, "password": password}


async def wait_pin():
    if sys.stdin.isatty():
        return getpass.getpass("Blink verification code: ").strip()
    print(
        "2FA required: write the new PIN to .secrets/pin within 5 minutes", flush=True
    )
    async with asyncio.timeout(300):
        while True:
            if PIN.exists() and (code := PIN.read_text().strip()):
                PIN.unlink()
                return code
            await asyncio.sleep(1)


def describe(data, prefix=""):
    """Print static setting names and types only, never values or user labels."""
    if not isinstance(data, dict):
        return
    for key, value in sorted(data.items()):
        if not key.isascii() or not key.replace("_", "").isalpha():
            continue
        if isinstance(value, dict) and not prefix:
            describe(value, key + ".")
        elif any(
            word in key.lower()
            for word in (
                "motion",
                "pir",
                "region",
                "zone",
                "privacy",
                "record",
                "audio",
                "illum",
                "night",
                "ir_",
                "sensitiv",
                "alert",
                "video",
                "storage",
                "retrigger",
                "battery",
                "wifi",
                "signal",
                "temperature",
                "snooze",
            )
        ):
            print(prefix + key, type(value).__name__)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--mini-only", action="store_true")
    args = parser.parse_args()
    from custom_components.blink_security.devices import connectivity

    groups = ("owls",) if args.mini_only else ("owls", "doorbells")
    SECRETS.mkdir(mode=0o700, exist_ok=True)
    if PIN.exists():
        print("Remove stale .secrets/pin before starting.")
        return 1
    async with ClientSession(timeout=ClientTimeout(total=30)) as session:
        blink = Blink(session=session)
        from custom_components.blink_security.coordinator import SessionAuth

        cached = SESSION.exists()
        try:
            login = json.loads(SESSION.read_text()) if cached else credentials()
        except (OSError, ValueError):
            print("Cannot load local login data.")
            return 1
        auth = blink.auth = SessionAuth(
            login_data=login,
            no_prompt=True,
            session=session,
            callback=lambda: save_session(auth),
        )
        if not cached:
            try:
                await auth.startup()
            except BlinkTwoFARequiredError:
                if not await auth.complete_2fa_login(await wait_pin()):
                    print("PIN not accepted. Stopping.")
                    return 1
            save_session(auth)
            print("Session saved.")
        else:
            print("Using saved session.")
        if not auth.account_id or not auth.region_id:
            return 1
        blink.setup_urls()
        assert blink.urls is not None
        await blink.get_homescreen()
        for group in groups if args.mini_only else ("sync_modules", *groups):
            devices = blink.homescreen.get(group) or []
            print(group, len(devices))
            for device in devices:
                print(group, "online:", connectivity(device))
                if connectivity(device) is False:
                    continue
                describe(device)
                if group == "sync_modules":
                    continue
                url = (
                    f"{blink.urls.base_url}/api/v1/accounts/{int(auth.account_id)}"
                    f"/networks/{int(device['network_id'])}/{group}/{int(device['id'])}/config"
                )
                async with session.get(
                    url, headers=auth.header, allow_redirects=False
                ) as response:
                    print(group, "config status", response.status)
                    if response.status in (401, 403, 429):
                        return 1
                    if response.status == 200:
                        config = await response.json()
                        describe(config)
                        for field in (
                            "night_vision_control",
                            "illuminator_enable",
                            "illuminator_enable_v2",
                        ):
                            value = str(config.get(field, "")).lower()
                            if value in (
                                "auto",
                                "off",
                                "on",
                                "automatic",
                                "enabled",
                                "disabled",
                                "0",
                                "1",
                                "2",
                                "true",
                                "false",
                            ):
                                print(field, "enum:", value)
                        for key in (
                            "privacy_zones_compatible",
                            "motion_regions_compatible",
                        ):
                            print(key, "supported:", config.get(key) is True)
                        print(
                            "recognized night mode:",
                            config.get("night_vision_control") in ("auto", "off", "on"),
                        )
                        print(
                            "advanced mask present:",
                            config.get("advanced_motion_regions") is not None,
                        )
                await asyncio.sleep(1)
        if args.live:
            from custom_components.blink_security.devices import devices as discover
            from custom_components.blink_security.liveview import media, open_session

            for group in groups:
                camera = next(discover(blink.homescreen, group), None)
                if not camera or connectivity(camera.lookup(blink.homescreen)) is False:
                    continue
                serial = camera.lookup(blink.homescreen).get("serial")
                print(group, "serial available:", bool(serial), flush=True)
                if not serial:
                    continue
                stream = await open_session(blink, camera, serial)
                print(
                    group,
                    "IMMI TLS:",
                    stream.target.scheme == "immis",
                    "port 443:",
                    stream.target.port == 443,
                )
                try:
                    async with aclosing(media(stream)) as chunks:
                        chunk = await anext(chunks, b"")
                        print(
                            group, "received TS sync byte:", chunk.startswith(b"\x47")
                        )
                except ssl.SSLCertVerificationError as exc:
                    print(group, "TLS verification code:", exc.verify_code)
                await asyncio.sleep(5)
    return 0


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    try:
        raise SystemExit(asyncio.run(main()))
    except Exception as err:
        print("Probe stopped:", type(err).__name__)
        raise SystemExit(1) from None
