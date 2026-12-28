# ChairFrame-Server

A server on the home NAS that plays pictures and videos on the photo frames in the house over the LAN, deciding what
is on screen and for how long.

## Language

**Frame**:
A screen that shows pictures: the EO1 running eo1bian, an Android frame running the ChairFrame app, or an e-ink
frame (Bloomin8, or a **pulling screen**). It shows whatever the server says is current; an e-ink frame sleeps in between, and asks when it wakes.
_Avoid_: Display, screen, client

**Device**:
A frame as the server knows it: a name, a type (EO1, LCD frame, E-ink frame), a shape, and what it may show.

**Show**:
What one device plays: its own cycle, album switches, timing and features.

**Morning page**:
One printed page a day on an e-ink frame, instead of its pictures: plans, weather, birthdays and a photo. It is for one
day, says which, and stays the same all day.
_Avoid_: Newspaper, dashboard, daily

**Ink**:
One of the few colours an e-ink panel can print: six, black and white, or four greys. Everything else is dots of these.

**Pulling screen**:
An e-ink frame that nobody can call: it wakes by itself and fetches its picture. One with TRMNL's firmware, an e-reader, or
a **board** that somebody built.

**Test sheet**:
A page with small type, pure inks and a photo, to see how a frame prints.

**Library**:
The one folder of albums the server reads, curated for the frame; not the family photo archive that
PhotoPrism uses.
_Avoid_: Gallery, photos, collection

**Album**:
A folder of source files in the library; the unit you switch on or off for play. Loose files at the top
of the library form an album called **Unsorted**. It can also have **added photos**. New albums start switched on.
_Avoid_: Collection, gallery, folder (when meaning the play unit)

**Added photo**:
A picture or video sent to the server from a phone or a program, rather than put in the library. The server keeps it, and
it plays like any other source file.
_Avoid_: Upload (the code's word for it), guest photo

**Source file**:
An original picture, video or animation (GIF, animated webp) as you put it in an album; never changed by the
server.
_Avoid_: Original, upload, asset

**Rendition**:
What the frame is actually sent for a source file: a **picture rendition** (a still) or a **video rendition**
(a moving clip with its poster). Animations get video renditions; one-frame animations or videos get picture
renditions.
_Avoid_: Output, converted file, transcode, media

**Poster**:
The still first frame of a video rendition, shown while it fades in or if it will not play.
_Avoid_: Thumbnail, preview

**Item**:
One entry in what the frame plays, pointing at one rendition.
_Avoid_: Slide, track, media item

**Portrait**:
Taller than wide after the picture's or video's own rotation metadata is applied. Square is neither portrait nor landscape.
_Avoid_: Vertical, upright

**Landscape**:
Wider than tall, judged the same way. Landscape files play only on landscape frames.
_Avoid_: Horizontal, wide

**Show**:
What the frames of one orientation play: its own cycle, album switches and display time, over the shared library.
Frames of the same orientation follow the same show.
_Avoid_: Channel, profile, stream

**Rejected file**:
A source file that never plays, kept on a list with its reason: square, too long (a video over a minute,
or too big for the frame), or unreadable.
_Avoid_: Error, skipped file, invalid file

**Ready**:
Said of a source file once its rendition exists; only ready files play.
_Avoid_: Processed, done

**Cycle**:
One pass in which every ready file in the switched-on albums plays once, in a fresh shuffled order. Files that
become ready, or albums switched on, join the cycle already under way.
_Avoid_: Round, loop, playlist (for the pass itself)

**Display time**:
How long one item stays on screen before the next; the same for pictures and videos (a video loops for it).
Set on the server, not on the frame.
_Avoid_: Interval, duration, seconds per picture

**Next / Previous**:
Next moves on in the cycle; Previous goes back to what was actually on screen before. Both restart the display
time.
_Avoid_: Skip, back

**Title**:
The name shown on the frame for a source file, taken from its filename with underscores as spaces. An added photo can
be sent with a title of its own instead.
_Avoid_: Caption, label, name

**Frame shape**:
The proportions an added photo was cut for, such as 9:16. It plays only on frames whose screen has nearly those
proportions; one without a frame shape plays on every frame of its orientation.
_Avoid_: Aspect ratio, format, crop

**Offline copy**:
The pictures the frame keeps in its own storage to play when it cannot reach the server.
_Avoid_: Fallback gallery, cache, local gallery


**Notification**:
A short message from Home Assistant shown on the frame over the current art for a while, then gone; the
cycle does not move. An urgent one also wakes a sleeping screen.
_Avoid_: Alert, message, toast

**Special day**:
A day in the calendar (a birthday, 17. mai, an Advent Sunday) on which the frame shows only that day's own
scene and pictures, from midnight to midnight; the cycle comes back the next day. Norwegian holidays are known
already; people add their own. An album attached to a special day plays only on that day.
_Avoid_: Occasion (the code's word for it), event, holiday (not all are)

**Scene**:
A moving picture the server draws itself for a special day, such as the Advent candles with the right number lit
or a birthday cake with the age; made a few days ahead, as a video rendition.
_Avoid_: Template, card, animation
