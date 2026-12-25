# Blink Security for Home Assistant

> [!CAUTION]
> **This project is fully vibecoded.** An AI wrote all of the code, tests and documentation, and no human has reviewed the code. It signs in to your Blink account and can control your cameras, so read it yourself or use it at your own risk.

> [!WARNING]
> This is experimental and unofficial. It is not made or supported by Blink or Amazon. Keep the Blink app, and do not rely on this for security.

Use your Blink cameras in Home Assistant: live view with sound, push-to-talk, recordings, motion events and camera settings.

[![Add to HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=rahulc07&repository=home-assistant-blink&category=integration)
[![Set up the integration](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=blink_security)

## Install

You need Home Assistant **2026.10 or newer**. Remove Home Assistant's built-in Blink integration first if you use it, because the two need different versions of the same library.

### 1. Get the files

**Option A: one line (Home Assistant OS).** Install the **Terminal & SSH** app, open it, and paste:

```sh
wget -qO- https://raw.githubusercontent.com/rahulc07/home-assistant-blink/master/install.sh | sh
```

It downloads the integration and restarts Home Assistant. [Read the script](install.sh) first if you like.

**Option B: HACS.** Press the **HACS** button above, choose **Download**, then restart Home Assistant.

**Option C: by hand.** Copy `custom_components/blink_security` into the `custom_components` folder next to your `configuration.yaml`, then restart.

### 2. Sign in

Press the **Add integration** button above, or go to **Settings → Devices & services → Add integration** and search for **Blink Security**. Enter your Blink email and password, then the code Blink sends you.

### Updating

Paste the same line again, or update in HACS. You stay signed in.

## What you get

| | |
| --- | --- |
| **Live view** | Video and sound. Open the camera; the first picture can take about 10 seconds, and the player may start muted |
| **Push-to-talk** | Speak through the camera from a dashboard ([set it up](#push-to-talk)) |
| **Recordings** | **Media → Blink Security**, from the Sync Module's USB drive or Blink's cloud |
| **Events** | Motion and doorbell events for automations ([details](#motion-and-doorbell-events)) |
| **Security** | Arm and disarm, and motion detection for each camera |
| **Settings** | Motion sensitivity, night vision, audio recording and [motion zones](#motion-zones) |
| **Status** | Battery, temperature, Wi-Fi, connection and USB storage |
| **Privacy mode** | Hides a camera inside Home Assistant only. **The camera stays on**: the Blink app still works and Blink still records |

Video, events and commands all go through Blink's servers, so this needs an internet connection. Blink offers no local access, even for recordings on your own USB drive.

## Push-to-talk

1. Open a dashboard, press the pencil, then **Add card**.
2. Search for **Blink live view and talk** and pick your camera.
3. Tap the picture to start live view, and wait for moving video.
4. Hold **Hold to talk** to speak, and let go to stop.

The card shows a still picture until you tap it, so opening the dashboard does not wake the camera. Live view ends after two minutes, when you leave the page, or when you press **Stop video**.

If the card is not listed, reload the page. You can also add it as a manual card:

```yaml
type: custom:blink-talk
entity: camera.front_door
```

- **You must open Home Assistant over HTTPS**, for example through Home Assistant Cloud. Browsers block the microphone on plain `http://` addresses, and this includes most local ones.
- Only administrators can talk, one at a time, for up to 30 seconds per press.
- Use Chrome, Edge or Safari. Firefox may not support the required audio format.

## Motion zones

Add the **Blink motion zones** card (administrators only). Press **Load**, drag over the picture to switch areas on or off, then press **Save**. Shaded areas are ignored. Compare the result with the Blink app the first time.

## Motion and doorbell events

Each camera has a **Motion** event entity, and doorbells also have a **Doorbell** one. This automation turns on a light when a camera sees motion:

```yaml
triggers:
  - trigger: state
    entity_id: event.front_door_motion
    not_from: unavailable
    not_to: unavailable
actions:
  - action: light.turn_on
    target:
      entity_id: light.porch
```

There is also a `blink_security_event` bus event with `event_type` (`motion` or `ring`), `camera_key` and `source`.

By default, events come from new recordings, so they arrive **a few minutes late** and only while the system is armed. USB recordings do not say why they started, so **a doorbell press saved to USB appears as motion**.

<details>
<summary><b>Faster alerts (experimental, not reliable yet)</b></summary>

Blink can send alerts directly. In testing it sent them within about a second of the motion, but some arrived only after reconnecting. Recordings are still checked as a backup.

1. If you first signed in before version 0.2, choose **Reconfigure** on the integration and sign in again.
2. Choose **Configure** and enter the Firebase API key of the Blink Android app. It is not included here; [ha-blink-live-events](https://github.com/CoreyHayward/ha-blink-live-events) publishes it as `google_api_key` in `receiver/firebase-config.default.json`.

This registers Home Assistant with Google and Blink as a notification client.

</details>

## What has been tested

| Feature | Mini | Video Doorbell |
| --- | --- | --- |
| Live view | ✅ with sound | ✅ |
| Motion events from USB | ✅ | Not yet |
| Motion detection switch | ✅ | Not yet |
| Push-to-talk | ✅ | ✅ |
| Doorbell press | – | Not yet |
| Snapshots, arming, clip playback, other settings, saving zones | Automated tests only | Automated tests only |

Outdoor, Indoor and XT cameras get snapshots, motion control, events and status, but no live view, talk or settings. None have been tested.

## Good to know

- **Battery:** live view keeps the camera awake. The Blink talk card only starts it when you tap. Other cards set to `camera_view: live` start it every time the dashboard is open, so do not use that setting with battery cameras.
- **Changing settings while watching:** Blink refuses changes during live view, so the video pauses for several seconds. Live view in the Blink app has to be closed by hand.
- **Doorbell snapshots** only work while its motion detection is on.
- **Your account:** Home Assistant stores session tokens, not your password. Its backups contain those tokens, so keep them safe.
- Blink can change its service at any time and break this.

## If something goes wrong

| Problem | Try |
| --- | --- |
| Blink Security is not in the list | Restart Home Assistant and reload the page |
| Live view stays on the still picture | Close the Blink app, wait 10 seconds and open the camera again |
| "Blink is busy" | Close live view in the Blink app |
| "Open Home Assistant over HTTPS" | See [push-to-talk](#push-to-talk) |

To see the log, paste this in Terminal & SSH. Remove emails, codes and links before sharing it.

```sh
ha core logs | grep -iE "blink|go2rtc|stream" | tail -30
```

## Remove

Delete **Blink Security** under Devices & services, then delete the `custom_components/blink_security` folder and restart. You can also remove the Home Assistant sign-in from your account in the Blink app.

## Development

```sh
pip install -r requirements_test.txt
pytest && ruff check .
```

Tests use mocks and synthetic media. [docs/DESIGN.md](docs/DESIGN.md) has the protocol notes and [docs/HARDWARE.md](docs/HARDWARE.md) the hardware checklist. `scripts/probe.py` reads a real account from `.secrets/`, which Git ignores. Never share that folder.

## Credits

Built on [blinkpy](https://github.com/fronzbot/blinkpy), with protocol knowledge from [ha-blink-live-view-proxy](https://github.com/Teethree89/ha-blink-live-view-proxy) (talk), [ha-blink-live-events](https://github.com/CoreyHayward/ha-blink-live-events) (alerts), [blink-camera-relay](https://github.com/centauri/blink-camera-relay) (relay certificate, zones), [ha-blink-live](https://github.com/Derinbay-Labs/ha-blink-live) and [homebridge-blink-security](https://github.com/BitWise-0x/homebridge-blink-security).
