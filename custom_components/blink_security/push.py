"""Optional Android push transport. Never forward raw notification content."""

import asyncio
import base64
import json
import logging
import secrets
import time
from collections import deque

from blinkpy import api
from firebase_messaging.const import MCS_HOST, MCS_PORT
from firebase_messaging.fcmpushclient import (
    FcmPushClient,
    FcmPushClientConfig,
    FcmPushClientRunState,
)
from firebase_messaging.fcmregister import FcmRegisterConfig
from firebase_messaging.proto.android_checkin_pb2 import AndroidCheckinProto
from firebase_messaging.proto.checkin_pb2 import (
    AndroidCheckinRequest,
    AndroidCheckinResponse,
)
from firebase_messaging.proto.mcs_pb2 import (
    Close,
    DataMessageStanza,
    HeartbeatPing,
    LoginResponse,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util.ssl import get_default_context

from .auth import ANDROID
from .const import DOMAIN
from .devices import devices

_LOGGER = logging.getLogger(__name__)
PACKAGE = "com.immediasemi.android.blink"
CERT = "65902c52c99a37502bdd4f342db2180c4c73b578"
PROJECT = "blink-6c1ea"
SENDER = "351117235468"
APP = f"1:{SENDER}:android:14fb3ef63df2a7c2"
CLIENT = "android-min-sdk/23 fire-core/20.0.0 fire-installations/17.0.0 fire-fcm/22.0.0"
GOOGLE = "https://android.clients.google.com"


async def register(session, key):
    """Obtain installation and Android checkin credentials for this entry only."""
    fid = bytearray(secrets.token_bytes(17))
    fid[0] = 112 | (fid[0] & 15)
    async with session.post(
        f"https://firebaseinstallations.googleapis.com/v1/projects/{PROJECT}/installations",
        headers={
            "X-Android-Package": PACKAGE,
            "X-Android-Cert": CERT,
            "x-goog-api-key": key,
            "x-firebase-client": CLIENT,
            "x-firebase-client-log-type": "3",
        },
        json={
            "fid": base64.urlsafe_b64encode(fid).decode()[:22],
            "appId": APP,
            "authVersion": "FIS_v2",
            "sdkVersion": "a:17.0.0",
        },
        allow_redirects=False,
    ) as resp:
        resp.raise_for_status()
        installation = (await resp.json())["authToken"]["token"]
    request = AndroidCheckinRequest(
        locale="en_US",
        time_zone="GMT",
        version=3,
        checkin=AndroidCheckinProto(type="DEVICE_ANDROID_OS"),
    )
    async with session.post(
        f"{GOOGLE}/checkin",
        data=request.SerializeToString(),
        headers={"Content-Type": "application/x-protobuffer"},
        allow_redirects=False,
    ) as resp:
        resp.raise_for_status()
        identity = AndroidCheckinResponse.FromString(await resp.read())
    if not identity.android_id or not identity.security_token:
        raise ValueError("Missing Android identity")
    device, secret = str(identity.android_id), str(identity.security_token)
    form = {
        "app": PACKAGE,
        "cert": CERT,
        "device": device,
        "sender": SENDER,
        "X-subtype": SENDER,
        "X-scope": "*",
        "X-gms_app_id": APP,
        "X-Goog-Firebase-Installations-Auth": installation,
        "X-Firebase-Client": CLIENT,
        "X-Firebase-Client-Log-Type": "1",
        "X-osv": "29",
        "X-cliv": "fiid-21.1.1",
        "X-gmsv": "220217001",
        "app_ver": "1",
        "X-app_ver": "1",
        "X-app_ver_name": "1",
        "target_ver": "31",
    }
    async with session.post(
        f"{GOOGLE}/c2dm/register3",
        data=form,
        headers={"Authorization": f"AidLogin {device}:{secret}"},
        allow_redirects=False,
    ) as resp:
        resp.raise_for_status()
        name, _, token = (await resp.text()).strip().partition("=")
    if name != "token" or not token:
        raise ValueError("Push registration rejected")
    return {"android_id": device, "security_token": secret, "token": token}


async def client_id(blink) -> str:
    """Return the numeric Blink client that owns this session.

    The homescreen Client-Id header can hold the hardware UUID instead.
    """
    value = str(blink.auth.client_id)
    if not value.isdecimal():
        info = await api.http_get(blink, f"{blink.urls.base_url}/api/v2/users/info")
        info = info if isinstance(info, dict) else {}
        if str(info.get("account_id")) != str(blink.account_id):
            raise ValueError("Missing Blink account details")
        value = str(info.get("client_id"))
    if not value.isdecimal():
        raise ValueError("Missing Blink client ID")
    return value


class Receiver(FcmPushClient):
    """Receive Blink's plain Android messages, and stay connected.

    The library stops for good when a connection dies quietly: it keeps reading
    the dead connection while opening the next one and counts each read as an
    error. So its connection handling is replaced here by one simple loop.
    """

    IDLE: float = 30  # Seconds without a message before asking whether Google is there.
    REPLY: float = 10  # Seconds to wait for that answer, a connection or a login.
    MAX_DELAY: float = 300

    def __init__(self, callback, fcm_config, credentials=None):
        super().__init__(
            callback,
            fcm_config,
            credentials,
            config=FcmPushClientConfig(
                server_heartbeat_interval=None, abort_on_sequential_error_count=None
            ),
        )

    async def start(self):
        self.stopping_lock = asyncio.Lock()
        self.do_listen = True
        self.tasks = [asyncio.create_task(self._listen())]

    async def _reset(self):
        raise ConnectionError("Could not send the login")

    async def _listen(self):
        loop = asyncio.get_running_loop()
        delay = 1
        while self.do_listen:
            began = loop.time()
            try:
                await self._run_connection()
            except Exception as err:
                _LOGGER.debug("Alert connection ended (%s)", type(err).__name__)
            finally:
                self.run_state = FcmPushClientRunState.RESETTING
                if writer := self.writer:
                    self.writer = None
                    # A polite close waits 30 seconds for a dead connection.
                    writer.transport.abort()
            if not self.do_listen:
                return
            if loop.time() - began > 60:
                delay = 1
            await asyncio.sleep(delay)
            delay = min(delay * 2, self.MAX_DELAY)

    async def _next_message(self):
        read = asyncio.create_task(self._receive_msg())
        try:
            started = self.is_started()
            done, _ = await asyncio.wait(
                {read}, timeout=self.IDLE if started else self.REPLY
            )
            if not done and started:
                await self._send_heartbeat()
                done, _ = await asyncio.wait({read}, timeout=self.REPLY)
            if not done:
                raise TimeoutError
            return read.result()
        finally:
            read.cancel()

    async def _run_connection(self):
        async with asyncio.timeout(self.REPLY):
            self.reader, self.writer = await self._open_connection(
                MCS_HOST, MCS_PORT, get_default_context()
            )
        await self._login()
        while self.do_listen:
            message = await self._next_message()
            self.input_stream_id += 1
            if isinstance(message, LoginResponse):
                if str(message.error):
                    _LOGGER.debug("Google rejected the alert sign-in")
                    self.do_listen = False
                    return
                self.run_state = FcmPushClientRunState.STARTED
            elif isinstance(message, DataMessageStanza):
                try:
                    self._handle_data_message(message)
                except Exception as err:
                    _LOGGER.debug("Alert not understood (%s)", type(err).__name__)
                if message.persistent_id:
                    # Listed at the next login, so Google does not send it again.
                    self.persistent_ids = [
                        *self.persistent_ids[-99:],
                        message.persistent_id,
                    ]
                    await self._send_selective_ack(message.persistent_id)
            elif isinstance(message, HeartbeatPing):
                await self._handle_ping(message)
            elif isinstance(message, Close):
                return

    def _handle_data_message(self, msg):
        if getattr(msg, "from") != SENDER or msg.category != PACKAGE:
            return
        if msg.sent and abs(time.time() - msg.sent / 1000) > 180:
            return
        sent = msg.sent / 1000 if msg.sent else None
        fields = {item.key: item.value for item in msg.app_data}
        payload = {}
        for field in ("data", "payload", "message", "notification"):
            if value := fields.get(field):
                try:
                    nested = json.loads(value)
                except (ValueError, RecursionError):
                    continue
                if isinstance(nested, dict):
                    payload.update(nested)
        self.callback({**payload, **fields}, msg.persistent_id or msg.id, sent)


class ActivityFeed:
    def __init__(self, coordinator, entry):
        self.coordinator = coordinator
        self.entry = entry
        self.signal = f"{DOMAIN}_{entry.entry_id}_activity"
        self.seen = deque(maxlen=256)
        self.receiver = None
        self.delivered = False
        self.history = {}
        self.retry_after = 0.0
        self.wanted = False

    @callback
    def receive(self, payload, message_id, sent=None):
        category, event = payload.get("category"), payload.get("event_type")
        if category == "media" and event == "button_press":
            kind = "ring"
        elif (
            category == "motion" and event in ("cloud_motion", "cam2sm_motion")
        ) or event in ("pir", "cv_motion"):
            kind = "motion"
        else:
            return
        account = payload.get("account_id", self.entry.unique_id)
        if str(account) != self.entry.unique_id:
            return
        self._send_receipt(payload)
        data = self.coordinator.data
        target = str(payload.get("camera") or payload.get("target_id"))
        matches = [
            d
            for d in devices(data)
            if str(d.id) == target
            and str(d.network) == str(payload.get("network", d.network))
            and (kind != "ring" or d.group == "doorbells")
        ]
        if len(matches) > 1:
            matches = [
                d
                for d in matches
                if d.lookup(data).get("name") == payload.get("camera_name")
            ]
        if len(matches) != 1:
            return
        camera = matches[0]
        key = (camera, kind, message_id)
        if message_id:
            if key in self.seen:
                return
            self.seen.append(key)
        self.delivered = True
        self.report(camera, kind, "push", sent or time.time())

    @callback
    def _send_receipt(self, payload):
        """Tell Blink the alert arrived, when it asks, as its app does."""
        transaction = payload.get("unique_id")
        if not transaction or str(payload.get("return_receipt")).lower() not in (
            "1",
            "true",
            "yes",
        ):
            return
        blink = self.coordinator.blink

        async def send():
            try:
                async with asyncio.timeout(15):
                    response = await blink.auth.query(
                        url=f"{blink.urls.base_url}/api/v2/notification",
                        headers=blink.auth.header,
                        reqtype="post",
                        json_resp=False,
                        data=json.dumps(
                            {"transaction_id": str(transaction), "status": "RECEIVED"}
                        ),
                    )
                    if response is not None:
                        response.release()
            except Exception as err:
                _LOGGER.debug("Alert receipt not sent (%s)", type(err).__name__)

        self.entry.async_create_background_task(
            self.coordinator.hass, send(), "Blink alert receipt"
        )

    @callback
    def report(self, camera, kind, source, when):
        """Emit activity once, though alerts and recordings both describe it."""
        history = self.history.setdefault(camera, deque(maxlen=32))
        for known, other, at in history:
            # Recordings cannot always tell a press from motion, so a press
            # covers the motion next to it but not the other way round.
            if other != source and abs(at - when) < 60 and kind in (known, "motion"):
                return False
        history.append((kind, source, when))
        self.emit(camera, kind, source)
        return True

    @callback
    def emit(self, camera, kind, source):
        hass = self.coordinator.hass
        async_dispatcher_send(hass, self.signal, camera, kind, source)
        hass.bus.async_fire(
            f"{DOMAIN}_event",
            {
                "config_entry_id": self.entry.entry_id,
                "camera_key": camera.key,
                "event_type": kind,
                "source": source,
            },
        )

    @property
    def delivering(self):
        """True once Blink has really sent an alert over this connection.

        Google can accept the connection while Blink never uses the token, so
        being connected is not enough to relax the check for recordings.
        """
        return (
            self.delivered and self.receiver is not None and self.receiver.is_started()
        )

    async def revive(self):
        """Retry, at most hourly, a failed start or a connection Google ended."""
        now = self.coordinator.hass.loop.time()
        if not self.wanted or now < self.retry_after:
            return
        if self.receiver:
            # The receiver reconnects by itself unless Google rejects it.
            alive = not any(task.done() for task in self.receiver.tasks)
            if self.receiver.do_listen and alive:
                return
            await self.stop()
            self.delivered = False
            # A rejected identity stays rejected, so make a new one.
            data = {k: v for k, v in self.entry.data.items() if k != "push"}
            self.coordinator.hass.config_entries.async_update_entry(
                self.entry, data=data
            )
        self.retry_after = now + 3600
        await self.start()

    async def start(self):
        key = self.entry.options.get("firebase_api_key")
        if not key:
            return
        if self.entry.data.get("oauth_client") != ANDROID:
            _LOGGER.warning(
                "Blink sends alerts only to Android-style sign-ins. Choose "
                "Reconfigure on the Blink Security entry and sign in again"
            )
            return
        self.wanted = True
        hass = self.coordinator.hass
        auth = self.coordinator.blink.auth
        try:
            async with asyncio.timeout(30):
                client = await client_id(self.coordinator.blink)
                state = self.entry.data.get("push")
                if not state:
                    state = await register(async_get_clientsession(hass), key)
                    hass.config_entries.async_update_entry(
                        self.entry, data={**self.entry.data, "push": state}
                    )
                response = await auth.query(
                    url=f"{self.coordinator.blink.urls.base_url}/clients/{client}/update",
                    headers={**auth.header, "Client-Id": client},
                    reqtype="post",
                    json_resp=False,
                    data=json.dumps(
                        {
                            "notification_key": state["token"],
                            "client_name": "Home Assistant",
                            "app_version": "60.0 (29834864)",
                            "os_version": "14",
                        }
                    ),
                )
                if response is None:
                    raise ValueError("No client response")
                response.release()
                if not 200 <= response.status < 300:
                    raise ValueError("Client update rejected")
                receiver = Receiver(
                    self.receive,
                    FcmRegisterConfig(PROJECT, APP, key, SENDER),
                    credentials={"gcm": state},
                )
                await receiver.start()
                self.receiver = receiver
        except Exception as err:
            # Third party errors may contain the registration token or payload.
            _LOGGER.warning(
                "Blink push unavailable (%s); trying again later", type(err).__name__
            )

    async def stop(self):
        if receiver := self.receiver:
            self.receiver = None
            await receiver.stop()
            await asyncio.gather(*receiver.tasks, return_exceptions=True)
