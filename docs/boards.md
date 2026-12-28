# Colour e-ink boards

Six boards with colour e-ink and Wi-Fi can show ChairFrame's [morning page](morning-page.md), with the program in
[`boards/`](../boards). The board wakes, asks the server for its picture, draws it once in the panel's own inks and sleeps for
as long as the server says. Most other TRMNL-type screens need nothing from here: see
[the list](#boards-that-need-nothing-from-here).

**None of this has been tried on a real board.** No board was at hand. What was done instead is under
[What is checked](#what-is-checked).

## The boards

| Board | Panel | Price | Button that fetches at once | State |
|---|---|---|---|---|
| [Seeed reTerminal E1002](https://wiki.seeedstudio.com/reterminal_e10xx_main_page/) | 7.3", 800×480 | $99–127 | The green one | Compiled and run in a simulator, not tried on a real board |
| [Seeed reTerminal E1004](https://wiki.seeedstudio.com/getting_started_with_reterminal_e1004/) | 13.3", 1200×1600 | $280 | Refresh | Compiled and run in a simulator, not tried on a real board |
| [Waveshare ESP32-S3 PhotoPainter](https://docs.waveshare.com/ESP32-S3-PhotoPainter) | 7.3", 800×480 | $168 | KEY | Compiled, not tried on a real board |
| [Waveshare ESP32-S3-ePaper-13.3E6](https://docs.waveshare.com/ESP32-S3-ePaper-13.3E6) | 13.3", 1200×1600 | $254–260 | BOOT | Compiled, not tried on a real board |
| [Soldered Inkplate 13SPECTRA](https://docs.soldered.com/inkplate/13spectra/overview/) | 13.3", 1200×1600 | $329–379 (pre-order) | WAKE | Compiled, not tried on a real board |
| [Soldered Inkplate 6COLOR](https://soldered.com/products/inkplate-6color-e-paper-display) | 5.8", 600×448 | about €170–210 | WAKE | Compiled, not tried on a real board |

Prices are from web searches in December 2026, without shipping, and differ from shop to shop. The two 13.3" boards from
Waveshare and Soldered are the least certain: ESPHome has no driver for them, so
[`panels.h`](../boards/components/chairframe_panels/panels.h) adds the values from the makers' own programs.

## Put it on a board

You need a computer, a USB cable that carries data, and about 5 GB of free disk the first time.

1. Install [ESPHome](https://esphome.io) in the version this was made with: `uv tool install esphome==2026.12.2`.
2. Get this repository, and connect the board with the cable.
3. Give the server's address and the file for your board. The first time takes 5 to 15 minutes:

   ```
   esphome -s server 192.168.1.13:8090 run boards/reterminal-e1002.yaml
   ```

   The files are `reterminal-e1002`, `reterminal-e1004`, `waveshare-photopainter-7`, `waveshare-13`, `inkplate-13spectra`
   and `inkplate-6color`. If the computer cannot reach a board with a BOOT button, hold BOOT while you connect the cable.
4. The panel shows what to do. On your phone, join the Wi-Fi network `chairframe-a1b2c3` (the last part differs), or point
   the camera at the code. Choose your home Wi-Fi in the page that opens.
5. Wait about four minutes: the panel has to rest between two pictures. The board then appears under **Devices**, where you
   switch on the morning page.

No Wi-Fi password is ever in a file. It can also be given over the cable, at <https://web.esphome.io>.

This replaces the maker's program. How to put that back is on the maker's page.

**To change something later**, press the board's reset button or switch it off and on. For 10 minutes it stays awake, and
`http://chairframe-a1b2c3.local` has its **Server address**, its **Name** and a **Status** line that says what happened last.
If the old Wi-Fi is gone, its own network comes back after a minute and a half. On that page, as on the rest of ChairFrame,
there is no password: anyone on your Wi-Fi can open it while the board is awake.

**Upside down?** Add `-s rotation 180`. Whether the page lies or stands is chosen under **Devices**.

## What to expect

- **One refresh a day**, about 20 to 30 seconds of flashing. The radio is switched off before it begins.
- **A page that is already on the panel is not drawn again**, also when you press the button. A restart always draws it.
- **At least three minutes between two refreshes**, as the makers ask. A new page that comes sooner waits its turn.
- **Without Wi-Fi or server** the page stays, and it says which day it is for. The board looks for Wi-Fi for 45 seconds at most,
  then tries again after 10 minutes, 30 minutes and every hour. A picture that was cut off never reaches the panel.
- **After a crash or an empty battery** it does not go straight on, but waits the same 10 minutes, 30 minutes and hour.
- **The battery** is shown under Devices in percent, worked out from its voltage, so it is a rough number. How long a charge
  lasts has not been measured.

The panels want 0 to 40 °C, and a new picture at least every 24 hours; the morning page gives them one. When the server is
away for days, they do not get it. Before you put a panel away for long, make it white.

## When it does not work

`esphome logs boards/<board>.yaml`, with the cable connected, shows what the board does.

| What you see | |
|---|---|
| "No answer from the server" | Open the server's address on your phone. Is the port right? |
| "The server knows this board as another type of frame" | Remove it under Devices |
| "The panel did not finish" | The panel stayed busy for two minutes: look at its flat cable |
| "The board stopped by itself" | Charge it. If it comes back, report it with the log |
| Wrong colours, or two halves that do not fit | Please report it with a photo |

## What is checked

- **Every file is compiled** with ESPHome 2026.12.2 (ESP-IDF 6.1.1): `esphome compile boards/<board>.yaml`.
- **What the board decides** (answers, pauses, rest, battery, addresses, cut-off pictures) is tried on a computer:
  `g++ -std=c++17 boards/test/logic_test.cpp -o /tmp/logic && /tmp/logic`.
- **The finished programs for E1002 and E1004** were run in [TRMNL's simulator](https://github.com/usetrmnl/trmnl-sim) 0.9.1 with
  [`in_simulator.py`](../boards/test/in_simulator.py): set-up from the hotspot, a wake by the clock, new pages, broken answers and
  lost Wi-Fi. Every pixel was the right ink. For this the simulator needed
  [three small changes](../boards/test/trmnl-sim-0.9.1.patch). It cannot tell how a real panel, battery or radio behaves.
- **The same two programs with ChairFrame itself** as the server showed a photo from an album, also pixel for pixel.

[`stand_in_server.py`](../boards/test/stand_in_server.py) acts as the server, for anyone who wants to try a board without one.
It follows [the boards' protocol](boards-protocol.md).

The picture needs little memory: at most 1 MB as it comes and 1 MB for the panel (13.3"), with 8 MB or more on the Seeed and
Waveshare boards. Soldered does not say how much the Inkplate 13SPECTRA has.

## Boards that need nothing from here

These are the boards that [TRMNL's own firmware](https://github.com/usetrmnl/trmnl-firmware) 1.8.23 (23 December 2026) is built
for, read from its source. Put that on the board, choose a custom server in its Wi-Fi set-up, and type ChairFrame's address.

| | |
|---|---|
| TRMNL | TRMNL and its second generation, both also with four colours; TRMNL X; the 5.83" and 31.5" ones |
| Seeed | TRMNL 7.5" DIY kit (also with three and six colours), 4.26" DIY kit, XIAO ESP32-C3 and ESP32-S3 with a panel, Sticky, reTerminal E1001, E1002, E1003, E1004 |
| Waveshare | E-paper ESP32 driver board, 3.97" board, PhotoPainter 7.3" |
| M5Stack | PaperS3, Paper Mono, Paper Color |
| Others | Xteink X3 and X4, LilyGo T5 Pro, CrowPanel 4.2", Sensoria S3 and C5, Zectrix Note 4 (also with four colours) |

Soldered has example programs for the same protocol in
[its library](https://github.com/SolderedElectronics/Inkplate-Arduino-library) (`…_TRMNL_BYOS`, read in 11.2.4) for Inkplate 2,
4TEMPERA, 5, 6, 6COLOR, 6FLICK, 6PLUS, 7SPECTRA, 10 and 13SPECTRA. In those, Wi-Fi and server are typed into the program.

**E1002, E1004 and PhotoPainter are in both lists**, and TRMNL's firmware has six inks on them too. It is the easier start. The
difference is what happens when the server is away: after about an hour it draws an error message over the page, and the
program here keeps the page.
