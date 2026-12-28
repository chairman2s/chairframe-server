package com.github.chairman2s.eo1frame;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.admin.DevicePolicyManager;
import android.content.ComponentName;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Rect;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.text.InputType;
import android.util.Log;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewConfiguration;
import android.view.WindowManager;
import android.view.inputmethod.InputMethodManager;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.TextView;
import android.widget.Toast;

import java.io.File;
import java.util.ArrayList;
import java.util.List;

/**
 * The photos or the family calendar (the server's player page has both), filling the screen, and a dashboard beside
 * them: a swipe to the left opens it, and it goes away by itself. Home Assistant can also put a page there, which stays
 * until it says so. A long press opens the menu, as does Menu or a held OK on a remote. Everything else goes to the page.
 */
public class MainActivity extends Activity {
    private static final String TAG = "eo1frame", FRAMEO = "net.frameo.frame", SU = "/system/xbin/su";
    private static final int LONG_PRESS_MS = 1_500, SLIDE_MS = 250;
    private static final int BACK_MS = 2 * 60_000, BACK_LOGIN_MS = 15 * 60_000; // typing is not seen as touches
    private static final int PRELOAD_MS = 30_000, SERVICE_MS = 3_000, LOOK_AGAIN_MS = 15_000, VEIL_MS = 5_000;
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
    private TextView bar;
    private FrameLayout side; // the dashboard, with the bar above it
    private String sideShows = ""; // the address it was opened with
    private View veil; // black, for a TV that may not turn its screen off
    private boolean sideOpen, menuOpen, swallow, swiping, tv, okHeld, looking;
    private AlertDialog notFound; // while there is no server
    private float downX, downY;

    private final Runnable longPress = this::longPressed, back = this::showPhotos, preload = this::preload,
            longOk = this::okLongPressed, look = this::findServer, night = this::drawVeil;
    private final SharedPreferences.OnSharedPreferenceChangeListener changed = (p, key) -> {
        if ("dashboard".equals(key)) main.post(this::newDashboard);
        if ("page".equals(key) || "page_url".equals(key)) main.post(this::newPage);
        if ("dark".equals(key)) main.post(night);
        if ("shows".equals(key)) main.post(this::nameBar);
    };

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = new Prefs(this);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.BLACK);
        tv = ScreenService.isTv(this);
        photos = new Page(this, getString(R.string.photo_server), null,
                getString(tv ? R.string.hint_remote : R.string.hint_touch));
        root.addView(photos, Page.match());
        side = makeSide();
        side.setVisibility(View.INVISIBLE);
        root.addView(side, Page.match());
        veil = new View(this);
        veil.setBackgroundColor(Color.BLACK);
        veil.setVisibility(View.GONE);
        root.addView(veil, Page.match());
        setContentView(root);
        makeRoomForKeyboard(root);
        takeExtras(getIntent());
        prefs.listen(changed);
        main.postDelayed(this::startScreenService, SERVICE_MS);
        if (prefs.server().isEmpty()) findServer();
        else openPhotos();
        drawVeil();
        if (pageWanted()) main.post(this::newPage); // the app was restarted meanwhile
        main.postDelayed(preload, PRELOAD_MS);
    }

    /**
     * Android stops an app whose service does not start within some seconds, and a slow TV needs those for the first
     * page: so it starts after that, and not as a foreground service at once, which has the least time.
     */
    private void startScreenService() {
        Intent service = new Intent(this, ScreenService.class);
        try {
            startService(service);
        } catch (IllegalStateException e) { // started with the screen off
            startForegroundService(service);
        }
    }

    @Override
    protected void onNewIntent(Intent intent) {
        if (takeExtras(intent)) {
            hideNotFound();
            openPhotos();
        }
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
        photos.open(prefs.server() + "/play?" + prefs.me() + (tv ? "&screen=tv" : ""));
    }

    // ---- the dashboard ----

    private int px(int dp) {
        return Math.round(dp * getResources().getDisplayMetrics().density);
    }

    private FrameLayout makeSide() {
        FrameLayout f = new FrameLayout(this);
        f.setBackgroundColor(0xFF111111);
        bar = new TextView(this);
        nameBar();
        bar.setFocusable(false); // a remote has Back
        bar.setTextSize(20);
        bar.setTextColor(0xFFE1E1E1);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.setPadding(px(20), 0, px(40), 0);
        bar.setOnClickListener(v -> leave());
        f.addView(bar, new FrameLayout.LayoutParams(FrameLayout.LayoutParams.WRAP_CONTENT, px(BAR_DP)));
        dashboard = new Page(this, "Home Assistant", KIOSK, "");
        dashboard.setAwake(false);
        FrameLayout.LayoutParams below = Page.match();
        below.topMargin = px(BAR_DP);
        f.addView(dashboard, below);
        return f;
    }

    /** What is behind the dashboard. */
    private void nameBar() {
        bar.setText(prefs.shows().equals("photos") ? R.string.to_photos : R.string.to_calendar);
    }

    /** Loaded ahead, since a frame needs many seconds for it, but not while the photos start. */
    private void preload() {
        if (!dashboard.isOpen() && !prefs.dashboard().isEmpty()) openDashboard();
    }

    /** Home Assistant's page is up, or should be. */
    private boolean pageWanted() {
        return !prefs.pageId().isEmpty() && !prefs.pageClosed();
    }

    /** What belongs beside the photos now. */
    private String sideUrl() {
        return pageWanted() ? prefs.pageUrl() : prefs.dashboard();
    }

    private void openDashboard() {
        dashboard.say(getString(R.string.loading));
        sideShows = sideUrl();
        dashboard.open(sideShows);
    }

    private void newDashboard() {
        if (pageWanted()) return; // for after it
        dashboard.close();
        if (prefs.dashboard().isEmpty()) showPhotos();
        else openDashboard();
    }

    /** Home Assistant put a page up, changed it or took it away. */
    private void newPage() {
        if (pageWanted()) {
            if (!sideUrl().equals(sideShows) || !dashboard.isOpen()) openDashboard();
            showDashboard();
            stay();
        } else if (!sideUrl().equals(sideShows)) { // what is up is Home Assistant's page, and that is over
            showPhotos();
        } else {
            stay(); // the same address as the dashboard: it goes away like the dashboard does
        }
    }

    private void showPageAgain() {
        prefs.setPageClosed(false);
        newPage();
    }

    /** People go back to the photos. */
    private void leave() {
        if (sideOpen && pageWanted()) prefs.setPageClosed(true);
        showPhotos();
    }

    private void showDashboard() {
        if (sideOpen || sideUrl().isEmpty()) return;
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
            boolean elsewhere = !at.isEmpty() && !isLogin(at) && !at.startsWith(sideShows);
            if (sideUrl().isEmpty()) dashboard.close();
            else if (elsewhere || !sideUrl().equals(sideShows)) openDashboard();
            dashboard.setAwake(false);
        });
    }

    private static boolean isLogin(String url) {
        return url.contains("/auth/authorize");
    }

    /** The photos come back this long after the last touch. */
    private void stay() {
        main.removeCallbacks(back);
        if (sideOpen && !pageWanted()) main.postDelayed(back, isLogin(dashboard.at()) ? BACK_LOGIN_MS : BACK_MS);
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
                // On the dashboard and the calendar only from the edge: they use swipes themselves
                if (sideOpen) swiping = downX < px(EDGE_DP);
                else swiping = !prefs.dashboard().isEmpty() && (prefs.shows().equals("photos")
                        || downX > getWindow().getDecorView().getWidth() - px(EDGE_DP));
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
                        if (sideOpen) leave();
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

    // ---- a remote or a keyboard ----

    @Override
    public boolean dispatchKeyEvent(KeyEvent e) {
        boolean down = e.getAction() == KeyEvent.ACTION_DOWN;
        ScreenService.used();
        stay();
        if (veil.getVisibility() == View.VISIBLE) { // the first key only gives the screen back
            if (!down) drawVeil();
            return true;
        }
        switch (e.getKeyCode()) {
            case KeyEvent.KEYCODE_MENU:
                if (!down) menu();
                return true;
            case KeyEvent.KEYCODE_DPAD_CENTER: // sent on when it is let go, since it may turn out to be a long one
                if (down && e.getRepeatCount() == 0) {
                    okHeld = false;
                    main.postDelayed(longOk, ViewConfiguration.getLongPressTimeout() * 2L);
                } else if (down && e.isLongPress() && !okHeld) { // not every remote says so: the timer above
                    main.removeCallbacks(longOk);
                    okLongPressed();
                } else if (!down) {
                    main.removeCallbacks(longOk);
                    if (!okHeld && !e.isCanceled()) ok();
                }
                return true;
            case KeyEvent.KEYCODE_BACK: // closes what is open on the page. There is nothing behind the page
                if (!down && !e.isCanceled()) onBackPressed();
                return true;
            case KeyEvent.KEYCODE_ESCAPE: // Android makes it a Back when nobody takes it, and the page got it already
                super.dispatchKeyEvent(e);
                return true;
            default:
                return super.dispatchKeyEvent(e);
        }
    }

    /** OK is Enter to the page, but in a text field it opens the keyboard. */
    private void ok() {
        Page p = sideOpen ? dashboard : photos;
        p.inField(typing -> {
            if (!typing) {
                p.press(KeyEvent.KEYCODE_ENTER);
                return;
            }
            p.focus();
            View at = getCurrentFocus();
            if (at != null) getSystemService(InputMethodManager.class).showSoftInput(at, 0);
        });
    }

    private void okLongPressed() {
        okHeld = true;
        menu();
    }

    @Override
    public void onBackPressed() {
        if (sideOpen) leave();
        else photos.press(KeyEvent.KEYCODE_ESCAPE);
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
        if (!prefs.pageId().isEmpty() && prefs.pageClosed()) {
            names.add(getString(R.string.menu_page_again));
            actions.add(this::showPageAgain);
        }
        if (!prefs.server().isEmpty()) {
            names.add(getString(R.string.menu_shows));
            actions.add(this::askShows);
        }
        names.add(getString(R.string.menu_reload));
        actions.add(() -> {
            openPhotos();
            if (dashboard.isOpen()) openDashboard();
        });
        names.add(getString(R.string.menu_server));
        actions.add(this::askServer);
        if (!ScreenService.mayTurnOff(this)) {
            names.add(getString(R.string.menu_allow_off));
            actions.add(() -> open(new Intent(DevicePolicyManager.ACTION_ADD_DEVICE_ADMIN)
                    .putExtra(DevicePolicyManager.EXTRA_DEVICE_ADMIN, new ComponentName(this, Admin.class))
                    .putExtra(DevicePolicyManager.EXTRA_ADD_EXPLANATION, getString(R.string.admin_about))));
        }
        if (!tv) { // a TV keeps its own home screen
            names.add(getString(isHome() ? R.string.menu_no_start : R.string.menu_start));
            actions.add(() -> {
                boolean on = !isHome();
                setHome(on);
                if (on) open(new Intent(Settings.ACTION_HOME_SETTINGS)); // Android asks people which home to use
            });
        }
        names.add(getString(R.string.menu_wifi));
        actions.add(() -> open(new Intent(Settings.ACTION_WIFI_SETTINGS)));
        names.add(getString(R.string.menu_settings));
        actions.add(() -> open(new Intent(Settings.ACTION_SETTINGS)));
        Intent frameo = getPackageManager().getLaunchIntentForPackage(FRAMEO);
        if (frameo != null || new File(SU).exists()) { // others do not let an app do this
            names.add(getString(R.string.menu_restart));
            actions.add(this::confirmReboot);
        }
        if (frameo != null) {
            names.add(getString(R.string.menu_frameo));
            actions.add(() -> open(frameo));
        }
        if (!isHome()) {
            names.add(getString(R.string.menu_leave));
            actions.add(() -> moveTaskToBack(true));
        }
        menuOpen = true;
        AlertDialog d = new AlertDialog.Builder(this).setTitle(R.string.app_name)
                .setItems(names.toArray(new String[0]), (x, i) -> actions.get(i).run())
                .setNegativeButton(R.string.close, null).create();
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

    private void confirmReboot() {
        new AlertDialog.Builder(this).setTitle(R.string.menu_restart)
                .setMessage(R.string.restart_sure)
                .setPositiveButton(R.string.restart, (d, w) -> reboot())
                .setNegativeButton(R.string.cancel, null)
                .setOnDismissListener(x -> fullScreen()).show();
    }

    private void reboot() {
        new Thread(() -> {
            try {
                new ProcessBuilder(SU, "0", "reboot").start().waitFor();
            } catch (Exception e) {
                Log.w(TAG, "reboot failed", e);
            }
        }).start();
    }

    // ---- the server, and what this screen is for ----

    /** At the first start, and until there is one. */
    private void findServer() {
        main.removeCallbacks(look);
        if (looking) return;
        looking = true;
        photos.say(getString(R.string.looking));
        new Thread(() -> {
            List<String> found = Finder.find();
            main.post(() -> {
                looking = false;
                if (isDestroyed()) return;
                if (found.isEmpty()) noServer();
                else if (found.size() == 1) use(found.get(0));
                else chooseServer(found);
            });
        }, "find").start();
    }

    /** It keeps looking behind the question: the server may still be starting after a power cut. */
    private void noServer() {
        if (!prefs.server().isEmpty()) {
            Toast.makeText(this, R.string.not_found, Toast.LENGTH_LONG).show();
            return;
        }
        main.postDelayed(look, LOOK_AGAIN_MS);
        if (notFound != null) return;
        notFound = new AlertDialog.Builder(this).setTitle(R.string.not_found).setMessage(R.string.not_found_help)
                .setPositiveButton(R.string.look_again, (d, w) -> findServer())
                .setNegativeButton(R.string.type_address, (d, w) -> askServer())
                .setNeutralButton(R.string.menu_wifi, (d, w) -> open(new Intent(Settings.ACTION_WIFI_SETTINGS)))
                .setOnDismissListener(d -> {
                    notFound = null;
                    fullScreen();
                }).show();
    }

    private void hideNotFound() {
        main.removeCallbacks(look);
        if (notFound != null) notFound.dismiss();
    }

    private void chooseServer(List<String> found) {
        hideNotFound();
        new AlertDialog.Builder(this).setTitle(R.string.which_server)
                .setItems(found.toArray(new String[0]), (d, i) -> use(found.get(i)))
                .setOnDismissListener(d -> fullScreen()).show();
    }

    /** False: there is no address in it. */
    private boolean use(String server) {
        boolean first = prefs.server().isEmpty();
        if (!prefs.setServer(server)) return false;
        hideNotFound();
        openPhotos();
        if (first) askShows();
        return true;
    }

    private void askShows() {
        int[] texts = {R.string.for_both, R.string.for_calendar, R.string.for_photos};
        String[] values = {"both", "calendar", "photos"}, names = new String[texts.length];
        for (int i = 0; i < texts.length; i++) names[i] = getString(texts[i]);
        new AlertDialog.Builder(this).setTitle(R.string.what_for)
                .setItems(names, (d, i) -> setShows(values[i]))
                .setOnDismissListener(d -> fullScreen()).show();
    }

    private void setShows(String shows) {
        String url = prefs.server() + "/api/frame/shows?" + ScreenService.query(this, prefs);
        new Thread(() -> {
            int wrong = 0;
            try {
                Finder.http("POST", url, "{\"shows\":\"" + shows + "\"}");
                prefs.setShows(shows);
            } catch (Exception e) {
                Log.w(TAG, "shows: " + e);
                wrong = "HTTP 404".equals(e.getMessage()) ? R.string.no_calendar : R.string.not_saved;
            }
            int why = wrong;
            main.post(() -> {
                if (isDestroyed()) return;
                if (why == 0) openPhotos();
                else Toast.makeText(this, why, Toast.LENGTH_LONG).show();
            });
        }, "shows").start();
    }

    private void askServer() {
        EditText address = new EditText(this);
        address.setSingleLine();
        address.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        address.setHint("192.168.1.13");
        address.setText(prefs.server());
        AlertDialog d = new AlertDialog.Builder(this).setTitle(R.string.menu_server).setView(address)
                .setPositiveButton(R.string.save, (x, w) -> {
                    if (!use(address.getText().toString())) askServer();
                })
                .setNeutralButton(R.string.look_again, (x, w) -> findServer())
                .setNegativeButton(R.string.cancel, null).setOnDismissListener(x -> {
                    fullScreen();
                    if (prefs.server().isEmpty()) {
                        photos.say(getString(R.string.no_address) + "\n\n"
                                + getString(tv ? R.string.hint_remote : R.string.hint_touch));
                        main.postDelayed(look, 4 * LOOK_AGAIN_MS);
                    }
                }).create();
        address.setOnEditorActionListener((v, action, e) -> { // the keyboard's own OK is enough
            d.getButton(AlertDialog.BUTTON_POSITIVE).performClick();
            return true;
        });
        d.show();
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

    /** Full screen, Android does not move the page out from under the keyboard. */
    private static void makeRoomForKeyboard(FrameLayout root) {
        root.getViewTreeObserver().addOnGlobalLayoutListener(() -> {
            Rect seen = new Rect();
            root.getWindowVisibleDisplayFrame(seen);
            int height = root.getRootView().getHeight(), hidden = height - seen.bottom;
            int room = hidden > height / 5 ? hidden : 0;
            if (room != root.getPaddingBottom()) root.setPadding(0, 0, 0, room);
        });
    }

    /** At night on a TV that does not let us turn it off: black, and the TV may go to sleep as it is set up to. */
    private void drawVeil() {
        main.removeCallbacks(night);
        boolean dark = tv && prefs.dark() && !ScreenService.mayTurnOff(this);
        boolean on = dark && !ScreenService.usedLately();
        if (on != (veil.getVisibility() == View.VISIBLE)) {
            veil.setVisibility(on ? View.VISIBLE : View.GONE);
            if (on) getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
            else getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        }
        if (dark) main.postDelayed(night, VEIL_MS);
    }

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
        ScreenService.inFront = true;
        if (tv) ScreenService.used(); // someone opened it, perhaps at night
        (sideOpen ? dashboard : photos).setAwake(true);
        drawVeil();
    }

    @Override
    protected void onPause() {
        super.onPause();
        ScreenService.inFront = false;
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

}
