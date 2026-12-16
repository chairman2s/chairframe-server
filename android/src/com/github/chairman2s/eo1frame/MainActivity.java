package com.github.chairman2s.eo1frame;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.admin.DevicePolicyManager;
import android.content.ComponentName;
import android.content.Intent;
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
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.TextView;

import java.util.ArrayList;
import java.util.List;

/** The server's player page, filling the screen. A long press opens the menu; everything else goes to the page. */
public class MainActivity extends Activity {
    private static final String TAG = "eo1frame", FRAMEO = "net.frameo.frame";
    private static final int RETRY_MS = 10_000, LONG_PRESS_MS = 1_500;

    private final Handler main = new Handler(Looper.getMainLooper());
    private Prefs prefs;
    private FrameLayout root;
    private WebView web;
    private TextView message;
    private boolean failed, menuOpen, swallow;
    private float downX, downY;

    private final Runnable load = this::load, longPress = this::longPressed;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = new Prefs(this);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        root = new FrameLayout(this);
        root.setBackgroundColor(Color.BLACK);
        message = new TextView(this);
        message.setTextColor(0xFFB0B8C0);
        message.setTextSize(20);
        message.setGravity(Gravity.CENTER);
        message.setPadding(48, 48, 48, 48);
        root.addView(message, match());
        setContentView(root);
        takeServer(getIntent());
        takeHome(getIntent());
        startForegroundService(new Intent(this, ScreenService.class));
        if (prefs.server().isEmpty()) askServer();
        else load();
    }

    @Override
    protected void onNewIntent(Intent intent) {
        takeHome(intent);
        if (takeServer(intent)) load();
    }

    /** adb shell am start -n com.github.chairman2s.eo1frame/.MainActivity --es server http://192.168.1.13:8090 */
    private boolean takeServer(Intent i) {
        String s = i == null ? null : i.getStringExtra("server");
        return s != null && prefs.setServer(s);
    }

    // ---- the home screen: the .Home alias in the manifest. adb may not switch it, only the app itself ----

    /** adb shell am start -n com.github.chairman2s.eo1frame/.MainActivity --ez home true */
    private void takeHome(Intent i) {
        if (i != null && i.hasExtra("home")) setHome(i.getBooleanExtra("home", false));
    }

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

    private static FrameLayout.LayoutParams match() {
        return new FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT);
    }

    // ---- the page ----

    private void load() {
        main.removeCallbacks(load);
        if (prefs.server().isEmpty()) return;
        if (web == null) makeWeb();
        failed = false;
        web.loadUrl(prefs.server() + "/play");
    }

    private void makeWeb() {
        web = new WebView(this);
        web.setBackgroundColor(Color.BLACK);
        web.setVisibility(View.INVISIBLE); // the message stays until the page is there
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true); // the page remembers a hidden clock
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        web.setWebViewClient(new Client());
        root.addView(web, match());
    }

    private void dropWeb() {
        if (web == null) return;
        root.removeView(web);
        web.destroy();
        web = null;
    }

    private void retry(String why) {
        failed = true;
        Log.w(TAG, "page: " + why);
        message.setText("Cannot reach the photo server\n" + prefs.server() + "\n\nTrying again. Hold a finger on the"
                + " screen for the menu.");
        if (web != null) web.setVisibility(View.INVISIBLE);
        main.removeCallbacks(load);
        main.postDelayed(load, RETRY_MS);
    }

    private class Client extends WebViewClient {
        @Override
        public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
            if (r.isForMainFrame()) retry(String.valueOf(e.getDescription()));
        }

        @Override
        public void onReceivedHttpError(WebView v, WebResourceRequest r, WebResourceResponse e) {
            if (r.isForMainFrame()) retry("HTTP " + e.getStatusCode());
        }

        @Override
        public void onPageFinished(WebView v, String url) {
            if (!failed) v.setVisibility(View.VISIBLE);
        }

        @Override
        public boolean onRenderProcessGone(WebView v, RenderProcessGoneDetail d) {
            Log.w(TAG, "the page's process went away, crashed: " + d.didCrash());
            if (v == web) {
                dropWeb();
                main.postDelayed(load, 2_000);
            }
            return true; // handled: the app itself lives on
        }
    }

    // ---- touch and the menu ----

    @Override
    public boolean dispatchTouchEvent(MotionEvent e) {
        ScreenService.used();
        switch (e.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                swallow = false;
                downX = e.getX();
                downY = e.getY();
                main.postDelayed(longPress, LONG_PRESS_MS);
                break;
            case MotionEvent.ACTION_MOVE:
                int slop = 2 * ViewConfiguration.get(this).getScaledTouchSlop();
                if (Math.hypot(e.getX() - downX, e.getY() - downY) > slop) main.removeCallbacks(longPress);
                break;
            case MotionEvent.ACTION_UP:
            case MotionEvent.ACTION_CANCEL:
                main.removeCallbacks(longPress);
                break;
            default:
        }
        return swallow || super.dispatchTouchEvent(e);
    }

    private void longPressed() {
        MotionEvent cancel = MotionEvent.obtain(0, 0, MotionEvent.ACTION_CANCEL, 0, 0, 0);
        super.dispatchTouchEvent(cancel); // so the page does not take it for a tap
        cancel.recycle();
        swallow = true;
        menu();
    }

    private void menu() {
        if (menuOpen || isFinishing()) return;
        List<String> names = new ArrayList<>();
        List<Runnable> actions = new ArrayList<>();
        names.add("Reload the page");
        actions.add(this::load);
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
                    if (prefs.setServer(address.getText().toString())) load();
                    else askServer();
                })
                .setNegativeButton("Cancel", null).setOnDismissListener(d -> {
                    fullScreen();
                    if (prefs.server().isEmpty()) message.setText("No server address yet. Hold a finger on the screen.");
                }).show();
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
        if (web != null) web.onResume();
    }

    @Override
    protected void onPause() {
        super.onPause();
        if (web != null) web.onPause();
    }

    @Override
    protected void onDestroy() {
        main.removeCallbacksAndMessages(null);
        dropWeb();
        super.onDestroy();
    }

    @Override
    public void onBackPressed() {} // there is nothing behind the photos
}
