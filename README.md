# Blink Security for Home Assistant

Experimental custom integration for Blink Video Doorbell, Mini (Owl) and Sync Module 2. Uses Blink's cloud via blinkpy, not a direct LAN connection. **Mini live view with sound is confirmed on Home Assistant OS; Doorbell video still needs testing.** Keep the Blink app available and do not rely on this preview for security alerts.

## Install

Target: Home Assistant 2026.10 or newer. Back up first. Avoid loading the built-in Blink integration alongside this one because the blinkpy versions may conflict.

- **Manual / HAOS:** Copy `custom_components/blink_security` into `/config/custom_components/` using Samba or SSH. Verify `/config/custom_components/blink_security/manifest.json` exists. Do not copy the entire repository or `.secrets/`.
- **HACS:** Once the integration is published, add `https://github.com/rahulc07/home-assistant-blink` under HACS → Custom repositories as an Integration, then download Blink Security. Use manual installation for unpublished changes.

Restart Home Assistant. Under **Settings → Devices & services → Add integration → Blink Security**, enter your credentials and complete Blink verification. HA stores session tokens separately from any developer login. Protect your HA configuration and backups. Leave the optional Firebase key blank for initial setup. Enable `stream` and `media_source` if not using `default_config`.

## What to expect

- **Discovery:** The developer probe verified sign-in, token reuse and configuration reads on both camera families. HA device and entity behavior still needs user validation. Camera connectivity reports connected, disconnected or unknown based on Blink status. Explicitly offline cameras and controls become unavailable while diagnostics remain visible. Look for camera thumbnails, snapshot controls, system arm/disarm, motion switches and available battery, temperature, signal and storage diagnostics. Polls are not instantaneous.
- **Settings:** Sensitivity, night vision and audio recording appear only for recognized settings. Writes must be confirmed by a fresh read. Test changes only when safe and restore original settings. Motion zones have an experimental editor (below). Privacy zones are preserved but cannot be edited, and there is no privacy shutter.
- **Clips:** Media → Blink Security → Cloud or USB. Playback of USB recordings requests an upload through Blink; this is not local-only. See [hardware checks](docs/HARDWARE.md) for history limits and playback tests.
- **Events:** Listen for `blink_security_event` in Developer Tools; filter `event_type` (`motion` or `ring`), `camera_key` and `source` in automations, or use the event entities. By default events come from new recordings, checked about every 90 seconds, so expect a delay of up to a couple of minutes. USB lists are read only while the system is armed and do not say what started a clip, so **a doorbell press recorded to USB appears as `motion`**. Cloud recordings distinguish the two. For immediate events and reliable rings, opt in to push in the integration options with a compatible Blink Android Firebase API key (none is bundled); polling stops once a push alert has actually arrived. **Tested on a Mini:** two walk-pasts were recorded to USB and listed about 2½ minutes later. **Push did not work:** Google and Blink accepted the registration, but no alert arrived. The likely cause is that blinkpy signs in as an iPhone while these alerts go to Android sign-ins.
- **Live view:** The Mini delivered decodable H.264 video with AAC tracks via a dedicated, pinned Blink relay certificate. Keep `blink-immis.pem` alongside the Python files. The Doorbell was offline during testing. Certificate verification remains enabled. Push-to-talk is experimental; see below.

## Development

Use a virtual environment and `pip install -r requirements_test.txt`, then `pytest && ruff check .`. Tests use mocks and local synthetic media. See [design notes](docs/DESIGN.md) for research, not a list of shipped features.

For authorized device testing only, `.venv/bin/python -m scripts.probe` reads `.secrets/creds` (email and password on separate lines) on first login. Enter the PIN locally. `.secrets/session.json` holds reusable bearer credentials; never share it. A cached session does not fall back to password login. `--mini-only` restricts device requests to Minis. `--live` briefly wakes cameras to check transport without saving footage. Do not retry repeatedly on authentication or service errors. Never post raw account responses, logs containing identifiers, verification codes or stream URLs.

## Experimental push-to-talk (admin only)

Use HTTPS and a browser with microphone permission. Under Settings → Dashboards → Resources (advanced mode), add `/blink_security/blink-talk.js` as a **JavaScript module**; the integration serves the file itself. Reload the browser. Add this manual dashboard card, replacing both entity IDs:

```yaml
type: vertical-stack
cards:
  - type: picture-entity
    entity: camera.desk
    camera_view: live
  - type: custom:blink-talk
    entity: camera.desk
```

Opening this dashboard can start live view. Use a dedicated view for the Mini, not an always-open screen. Wait for moving video. With someone at the camera expecting the test, hold the button to speak and release to stop. If a microphone permission prompt interrupts the first press, grant permission and press again. Use headphones to avoid feedback. Test listening separately by unmuting the player. The microphone uses the active stream; it does not wake the camera independently. One speaker per camera, maximum 30 seconds per press. Leave the dashboard after testing. No microphone recordings are saved by the integration. Browsers that cannot capture at 16 kHz (Firefox may refuse) are not supported.

AAC framing and control messages are tested offline only. Camera speaker output, browser playback and latency still require hardware validation.

## Experimental motion zones (admin only)

Add `/blink_security/blink-zones.js` as a JavaScript module the same way as the talk button, then add a card:

```yaml
type: custom:blink-zones
entity: camera.desk
```

Press **Load**, drag to switch areas on or off, then **Save**. Shaded areas are ignored. Blink accepted an unchanged write from a Mini, but an actual change has not been tested: compare the result with the Blink app after saving, especially that rows and columns line up. Cameras without the newer zone grid show an error.
