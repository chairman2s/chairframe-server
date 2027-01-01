# OLED panels: burn-in care (plan)

**Status: a plan, nothing here is built yet.** It started with the Samsung S90F
([research](research/samsung-tizen-screensaver.md)), but it is written for any screen that burns in: an OLED TV, an
OLED frame or tablet, and the plasma or old LCD we might get. The EO1 and the e-ink frame do not need it.

## Why it needs its own setting

A photo frame is the worst case for an OLED: the same picture, a clock in the same corner, hours a day. The TV's own
defence is a screensaver that comes after about 2 minutes of a still picture, and then dims the picture. A frame that
hides that screensaver (the TV app will have to) takes over the job of protecting the panel.

That is a property of the **panel**, not of the device type. An LCD frame and an OLED TV are both "LCD frame" to the
server today, and a future OLED Android frame would be too. So it should be a switch on the device, not a new type.

## The plan

1. **A "Burns in (OLED)" switch per device** in the web UI, next to the features. Off by default. The server sends it
   in the frame state, so every player (the web page, the Android app, the TV app) can follow it.
2. **Shorter display time.** With the switch on, no picture stays longer than 2 minutes (a setting, 30 s to 5 min),
   whatever the device's display time says, and pictures change with a crossfade.
3. **Nothing stays in one place.** The clock, weather and captions are dimmer and move further and more often than on
   an LCD. No fixed black bars: a picture of the wrong shape gets a dark, blurred copy of itself behind it.
4. **Keep the TV's own saver away only where we must.** On Samsung Tizen, a hidden, muted, looping black video behind
   the pictures (bundled in the app, a few KB), with `setScreenSaver(OFF)` kept too. Only when the switch is on.
5. **Rest.** Night hours turn the screen black or off on an OLED, instead of a dim picture. Home Assistant turns
   the TV off when nobody is home, since the video may stop the TV switching itself off, and standby lets the panel
   run its own compensation.
6. **Home Assistant opens it.** When the TV has been on and idle for some minutes, HA opens ChairFrame. This is the
   "screensaver" a TV will not let an app be. A sensor on the TV's REST API says whether ChairFrame is in front.

## To test first, on the S90F

- One still picture, no video: how long until Samsung's screensaver comes?
- The same with the hidden video, 20 minutes or more: no screensaver, and does the picture fade?
- Left for 4 hours or more with the video: does the TV still switch itself off?
- Which way HA can open a developer-mode app: `play_media` with type `app`, `NATIVE_LAUNCH`, or a REST POST.

## Not doing

- Becoming the TV's real screensaver, Ambient Mode or Art Mode: no TV we have lets an app do that
  (see the research).
- Pressing remote keys from HA every minute to keep the screensaver away: only if the video fails.
