package com.github.chairman2s.eo1frame;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.admin.DevicePolicyManager;
import android.content.ComponentName;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.text.InputType;
import android.util.Log;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewConfiguration;
import android.view.WindowManager;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.TextView;

import java.util.ArrayList;
import java.util.List;

/**
 * The photos (the server's player page), filling the screen, and a dashboard beside them: a swipe to the left opens it,
 * and it goes away by itself. A long press on the photos opens the menu. Everything else goes to the page.
 */
public class MainActivity extends Activity {
    private static final String TAG = "eo1frame", FRAMEO = "net.frameo.frame";
    private static final int LONG_PRESS_MS = 1_500, SLIDE_MS = 250;
    private static final int BACK_MS = 2 * 60_000, BACK_LOGIN_MS = 15 * 60_000; // typing is not seen as touches
    private static final int PRELOAD_MS = 30_000;
    private static final int BAR_DP = 48, EDGE_DP = 32, SWIPE_DP = 100;

    /** Home Assistant's own kiosk mode: no sidebar and header. It listens once it has started. */
    private static final String KIOSK = "(function () { var n = 0, t = setInterval(function () {"
            + " var e = document.querySelector('home-assistant');"
            + " if (++n > 240 || (e && e.hass && e.hass.kioskMode)) { clearInterval(t); return; }"
            + " if (e && e.hass) window.dispatchEvent(new CustomEvent('hass-kiosk-mode', {detail: {enable: true}}));"
            + " }, 500); })()";

    private final Handler main = new Handler(Looper.getMainLooper());
    private Prefs prefs;
    private Page photos, dashboard;
    private FrameLayout side; // the dashboard, with the bar above it
    private boolean sideOpen, menuOpen, swallow, swiping;
    private float downX, downY;

    private final Runnable longPress = this::longPressed, back = this::showPhotos, preload = this::preload;
    private final SharedPreferences.OnSharedPreferenceChangeListener changed = (p, key) -> {
        if ("dashboard".equals(key)) main.post(this::newDashboard);
    };

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = new Prefs(this);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.BLACK);
        photos = new Page(this, "the photo server", null);
        root.addView(photos, Page.match());
        side = makeSide();
        side.setVisibility(View.INVISIBLE);
        root.addView(side, Page.match());
        setContentView(root);
        takeExtras(getIntent());
        prefs.listen(changed);
        startForegroundService(new Intent(this, ScreenService.class));
        if (prefs.server().isEmpty()) askServer();
        else openPhotos();
        main.postDelayed(preload, PRELOAD_MS);
    }

    @Override
    protected void onNewIntent(Intent intent) {
        if (takeExtras(intent)) openPhotos();
    }

    /**
     * For adb shell am start -n com.github.chairman2s.eo1frame/.MainActivity:
     * --es server http://192.168.1.13:8090 and --ez home true. True: there is a new server.
     */
    private boolean takeExtras(Intent i) {
        if (i == null) return false;
        if (i.hasExtra("home")) setHome(i.getBooleanExtra("home", false));
        String s = i.getStringExtra("server");
        return s != null && prefs.setServer(s);
    }

    private void openPhotos() {
        photos.open(prefs.server() + "/play?" + prefs.me());
    }

    // ---- the dashboard ----

    private int px(int dp) {
        return Math.round(dp * getResources().getDisplayMetrics().density);
    }

    private FrameLayout makeSide() {
        FrameLayout f = new FrameLayout(this);
        f.setBackgroundColor(0xFF111111);
        TextView bar = new TextView(this);
        bar.setText("‹  Bilder");
        bar.setTextSize(20);
        bar.setTextColor(0xFFE1E1E1);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.setPadding(px(20), 0, px(40), 0);
        bar.setOnClickListener(v -> showPhotos());
        f.addView(bar, new FrameLayout.LayoutParams(FrameLayout.LayoutParams.WRAP_CONTENT, px(BAR_DP)));
        dashboard = new Page(this, "Home Assistant", KIOSK);
        dashboard.setAwake(false);
        FrameLayout.LayoutParams below = Page.match();
        below.topMargin = px(BAR_DP);
        f.addView(dashboard, below);
        return f;
    }

    /** Loaded ahead, since a frame needs many seconds for it, but not while the photos start. */
    private void preload() {
        if (!dashboard.isOpen() && !prefs.dashboard().isEmpty()) openDashboard();
    }

    private void openDashboard() {
        dashboard.say("Laster …");
        dashboard.open(prefs.dashboard());
    }

    private void newDashboard() {
        dashboard.close();
        if (prefs.dashboard().isEmpty()) showPhotos();
        else openDashboard();
    }

    private void showDashboard() {
        if (sideOpen || prefs.dashboard().isEmpty()) return;
        sideOpen = true;
        dashboard.setAwake(true);
        if (!dashboard.isOpen()) openDashboard();
        side.animate().cancel();
        side.setTranslationX(side.getRootView().getWidth());
        side.setVisibility(View.VISIBLE);
        side.animate().translationX(0).setDuration(SLIDE_MS).withEndAction(() -> photos.setAwake(false));
        stay();
    }

    private void showPhotos() {
        main.removeCallbacks(back);
        if (!sideOpen) return;
        sideOpen = false;
        photos.setAwake(true);
        side.animate().cancel();
        side.animate().translationX(side.getWidth()).setDuration(SLIDE_MS).withEndAction(() -> {
            side.setVisibility(View.INVISIBLE);
            String at = dashboard.at();
            // someone went elsewhere in Home Assistant: next time, the frame's own dashboard. A login is left alone.
            if (!at.isEmpty() && !isLogin(at) && !at.startsWith(prefs.dashboard())) openDashboard();
            dashboard.setAwake(false);
        });
    }

    private static boolean isLogin(String url) {
        return url.contains("/auth/authorize");
    }

    /** The photos come back this long after the last touch. */
    private void stay() {
        main.removeCallbacks(back);
        if (sideOpen) main.postDelayed(back, isLogin(dashboard.at()) ? BACK_LOGIN_MS : BACK_MS);
    }

    // ---- touch ----

    @Override
    public boolean dispatchTouchEvent(MotionEvent e) {
        ScreenService.used();
        stay();
        float dx = e.getX() - downX, dy = e.getY() - downY;
        switch (e.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                swallow = false;
                downX = e.getX();
                downY = e.getY();
                // On the dashboard only from the edge: its sliders go sideways too
                swiping = sideOpen ? downX < px(EDGE_DP) : !prefs.dashboard().isEmpty();
                if (!sideOpen) main.postDelayed(longPress, LONG_PRESS_MS); // Home Assistant has its own long press
                break;
            case MotionEvent.ACTION_POINTER_DOWN:
                swiping = false;
                main.removeCallbacks(longPress);
                break;
            case MotionEvent.ACTION_MOVE:
                if (Math.hypot(dx, dy) > 2 * ViewConfiguration.get(this).getScaledTouchSlop())
                    main.removeCallbacks(longPress);
                if (swiping && Math.abs(dx) > px(SWIPE_DP) && Math.abs(dx) > 2 * Math.abs(dy)) {
                    swiping = false;
                    if (sideOpen == dx > 0) {
                        takeTouch();
                        if (sideOpen) showPhotos();
                        else showDashboard();
                    }
                }
                break;
            case MotionEvent.ACTION_UP:
            case MotionEvent.ACTION_CANCEL:
                main.removeCallbacks(longPress);
                break;
            default:
        }
        return swallow || super.dispatchTouchEvent(e);
    }

    /** The rest of this touch is the app's; the page must not take it for a tap. */
    private void takeTouch() {
        MotionEvent cancel = MotionEvent.obtain(0, 0, MotionEvent.ACTION_CANCEL, 0, 0, 0);
        super.dispatchTouchEvent(cancel);
        cancel.recycle();
        swallow = true;
    }

    private void longPressed() {
        takeTouch();
        menu();
    }

    // ---- the menu ----

    private void menu() {
        if (menuOpen || isFinishing()) return;
        List<String> names = new ArrayList<>();
        List<Runnable> actions = new ArrayList<>();
        if (!prefs.dashboard().isEmpty()) {
            names.add("Home Assistant");
            actions.add(this::showDashboard);
        }
        names.add("Reload the pages");
        actions.add(() -> {
            openPhotos();
            if (dashboard.isOpen()) openDashboard();
        });
        names.add("Server address");
        actions.add(this::askServer);
        if (!ScreenService.mayTurnOff(this)) {
            names.add("Allow turning the screen off at night");
            actions.add(() -> open(new Intent(DevicePolicyManager.ACTION_ADD_DEVICE_ADMIN)
                    .putExtra(DevicePolicyManager.EXTRA_DEVICE_ADMIN, new ComponentName(this, Admin.class))
                    .putExtra(DevicePolicyManager.EXTRA_ADD_EXPLANATION, getString(R.string.admin_about))));
        }
        names.add(isHome() ? "Do not start with the frame" : "Start with the frame");
        actions.add(() -> {
            boolean on = !isHome();
            setHome(on);
            if (on) open(new Intent(Settings.ACTION_HOME_SETTINGS)); // Android asks people which home to use
        });
        names.add("Wi-Fi");
        actions.add(() -> open(new Intent(Settings.ACTION_WIFI_SETTINGS)));
        names.add("Android settings");
        actions.add(() -> open(new Intent(Settings.ACTION_SETTINGS)));
        Intent frameo = getPackageManager().getLaunchIntentForPackage(FRAMEO);
        if (frameo != null) {
            names.add("Open Frameo");
            actions.add(() -> open(frameo));
        }
        menuOpen = true;
        AlertDialog d = new AlertDialog.Builder(this).setTitle(R.string.app_name)
                .setItems(names.toArray(new String[0]), (x, i) -> actions.get(i).run())
                .setNegativeButton("Close", null).create();
        d.setOnDismissListener(x -> {
            menuOpen = false;
            fullScreen();
        });
        d.show();
        main.postDelayed(() -> { // left open: the photos come back
            if (d.isShowing()) d.dismiss();
        }, 60_000);
    }

    private void open(Intent i) {
        try {
            startActivity(i);
        } catch (RuntimeException e) {
            Log.w(TAG, "cannot open " + i, e);
        }
    }

    private void askServer() {
        EditText address = new EditText(this);
        address.setSingleLine();
        address.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        address.setHint("192.168.1.13:8090");
        address.setText(prefs.server());
        new AlertDialog.Builder(this).setTitle("Server address").setView(address)
                .setPositiveButton("Save", (d, w) -> {
                    if (prefs.setServer(address.getText().toString())) openPhotos();
                    else askServer();
                })
                .setNegativeButton("Cancel", null).setOnDismissListener(d -> {
                    fullScreen();
                    if (prefs.server().isEmpty()) photos.say("No server address yet. Hold a finger on the screen.");
                }).show();
    }

    // ---- the home screen: the .Home alias in the manifest. adb may not switch it, only the app itself ----

    private ComponentName homeAlias() {
        return new ComponentName(this, getPackageName() + ".Home");
    }

    private boolean isHome() {
        return getPackageManager().getComponentEnabledSetting(homeAlias())
                == PackageManager.COMPONENT_ENABLED_STATE_ENABLED;
    }

    private void setHome(boolean on) {
        getPackageManager().setComponentEnabledSetting(homeAlias(), on ? PackageManager.COMPONENT_ENABLED_STATE_ENABLED
                : PackageManager.COMPONENT_ENABLED_STATE_DISABLED, PackageManager.DONT_KILL_APP);
    }

    // ---- the window ----

    @SuppressWarnings("deprecation")
    private void fullScreen() {
        getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                | View.SYSTEM_UI_FLAG_FULLSCREEN | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                | View.SYSTEM_UI_FLAG_LAYOUT_STABLE | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION);
    }

    @Override
    public void onWindowFocusChanged(boolean focus) {
        super.onWindowFocusChanged(focus);
        if (focus) fullScreen();
    }

    @Override
    protected void onResume() {
        super.onResume();
        (sideOpen ? dashboard : photos).setAwake(true);
    }

    @Override
    protected void onPause() {
        super.onPause();
        photos.setAwake(false);
        dashboard.setAwake(false);
    }

    @Override
    protected void onDestroy() {
        prefs.unlisten(changed);
        main.removeCallbacksAndMessages(null);
        photos.close();
        dashboard.close();
        super.onDestroy();
    }

    @Override
    public void onBackPressed() { // there is nothing behind the photos
        showPhotos();
    }
}
