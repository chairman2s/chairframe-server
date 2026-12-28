# The morning page

An e-ink frame can show one printed page a day instead of the album pictures: today's plans, what comes tomorrow, the
weather, birthdays and special days, and a photo. It changes once, early in the morning, and then stays the same all day.
The frame sleeps in between, so it uses very little battery.

It is off until you turn it on, for each frame by itself.

## Turning it on

1. The server has to know its time zone: `TZ` in `docker-compose.yml`, such as `TZ: Europe/Oslo`. Without it the server runs
   on UTC, the page comes at the wrong time, and the settings say so.
2. On the web page: **Devices**, then **Edit** at the e-ink frame, and switch on **Morning page**.
3. Choose when the new page comes (05:30 unless you change it), the language (Norwegian or English), and the place that is
   printed on it.
4. For the weather: the position, as latitude and longitude. A map on your phone shows them when you press and hold the
   place. The server asks [MET Norway](https://api.met.no) for the forecast there, and rounds the position to about 100
   metres. Leave it empty if Home Assistant sends the weather.
5. Add the calendars: a name (it is printed beside the plans), a colour, and the calendar's address.
6. The picture shows tomorrow's page as it would be now. Press **Save**.

The frame gets its first page when it wakes: today's, also when that is before the time you chose. It is made again when
the time comes. **Show now** makes today's page at once, and sends it to a Bloomin8 frame.

### A calendar's address

| | |
|---|---|
| Google | On a computer: the calendar's settings, **Secret address in iCal format** |
| iCloud | Share the calendar as a public calendar, and copy the link |
| Outlook | The calendar's settings: publish it, and copy the ICS link |

Whoever has the address can read the calendar, so treat it like a password. The server keeps it in `devices.json` in its
data folder and never sends it back: the web page only shows that one is saved, and where (`calendar.google.com`). When you
remove a calendar, or give it another address, what the server had fetched from it is deleted.

### With Home Assistant

Home Assistant can send its calendars and its weather, and then no addresses are needed. See
[`home-assistant.md`](home-assistant.md#the-morning-page). Both ways can be used together; a plan that comes twice is
printed once.

## Which frames

| | |
|---|---|
| Bloomin8 | [Connect it](bloomin8.md) first |
| Screens with TRMNL's firmware | In the screen's own Wi-Fi setup, choose a custom server and type this one's address, like `http://192.168.1.13:8090`. The screen then appears under **Devices** by itself |
| A Kindle or an e-reader with a TRMNL program | The same address, in the program's settings |
| Open colour boards from Seeed, Waveshare and Inkplate | [`boards.md`](boards.md): ready programs, not yet tried on real boards |
| A board you program yourself | [`boards-protocol.md`](boards-protocol.md) |

The page is drawn for the panel: six colours, black and white, or four greys, lying or upright. Only the Bloomin8 has been
tried with photos on a real frame. The morning page, the TRMNL protocol and the boards' one are tested with programs that act
like the frames, not with real ones.

## What to expect

- **One wake and one refresh a day.** The page is made well over an hour before it goes up (earlier with many frames), and once more ten minutes before,
  with the last forecast, if no frame has fetched it yet. A frame that wakes up to an hour early gets the new page then, and
  not yesterday's again.
  Two exceptions, each one more wake: the first page on a Bloomin8 frame ([why](bloomin8.md#a-morning-page)), and a frame that
  asks before its first page is made, such as when the server has just started. That one is asked to come back after 10 minutes, once.
- **What you change is on the next page.** The frame does not refresh in the middle of the day, unless you press **Show
  now**.
- **The page always says its day.** If something goes wrong, you can see that it is an old one.
- **When something is missing**, the page is made without it and says so at the bottom ("The calendar “Emma” did not
  answer"). Plans and the forecast from the last time are used for a while, with a note of how old they are. When Home
  Assistant has sent nothing for three hours, the page says since when.
- **When no page can be made**, the frame keeps the one it has, or shows a photo from its albums if it had none. The reason
  is in the server's log.
- **The photo** comes from the albums that are switched on for the frame. The server picks one that suits the panel's inks
  and was not on the page lately. On a special day with an album of its own, it is from that album.
- **Its clock is learned.** The clock in a TRMNL screen or a board can be some percent wrong. The server sees that after the first
  night and asks it to sleep a little more or less. In the first days it may wake once too often. A Bloomin8 frame is told the time
  to wake, and nothing is adjusted.

### When the server cannot be reached

- A **board** keeps the page and tries again after 10 minutes, 30 minutes, and then every hour.
- A screen with **TRMNL's firmware** tries every 5 minutes. After about an hour it draws its own error message over the page.
  That is how the firmware is made, and the server cannot change it.
- What a **Bloomin8** frame does is not in the maker's description. If only the picture's download fails, it keeps the old page
  until it wakes next time.

## The test sheet

Under **Test sheet** in the frame's settings, **Show it on the frame** sends a page with type from 12 to 42 pixels, pure
patches of every ink, fine lines, and a photo. Look at it on the panel:

1. **Pure inks** should be even. Dots in them mean that the frame mixes its colours in another way than the server thinks.
2. **Nearly those inks** (Bloomin8 only) shows how exact a colour has to be to come out without dots.
3. **Type**: the smallest size you can read from where you stand, and whether it has specks around it.
4. **The two photos** (Bloomin8 only): the left one has its dots made by the server, the right one by the frame.

For a Bloomin8 it can be sent in two ways, and says at the top which: with full colour (4:4:4), which gives the sharpest type, or
with halved colour (4:2:0), which every frame reads. If the 4:4:4 one never comes, the frame cannot show it. The server
[finds that out by itself](bloomin8.md#a-morning-page) with the first morning page, and uses 4:2:0 then.
