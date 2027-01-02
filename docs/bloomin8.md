# Bloomin8 e-ink frames

A Bloomin8 frame runs on a battery and sleeps nearly always. It wakes at the time it was told, fetches a picture from the
server, shows it and sleeps again. Everything stays on the home network; Bloomin8's cloud and its API token are not used.

Fetching a picture and **Show now** are checked on a 13.3" one (firmware 1.8.46). What the server answers follows the
maker's
[Schedule Pull API](https://github.com/ARPOBOT-BLOOMIN8/eink_canvas_home_assistant_component/blob/main/docs/Schedule_Pull_API.md).

## Connecting one

1. Open the web page **with the server's IP address**, like `http://192.168.1.13:8090`. The frame uses the same address.
2. **Devices → Add device**: a name, the type **E-ink frame**, and how it hangs.
3. Wake the frame with its button, or the Bloomin8 app. It falls asleep again after about two minutes.
   For the family calendar, use a browser that has it: the frame gets it from you.
4. Type its IP address and press **Connect**. The first picture comes after about a minute and a half.

This replaces the server the frame asked before, so pictures sent through Bloomin8's cloud no longer come. Its own app
and the Home Assistant integration still work; a picture sent with them stays until the frame wakes next time.
To stop, turn off the upstream in the app. Removing the device here only means that it gets no pictures.

## What to expect

- A picture stays for 6 hours, until you choose another time. The frame never wakes more often than every 10 minutes,
  and every wake uses battery.
- A change in the web page (another album, next, a new photo) is seen when the frame wakes, or with **Show now**.
- It can show the family calendar instead of photos, made new five times a day: [`family-screens.md`](family-screens.md#e-ink).
- It shows still pictures of its own shape. Videos do not play, and special days show their scene standing still.
- If the server's address changes, connect the frame again.

## Show now

**Show now** on the web page, or `button.<frame>_show_now` in Home Assistant, sends the frame what its show is at. The
server tries for two minutes to reach it, so the frame only has to wake meanwhile:

- **By itself, with Home Assistant.** The server does not use Bluetooth. The `chairframe` integration (0.5.0 or newer) sees
  that the server waits, and sends the frame a wake signal over Home Assistant's Bluetooth. It finds the frame's Bluetooth
  address in the [BLOOMIN8 integration](https://github.com/ARPOBOT-BLOOMIN8/eink_canvas_home_assistant_component), so
  that has to be set up too, with the Bluetooth address and not the Wi-Fi one (the app shows it). It looks every 10
  seconds, and holds the signal longer each time the frame sleeps on. An ESPHome Bluetooth proxy near the frame helps if
  it is out of reach. The log of Home Assistant says what was sent.
- **By hand**, with the frame's button or its app.

Each wake uses battery. The time of the next ordinary wake does not change.

```yaml
# Another picture when the front door opens
actions:
  - action: button.press
    target: {entity_id: button.bloomin8_next}
  - action: button.press
    target: {entity_id: button.bloomin8_show_now}
```

### Could the server wake the frame itself?

Yes, if its machine had Bluetooth in range of the frame; the ZimaCube this was made for has none, so it is not built. For
whoever wants it without Home Assistant:

- Any Bluetooth LE adapter will do, such as a USB stick. The container needs the host's BlueZ, for instance by mounting
  `/run/dbus`, and a library like `bleak`.
- The wake signal works like a button: connect, write `01` to characteristic `0xF001`, hold it, write `00`, and write to
  no other characteristic. Without the `00` the frame does not sleep again. The BLOOMIN8 integration 1.7.0 holds it for
  1 ms, and a 13.3" frame (firmware 1.8.46) slept on. It slept through 50 ms too, and woke at 200 ms, which is where
  `custom_components/chairframe/wake.py` starts.
- The frame tells its Bluetooth address as `bt_mac` in `/deviceInfo`.
- In the code it belongs where `ShowNow` in `bloomin8.py` waits for the frame. The rest stays as it is.

## The pictures

They are made from the original file when the frame asks:

- Exactly the panel's size (1200×1600 or 480×800), which the frame tells when it is connected.
- Cropped to fill the panel if that cuts at most 15 % (a 2:3 photo). A photo that needs more, like a phone's 9:16, is shown
  whole over its own blurred edges.
- A little brighter and stronger in colour, since the panel has no light and looks darker than a screen. The numbers come from
  [eink-optimize](https://github.com/fwmone/eink-optimize), tuned by eye on this frame: `_brighter` in `bloomin8.py`. After
  changing them, raise `RECIPE`.
- Ordinary full colour. The frame makes the dots for its six inks itself.
- Baseline JPEG, always stored upright. A landscape picture is turned 90° clockwise and its name ends in `_L.jpg`, and the
  frame turns it back; a portrait one ends in `_P.jpg`.

## What the frame asks

Both with the header `X-Access-Token`, a token the server makes when it connects the frame (256 random bits). It is what lets the frame have the
[family calendar](family.md#what-a-guest-sees). A secret in the address as well would add nothing: the frame tells both, at `GET /upstream/pull_settings`, to whoever asks while it is awake.
Before **Show now** sends a page of the calendar, the server asks the frame there whether it has the right token, since anything can say that it has a frame's serial number.

- `GET /eink_pull?device_id=&pull_id=&cron_time=&battery=`: answers HTTP 200 always, with `status` 200 and
  `data.image_url`, or `status` 204 when the frame already shows the right picture. `data.next_cron_time` (UTC) is when to
  wake. It is always there: without it the frame would stop for good.
- `GET /eink_signal?pull_id=&success=1`: the frame shows the picture. Until it says so, it is offered the same one again.
