package com.github.chairman2s.eo1frame;

import android.app.AlarmManager;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.app.admin.DevicePolicyManager;
import android.content.BroadcastReceiver;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.os.SystemClock;
import android.util.DisplayMetrics;
import android.util.Log;
import android.view.Display;
import android.view.WindowManager;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.Calendar;

/**
 * Turns the screen off at night and on in the morning. It asks the server for the hours (and for the pages that
 * MainActivity shows) and keeps them, so they also hold while the server is away. The frame runs on mains power, so the
 * CPU stays awake with the screen off.
 */
public class ScreenService extends Service {
    private static final String TAG = "eo1frame";
    private static final int TICK_MS = 5_000, ASK_MS = 10_000;
    private static final int STAY_MS = 5 * 60_000; // how long the screen stays on at night after someone used it

    /** The last touch, or the screen being turned on by hand; elapsedRealtime. Far back: nobody yet. */
    private static volatile long lastUse = -STAY_MS;

    private final Handler main = new Handler(Looper.getMainLooper());
    private Prefs prefs;
    private PowerManager power;
    private PowerManager.WakeLock cpu;
    private volatile boolean running = true;
    private int alarmFor = -1;

    static void used() {
        lastUse = SystemClock.elapsedRealtime();
    }

    static boolean mayTurnOff(Context c) {
        return c.getSystemService(DevicePolicyManager.class).isAdminActive(new ComponentName(c, Admin.class));
    }

    private final BroadcastReceiver screenOn = new BroadcastReceiver() {
        @Override
        public void onReceive(Context c, Intent i) {
            used(); // the power button, at night: leave it on for a while
        }
    };

    private final Runnable tick = new Runnable() {
        @Override
        public void run() {
            main.removeCallbacks(this);
            try {
                update();
            } catch (RuntimeException e) {
                Log.e(TAG, "screen", e);
            }
            main.postDelayed(this, TICK_MS);
        }
    };

    @Override
    public void onCreate() {
        prefs = new Prefs(this);
        power = getSystemService(PowerManager.class);
        getSystemService(NotificationManager.class)
                .createNotificationChannel(new NotificationChannel("run", "Running", NotificationManager.IMPORTANCE_MIN));
        startForeground(1, new Notification.Builder(this, "run").setSmallIcon(R.drawable.icon)
                .setContentTitle(getString(R.string.app_name)).build());
        cpu = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "eo1frame:cpu");
        cpu.acquire();
        registerReceiver(screenOn, new IntentFilter(Intent.ACTION_SCREEN_ON));
        new Thread(this::ask, "ask").start();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        tick.run();
        return START_STICKY;
    }

    @Override
    public void onDestroy() {
        running = false;
        main.removeCallbacks(tick);
        unregisterReceiver(screenOn);
        cpu.release();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    private void update() {
        Calendar now = Calendar.getInstance();
        int minute = now.get(Calendar.HOUR_OF_DAY) * 60 + now.get(Calendar.MINUTE);
        Night night = prefs.night();
        boolean dark = night.covers(minute);
        if (dark != prefs.dark()) {
            Log.i(TAG, dark ? "night" : "morning");
            prefs.setDark(dark);
            if (!dark && !power.isInteractive()) wake();
        }
        if (dark && power.isInteractive() && SystemClock.elapsedRealtime() - lastUse >= STAY_MS) sleep();
        setAlarm(night, minute, now);
    }

    private void sleep() {
        if (!mayTurnOff(this)) return; // the menu says so
        Log.i(TAG, "screen off");
        getSystemService(DevicePolicyManager.class).lockNow();
    }

    @SuppressWarnings("deprecation") // the newer ways need an activity on screen
    private void wake() {
        Log.i(TAG, "screen on");
        power.newWakeLock(PowerManager.SCREEN_BRIGHT_WAKE_LOCK | PowerManager.ACQUIRE_CAUSES_WAKEUP
                | PowerManager.ON_AFTER_RELEASE, "eo1frame:wake").acquire(5_000);
    }

    /** The ticks do the work; the alarm is for when Android has stopped the app in the meantime. */
    private void setAlarm(Night night, int minute, Calendar now) {
        AlarmManager alarms = getSystemService(AlarmManager.class);
        PendingIntent start = PendingIntent.getForegroundService(this, 0, new Intent(this, ScreenService.class),
                PendingIntent.FLAG_UPDATE_CURRENT);
        if (night.from == night.to) {
            if (alarmFor >= 0) alarms.cancel(start);
            alarmFor = -1;
            return;
        }
        int left = night.untilChange(minute), at = (minute + left) % 1440;
        if (at == alarmFor) return;
        alarmFor = at;
        Calendar when = (Calendar) now.clone();
        when.set(Calendar.SECOND, 1);
        when.add(Calendar.MINUTE, left);
        alarms.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, when.getTimeInMillis(), start);
    }

    // ---- the server ----

    private void ask() {
        while (running) {
            String server = prefs.server();
            if (!server.isEmpty()) {
                try {
                    String answer = get(server + "/api/frame/screen?scr=" + screenSize() + "&" + prefs.me());
                    JSONObject all = new JSONObject(answer);
                    String url = all.isNull("dashboard") ? "" : all.getString("dashboard");
                    if (!url.equals(prefs.dashboard())) prefs.setDashboard(url);
                    JSONObject page = all.optJSONObject("page");
                    String id = page == null ? "" : page.getString("id");
                    String at = page == null ? "" : page.getString("url");
                    if (!id.equals(prefs.pageId()) || !at.equals(prefs.pageUrl())) prefs.setPage(id, at);
                    Night n = Night.parse(answer);
                    Night old = prefs.night();
                    if (n.from != old.from || n.to != old.to) {
                        prefs.setNight(n);
                        main.post(tick);
                    }
                } catch (Exception e) { // away, or an older server: the hours it last gave still hold
                    Log.d(TAG, "server: " + e);
                }
            }
            SystemClock.sleep(ASK_MS);
        }
    }

    private static String get(String url) throws java.io.IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setConnectTimeout(8_000);
        c.setReadTimeout(8_000);
        try {
            if (c.getResponseCode() != 200) throw new java.io.IOException("HTTP " + c.getResponseCode());
            try (InputStream in = c.getInputStream()) {
                ByteArrayOutputStream out = new ByteArrayOutputStream();
                byte[] buf = new byte[4096];
                for (int n; (n = in.read(buf)) > 0 && out.size() < 65_536; ) out.write(buf, 0, n);
                return out.toString("UTF-8");
            }
        } finally {
            c.disconnect();
        }
    }

    private String screenSize() {
        Display d = getSystemService(WindowManager.class).getDefaultDisplay();
        DisplayMetrics m = new DisplayMetrics();
        d.getRealMetrics(m);
        return m.widthPixels + "x" + m.heightPixels;
    }
}
