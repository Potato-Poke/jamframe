package com.jamframe.tv;

import android.app.Activity;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.os.Build;
import android.os.Bundle;
import android.os.SystemClock;
import android.util.Base64;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.webkit.WebView;
import android.widget.TextView;

import java.nio.charset.StandardCharsets;

/** The screen: one room's JamFrame page, edge to edge. Opened by Watch when music starts, or by hand. */
public class Main extends Activity {
    static volatile Main showing;   // the open screen, if any
    boolean closing;                // Watch is closing it, as opposed to someone pressing Home or Back
    long opened;                    // when this screen went up (uptime ms)
    WebView web;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        if (Build.VERSION.SDK_INT >= 27) {
            setShowWhenLocked(true);
            setTurnScreenOn(true);
        }
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON | WindowManager.LayoutParams.FLAG_FULLSCREEN);
        configure(getIntent());
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        configure(intent);
    }

    /** Takes the watcher's address and the room when the installer passes them, then shows the page. */
    void configure(Intent intent) {
        SharedPreferences prefs = getSharedPreferences("jamframe", MODE_PRIVATE);
        boolean alone = "alone".equals(intent.getStringExtra("mode"));   // anything else is normal
        if (intent.hasExtra("room") && (alone || intent.hasExtra("server"))) {
            SharedPreferences.Editor edit = prefs.edit().putString("room", intent.getStringExtra("room"))
                    .putString("mode", alone ? "alone" : "normal").remove("speaker");
            if (intent.hasExtra("server")) edit.putString("server", intent.getStringExtra("server"));
            if (intent.hasExtra("look")) {
                edit.putString("look", new String(Base64.decode(intent.getStringExtra("look"), Base64.DEFAULT), StandardCharsets.UTF_8));
            }
            edit.apply();
            Watch.installed = true;
        }
        if (Watch.alone(prefs)) Alone.get(this);    // the page is served from here: be up before it loads
        Watch.start(this);
        String url = Watch.url(prefs, "/");
        if (url == null) {
            TextView note = new TextView(this);
            note.setText("JamFrame is not set up on this TV yet.\nRun scripts/install-tv.sh from the computer.");
            note.setTextSize(22);
            note.setTextColor(Color.LTGRAY);
            note.setGravity(Gravity.CENTER);
            setContentView(note);
            return;
        }
        if (web != null) web.destroy();     // a second open (new room, or reopened) must not keep the old page running
        WebView.setWebContentsDebuggingEnabled(true);   // adb only: lets the page be profiled on the TV itself
        web = new WebView(this);
        web.setBackgroundColor(Color.BLACK);
        web.getSettings().setJavaScriptEnabled(true);   // our own page, from the watcher on the home network
        web.loadUrl(url);
        setContentView(web);
        web.setSystemUiVisibility(View.SYSTEM_UI_FLAG_FULLSCREEN | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY);
        opened = SystemClock.uptimeMillis();
        showing = this;
    }

    void close() {
        closing = true;
        finishAndRemoveTask();
    }

    @Override
    protected void onStop() {
        super.onStop();
        if (!closing && showing == this) {
            // Covered within seconds of opening is the TV itself (waking from standby opens its home screen), not
            // someone leaving: Watch opens it again. A few times at most, in case it keeps being covered.
            boolean bounced = SystemClock.uptimeMillis() - opened < 6000 && Watch.bounces++ < 3;
            if (!bounced) Watch.dismissed = true;     // someone left it: stay away until the music stops and starts again
            finishAndRemoveTask();
        }
    }

    @Override
    protected void onDestroy() {
        if (showing == this) showing = null;
        if (web != null) web.destroy();
        super.onDestroy();
    }
}
