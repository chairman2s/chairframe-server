# Panel types: what each one needs

A frame's **device type** (EO1, LCD frame, e-ink frame, see [`play.md`](play.md)) says how it gets pictures. The
**panel** says what the pictures do to the screen, and how they look on it. Two frames of the same type can have very
different panels: an Android LCD frame and an OLED TV are both "LCD frame" to the server today.

This page lists what to think about for each panel. Only the e-ink part is built (in [`bloomin8.md`](bloomin8.md)).
The rest is a plan. Start with the OLED section, because the Samsung S90F needs it now.

## The questions, for any panel

- **Burn-in:** does a picture that stays too long leave a mark, and does the mark go away?
- **Black:** is black really off (OLED, e-ink), or a lit grey (LCD)? This decides how night hours should look.
- **Change:** how fast can it change, and what does a change cost (a flash, power, wear)?
- **Colour:** how many colours, and do pictures need preparing for it (brighter, dithered)?
- **Viewing angle:** a frame on a wall is seen from the side and from below.
- **Light:** does it make its own light, or does it need the room's light (e-ink)?

## Quick guide

- **OLED:** burns in. True black. Changes are free. Needs the care plan below.
- **LCD, IPS:** no lasting burn-in. Black glows grey. Wide viewing angle, so good on a wall. Most frames and tablets.
- **LCD, VA:** like IPS, but with deeper black and narrower angles: colours wash out from the side.
- **LCD, TN:** cheap, poor angles. Fine on a desk, poor on a wall.
- **Mini-LED or local dimming (Samsung "QLED" and "Neo QLED"):** an LCD with a backlight in zones. A small bright
  clock on black can glow a halo around it.
- **E-ink, monochrome:** greys only. Each change flashes, and greys need dithering. Uses no power while still.
- **E-ink, colour (for example Spectra 6 on the Bloomin8):** a few inks only. A change takes many seconds and flashes.
  Pictures look darker and duller than on a screen.

"TFT" is not a panel of its own: it is the thin-film transistor layer behind almost every LCD and OLED. A frame sold
as "TFT" is nearly always a TN or IPS LCD; check which one.

## OLED

**Status: a plan, nothing here is built yet.** It started with the Samsung S90F
([research](research/samsung-tizen-screensaver.md)). It also covers an OLED frame or tablet, and a plasma or older
LCD with lasting image retention.

A photo frame is the worst case for an OLED: the same picture and a clock in the same corner, hours a day. The TV's own
defence is a screensaver that comes after about 2 minutes of a still picture, and it also dims still content. A frame
that hides that screensaver (the TV app will have to) takes over the job of protecting the panel.

1. **A panel setting per device** in the web UI (see [the plan for all panels](#a-panel-setting)). "OLED" switches on
   the rest of this list, and the server sends it in the frame state so every player can follow it: the web page,
   the Android app and the TV app.
2. **Shorter display time.** No picture stays longer than 2 minutes (a setting, 30 s to 5 min), whatever the device's
   display time says, and pictures change with a crossfade.
3. **Nothing stays in one place.** The clock, weather and captions are dimmer, and they move further and more often
   than on an LCD. No fixed black bars: a picture of the wrong shape gets a dark, blurred copy of itself behind it.
4. **Keep the TV's own saver away only where we must.** On Samsung Tizen, play a hidden, muted, looping black video
   behind the pictures. It is bundled in the app and a few KB. Keep `setScreenSaver(OFF)` too.
5. **Rest.** On an OLED, night hours turn the screen black or off instead of showing a dim picture. Home Assistant
   turns the TV off when nobody is home: the video may stop the TV switching itself off, and standby lets the panel
   run its own compensation.
6. **Home Assistant opens it.** When the TV has been on and idle for some minutes, HA opens ChairFrame. This is the
   "screensaver" a TV will not let an app be. A sensor on the TV's REST API says whether ChairFrame is in front.

To test first, on the S90F:

- One still picture, no video: how long until Samsung's screensaver comes?
- The same with the hidden video, for 20 minutes or more: does the screensaver stay away, and does the picture fade?
- Left for 4 hours or more with the video: does the TV still switch itself off?
- Which way can HA open a developer-mode app: `play_media` with type `app`, `NATIVE_LAUNCH`, or a REST POST?

Not doing:

- Becoming the TV's real screensaver, Ambient Mode or Art Mode. No TV we have lets an app do that (see the research).
- Sending remote keys from HA every minute to keep the screensaver away. Only if the video fails.

## LCD (IPS, VA, TN)

No lasting burn-in to plan for: a mark left by a long still picture fades within minutes to hours. What matters:

- **Night:** a black picture still glows, because the backlight is on. At night, turn the backlight down or the screen
  off (the Android app's night hours already do this), rather than showing black.
- **Dark pictures:** they look grey and flat, especially on IPS in a dark room ("IPS glow"). A slightly darker room
  setting at night helps more than a black background.
- **Local dimming:** keep overlays small and not pure white on black, or the zones glow around them.
- **Angle:** on VA and TN, a frame hung high looks washed out. Tilt it, or prefer IPS.

## E-ink, monochrome

- **Pictures:** convert to greys and dither on the server (16 greys at most on most panels). Raise contrast; fine detail
  and faces in shadow get lost.
- **Changes:** every change flashes, and a partial refresh leaves ghosts, so do a full refresh now and then. Change
  rarely: minutes to hours, not seconds.
- **No video, animation, clock seconds or notifications.** The e-ink type already says so in the web UI.
- **Power:** a still picture costs nothing, so a battery frame should sleep between changes. How often it wakes sets
  the battery life.

## E-ink, colour

What [`bloomin8.md`](bloomin8.md) already does: pictures a little brighter and stronger in colour, because the panel has
no light of its own, and the frame makes the dots for its inks itself. Also:

- **Few colours:** skin tones, skies and gradients band. Pictures with strong, flat colour work best; an album made for
  e-ink is worth having.
- **Slow and visible changes:** a change takes many seconds and flashes through the inks, so once an hour or a few
  times a day is plenty.
- **Cold:** colour e-ink gets slower and duller in a cold room.

## A panel setting

When this is built: a **Panel** choice on each device (OLED, LCD, e-ink monochrome, e-ink colour), next to its type.
It defaults from the type (e-ink for e-ink frames, LCD for the rest), and the server sends it in the frame state. What
each panel changes (display time limits, overlays, night behaviour, picture preparation) follows from the sections
above. Add a panel only when a real frame needs it.
