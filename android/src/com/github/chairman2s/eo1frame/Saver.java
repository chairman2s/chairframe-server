package com.github.chairman2s.eo1frame;

import android.service.dreams.DreamService;

/** The same pages as the screen saver, on a TV or tablet where people chose it. Any key or touch ends it. */
public class Saver extends DreamService {
    private Page page;

    @Override
    public void onAttachedToWindow() {
        super.onAttachedToWindow();
        setInteractive(false);
        setFullscreen(true);
        Prefs prefs = new Prefs(this);
        page = new Page(this, getString(R.string.photo_server), null, "");
        setContentView(page);
        if (prefs.server().isEmpty()) page.say(getString(R.string.no_address));
        else page.open(prefs.server() + "/play?" + prefs.me() + "&idle=1"); // nobody is there: photos, if it has both
    }

    @Override
    public void onDetachedFromWindow() {
        if (page != null) page.close();
        super.onDetachedFromWindow();
    }
}
