package com.github.chairman2s.eo1frame;

import org.json.JSONException;
import org.json.JSONObject;

/** When the screen is off: from one time of day to another, in minutes after midnight. */
final class Night {
    static final Night NEVER = new Night(0, 0);

    final int from, to;

    Night(int from, int to) {
        this.from = from;
        this.to = to;
    }

    boolean covers(int minute) {
        if (from <= to) return from <= minute && minute < to;
        return minute >= from || minute < to; // over midnight
    }

    /** Minutes until the screen next goes off or on; at most a day. */
    int untilChange(int minute) {
        int a = Math.floorMod(from - minute - 1, 1440) + 1, b = Math.floorMod(to - minute - 1, 1440) + 1;
        return Math.min(a, b);
    }

    /** "23:30" to minutes after midnight. */
    static int minutes(String time) {
        String[] p = time.split(":");
        int h = Integer.parseInt(p[0]), m = Integer.parseInt(p[1]);
        if (p.length != 2 || h < 0 || h > 23 || m < 0 || m > 59) throw new IllegalArgumentException(time);
        return h * 60 + m;
    }

    /** The server's answer: {"night": null} or {"night": {"from": "23:00", "to": "07:00"}}. */
    static Night parse(String json) throws JSONException {
        JSONObject all = new JSONObject(json);
        if (!all.has("night")) throw new JSONException("no night in the answer");
        JSONObject n = all.optJSONObject("night");
        return n == null ? NEVER : new Night(minutes(n.getString("from")), minutes(n.getString("to")));
    }
}
