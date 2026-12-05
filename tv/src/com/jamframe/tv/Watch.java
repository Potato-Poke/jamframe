package com.jamframe.tv;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.app.usage.UsageEvents;
import android.app.usage.UsageStatsManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.content.pm.ResolveInfo;
import android.net.Uri;
import android.net.nsd.NsdManager;
import android.net.nsd.NsdServiceInfo;
import android.util.Log;
import android.os.IBinder;
import android.os.PowerManager;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;

/**
 * Asks the watcher every few seconds whether this TV's room has music, and opens or closes the screen.
 * It only ever takes a TV that is free: asleep, on its screensaver, or on the home screen.
 */
public class Watch extends Service implements Runnable {
    static volatile boolean dismissed;   // someone closed the screen during this run of music
    static volatile int bounces;         // times this run of music the TV covered the screen as it opened
    static volatile boolean installed;   // the installer opened the screen: it closes when the room is quiet, like ours
    volatile boolean running, dreaming;
    boolean heard;                       // the watcher has said "show" while the screen is up: it may close the screen
    int failed;                          // rounds in a row that could not reach the saved server
    NsdManager.DiscoveryListener finder; // set while looking for the watcher on the network
    long findStart;
    boolean resolving;
    String front;                        // package of the app in front, as far as usage events have told us
    boolean frontDream;                  // the last app to come up was the screensaver
    long checked;                        // usage events are read from here on
    Door door;                           // the doorbell camera; not in standalone mode

    static void start(Context context) {
        context.startForegroundService(new Intent(context, Watch.class));
    }

    /** The watcher's address for this TV's room, e.g. url(prefs, "/state"); null until set up. */
    static String url(SharedPreferences prefs, String path) {
        String server = prefs.getString("server", null), room = prefs.getString("room", null);
        if (alone(prefs) && room != null) return "http://127.0.0.1:8765" + path + "?room=" + Uri.encode(room);   // our own server
        if (server == null || room == null) return null;
        return server.replaceAll("/+$", "") + path + "?room=" + Uri.encode(room) + "&screen=tv";
    }

    /** Standalone: this TV asks its room's speaker itself, with no watcher on a computer. */
    static boolean alone(SharedPreferences prefs) {
        return "alone".equals(prefs.getString("mode", null));
    }

    final BroadcastReceiver dreams = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            dreaming = Intent.ACTION_DREAMING_STARTED.equals(intent.getAction());
        }
    };

    @Override
    public void onCreate() {
        super.onCreate();
        NotificationManager manager = getSystemService(NotificationManager.class);
        manager.createNotificationChannel(new NotificationChannel("watch", "JamFrame", NotificationManager.IMPORTANCE_MIN));
        startForeground(1, new Notification.Builder(this, "watch").setContentTitle("JamFrame")
                .setContentText("Waiting for music").setSmallIcon(android.R.drawable.ic_media_play).build());
        IntentFilter filter = new IntentFilter(Intent.ACTION_DREAMING_STARTED);
        filter.addAction(Intent.ACTION_DREAMING_STOPPED);
        registerReceiver(dreams, filter);
        checked = System.currentTimeMillis() - 12 * 3600 * 1000L;
        running = true;
        new Thread(this, "jamframe").start();
        if (!alone(getSharedPreferences("jamframe", MODE_PRIVATE))) {
            door = new Door(this);
            door.start();
        }
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int id) {
        return START_STICKY;
    }

    @Override
    public void run() {
        while (running) {
            try {
                step();
            } catch (Exception e) {
                // watcher off, Wi-Fi blip: the next round tries again
            }
            try {
                Thread.sleep(3000);
            } catch (InterruptedException e) {
                return;
            }
        }
    }

    void step() throws Exception {
        SharedPreferences prefs = getSharedPreferences("jamframe", MODE_PRIVATE);
        Main screen = Main.showing;
        JSONObject state;
        if (alone(prefs)) {
            state = Alone.get(this).poll();
        } else {
            String url = url(prefs, "/state");
            if (url != null) url += "&up=" + (screen != null ? 1 : 0);
            if (finder != null && System.currentTimeMillis() - findStart > 15000) stopFinding();
            if (url == null) {
                if (prefs.getString("room", null) != null) find();
                return;
            }
            try {
                state = new JSONObject(get(url));
                failed = 0;
            } catch (Exception e) {
                if (++failed >= 5) find();
                throw e;
            }
        }
        boolean show = state.has("show") ? state.optBoolean("show") : !state.isNull("art");
        if (!show) { dismissed = false; bounces = 0; }
        if (screen == null) heard = false;
        else if (show || installed) { heard = true; installed = false; }
        if (show && screen == null && !dismissed && free()) {
            // the screen itself asks to be turned on; this wakes a sleeping TV so that it can
            PowerManager power = getSystemService(PowerManager.class);
            power.newWakeLock(PowerManager.SCREEN_BRIGHT_WAKE_LOCK | PowerManager.ACQUIRE_CAUSES_WAKEUP, "jamframe:show")
                    .acquire(10000);
            startActivity(new Intent(this, Main.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            heard = true;
        } else if (!show && screen != null && heard) {
            heard = false;
            screen.runOnUiThread(screen::close);
        }
    }

    /** Looks for the watcher (_jamframe._tcp) on the network and saves the first one found as the server. */
    void find() {
        if (finder != null) return;
        NsdManager nsd = getSystemService(NsdManager.class);
        findStart = System.currentTimeMillis();
        resolving = false;
        finder = new NsdManager.DiscoveryListener() {
            @Override public void onDiscoveryStarted(String type) { }
            @Override public void onDiscoveryStopped(String type) { }
            @Override public void onStartDiscoveryFailed(String type, int code) { stopFinding(); }
            @Override public void onStopDiscoveryFailed(String type, int code) { }
            @Override public void onServiceLost(NsdServiceInfo info) { }
            @Override
            public void onServiceFound(NsdServiceInfo info) {
                synchronized (Watch.this) {
                    if (resolving) return;
                    resolving = true;
                }
                nsd.resolveService(info, new NsdManager.ResolveListener() {
                    @Override public void onResolveFailed(NsdServiceInfo i, int code) { resolving = false; }
                    @Override
                    public void onServiceResolved(NsdServiceInfo i) {
                        String server = "http://" + i.getHost().getHostAddress() + ":" + i.getPort();
                        getSharedPreferences("jamframe", MODE_PRIVATE).edit().putString("server", server).apply();
                        Log.i("jamframe", "found the watcher at " + server);
                        failed = 0;
                        stopFinding();
                    }
                });
            }
        };
        try {
            nsd.discoverServices("_jamframe._tcp.", NsdManager.PROTOCOL_DNS_SD, finder);
        } catch (Exception e) {
            finder = null;
        }
    }

    synchronized void stopFinding() {
        NsdManager.DiscoveryListener listener = finder;
        finder = null;
        if (listener == null) return;
        try {
            getSystemService(NsdManager.class).stopServiceDiscovery(listener);
        } catch (Exception e) {
            // already stopped
        }
    }

    /** Is nobody using the TV? Asleep, on the screensaver, or on the home screen. Not knowing counts as in use. */
    synchronized boolean free() {
        if (!getSystemService(PowerManager.class).isInteractive() || dreaming) return true;
        long now = System.currentTimeMillis();
        UsageEvents events = getSystemService(UsageStatsManager.class).queryEvents(checked, now);
        UsageEvents.Event event = new UsageEvents.Event();
        while (events.hasNextEvent()) {
            events.getNextEvent(event);
            if (event.getEventType() == UsageEvents.Event.ACTIVITY_RESUMED) {
                front = event.getPackageName();
                frontDream = "android.service.dreams.DreamActivity".equals(event.getClassName());
            }
        }
        checked = now;
        if (frontDream) return true;     // the screensaver, even one that started before this service did
        ResolveInfo home = getPackageManager().resolveActivity(
                new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME), 0);
        return front != null && home != null && front.equals(home.activityInfo.packageName);
    }

    static String get(String address) throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL(address).openConnection();
        c.setConnectTimeout(4000);
        c.setReadTimeout(4000);
        try (InputStream in = c.getInputStream()) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buffer = new byte[8192];
            for (int n; (n = in.read(buffer)) > 0; ) out.write(buffer, 0, n);
            return out.toString("UTF-8");
        } finally {
            c.disconnect();
        }
    }

    @Override
    public void onDestroy() {
        running = false;
        if (door != null) door.stop();
        stopFinding();
        unregisterReceiver(dreams);
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
