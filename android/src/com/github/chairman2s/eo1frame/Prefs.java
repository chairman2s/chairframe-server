package com.github.chairman2s.eo1frame;

import android.content.Context;
import android.content.SharedPreferences;

/** What survives a restart: the server's address, the night it last sent, and whether it is night now. */
final class Prefs {
    private final SharedPreferences p;

    Prefs(Context c) {
        p = c.getSharedPreferences("frame", Context.MODE_PRIVATE);
    }

    /** "http://192.168.1.13:8090", or "" before it is set. */
    String server() {
        return p.getString("server", "");
    }

    /** Takes what people type: without http://, with /play or a slash at the end. False: no address in it. */
    boolean setServer(String typed) {
        String s = typed.trim();
        if (!s.contains("://")) s = "http://" + s;
        android.net.Uri u = android.net.Uri.parse(s);
        String scheme = u.getScheme() == null ? "" : u.getScheme().toLowerCase(java.util.Locale.ROOT);
        if (!(scheme.equals("http") || scheme.equals("https")) || u.getHost() == null || u.getHost().isEmpty())
            return false;
        p.edit().putString("server", scheme + "://" + u.getEncodedAuthority()).apply();
        return true;
    }

    Night night() {
        return new Night(p.getInt("from", 0), p.getInt("to", 0));
    }

    void setNight(Night n) {
        p.edit().putInt("from", n.from).putInt("to", n.to).apply();
    }

    boolean dark() {
        return p.getBoolean("dark", false);
    }

    void setDark(boolean dark) {
        p.edit().putBoolean("dark", dark).apply();
    }
}
