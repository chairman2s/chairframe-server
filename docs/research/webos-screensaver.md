# Research: an LG webOS TV as a second eo1bian screen (screensaver or ambient app)

Researched 2026-12-04. Question: can a third-party app replace, or act as, the screensaver on an LG webOS TV, so the
TV shows art from ChairFrame-Server ([`frame-contract.md`](../frame-contract.md), [`design.md`](../design.md))
when it would otherwise idle? The TV model is unknown, so answers are given per webOS version and year.

Naming: LG's marketing names and internal versions differ. webOS 22 = 7.x, 23 = 8.x, 24 = 9.x, 25 = 10.x,
26 = 11.x [24][30]. Through webOS 6, the marketing and internal numbers match. Older TVs can be upgraded to newer
webOS versions; for example, a 2022 B2 runs webOS 25 [22].

Claims marked **(unverified)** come only from a forum, blog, issue comment or my own inference, not from the
source that owns the fact.

## Short answer

- **Stock webOS has no official way for an app to *be* the screensaver.** LG documents only appinfo.json flags
  that change how the stock screensaver treats your app while it is in front. On OLED with webOS 5+,
  `screenSaverProperties.preferredType: 3` + `useGalleryMode: true` makes a gallery app dim gradually and puts
  the screensaver off for 30 minutes [1][2]. None of LG's own idle features can show LAN/HTTP content:
  Always Ready, Gallery and Gallery+ show built-in art, or photos from USB, LG ThinQ or Google Photos [14][15].
- **Replacing the real screensaver needs root.** Homebrew projects do it by bind-mounting their own code over
  the system app `com.webos.app.screensaver`:
  - webosbrew `custom-screensaver` (QML, webOS 5–23) [20][21][22].
  - `custom-screensaver-aerial`, which already **streams videos over HTTP** on webOS 3–23, 25 and 26. Its
    webOS 25/26 version is a plain web page. A report of it on webOS 24 says it doesn't work [24].

  Rooting depends entirely on the firmware. On current firmware, most of the older exploits are patched. The
  newest tool, ManifestBro (Nov 2026), claims webOS 5.3–11.2 with no Developer Mode needed [33]. SlopBro was
  patched on webOS 10/11 around 2026-10-10 [32]. Check [CanI.RootMy.TV](https://cani.rootmy.tv) [34].
  *Confidence: high for the mechanism, medium for whether rooting is possible on any given TV today.*
- **Without root, the realistic option is an "ambient" web app** that you start yourself (or that Home Assistant
  or eo1bian start over the LAN with SSAP [40]). It runs full screen and fends off the stock screensaver:
  - With LG's official Type 3 flag, which only works on OLED with webOS 5+ and dims the screen [2].
  - Or with the **undocumented** Luna call `com.webos.service.tvpower/power/registerScreenSaverRequest`, used
    by Kodi, Immich TV and others [35][36][37].

  Installing it needs Developer Mode (a session of up to 1000 h, renewable; apps are removed when it lapses
  [3][4][27]), or publication in the LG Content Store (Seller Lounge account and LG QA review [19]).
  *Confidence: high for the installation side, medium for the screensaver veto (undocumented API).*
- **Recommendation:** build a small web app, "eo1bian TV", that polls `/api/frame/state` for a **landscape
  screen profile**. Run it in Developer Mode first. If the TV can be rooted, the same page can later be installed
  as the real screensaver, the way Aerial does it on webOS 25/26 [24].

## 1. What stock webOS offers

### No app type, manifest flag or public API for "be the screensaver"
- **App types:** LG's appinfo.json reference allows only `"type": "web"` for Content Store apps [1].
- **Public Luna APIs:** LG's public list has no screensaver, idle or power-state service [8]:
  - Activity Manager, Application Manager, Audio, BLE GATT, Camera, Connection Manager, Database,
    Device Unique ID, DRM, Keymanager3, Media Database, Magic Remote, Settings Service, System Service and
    TV Device Information.
  - Settings Service documents only `getSystemSettings`, for locale, country and caption keys. It has no
    setter and no screensaver or power keys [9].
- **Screensaver flags in appinfo.json** [1][2]. These only change how the **stock** screensaver treats your app
  while it is in front:

  | Flag | What it does |
  |---|---|
  | (none) | **Basic policy:** "If there is no user action for a certain period of time, the screensaver starts." On OLED that period is "just a few minutes" (LG gives no exact number). **Full-screen video is exempt:** "while video is being played in full screen, the screensaver does not appear." |
  | `screenSaverProperties.preferredType: 2` | For apps with an on-screen UI over video. The UI area dims gradually, and the timeout becomes 30 min. |
  | `preferredType: 3` + `useGalleryMode: true` | For "apps that show images or still frames, such as a gallery app". The **whole screen dims gradually for 30 minutes** and then stays dim, and the timeout becomes 30 min. The picture mode switches to Gallery automatically. **Key presses don't restore the brightness.** |
  | `enablePigScreenSaver` | Whether a smaller screensaver is used while video plays in a window. |

  Types 2 and 3 "apply only to OLED TVs with webOS TV 5.0 or higher" [2]. LG warns that an app whose screensaver
  setting is wrong "may not be published" [2].
- **Pixel changes don't count:** the trigger is the lack of *user action* [2]. A slideshow that changes
  pictures does not reset the timer. Only full-screen `<video>` is exempt.

### LG's built-in idle features
| Feature | webOS / years | Content | LAN/HTTP? |
|---|---|---|---|
| Screensaver (stock app `com.webos.app.screensaver`) | all. QML through webOS 23, **Flutter on webOS 25/26** [21][22][24] | LG's own | no |
| Always Ready (webOS 22–24, select models). Starts when you turn the TV *off* with the remote | webOS 22+ [14] | Clock, Art (built-in images), Movement (built-in clips), **Moment: "at least 16 pictures of your choice"**, Sound Palette | not documented. LG's pages name external devices, LG ThinQ and Google Photos as photo sources [14] |
| LG Gallery+ (merges Always Ready and the Gallery app) | "LG TVs released in 2025 or later that run webOS 25 or newer", some older ones by update [15] | 100+ free artworks; 5,000+ for $5/month; personal photos from external devices, ThinQ or Google Photos | no (not listed) [15] |
| Gallery app / Gallery picture mode | webOS 4.5+ (from LG search snippets; the help pages didn't load) **(unverified)** | themes, USB images | no |

None of these can be pointed at a self-hosted HTTP server. The nearest workaround is outside eo1bian's design:
push an album to Google Photos and choose it in Always Ready or Gallery+ [14][15].

## 2. Homebrew: replacing the real screensaver (root)

### webosbrew/custom-screensaver [20]
- **What it is:** a bouncing DVD logo, MIT licence, v1.0.1 from 2022. The README says "**Requires root.**"
  It installs through the Homebrew Channel.
- **How it works:** `assets/apply.sh` bind-mounts its own QML file over
  `/usr/palm/applications/com.webos.app.screensaver/qml/main.qml`. That file is a `WebOSWindow` with
  `windowType: "_WEBOS_WINDOW_TYPE_SCREENSAVER"` and `appId: "com.webos.app.screensaver"`.
- **Autostart:** a symlink in `/var/lib/webosbrew/init.d/`. The Homebrew Channel runs those scripts at boot,
  as root [29].
- **Test trigger:** `luna-send -n 1 'luna://com.webos.service.tvpower/power/turnOnScreenSaver' '{}'`, run as root
  through `luna://org.webosbrew.hbchannel.service/exec`.
- **Why the mount:** system partitions are signed, read-only squashfs. Mods mount over the original at run time
  and redo it at every boot [28].
- **Version support:**
  - Works on webOS 23 (13.30.56.01) [21].
  - **Fails on webOS 25:** the stock screensaver is now a Flutter app, so the QML target doesn't exist [21].
  - An open PR (#15, not merged) stages the stock appinfo retyped to `qml` and mounts the whole directory.
    It was validated only on a B2 with webOS 25 (10.3.1) [22].
- **Restoring the stock screensaver** needs a real reboot (unplug, or turn off Quick Start+) [23].
- **Not the same as the "No signal" screen** [23].

### aabytt/custom-screensaver-aerial (the closest precedent) [24][25]
- **What it is:** a fork that plays **330+ videos streamed from the internet** (e.g. `http://sylvan.apple.com/…`),
  with playlists, a clock and panel protection (dimming, auto panel-off, moving text).
- **Requirements:** "a rooted LG TV with the Homebrew Channel."
- **Versions:** lists webOS 3, 3.5, 4, 4.5, 5, 6, 22, 23, 25 and 26. **webOS 24 is not listed,** and the one
  webOS 24 report (OLED55B42LA, 9.2.4) says "Not working".
- **Compatibility reports:** working on 2020–2025 OLED and LCD sets, among them webOS 26 / 11.2.0 (OLED65C36LC,
  G64, G69) and webOS 25 / 10.3.x.
- **How it works on each version** (`docs/webos-25-26.md`):
  - **5.x–24:** bind-mounts the QML over `main.qml`.
  - **25/26:** bind-mounts a **web app** directory over the screensaver app. Its appinfo has
    `"id": "com.webos.app.screensaver"`, `"type": "web"`, `"main": "web-screensaver.html"` and
    `"defaultWindowType": "screenSaver"`.
    - It makes the app manager (SAM) reread the app with `blockSystemApp`/`releaseBlockSystemApp`.
    - Each run it calls `com.webos.service.screenmanager/setScreenSaverMode {mode:"manual"}`. Without that,
      the TV ends the screensaver as soon as it sees full-screen video ("within a second on webOS 26").
    - It also mounts over LG's video-ad screensaver `com.webos.app.videoads` where that exists.
    - It switches system notifications off while a video starts, because any toast ends the screensaver.
  - **3.x–4.x:** a transparent overlay plus a separate player app.
- **What this means for eo1bian:** on webOS 25/26, a rooted screensaver is just an HTML page with
  `<video>`/`<img>` and XHR. The eo1bian client could be the *same page* as the non-root app.

### Others
- `org.rchalaaa.webos.custom-screensaver` is another Aerial fork, for webOS 5–23 [25].
- A GitHub issue comment reports replacing `com.webos.app.lifeonscreen` (Gallery+/Always Ready) on webOS 26
  with a QML app, so it shows when Always Ready would [23] **(unverified)**.

### Rooting: methods and patch status (as of 2026-12-04)
CanI.RootMy.TV [34] is the authority for each firmware. Summary from the tools' own READMEs:

| Method | Range | Status |
|---|---|---|
| RootMyTV v1/v2 [26] | webOS 3–6 | patched ~2022 |
| crashd, GetMeIn [26] | — | patched 2024-04 (Developer Mode jail update) |
| WTA, ASM [26] | — | patched 2024 |
| DejaVuln [31] | 3.5+ | most webOS 5+ firmware patched; all release webOS 9 (24) patched; 2024 models patched from the factory. 3.5/4.0 unlikely to be patched |
| faultmanager [30] | 4.0–10.0 | as of 2025-08-24, the latest firmware for essentially all webOS 5/6/7/9 models is patched; webOS 10.1+ patched. Needs Developer Mode + SSH |
| mvpd [34] | 1–3.4.2 | old TVs only |
| SlopBro (jsserver) [32] | 4–11 | **patched on webOS 10/11 firmware released since ~2026-10-10**; a failed try is harmless |
| ManifestBro / FlipperBro [33] | **5.3.0–11.2.0**, no Developer Mode | created 2026-11-27; expect LG to patch it. FlipperBro covers 7.6.0 / 04.60.92 |
| DangBro [34] | — | DVB-tuner models only |

- **LG's pattern:** each public exploit is closed in a firmware update within weeks to months. The tools' advice
  is "**avoid updating**" if you might want root [31].
- **Root after a firmware update:** "usually remains" [26], but it is not guaranteed.
- **Factory reset:** loses root, and the TV may not be rootable again [26].
- **What root adds:** the Homebrew Channel then gives you an exec service, init.d hooks, SSH and telnet [29].

## 3. Without root: Developer Mode and an "ambient app"

- **Developer Mode session:**
  - LG's page says only that it lasts "a limited time". You extend it from the app (EXTEND) while the TV is
    online. "If the session time runs out, you cannot extend the session time." When it ends, apps installed in
    Developer Mode "are uninstalled". It is also disabled after ten reboots without network [3].
  - An answer on LG's developer forum (Dec 2025; the poster isn't identified as LG staff): "The maximum
    Developer Mode session time is now **1000 hours**." `ares-extend-dev` is gone; use
    `ares-launch com.palmdts.devmode -p extend=true` [4]. webosbrew also says 1000 h (~42 days) [27].
  - **The ~50 h figure is out of date.**
  - **Auto-renewal:** the Homebrew Channel app "Auto Dev Token Refresh" renews automatically. It works without
    root, but it uses an undocumented LG endpoint [27] **(unverified)**.
  - **One TV per developer account** [27].
  - **The app keeps working as long as the session is valid.** It is a normal app.
- **Detecting idle / the screensaver:**
  - There is no public API [8].
  - The undocumented subscription `luna://com.webos.service.tvpower/power/registerScreenSaverRequest`
    `{"subscribe":true,"clientName":…}` sends `{state:"Active", timestamp}` just before the screensaver starts.
    Replying to `…/responseScreenSaverRequest` with `{clientName, ack:false, timestamp}` **vetoes** it.
  - Code that uses this: Kodi (C++) [35]; Immich TV, a self-hosted photo slideshow for webOS 4+ installed
    through the Homebrew Channel or Developer Mode, which says "the TV screen saver stays away while it runs"
    [36]; and twitch-adfree [37]. On webOS 4.x the message has no `state` [37]. Blog write-up: [38].
  - **That this works for non-root apps** follows from these apps being distributed through Developer Mode and
    the Homebrew Channel. LG doesn't document it **(verify on the TV)**.
  - So a running app can both *detect* the idle moment and *prevent* the screensaver.
- **Keeping the screen on:**
  - The veto above, or LG's official Type 3 on OLED with webOS 5+ (dims over 30 min, then stays dim) [2].
  - Full-screen `<video>` is officially exempt [2]. So videos keep the TV awake even without either.
  - Moonfin also creates an Activity Manager activity with `power:true`. LG documents that flag only as
    "Activity requires device remain powered while it is running" [10][39].
- **Starting the app automatically:**
  - **By schedule:** Activity Manager supports `schedule.start` (a launch time) and one-shot `trigger`s on a
    subscribed method [10]. A JS service could perhaps subscribe to the screensaver request and launch the app
    when the TV goes idle. **That is untested (hypothesis).** JS services also exit after about 5 s idle unless
    an activity keeps them alive [13].
  - **From the LAN (simplest):** LG's SSAP WebSocket API (TCP 3000/3001; the TV must be paired with
    "LG Connect Apps" on) can launch an app, and Wake-on-LAN can turn the TV on. Home Assistant's `webostv`
    integration does both [40]. A server-side or Home Assistant schedule ("06:00: wake the TV, launch eo1bian
    TV") gets you most of the way to a screensaver without root.
  - **At power-on:** the setting "Power On Screen" (webOS 23+) or "Home Auto Launch" (4.5–22) only chooses
    between Home and the last *input*, not an app [17].
- **Turning off the stock screensaver and running the app all the time:** yes, in effect. Keep the app in front
  and veto the screensaver (or use Type 3). There is no documented user setting that turns the screensaver off
  on OLED [2]. When another app comes to the front, ours is suspended and can be killed [12].
- **Auto power-off:** separate from the screensaver. The "15 min force off" setting `autoOff15Min` is reported to
  switch off an idle TV [23] **(unverified, issue comment)**. Check the TV's auto power-off and eco settings.

## 4. Approaches ranked for eo1bian

| | (a) Official, no root | (b) Developer Mode | (c) Rooted + Homebrew Channel |
|---|---|---|---|
| What it is | eo1bian TV web app in the LG Content Store | the same app sideloaded (ares-install, Dev Manager or Homebrew Channel) | the same page mounted as `com.webos.app.screensaver` (webOS 25/26 web; ≤23 QML) |
| Real screensaver? | no; an ambient app you launch | no; an ambient app you launch | **yes**: starts on idle, then hands back to what was on |
| Keeps the screen on | Type 3 (OLED, webOS 5+, dims) or the undocumented veto (may fail QA) | undocumented veto | not needed: it *is* the screensaver |
| Needs from the user | nothing; from the developer: a Seller Lounge account, QA documents and a self-checklist [19]. Unlikely to pass for an app that needs a private LAN server **(unverified)** | free LG developer account, Developer Mode app, renewal every ≤1000 h (or auto-renew), one TV per account | a rootable firmware (most current firmware is patched; ManifestBro may work for now), no firmware updates; risks: warranty, and an exposed SSH/telnet [26] |
| Survives updates | yes | yes, while the session lasts | the mount may break; Aerial needed new code for 24, 25 and 26 |
| Effort | high, and slow | **low**. Recommended first | medium; reuse Aerial's `apply.sh` approach |

**What the ChairFrame-Server side needs (all approaches):**
1. **A second screen profile, landscape 16:9.**
   - Today the server rejects anything that isn't portrait and builds 1080×1920 / rotated-H.264 renditions for
     the EO1 [design.md, frame-contract.md].
   - The TV needs 1920×1080 JPEG for pictures. A web app's graphics plane is 1920×1080, even on UHD TVs [1][7].
   - For video it needs unrotated MP4. Video plays at 3840×2160 on UHD models [7]:
     - H.264 up to 4K30 (some models 4K60, ≤50 Mbps).
     - HEVC Main/Main10 4K60 (≤60 Mbps).
     - VP9 and AV1 4K60 on webOS 25 [6].
   - **Decide:** pillarbox portrait items (blurred sides) or use a separate landscape library. The
     portrait-only rule is a frame rule, not a TV rule.
2. **A cycle per screen.**
   - Today there is one global "now" and one `POST /api/now/next|prev`.
   - The TV must not drive the EO1 frame. Add a screen id, e.g. `?screen=tv&scr=1920x1080`, with its own cycle,
     clock and history, and next/prev for each screen.
   - The `scr=` parameter already exists in the contract.
3. **CORS:** add `Access-Control-Allow-Origin: *` on `/api/*` and on media, because a packaged app's page has a
   `file://` origin. Alternatively, ship a thin app that navigates to `http://<server>/tv/`, so the player code
   is served by ChairFrame-Server and updates without reinstalling **(both untested on webOS)**.
4. **HEVC/4K renditions are optional.** H.264 1080p plays on every webOS TV [6] and is cheapest to transcode on
   the ZimaCube. Add 4K HEVC later if a UHD panel makes the difference worth it.
5. `blank: true` and a night schedule are useful, so the TV can sleep. OLED compensation runs at power-off
   (below).

## 5. Format and panel notes

- **Web engine by year** [5]:
  - webOS 4.x (2018–19): Chromium 53.
  - 5.x (2020): Chromium 68.
  - 6.x (2021): Chromium 79.
  - 22: Chromium 87.
  - 23: Chromium 94.
  - 24: Chromium 108.
  - 25: Chromium 120.
  - 26: Chromium 132.
  - Target ES5/ES2015 with XHR or `fetch` for webOS 4–5.
- **Pictures:** JPEG, PNG, GIF, BMP and WebP are supported [6]. `<img>` is drawn on the 1920×1080 graphics
  plane, so **sending 4K stills to the web app is wasted** [1][7]. A 4K still would have to go through the video
  plane, e.g. as a short HEVC clip **(idea, untested)**.
- **Video** (webOS 25 table [6]; check the per-version pages for older TVs):
  - Containers: MP4/MOV (H.264, HEVC, AV1), MKV (also VP9) and TS.
  - LG's spec page doesn't distinguish HTML5 `<video>` from the native player. Test HEVC in `<video>` on the
    actual TV.
- **OLED protection that affects a slideshow:**
  - **The stock screensaver after "a few minutes" without input** [2]. Handle it with Type 3, the veto, or
    by being the screensaver.
  - **Type 3 dimming:** the whole screen dims over 30 min and stays dim [2]. That's fine for "art", but not if
    you want full brightness.
  - **Screen Shift** moves "the pixels of the static area" [16]. It's harmless for a slideshow.
  - **Logo Luminance Adjustment / TPC** lowers brightness on static regions [16]. Any fixed overlay (clock,
    title) may be dimmed and is the main burn-in risk; move it or leave it out, as Aerial does [24].
  - **Pixel Refresher** runs at power-off after more than 4 h of cumulative use, and the TV must stay plugged
    in [16]. So a TV that shows art 24/7 never gets compensated. **Turn it off at night**, with `blank` and a
    schedule plus SSAP power-off **(inference)**.
  - LCD TVs: LG documents no Type 2/3 behaviour and no timeout figure [2].

## Recommended approach for ChairFrame-Server

1. **Server, now:**
   - Add a `tv` screen with its own cycle and a landscape 1920×1080 rendition profile (JPEG; H.264 High 1080p,
     no rotation).
   - Add CORS headers. Keep `/api/frame/state` the same, with a screen parameter.
   - Decide how portrait items are shown on a landscape panel.
2. **Client, now:** a tiny web app ("eo1bian TV", type `web`, resolution 1920×1080). It:
   - Polls `/api/frame/state?screen=tv&scr=1920x1080`, follows `poll_ms`/`remaining_ms`, cross-fades `item`,
     preloads `next`, and handles `blank`.
   - Plays `native.url` in full-screen `<video muted autoplay>`.
   - Vetoes the screensaver through `registerScreenSaverRequest`.
   - On OLED with webOS 5+, may also set `preferredType: 3` + `useGalleryMode` as an official fallback (which
     dims).
   - Maps the remote's ◀/▶ to next/prev for the TV screen.
   - Sideload it with Developer Mode, and set up Developer Mode auto-renewal.
3. **Automation, no root:** use Home Assistant (or ChairFrame-Server itself through SSAP) to wake the TV and launch
   the app on a schedule, and to turn the TV off at night [40].
4. **Later, only if the TV can be rooted:** install the same HTML page as `com.webos.app.screensaver`, following
   `custom-screensaver-aerial`'s webOS 25/26 method (web appinfo with `defaultWindowType: screenSaver`, SAM
   block/release, `setScreenSaverMode manual`) [24]. On webOS ≤23, use a QML wrapper. Fork Aerial rather than
   writing from scratch, and do not update the TV's firmware while doing it.

## This TV

- **Model:** LG OLED65B16LA, a 65" B1 OLED from 2021 (the European model). It has a 4K panel and runs
  **webOS 6.0** (Chromium 79). LG's upgrade program only covers models from 2022 on, so it stays on 6.x.
- **What follows from that:**
  - The OLED screen-saving rules apply: static-area dimming, Pixel Refresher, and the 30-minute
    `photo-gallery` delay.
  - webosbrew `custom-screensaver` supports webOS 6, and Aerial has reports of working on it. A rooted TV can
    have a real replacement screensaver.
  - Of the rooting tools, only ManifestBro (5.3–11.2) and possibly faultmanager on older firmware are left.
    Look up the exact firmware on CanI.RootMy.TV before deciding, and turn off automatic updates first.
  - **The owner expects it can't be rooted, so plan for no root:** a sideloaded Developer Mode app that
    blocks the screensaver while it runs and is started by Home Assistant or the server.
  - The web runtime is Chromium 79, so the TV app must avoid newer JS/CSS (e.g. no `:has()`, no top-level
    await) or be built down to that target.

## Open questions (check on the actual TV)

- **webOS and firmware version:**
  - On webOS 23/24: Settings → ⚙ → Support → **TV Information**.
  - On webOS 6/22: All Settings → General → **About This TV** → TV Information.
  - On any model: press Mute or Settings three times [18].
  - With Developer Mode: `ares-device -i` shows `sdkVersion` [3]. On the TV:
    `luna-send -n 1 -f luna://com.webos.service.tv.systemproperty/getSystemInfo '{"keys":["modelName","firmwareVersion","sdkVersion","UHD"]}'` [11].
  - Then enter the model / OTA ID and firmware on CanI.RootMy.TV [34].
- **Panel type** (OLED or LCD) and UHD or FHD. These decide Type 3 and whether 4K video is worth it.
- **Does `registerScreenSaverRequest` accept a Developer Mode app** on this firmware, and does the veto hold for
  hours with a slideshow of stills (no video)?
- **Does HTML5 `<video>` play HEVC 4K** from the LAN on this TV? Does progressive MP4 seek work without range
  requests? Check that eo1bian sends `Accept-Ranges`.
- **Can a packaged app's `file://` page reach `http://<lan-ip>`** with XHR and CORS, and does a thin app that
  navigates to a remote page keep Luna access? (Luna calls are likely blocked on remote origins — untested.)
- **Auto power-off and eco settings** that switch the TV off while the app runs (`autoOff15Min`, "Auto Power
  Off" after 4 h without input) [23] **(unverified)**.
- **Rooting:** is the current firmware rootable (ManifestBro, faultmanager), and is automatic firmware updating
  off?

## Sources

1. LG webOS TV Developer, appinfo.json reference. https://webostv.developer.lge.com/develop/references/appinfo-json
2. LG webOS TV Developer, Screensaver guide. https://webostv.developer.lge.com/develop/guides/screensaver
3. LG webOS TV Developer, Developer Mode App. https://webostv.developer.lge.com/develop/getting-started/developer-mode-app
4. LG webOS TV developer forum, "What's the way to extend dev time with webOS CLI?" (answer 2025-12-22; poster not identified as staff). https://forum.webostv.developer.lge.com/t/whats-the-way-to-extend-dev-time-with-webos-cli/28033
5. LG webOS TV Developer, Web API and Web Engine. https://webostv.developer.lge.com/develop/specifications/web-api-and-web-engine
6. LG webOS TV Developer, AV Format on webOS TV 25. https://webostv.developer.lge.com/develop/specifications/video-audio-250
7. LG webOS TV Developer, Supported App Resolution (from a search-result summary; page not fetched). https://webostv.developer.lge.com/develop/specifications/app-resolution
8. LG webOS TV Developer, Luna Service API Introduction. https://webostv.developer.lge.com/develop/references/luna-service-introduction
9. LG webOS TV Developer, Settings Service. https://webostv.developer.lge.com/develop/references/settings-service
10. LG webOS TV Developer, Activity Manager. https://webostv.developer.lge.com/develop/references/activity-manager
11. LG webOS TV Developer, TV Device Information. https://webostv.developer.lge.com/develop/references/tv-device-information
12. LG webOS TV Developer, App Lifecycle Management and App Lifecycle. https://webostv.developer.lge.com/develop/guides/app-lifecycle-management, https://webostv.developer.lge.com/develop/getting-started/app-lifecycle
13. LG webOS TV Developer, JavaScript Service FAQ (from a search-result summary). https://webostv.developer.lge.com/develop/guides/js-service-faq
14. LG support, Always Ready (webOS 22). https://www.lg.com/us/support/help-library/lg-tv-how-to-use-the-always-ready-feature-webos-22--20153280995321 and https://www.lg.com/us/support/help-library/lg-tv-settings-i-would-like-to-learn-about-the-features-of-the-always-ready-mode-webos22--20154857966614
15. LG, LG Gallery+. https://www.lg.com/us/webos/gallery-plus
16. LG, OLED TV reliability. https://lg.com/in/tvs/oled-tvs/oled-reliability
17. LG support, startup screen / Home Auto Launch (from a search-result summary). https://www.lg.com/us/support/help-library/how-to-set-the-startup-screen-on-your-lg-tv-CT10000030-20155412183664
18. LG support, checking the webOS version (from search-result summaries). https://www.lg.com/lk/support/product-help/CT30012353-20153634773229, https://www.lg.com/ae/support/product-help/CT20076005-20153634773166
19. LG webOS TV Developer, App Approval Process (from a search-result summary). https://webostv.developer.lge.com/distribute/app-approval-process
20. webosbrew/custom-screensaver: README, `appinfo.json`, `assets/apply.sh`, `assets/screensaver-main.qml`, `frontend/views/MainPanel.js`. https://github.com/webosbrew/custom-screensaver
21. webosbrew/custom-screensaver issue #19, "Apply fails on webOS 25: screensaver main.qml no longer exists" (by mariotaku). https://github.com/webosbrew/custom-screensaver/issues/19
22. webosbrew/custom-screensaver PR #15, "Support flutter-based screensavers (webOS 10+)". https://github.com/webosbrew/custom-screensaver/pull/15
23. webosbrew/custom-screensaver issues #9 (autoOff15Min, comment by throwaway96), #12, #13 and #14 (lifeonscreen comment by exkc). https://github.com/webosbrew/custom-screensaver/issues
24. aabytt/custom-screensaver-aerial: README, `docs/webos-25-26.md`, `COMPATIBILITY.md`, `assets/appinfo.json`, `assets/apply.sh`, `assets/web-screensaver.html`. https://github.com/aabytt/custom-screensaver-aerial
25. webosbrew/apps-repo package manifests (`org.aabytt.webos.custom-screensaver-aerial.yml`, `org.rchalaaa.webos.custom-screensaver.yml`). https://github.com/webosbrew/apps-repo/tree/main/packages
26. webosbrew.org: Rooting, Root Exploits, Why Root?, Rooted vs Dev Mode (repo sources `src/views/rooting/*.md`, `src/views/guides/rooting/index.md`, `src/partials/rooted-vs-devmode.html`). https://www.webosbrew.org/rooting/
27. webosbrew.org: Dev Mode and the Dev Mode quick guide. https://www.webosbrew.org/devmode/ (source `src/views/devmode/index.md`, `src/views/guides/devmode/quick-guide.md`)
28. webosbrew.org: System Mods guide (source `src/views/develop/guides/system-mods.md`). https://github.com/webosbrew/webosbrew.github.io
29. webosbrew/webos-homebrew-channel README. https://github.com/webosbrew/webos-homebrew-channel
30. throwaway96/faultmanager-autoroot README. https://github.com/throwaway96/faultmanager-autoroot
31. throwaway96/dejavuln-autoroot README. https://github.com/throwaway96/dejavuln-autoroot
32. throwaway96/slopbro README. https://github.com/throwaway96/slopbro
33. slatinsky/manifestbro README (repo created 2026-11-27). https://github.com/slatinsky/manifestbro
34. CanI.RootMy.TV and webosbrew/caniroot (exploit list in `website/src/app.ts`). https://cani.rootmy.tv, https://github.com/webosbrew/caniroot
35. Kodi, `xbmc/windowing/wayland/OSScreenSaverWebOS.cpp`. https://github.com/xbmc/xbmc/blob/master/xbmc/windowing/wayland/OSScreenSaverWebOS.cpp
36. Seeky91/immich-tv-webos: README and `src/utils/screenSaver.ts`. https://github.com/Seeky91/immich-tv-webos
37. adamff-dev/twitch-adfree-webos, `src/scripts/screen_saver_responder.js`. https://github.com/adamff-dev/twitch-adfree-webos
38. illixion blog, "webOS: prevent screensaver" (blog, secondary). https://blog.illixion.com/2022/10/webos-prevent-screensaver/
39. Moonfin-Client/Smart-TV, `src/platform/webos/video.js`. https://github.com/Moonfin-Client/Smart-TV
40. Home Assistant, LG webOS TV integration. https://www.home-assistant.io/integrations/webostv/
