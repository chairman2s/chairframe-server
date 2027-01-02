package com.github.chairman2s.eo1frame;

import android.content.Context;
import android.graphics.Color;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.View;
import android.webkit.CookieManager;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.TextView;

import java.util.function.Consumer;

/** One web page that fills this view, with a message in its place while it is not there. It tries again by itself. */
final class Page extends FrameLayout {
    private static final String TAG = "eo1frame";
    private static final int RETRY_MS = 10_000, KEEP_MS = 3_000;

    /** Whether people are in a field where they type, also in a page inside the page. */
    private static final String IN_FIELD = "(function () { var e = document.activeElement;"
            + " while (e && e.tagName === 'IFRAME') {"
            + " try { e = e.contentDocument.activeElement; } catch (x) { return false; } }"
            + " return !!e && (e.tagName === 'TEXTAREA' || (e.tagName === 'INPUT'"
            + " && !/^(button|checkbox|radio|submit|reset|color|range|file)$/.test(e.type))); })()";

    private final Handler main = new Handler(Looper.getMainLooper());
    private final Runnable load = this::load;
    private final Runnable keepLogins = this::keepLogins;
    private final String what;  // it cannot reach this
    private final String onLoad; // JavaScript to run in each page that loads, or null
    private final String hint;   // for people who see that it cannot be reached
    private final TextView message;
    private WebView web;
    private String url = "";
    private boolean failed, awake = true, lost;

    Page(Context a, String what, String onLoad, String hint) {
        super(a);
        this.what = what;
        this.onLoad = onLoad;
        this.hint = hint;
        setBackgroundColor(Color.BLACK);
        message = new TextView(a);
        message.setTextColor(0xFFB0B8C0);
        message.setTextSize(20);
        message.setGravity(Gravity.CENTER);
        message.setPadding(48, 48, 48, 48);
        addView(message, match());
    }

    static LayoutParams match() {
        return new LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT);
    }

    void say(String text) {
        message.setText(text);
    }

    void open(String address) {
        url = address;
        load();
    }

    boolean isOpen() {
        return web != null;
    }

    /** Where it is now, after what people tapped; "" if nowhere. */
    String at() {
        String u = web == null ? null : web.getUrl();
        return u == null ? "" : u;
    }

    /** Asleep, it keeps its place but runs no videos or animations, and Home Assistant hangs up after a while. */
    void setAwake(boolean on) {
        awake = on;
        if (web != null) {
            if (on) web.onResume();
            else web.onPause();
            if (on) focus();
            else keepLogin();
        }
        if (on && lost) load();
    }

    /** Keys go to the page that shows. */
    void focus() {
        if (web != null) web.requestFocus();
    }

    /** As if someone pressed this key on a keyboard. */
    void press(int key) {
        if (web == null) return;
        web.requestFocus();
        web.dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_DOWN, key));
        web.dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_UP, key));
    }

    void inField(Consumer<Boolean> answer) {
        if (web == null) answer.accept(false);
        else web.evaluateJavascript(IN_FIELD, v -> answer.accept("true".equals(v)));
    }

    void close() {
        main.removeCallbacksAndMessages(null);
        if (web == null) return;
        removeView(web);
        web.destroy();
        web = null;
    }

    /**
     * Frames lose their power without warning; Android would write the cookies to disk when it suits it. Again and again,
     * since the calendar is let in without a new page. When there is nothing new, nothing is written.
     */
    private void keepLogins() {
        if (awake) keepLogin();
        main.postDelayed(keepLogins, KEEP_MS);
    }

    private static void keepLogin() {
        CookieManager.getInstance().flush();
    }

    private void load() {
        main.removeCallbacks(load);
        if (url.isEmpty()) return;
        if (web == null) makeWeb();
        failed = lost = false;
        web.loadUrl(url);
    }

    private void makeWeb() {
        web = new WebView(getContext());
        web.setBackgroundColor(Color.BLACK);
        web.setVisibility(View.INVISIBLE); // the message stays until the page is there
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true); // a hidden clock; the login in Home Assistant
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        web.setWebViewClient(new Client());
        addView(web, match());
        if (!awake) web.onPause();
    }

    private void retry(String why) {
        failed = true;
        Log.w(TAG, what + ": " + why);
        // its own words, without who this frame is
        String at = url.contains("?") ? url.substring(0, url.indexOf('?')) : url;
        say(getResources().getString(R.string.cannot_reach, what, at) + (hint.isEmpty() ? "" : "\n\n" + hint));
        web.setVisibility(View.INVISIBLE);
        main.removeCallbacks(load);
        main.postDelayed(load, RETRY_MS);
    }

    private class Client extends WebViewClient {
        @Override
        public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
            if (v == web && r.isForMainFrame()) retry(String.valueOf(e.getDescription()));
        }

        @Override
        public void onReceivedHttpError(WebView v, WebResourceRequest r, WebResourceResponse e) {
            if (v == web && r.isForMainFrame()) retry("HTTP " + e.getStatusCode());
        }

        @Override
        public void onPageFinished(WebView v, String address) {
            if (v != web || failed) return;
            v.setVisibility(View.VISIBLE);
            if (awake) focus();
            main.removeCallbacks(keepLogins);
            main.postDelayed(keepLogins, KEEP_MS);
            if (onLoad != null) v.evaluateJavascript(onLoad, null);
        }

        @Override
        public boolean onRenderProcessGone(WebView v, RenderProcessGoneDetail d) {
            Log.w(TAG, what + ": its process went away, crashed: " + d.didCrash());
            if (v == web) {
                close();
                lost = true; // one that is asleep waits until it is needed: perhaps the memory ran out
                if (awake) main.postDelayed(load, 2_000);
            }
            return true; // handled: the app itself lives on
        }
    }
}
