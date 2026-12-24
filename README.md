# Blink Security for Home Assistant

An unofficial integration for Blink Mini and Video Doorbell cameras with a Sync Module 2. It adds live view, two-way talk, USB clips, events and settings to Home Assistant. It works through Blink's cloud, not directly over your network, and is not affiliated with Amazon or Blink.

**This is experimental. Keep the Blink app, and do not rely on this for security alerts.**

## What has been tested

| Feature | Status |
| --- | --- |
| Sign-in with a verification code | Works on a real account |
| Live view with sound | Mini confirmed on Home Assistant OS. Doorbell not tested (it was offline) |
| Motion events from USB recordings | Checked against a real Mini and Sync Module 2, minutes after the event |
| Offline camera detection, zones and settings reads | Checked against real devices |
| Motion detection switch, including during live view | Works on a real Mini |
| Snapshots, arm/disarm, clip playback, other settings | Automated tests only |
| Push-to-talk, saving changed motion zones | Automated and browser tests only |
| Instant alerts (push) and doorbell presses | Registration works; **no alert has been seen arriving yet** |
| Live view after Blink ends a session (its help pages say 60 seconds without a subscription) | Simulated only: the WebRTC player resumed at once, the HLS fallback paused 10 seconds or longer |

## Install

You need Home Assistant 2026.10 or newer. Do not run the built-in Blink integration alongside this one: it needs an older version of the same library.

**Home Assistant OS:** open the Terminal & SSH app and paste:

```bash
cd /config && wget -qO- https://github.com/rahulc07/home-assistant-blink/archive/refs/heads/master.tar.gz | tar xz && mkdir -p custom_components && rm -rf custom_components/blink_security && mv home-assistant-blink-master/custom_components/blink_security custom_components/ && rm -rf home-assistant-blink-master && ha core restart
```

Paste the same line again to update.

**HACS:** add `https://github.com/rahulc07/home-assistant-blink` as a custom repository of type Integration, download Blink Security and restart.

Then go to **Settings → Devices & services → Add integration → Blink Security** and sign in. Home Assistant stores session tokens, not your password. Protect your backups, because they contain those tokens.

## Using it

- **Live view:** open the camera. The first picture can take about 10 seconds. The player may start muted. Viewing wakes the camera and uses battery on battery models, and keeps renewing while a player is open, so avoid always-on dashboards.
- **Clips:** Media → Blink Security → USB or Cloud. Playing a USB clip makes the Sync Module upload it through Blink. Clips over 32 MiB are refused, and nothing is deleted or saved automatically.
- **Events:** use each camera's Motion and Doorbell event entities, or the `blink_security_event` bus event with `event_type` (`motion` or `ring`), `camera_key` and `source`.
- **Settings:** motion sensitivity, night vision, audio recording and motion detection. Each change is read back from Blink, and you get an error if it was not confirmed. Blink refuses changes while a camera is streaming, so an open live view pauses for several seconds and then resumes. Live view in the Blink app has to be closed by hand.
- **Privacy mode (Home Assistant only):** hides one camera's picture, live view, snapshots and talk in Home Assistant. It does **not** turn the camera off: the Blink app still works and Blink still records. Blink offers no switch for that. To stop recording, turn off motion detection.

### Events: recordings or alerts

By default, events come from new recordings, checked about every 90 seconds. Expect them a few minutes late. USB recordings are read only while the system is armed (and for 10 minutes after disarming), and they do not say why they started, so **a doorbell press saved to USB appears as `motion`**.

Alerts should be faster and should tell presses from motion. To try them:

1. If you added the integration before version 0.2, open its menu, choose **Reconfigure** and sign in again. Blink appears to send these alerts only to Android-style sign-ins, which 0.2 uses.
2. Choose **Configure** and enter the Firebase API key of the Blink Android app. It is not bundled here; [ha-blink-live-events](https://github.com/CoreyHayward/ha-blink-live-events) publishes it as `google_api_key` in `receiver/firebase-config.default.json`.

This registers Home Assistant with Google and Blink as a notification client. Recordings are still checked, less often, in case an alert goes missing.

## Dashboard cards (administrators only)

Under **Settings → Dashboards → Resources** (turn on advanced mode in your profile), add `/blink_security/blink-talk.js` and `/blink_security/blink-zones.js` as **JavaScript modules**, then reload the browser. Replace `camera.desk` with your camera.

**Push-to-talk** needs HTTPS and microphone permission. Wait for moving video, hold the button to speak, and release to stop. One person at a time, up to 30 seconds. Browsers that cannot capture at 16 kHz (possibly Firefox) are not supported.

```yaml
type: vertical-stack
cards:
  - type: picture-entity
    entity: camera.desk
    camera_view: live
  - type: custom:blink-talk
    entity: camera.desk
```

**Motion zones:** press **Load**, drag to switch areas on or off, then **Save**. Shaded areas are ignored. Compare the result with the Blink app the first time, because the grid's orientation has not been confirmed. Privacy zones are kept but cannot be edited.

```yaml
type: custom:blink-zones
entity: camera.desk
```

## Known limits

- Outdoor, Indoor and XT cameras get snapshots, motion control, events and diagnostics, but no live view, talk or settings.
- A doorbell only takes a new snapshot while its motion detection is on.
- Blink can change its private service at any time and break this.

## Troubleshooting

```bash
ha core logs | grep -iE "blink|go2rtc|stream" | tail -30
```

Remove emails, codes and links before sharing. Account and device numbers in blinkpy's own messages are hidden automatically.

## Development

`pip install -r requirements_test.txt`, then `pytest && ruff check .`. Tests use mocks and synthetic media. [docs/DESIGN.md](docs/DESIGN.md) holds protocol notes and [docs/HARDWARE.md](docs/HARDWARE.md) the hardware checklist. `scripts/probe.py` inspects a real account using `.secrets/`, which Git ignores; never share that folder.

## Credits

Built on [blinkpy](https://github.com/fronzbot/blinkpy). The protocol work of [ha-blink-live-view-proxy](https://github.com/Teethree89/ha-blink-live-view-proxy) (talk), [ha-blink-live-events](https://github.com/CoreyHayward/ha-blink-live-events) (alerts), [blink-camera-relay](https://github.com/centauri/blink-camera-relay) (relay certificate, zones), [ha-blink-live](https://github.com/Derinbay-Labs/ha-blink-live) and [homebridge-blink-security](https://github.com/BitWise-0x/homebridge-blink-security) made this possible.
