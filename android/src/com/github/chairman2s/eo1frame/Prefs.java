package com.github.chairman2s.eo1frame;

import android.content.Context;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Build;

import java.util.UUID;

/**
 * What survives a restart: the server's address, who this frame is, the night and the dashboard the server last sent,
 * and whether it is night now.
 */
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
        boolean bare = !s.contains("://"); // then the port is the server's usual one
        if (bare) s = "http://" + s;
        android.net.Uri u = android.net.Uri.parse(s);
        String scheme = u.getScheme() == null ? "" : u.getScheme().toLowerCase(java.util.Locale.ROOT);
        if (!(scheme.equals("http") || scheme.equals("https")) || u.getHost() == null || u.getHost().isEmpty())
            return false;
        String port = bare && u.getPort() < 0 ? ":" + Finder.PORT : "";
        p.edit().putString("server", scheme + "://" + u.getEncodedAuthority() + port).apply();
        return true;
    }

    /** For the server's addresses: who this frame is, made up once, and a name for people until they give it one. */
    String me() {
        synchronized (Prefs.class) { // the screen service and the page both ask at the first start
            String id = p.getString("device", "");
            if (id.isEmpty()) {
                id = "app-" + UUID.randomUUID().toString().substring(0, 8);
                p.edit().putString("device", id).commit();
            }
            return "device=" + id + "&name=" + Uri.encode(Build.MODEL);
        }
    }

    Night night() {
        return new Night(p.getInt("from", 0), p.getInt("to", 0));
    }

    void setNight(Night n) {
        p.edit().putInt("from", n.from).putInt("to", n.to).apply();
    }

    /** The dashboard's address from the server, or "" for none. */
    String dashboard() {
        return p.getString("dashboard", "");
    }

    void setDashboard(String url) {
        boolean web = url.startsWith("http://") || url.startsWith("https://");
        p.edit().putString("dashboard", web ? url : "").apply();
    }

    /** "photos", "calendar" or "both": what the server says this screen is for. */
    String shows() {
        return p.getString("shows", "photos");
    }

    void setShows(String shows) {
        p.edit().putString("shows", shows).apply();
    }

    /** The page Home Assistant wants on the screen now, by its id; "" for none. */
    String pageId() {
        return p.getString("page", "");
    }

    String pageUrl() {
        return p.getString("page_url", "");
    }

    void setPage(String id, String url) {
        boolean web = url.startsWith("http://") || url.startsWith("https://");
        p.edit().putString("page_url", web ? url : "").putString("page", web ? id : "").apply();
    }

    /** Someone went back to the photos from it: it stays away. */
    boolean pageClosed() {
        return pageId().equals(p.getString("page_closed", ""));
    }

    void setPageClosed(boolean closed) {
        p.edit().putString("page_closed", closed ? pageId() : "").apply();
    }

    /** Keep the listener somewhere: Android holds it only weakly. */
    void listen(SharedPreferences.OnSharedPreferenceChangeListener l) {
        p.registerOnSharedPreferenceChangeListener(l);
    }

    void unlisten(SharedPreferences.OnSharedPreferenceChangeListener l) {
        p.unregisterOnSharedPreferenceChangeListener(l);
    }

    /** We turned a TV off, so we turn it on again. */
    boolean slept() {
        return p.getBoolean("slept", false);
    }

    void setSlept(boolean slept) {
        p.edit().putBoolean("slept", slept).apply();
    }

    boolean dark() {
        return p.getBoolean("dark", false);
    }

    void setDark(boolean dark) {
        p.edit().putBoolean("dark", dark).apply();
    }
}
