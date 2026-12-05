package com.jamframe.tv;

import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.graphics.Outline;
import android.graphics.PixelFormat;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.provider.Settings;
import android.util.DisplayMetrics;
import android.util.Log;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewOutlineProvider;
import android.view.WindowManager;
import android.webkit.JavascriptInterface;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.widget.FrameLayout;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;

/**
 * Waits on the watcher for the doorbell and shows the camera in a window over whatever is playing, waking the TV.
 * A small window in the top-right corner; OK switches to the whole screen and back, BACK closes.
 */
class Door implements Runnable {
    final Watch watch;
    final Context context;
    final Handler main = new Handler(Looper.getMainLooper());
    volatile boolean running;
    Thread thread;
    // main thread only from here on
    FrameLayout root;
    WebView web;
    boolean full;
    float ratio = 16f / 9;      // the camera picture's width over height, from the page once it plays
    final Runnable timeout = () -> close("time is up");

    Door(Watch watch) {
        this.watch = watch;
        this.context = watch;
    }

    void start() {
        running = true;
        thread = new Thread(this, "jamframe-door");
        thread.start();
    }

    void stop() {
        running = false;
        thread.interrupt();
        main.post(() -> close("stopped"));
    }

    @Override
    public void run() {
        SharedPreferences prefs = watch.getSharedPreferences("jamframe", Context.MODE_PRIVATE);
        long n = -1;
        while (running) {
            try {
                String url = Watch.url(prefs, "/door");
                if (url == null) {
                    Thread.sleep(3000);
                    continue;
                }
                JSONObject answer = new JSONObject(get(url + "&after=" + n));
                n = answer.optLong("n", n);
                if (answer.optBoolean("ring")) {
                    String stream = answer.optString("stream");
                    int seconds = answer.optInt("seconds", 30);
                    Log.i("JamFrame", "doorbell heard");
                    main.post(() -> show(stream, seconds));
                }
            } catch (InterruptedException e) {
                return;
            } catch (Exception e) {
                // watcher off, Wi-Fi blip: try again shortly
                try {
                    Thread.sleep(3000);
                } catch (InterruptedException i) {
                    return;
                }
            }
        }
    }

    /** The long poll: the watcher answers when the bell rings or after about 25 seconds. */
    static String get(String address) throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL(address).openConnection();
        c.setConnectTimeout(4000);
        c.setReadTimeout(35000);
        try (InputStream in = c.getInputStream()) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buffer = new byte[8192];
            for (int n; (n = in.read(buffer)) > 0; ) out.write(buffer, 0, n);
            return out.toString("UTF-8");
        } finally {
            c.disconnect();
        }
    }

    void show(String stream, int seconds) {
        if (!running || stream == null || stream.isEmpty()) return;
        main.removeCallbacks(timeout);
        main.postDelayed(timeout, seconds * 1000L);
        if (root != null) return;      // already up: only the timer restarts
        if (!Settings.canDrawOverlays(context)) {
            main.removeCallbacks(timeout);
            Log.w("JamFrame", "doorbell: no permission to draw over other apps");
            return;
        }
        context.getSystemService(PowerManager.class)
                .newWakeLock(PowerManager.SCREEN_BRIGHT_WAKE_LOCK | PowerManager.ACQUIRE_CAUSES_WAKEUP, "jamframe:door")
                .acquire(10000);
        if (!context.getSystemService(PowerManager.class).isInteractive())     // asleep: the lock alone does not wake it
            context.startActivity(new Intent(context, Wake.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        full = false;      // always the corner first, like an Apple TV
        root = new FrameLayout(context) {
            @Override
            public boolean dispatchKeyEvent(KeyEvent event) {
                int key = event.getKeyCode();
                if (key == KeyEvent.KEYCODE_BACK || key == KeyEvent.KEYCODE_DPAD_CENTER || key == KeyEvent.KEYCODE_ENTER) {
                    if (event.getAction() == KeyEvent.ACTION_UP) {
                        if (key == KeyEvent.KEYCODE_BACK) {
                            close("closed with the remote");
                        } else {
                            full = !full;
                            WindowManager.LayoutParams p = params();
                            getContext().getSystemService(WindowManager.class).updateViewLayout(this, p);
                            style();
                            Log.i("JamFrame", "doorbell " + (full ? "full" : "corner"));
                        }
                    }
                    return true;
                }
                return super.dispatchKeyEvent(event);
            }
        };
        root.setBackgroundColor(Color.BLACK);
        web = new WebView(context);
        web.setBackgroundColor(Color.BLACK);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        web.addJavascriptInterface(new Object() {
            /** Called by door.html when the video's size is known: shape the corner window to the picture. */
            @JavascriptInterface
            public void size(int w, int h) {
                if (w <= 0 || h <= 0) return;
                main.post(() -> {
                    if (root == null || Math.abs(ratio - (float) w / h) < 0.01f) return;
                    ratio = (float) w / h;
                    context.getSystemService(WindowManager.class).updateViewLayout(root, params());
                });
            }
        }, "JamFrame");
        root.addView(web, new FrameLayout.LayoutParams(-1, -1));
        style();
        try {
            context.getSystemService(WindowManager.class).addView(root, params());
        } catch (Exception e) {
            Log.w("JamFrame", "doorbell: could not open the window: " + e);
            close("no window");
            return;
        }
        web.loadUrl(stream);
        Log.i("JamFrame", "doorbell shown " + (full ? "full" : "corner"));
    }

    int width() {
        DisplayMetrics m = new DisplayMetrics();
        context.getSystemService(WindowManager.class).getDefaultDisplay().getRealMetrics(m);
        return m.widthPixels;
    }

    WindowManager.LayoutParams params() {
        int w = width();
        // the corner window covers as much screen as a 16:9 one 32% wide, in the picture's own shape
        double area = (w * 0.32) * (w * 0.32 * 9 / 16);
        WindowManager.LayoutParams p = new WindowManager.LayoutParams(
                full ? -1 : (int) Math.sqrt(area * ratio), full ? -1 : (int) Math.sqrt(area / ratio),
                WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL | WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON
                        | WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
                PixelFormat.OPAQUE);
        p.gravity = full ? Gravity.TOP | Gravity.START : Gravity.TOP | Gravity.END;
        p.x = p.y = full ? 0 : w * 25 / 1000;
        p.setTitle("JamFrame door");
        return p;
    }

    /** Rounded corners in the corner, square when full. */
    void style() {
        int radius = width() * 12 / 1000;
        root.setOutlineProvider(full ? ViewOutlineProvider.BACKGROUND : new ViewOutlineProvider() {
            @Override
            public void getOutline(View view, Outline outline) {
                outline.setRoundRect(0, 0, view.getWidth(), view.getHeight(), radius);
            }
        });
        root.setClipToOutline(!full);
    }

    void close(String why) {
        main.removeCallbacks(timeout);
        if (root == null) return;
        try {
            context.getSystemService(WindowManager.class).removeView(root);
        } catch (Exception e) {
            // already gone
        }
        web.destroy();
        root = null;
        web = null;
        Log.i("JamFrame", "doorbell closed: " + why);
    }
}
