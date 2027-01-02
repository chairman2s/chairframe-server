# Home Assistant

The `chairframe` integration (in `custom_components/chairframe/`) puts every frame in Home Assistant as a device of
its own. It talks to ChairFrame-Server for what plays, and to the EO1's own agent for its screen.

## Install

1. HACS → ⋮ → Custom repositories → `https://github.com/chairman2s/chairframe-server`, type **Integration**.
2. Download **ChairFrame** and restart Home Assistant.
3. Settings → Devices & services → Add integration → **ChairFrame**:
   - **Server address**: `http://192.168.1.13:8090`.
   - **Notification key**: the server's `NOTIFY_KEY` (empty: no notifications).
   - **Frame address**: filled in from where the server last saw the frame.
   - **Access code**: the frame's control page password (how to read it: [notifications.md](notifications.md)).
     Leave it empty to skip the screen entities.

Without HACS: copy `custom_components/chairframe` into Home Assistant's `config/custom_components/`.

### From the `eo1bian` integration (before 0.6.0)

Until 0.6.0 the integration was called `eo1bian` ("EO1 frame (ChairFrame-Server)"). Home Assistant cannot rename an
integration, so it is set up once more. The devices get the same names, and their entities the same entity ids, as long
as the old one is removed first. Two things change:

- A device that was in an area had the area in its entity ids (`light.living_room_eo1_frame_screen`). The new one is
  in no area until you put it back, and its ids start with the device's name (`light.eo1_frame_screen`).
- Home Assistant gives each device a new id. An action that picked a frame in `device` needs it picked again. Its id
  on the server, such as `landscape`, stays: an action that gives that keeps working.

1. Have the server's `NOTIFY_KEY` and the EO1's access code at hand: they are typed in again.
2. Settings → Devices & services → **EO1 frame** → ⋮ → **Delete**. This frees the entity ids.
3. HACS → **EO1 frame (ChairFrame-Server)** → ⋮ → **Remove**. This deletes `config/custom_components/eo1bian`.
4. HACS → **ChairFrame** → **Download** (add the custom repository again if it is gone), and restart Home Assistant.
5. Add the integration as above.
6. Put the devices back in their areas, and rename entity ids that something uses.
7. In automations and scripts, the actions are now `chairframe.*` instead of `eo1bian.*`, with the same fields. Pick
   the frame in `device` again, or give its id on the server.

## Devices

- **The EO1** is "EO1 frame", with the entities below.
- **Every other frame** on the server's **Devices** page is a device with the name it has there. A new frame appears by
  itself within seconds, a new name follows, and a frame removed there goes away here. A new name does not change the
  entity ids. The first landscape frame appears once a landscape screen has asked for pictures.

An older server, without devices, gives only the EO1.

## Entities

Those of the EO1:

| Entity | From | |
|---|---|---|
| `light.eo1_frame_screen` | frame | The screen on/off and its brightness. The same as the frame's own button: off stays off past the next scheduled morning, until it is switched on again |
| `switch.eo1_frame_automatic_brightness` | frame | Follow the room light |
| `camera.eo1_frame_screen` | frame | A screenshot: what the screen shows now, notifications included |
| `sensor.eo1_frame_room_light`, `..._processor_temperature` | frame | Light in the room (lx); the frame's processor temperature, not the room's (75 to 85 °C is normal while it plays) |
| `sensor.eo1_frame_now_showing` | server | The title on screen; attributes: album, kind, picture URL, seconds left, next title and album, the notification showing |
| `image.eo1_frame_now_showing` | server | The art on screen, as the server sends it |
| `button.eo1_frame_next`, `..._previous` | server | Next/previous item (dismisses a notification on screen) |
| `button.eo1_frame_show_qr_code` | server | The QR code for adding photos from a phone, on the frame for 5 minutes ([uploads.md](uploads.md)) |
| `switch.eo1_frame_album_<name>` | server | One per album; new albums get one by themselves |
| `number.eo1_frame_display_time` | server | Minutes per item |
| `notify.eo1_frame_notification` | server | `notify.send_message`: title and message, 60 s |

The other frames have the ones from the server, with their own name in the entity id:
`sensor.<frame>_now_showing`, `image.<frame>_now_showing`, `button.<frame>_next` and `..._previous`,
`switch.<frame>_album_<name>` and `number.<frame>_display_time`. Frames that can draw over the art also have:

| Entity | |
|---|---|
| `switch.<frame>_clock_and_date` | The clock and the date in the corner |
| `notify.<frame>_notification` | As for the EO1 |
| `button.<frame>_show_qr_code` | The QR code for adding photos from a phone, for 5 minutes ([`uploads.md`](uploads.md)) |
| `switch.<frame>_weather` | The weather in the corner: what `chairframe.update_weather` sent last |

A Bloomin8 frame also has `button.<frame>_show_now`: it wakes the frame over Bluetooth and changes its picture
([`bloomin8.md`](bloomin8.md#show-now)).

The server is polled every 10 s, the frame every 30 s. A frame that is away shows its entities as unavailable;
the server's keep working.

## The family calendar

For a home that uses the [family calendar](family.md). Without it, nothing here applies and nothing is added.

Settings → Devices & services → **ChairFrame** → **Configure** shows a code. Type it on a screen or phone that has the calendar, under **Let a screen in**, and press Submit. (A
new installation offers this at the end.) Home Assistant is then in the calendar's list of screens, and can be taken away there; **Configure** also lets it in again, or stops using the
calendar. The device "Family calendar" has:

| Entity | |
|---|---|
| `calendar.family_calendar` | All events, the next 60 days in its state. Events can be made, changed and deleted, repeating ones for one date, or this and all later. Events from a calendar by link can only be read |
| `todo.family_calendar_<list>` | One for each list: add, tick, rename, move, delete, a date to be done by |
| `sensor.family_calendar_<person>_stars` | What a person has earned and not spent |

Home Assistant's calendar has no place for people, reminders and countdowns: an event made there has none, and one that is changed there keeps its own.

The event `chairframe_reminder` comes once for each reminder of an event, up to 10 minutes late when Home Assistant was away. Its data: `title`, `start` (the
household's time, or a date), `minutes` (before the start), `location`, `people` (names), `id`, `config_entry_id`.

```yaml
# Ida's reminders on Ida's phone
triggers:
  - trigger: event
    event_type: chairframe_reminder
conditions: "{{ 'Ida' in trigger.event.data.people }}"
actions:
  - action: notify.mobile_app_ida
    data:
      title: "{{ trigger.event.data.title }}"
      message: "{{ trigger.event.data.start[11:] or 'All day' }} {{ trigger.event.data.location }}"
```

## Actions

The actions that show something for a while (`show_notification`, `show_picture`, `show_weather`, `show_sky`) take the frame
in `device`: pick it in the action editor, or give its id on the server. Left out, it is the EO1. E-ink frames cannot show
them.

`chairframe.show_notification`: `message`, and optionally `title`, `seconds` (5 to 3600), `urgent`, `tag`. See
[notifications.md](notifications.md) for how they behave.

`chairframe.show_picture`: a picture on the frame for a while, then the art comes back. The picture comes from a
camera or image entity (`entity_id`: its picture right now) or a `url`. Optionally `title` and `message` (a
band over it), `seconds`, `urgent`, `tag`. It goes through the same queue as notifications.

`chairframe.show_weather`: a weather picture on the frame for a while (120 s by default), drawn by the server in
Norwegian: now (big), today's high and low, wind, the next 8 hours and the next 5 days, on colours that follow
the weather and the time of day. It takes a `weather` entity (`entity_id`) and reads its hourly and daily
forecasts; optionally `location`, `seconds`, `urgent`, `tag` (`weather` by default, so a new one replaces it).

```yaml
# Every morning at 07:00, the weather for two minutes
- triggers:
    - trigger: time
      at: "07:00:00"
  actions:
    - action: chairframe.show_weather
      data:
        entity_id: weather.forecast_home
        seconds: 120
```

`chairframe.update_weather`: the weather now (`entity_id`) for the corner of landscape frames
([`play.md`](play.md)). Nothing shows on the EO1. It is gone after two hours without an update, so call it often:

```yaml
- triggers:
    - trigger: time_pattern
      minutes: "/15"
    - trigger: homeassistant
      event: start
  actions:
    - action: chairframe.update_weather
      data:
        entity_id: weather.forecast_home
```

`chairframe.show_sky`: the stars, planets and Moon above the home right now, as through a window facing `direction`
(`south` by default, `north`, `east`, `west`). Optionally `location`, `seconds`, `urgent`, `tag` (`sky` by default).

```yaml
# An hour and a half after sunset: the sky for five minutes
- triggers:
    - trigger: sun
      event: sunset
      offset: "01:30:00"
  actions:
    - action: chairframe.show_sky
      data:
        direction: south
        seconds: 300
```

`chairframe.show_page`: a web page (`url`), such as a dashboard, on an Android frame instead of its pictures. Needs the
[ChairFrame app](../android/README.md) 1.3. Optionally `device` (the frame: pick it in the action editor, or give its id on the
server; the first landscape frame when left out; the EO1 cannot show pages), `seconds` and `tag`. It stays until `chairframe.clear_page`, its time is up, or someone goes back to the
pictures on the frame. Asking again with the same `tag` goes on with the same page, so one that people closed stays
closed; a page that had `seconds` and is asked for again without them counts as a new one. It does not light a dark
screen.

```yaml
# The 3D printer, for as long as it prints and ten minutes after
- triggers:
    - trigger: state
      entity_id: sensor.printer_state
  conditions: "{{ trigger.to_state.state in ['printing', 'complete', 'cancelled'] }}"
  actions:
    - action: chairframe.show_page
      data: >
        {% set page = {'url': 'http://192.168.1.40:8123/photo-frame/printer', 'tag': 'printer'} %}
        {{ page if trigger.to_state.state == 'printing' else dict(page, seconds=600) }}
```

`chairframe.show_qr_code`: the QR code for adding photos from a phone, on a frame (`device`; the EO1 when left out). Optionally
`album` (the photos go there, such as Party) and `seconds` (300). See [`uploads.md`](uploads.md).

`chairframe.clear_notification`: `tag`, or nothing for all; on one frame (`device`), or on every one.

```yaml
# The washing machine is done: on the frame for two minutes; gone when the door opens
- triggers:
    - trigger: state
      entity_id: sensor.washer_state
      to: "done"
  actions:
    - action: chairframe.show_notification
      data:
        title: Washing machine
        message: Done. Time to hang it up.
        seconds: 120
        tag: washer
- triggers:
    - trigger: state
      entity_id: binary_sensor.washer_door
      to: "on"
  actions:
    - action: chairframe.clear_notification
      data:
        tag: washer
```

```yaml
# The doorbell: the camera's picture on the frame for 45 s, waking a dark screen
- triggers:
    - trigger: state
      entity_id: binary_sensor.doorbell
      to: "on"
  actions:
    - action: chairframe.show_picture
      data:
        entity_id: camera.front_door
        title: Someone is at the door
        seconds: 45
        urgent: true
        tag: doorbell
```

## Tests

`tests_ha/` runs the integration inside a real Home Assistant core, with the server and the frame mocked. The family calendar is not mocked: `test_family.py`
runs the real one, and is skipped without `fastapi` and `segno`:

```sh
uv venv /tmp/ha && uv pip install -p /tmp/ha/bin/python pytest-homeassistant-custom-component PyTurboJPEG fastapi segno "opentelemetry-api<1.46"
/tmp/ha/bin/python -m pytest tests_ha -o asyncio_mode=auto -o asyncio_default_fixture_loop_scope=function
```
