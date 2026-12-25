# Hardware checklist

Report the camera model, the feature, pass or fail, and any error with personal details removed. Stop after repeated sign-in or rate-limit errors.

Done:

- [x] Mini: sign-in, live view with sound on Home Assistant OS
- [x] Mini: motion recorded to USB is listed and matched to the camera
- [x] Mini: zones read, and written back unchanged
- [x] Mini: motion events seen in Home Assistant; motion switch during live view
- [x] Doorbell: live view on Home Assistant OS
- [x] Mini and Doorbell: 7 seconds of silent talk audio accepted without ending the video

Remaining, safe at any time:

- [ ] Leave live view open for 6 minutes. Note when it stops and whether it resumes by itself
- [ ] Media → Blink Security → USB: play a clip and seek in it
- [ ] Refresh snapshot
- [ ] Privacy mode: the picture and live view disappear in Home Assistant and come back

Remaining, change something (note the original value and restore it):

- [ ] Night vision, motion sensitivity, record audio: compare with the Blink app
- [ ] Motion zones: switch off one corner, save, and compare the position with the Blink app
- [ ] Arm and disarm, only when it is safe
- [ ] Push-to-talk, with someone at the camera expecting it
- [ ] Alerts: Reconfigure, enter the key, turn on motion detection and walk past. The event's `source` should be `push`
- [ ] Doorbell: talk, a press (`ring`) and motion
