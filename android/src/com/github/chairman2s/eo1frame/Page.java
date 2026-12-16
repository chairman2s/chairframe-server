package com.github.chairman2s.eo1frame;

import android.app.Activity;
import android.graphics.Color;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import android.view.Gravity;
import android.view.View;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.TextView;

/** One web page that fills this view, with a message in its place while it is not there. It tries again by itself. */
final class Page extends FrameLayout {
    private static final String TAG = "eo1frame";
    private static final int RETRY_MS = 10_000;

    private final Handler main = new Handler(Looper.getMainLooper());
    private final Runnable load = this::load;
    private final String what;  // it cannot reach this
    private final String onLoad; // JavaScript to run in each page that loads, or null
    private final TextView message;
    private WebView web;
    private String url = "";
    private boolean failed, awake = true, lost;

    Page(Activity a, String what, String onLoad) {
        super(a);
        this.what = what;
        this.onLoad = onLoad;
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
        }
        if (on && lost) load();
    }

    void close() {
        main.removeCallbacksAndMessages(null);
        if (web == null) return;
        removeView(web);
        web.destroy();
        web = null;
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
        say("Cannot reach " + what + "\n" + url + "\n\nTrying again.");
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
