"""Inspect available Blink settings without requesting media or changing devices.

Run with .venv/bin/python scripts/probe.py. Use .secrets/creds (email and
password on separate lines) or BLINK_USERNAME and BLINK_PASSWORD. Write a
fresh PIN to .secrets/pin only when prompted. No session is saved.
"""

import asyncio
import logging
import os
from pathlib import Path

from aiohttp import ClientSession, ClientTimeout
from blinkpy.auth import Auth, BlinkTwoFARequiredError
from blinkpy.blinkpy import Blink

SECRETS = Path(__file__).resolve().parents[1] / ".secrets"
PIN = SECRETS / "pin"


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
    SECRETS.mkdir(mode=0o700, exist_ok=True)
    if PIN.exists():
        print("Remove stale .secrets/pin before starting.")
        return 1
    async with ClientSession(timeout=ClientTimeout(total=30)) as session:
        blink = Blink(session=session)
        auth = blink.auth = Auth(credentials(), no_prompt=True, session=session)
        try:
            await auth.startup()
        except BlinkTwoFARequiredError:
            if not await auth.complete_2fa_login(await wait_pin()):
                print("PIN not accepted. Stopping.")
                return 1
        if not auth.account_id or not auth.region_id:
            print("No account details. Stopping.")
            return 1
        blink.setup_urls()
        await blink.get_homescreen()
        for group in ("sync_modules", "doorbells", "owls"):
            devices = blink.homescreen.get(group) or []
            print(group, len(devices))
            for device in devices:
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
                        describe(await response.json())
                await asyncio.sleep(1)
    return 0


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    try:
        raise SystemExit(asyncio.run(main()))
    except Exception as err:
        print("Probe stopped:", type(err).__name__)
        raise SystemExit(1) from None
