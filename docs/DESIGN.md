# Blink Security for Home Assistant — research & design

> Sections 1–4 are the original research and plan. The README describes what was built.

Domain: `blink_security` (custom integration, HACS). Builds on
[`blinkpy`](https://github.com/fronzbot/blinkpy) `0.26.0` (MIT) for auth, the
device model and the REST API; adds live view, push events, two-way talk and
settings that neither blinkpy nor the core `blink` integration expose.

## 1. Prior art surveyed (Dec 2026)

| Project | Licence | What we learned / reuse |
| --- | --- | --- |
| fronzbot/blinkpy 0.26.0 | MIT | OAuth2 + PKCE login with 2FA (`Auth`, `Blink.send_2fa_code`), token refresh, homescreen/owls/lotus device model, arm/disarm, motion enable, snapshots, clips, local storage manifests, `request_get_config`/`request_update_config`, night vision. `blinkpy.livestream` (PRs #1309–#1311) implements the IMMI transport with the real `liveview_token`; `API.md` "LiveView (current)" documents it. **Used as dependency.** |
| Teethree89/ha-blink-live-view-proxy | MIT | Most complete app-parity project (external proxy + HA integration). Push-to-talk over IMMI: session cmd `0x17` (start audio = 3, stop = 4), audio frames msgtype `0x05` with a 90 kHz timestamp in the sequence field, AAC-LC 16 kHz mono (ffmpeg `-aac_pns 0` required — the camera decoder drops sessions on PNS frames). Latency stats `0x12` seq 1000, 24-byte body. Inline cmd `0x14` (floodlight). Doorbell `snap_picture` only works while motion detection is enabled. Push-to-talk unavailable on `rtsps://` cameras (xt/white). Confirmed audible on Mini (`owl`), catalina, xt2, superior. |
| CoreyHayward/ha-blink-live-events | MIT | Real-time events via **FCM** as the Android app: Firebase installation with Android package/cert headers, GCM checkin + `register3` for `com.immediasemi.android.blink`, token associated via `POST {rest}/clients/{client_id}/update {"notification_key": ...}`. Pushes: `category=media,event_type=button_press` → doorbell press; `category=media,event_type=pir` → motion (doorbell, Mini); `category=motion,event_type=cloud_motion|cam2sm_motion` → motion. Fields `camera`/`target_id`, `network`. Optional receipt `POST {rest}/api/v2/notification` when `return_receipt` set. Validated on lotus, owl, catalina. |
| Derinbay-Labs/ha-blink-live | MIT | In-process relay: camera entity `stream_source` points at a local `127.0.0.1` socket; session opened on first viewer, closed on last. Pattern we follow (HTTP instead of raw TCP so go2rtc and PyAV both accept it). |
| Zaphkiel-Ivanovna/ha-blink-camera | MIT | Add-on rebroadcasting MPEG-TS; H.264 1080p + AAC 16 kHz mono, ~2 Mbit/s, stream copy. |
| lms-aqua/lostblink | GPL-3.0 | Byte-level IMMI/RTSPS docs; 300 s session cap, renew ~20 s early and splice on keyframe; battery budget guidance. **Read for understanding only — no code copied** (licence). |
| BitWise-0x/homebridge-blink-security | MIT | Endpoint map incl. doorbell `/api/v1/.../doorbells/{id}/{config,enable,disable,thumbnail,clip}`, owl config, sirens, programs, notification config; camera settings fields `motion_sensitivity`, `illuminator_enable` (0 off/1 on/2 auto), `video_length`, `early_termination`, `alert_interval`, `record_audio_enable`, `video_quality`, `illuminator_intensity`. |

## 2. Feature feasibility

| Feature | Source / mechanism | Feasibility |
| --- | --- | --- |
| Login + 2FA + reauth | blinkpy `Auth`/`Blink.start()` raises `BlinkTwoFARequiredError`; `blink.send_2fa_code(pin)`; tokens via `auth.login_attributes` stored in the config entry | **High** (same as core integration) |
| Snapshots | blinkpy `snap_picture()` + `get_media()`; doorbell needs motion detection on | **High** |
| Arm/disarm per system | blinkpy `sync.async_arm()` → `alarm_control_panel` | **High** |
| Per-camera motion toggle | blinkpy `async_arm()` on camera (owl/lotus specific endpoints already handled) | **High** |
| Diagnostic sensors | blinkpy attributes: battery, battery voltage, temperature, wifi/sync signal; sync module status, local storage | **High** |
| Night vision / IR | blinkpy `night_vision`/`async_set_night_vision` (catalina/owl: off/on/auto); `illuminator_enable` via config | **High** for supported models |
| Live view (immis — Mini, Doorbell, Outdoor/Indoor, Floodlight) | blinkpy `BlinkLiveStream`: POST liveview → TLS → 122-byte auth → MPEG-TS; we wrap with our own session manager + local HTTP MPEG-TS relay → `Camera.stream_source()`; HA `stream`/go2rtc give HLS/WebRTC | **High** (documented & verified upstream; needs live validation) |
| Live view (rtsps — xt/xt2/white) | `rtsps://` URL returned directly; HA/ffmpeg can open it (cert issues possible) | **Medium** — best effort, not a must-have |
| Motion / doorbell press events | FCM Android push receiver (own implementation on aiohttp + `firebase-messaging` protobufs) + Blink client association; fall back to polling (`last_record`/media list) when push is unavailable | **Medium-High** — proven by ha-blink-live-events; tied to app constants that Blink may rotate |
| Clip history / download | blinkpy `request_media`/`get_videos_metadata` (cloud, subscription) and local storage manifest (Sync Module 2 USB) → HA `media_source` | **High** (cloud), **Medium** (local storage is slow, command based) |
| Two-way talk | IMMI upstream audio on an open live view: session cmd `0x17` start(3)/stop(4), msgtype `0x05` AAC frames; HA ffmpeg binary encodes. Exposed as (a) service `blink_security.talk` (play a URL / TTS through the camera speaker) and (b) bundled Lovelace card with push-to-talk from the browser mic (HTTPS required) | **Medium** — proven by proxy project on owl/catalina/xt2/superior; doorbell (lotus) unconfirmed; impossible over rtsps |
| Motion sensitivity, retrigger, clip length, audio recording | Config GET/POST: catalina `/network/{n}/camera/{c}/config|update`; owl `/api/v1/accounts/{a}/networks/{n}/owls/{c}/config`; doorbell `/api/v1/accounts/{a}/networks/{n}/doorbells/{c}/config` | **Medium** — field names known for catalina/owl; doorbell fields to be confirmed by a read-only probe of the user's account |
| Motion zones | Older API exposes `motion_regions` bitmask (25 regions, 5×5); newer devices use "activity zones". Not documented in surveyed projects | **Low-Medium** — to be discovered via read-only config probe; otherwise documented limitation |
| Privacy mode | App "Privacy" (Mini) / snooze notifications. Snooze: notification config endpoints; Mini privacy toggle field unknown | **Low-Medium** — probe; snooze is achievable |

## 3. Architecture

```
custom_components/blink_security/
  __init__.py          setup/unload, platforms, services
  config_flow.py       user → 2FA → done; reauth; options (scan interval, push on/off, live-view limits)
  coordinator.py       DataUpdateCoordinator wrapping blinkpy Blink.refresh() (≥ 60 s), token persistence
  entity.py            base entities / device info
  camera.py            snapshots + stream_source() → live view relay
  liveview.py          LiveViewManager: one Blink session per camera, fan-out to N HTTP viewers, idle shutdown, 300 s renew, talk channel
  immi.py              IMMI framing helpers (outbound audio / session commands) layered on blinkpy.livestream
  talk.py              ffmpeg → AAC ADTS → IMMI audio frames; service + websocket/HTTP push-to-talk endpoint
  push.py              FCM Android registration + MCS listener → dispatcher → event entities + bus event `blink_security_event`
  event.py             event entities: doorbell (`ring`), motion (`motion`)
  binary_sensor.py     motion (auto-off), doorbell ding, online/battery-low
  alarm_control_panel.py  per sync module/network
  switch.py            motion detection, privacy/snooze (where supported)
  select.py            night vision mode, motion sensitivity (if enum), video quality
  number.py            motion sensitivity / retrigger / clip length (numeric)
  sensor.py            battery, temperature, wifi, sync signal, last event, storage
  button.py            snapshot, record clip, (re)start live view
  media_source.py      clip browser: cloud media + local storage
  diagnostics.py       redacted diagnostics
  frontend/blink-talk-card.js  optional push-to-talk Lovelace card
```

Key decisions:
- **In-process, no add-on/proxy** — HACS-only install; HA's own ffmpeg/go2rtc do the rest.
  Because: the user asked for an HA plugin; the proxy architecture is the main
  pain point reported by the proxy project (token ownership, two installs).
- **HTTP MPEG-TS relay on 127.0.0.1 with an unguessable path** instead of raw TCP — accepted by PyAV (HA `stream`) and go2rtc (WebRTC), lets several viewers share one Blink session (saves battery/quota).
- **Live view is on-demand only** with an idle timeout and a per-camera session cap; never auto-started (battery).
- **Push via FCM is optional** (option flag, default on) with polling fallback so a Blink change can't break the rest of the integration.
- **Settings use blinkpy's raw request helpers** where it lacks a typed API; unknown model fields are hidden rather than guessed.
- No credentials, tokens, serials or captures in the repo; fixtures sanitised.

## 4. Live validation plan (needs the user)

1. Read-only probe script (`scripts/probe.py`, credentials from env, output redacted, not committed) dumping camera/owl/doorbell config keys → confirms settings/motion zone/privacy fields.
2. Session A: login/2FA, entities, arm/disarm, motion toggle, snapshots.
3. Session B: live view on Doorbell and Mini (HLS + WebRTC), concurrent viewers, renew past 300 s.
4. Session C: doorbell press + motion pushes; clip browser; talk (TTS service + card) on Mini and Doorbell.

## Numeric IMMIS relay trust

`custom_components/blink_security/blink-immis.pem` is Amazon/Blink public certificate data, not a private key. Source: [centauri/blink-camera-relay certificate and provenance](https://github.com/centauri/blink-camera-relay/tree/main/bridge/certificates). That project reports verifying the signed Android APK and matching its embedded public certificate. We checked the DER SHA-256 `b1bfa71ba445f0de14172a1382db19e8848f93b850eb78bd13fdabc1be7e2481` against the published fingerprint and successfully tested a Mini. Valid through 2039-01-17. Only authenticated API-provided numeric IMMIS endpoints use this dedicated context, with required TLS verification, the Blink `*.immedia-semi.com` identity and an exact leaf pin checked before sending the header. DNS endpoints use normal public trust. Never install this certificate globally. Review provenance and update tests before any pin rotation.

## Motion and privacy zones (read and unchanged write verified on a Mini)

`GET /api/v2/accounts/{account}/networks/{network}/owls/{id}/zones` returned HTTP 200 on a Mini reporting `zone_version: v2`. Endpoint and field names came from centauri/blink-camera-relay (MIT), which only reads it.

- Grid: `basic_zone_columns`/`basic_zone_rows` 8×8, each split `sub_zone_columns`/`sub_zone_rows` 2×2, so `zone_mask` holds 256 integers (16×16). Every cell was `1` on a camera with no zones configured, so `1` probably means "detect motion here". Row order is assumed, not confirmed.
- `privacy_zones`: list of rectangles (`x`, `y`, `w`, `h` per the relay project); empty on this camera, so units are unconfirmed.
- The older `motion_regions` field was `0` on the same camera and must not be used for v2 zones.
- `POST` to the same URL with the whole document returned HTTP 200 and a `command`; an identical-value write left the zones unchanged. A changed mask is still untested.

## Push finding (Mini, Dec 2026)

Registration and `clients/{id}/update` both succeeded and the FCM connection stayed up, but two motion recordings produced no alert. blinkpy authorizes with the `ios` OAuth client; ha-blink-live-events, where push works, uses a separate `android` sign-in. Likely but unproven cause. The integration now signs in with the `android` client: sign-in, refresh, device list, live view, zones and push association all work with it, and Blink sent two real `media`/`pir` alerts within about a second of motion. The open connection did not deliver them; both arrived immediately after reconnecting. The likely cause is in `firebase_messaging`: when a connection died quietly, it kept reading the dead connection, counted three errors and stopped for good. `push.Receiver` replaces that loop. A waiting `media`/`button_press` alert was also received, so presses are distinct from motion. Live delivery with the new loop has not been observed yet. The homescreen `Client-Id` header can hold the hardware UUID; the numeric ID is in `/api/v2/users/info`.

## Sessions and retries

A Mini sometimes accepts a live view and closes it before any media, so the relay retries up to three times while a viewer waits (both go2rtc 1.9.14 and Home Assistant's stream worker waited at least 15 seconds for a slow source). `hassfest` for 2026.10.4 reports only that `blinkpy==0.26.0` differs from the version pinned by the core `blink` integration; the live-view code needs 0.26.
