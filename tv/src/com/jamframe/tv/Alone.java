package com.jamframe.tv;

import android.content.Context;
import android.content.SharedPreferences;
import android.net.wifi.WifiManager;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.HttpURLConnection;
import java.net.InetAddress;
import java.net.URL;
import java.net.URLEncoder;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Standalone mode: the TV asks its room's Sonos speaker itself (read-only UPnP, nothing is ever played,
 * paused or changed) and makes the same state the Mac's watcher would, for the page to poll.
 */
public class Alone {
    static final String[] TRANSITIONS = {"develop", "inmat", "ink", "sleeve", "fade"};
    static final String LOOK = "{\"caption\":true,\"align\":\"center\",\"fields\":[\"title\",\"artist\",\"album\"],"
            + "\"size\":\"medium\",\"style\":\"print\",\"mute\":0.5,\"mat\":\"paper\",\"cover\":0.62,\"grain\":true,"
            + "\"shift\":false,\"idle\":\"black\",\"clock\":\"classic\",\"lyrics\":\"off\",\"waves\":\"off\","
            + "\"wave_level\":0.6,\"wave_color\":\"edges\",\"wall\":2,\"upnext\":\"off\",\"station\":\"logo\","
            + "\"brightness\":1,\"night\":{\"on\":false,\"from\":\"21:00\",\"to\":\"07:00\",\"brightness\":0.3}}";

    static Alone one;

    final Context context;
    final SharedPreferences prefs;
    Local server;
    int failed, turn;                        // polls in a row that failed; covers shown so far (picks the transition)
    long heard;                              // when music was last playing
    String url, title, artist, album, key;   // the cover now shown, and its song
    String name, from, transition;           // cover path pieces: now, the one before, how it arrives
    double position, duration;               // seconds into the song when it was asked, and its length
    long positionAt;
    boolean playing;
    JSONArray lyrics;
    final Map<String, byte[]> covers = new LinkedHashMap<>();   // the last three, by name

    private Alone(Context context) {
        this.context = context.getApplicationContext();
        prefs = this.context.getSharedPreferences("jamframe", Context.MODE_PRIVATE);
    }

    /** The one Alone of this app; the first call also starts the little web server. */
    static synchronized Alone get(Context context) {
        if (one == null) {
            one = new Alone(context);
            one.server = new Local(one);
            one.server.start();
        }
        return one;
    }

    /** Asks the speaker once and returns the state, as the page wants it. Called every round by Watch. */
    JSONObject poll() throws Exception {
        String room = prefs.getString("room", null);
        if (room != null) {
            String speaker = prefs.getString("speaker", null);
            if (speaker == null) {
                speaker = search(room);
                if (speaker != null) prefs.edit().putString("speaker", speaker).apply();
            }
            if (speaker != null) {
                try {
                    ask(speaker);
                    failed = 0;
                } catch (Exception e) {
                    Log.i("jamframe", "speaker not answering: " + e);
                    if (++failed >= 5) {
                        failed = 0;
                        prefs.edit().remove("speaker").apply();   // search again next round
                    }
                }
            }
        }
        return state();
    }

    /** Reads what the speaker (or, when grouped, its group's coordinator) is playing. */
    void ask(String speaker) throws Exception {
        String ip = speaker;
        String position = soap(ip, "AVTransport", "/MediaRenderer/AVTransport/Control", "GetPositionInfo");
        String uri = tag(position, "TrackURI");
        if (uri.startsWith("x-rincon:")) {      // grouped: the coordinator holds the music
            ip = coordinator(ip, uri.substring(9));
            position = soap(ip, "AVTransport", "/MediaRenderer/AVTransport/Control", "GetPositionInfo");
            uri = tag(position, "TrackURI");
        }
        String mode = tag(soap(ip, "AVTransport", "/MediaRenderer/AVTransport/Control", "GetTransportInfo"), "CurrentTransportState");
        boolean now = mode.equals("PLAYING") && !uri.startsWith("x-sonos-htastream:") && !uri.isEmpty()
                && !uri.startsWith("x-rincon:");
        if (!now) {
            playing = false;
            if (System.currentTimeMillis() - heard > 60000) url = null;   // grace is over: nothing to show
            return;
        }
        String didl = tag(position, "TrackMetaData");
        String t = tag(didl, "dc:title"), a = tag(didl, "dc:creator"), b = tag(didl, "upnp:album");
        String art = tag(didl, "upnp:albumArtURI");
        if (art.startsWith("/")) art = "http://" + ip + ":1400" + art;
        heard = System.currentTimeMillis();
        playing = true;
        this.position = seconds(tag(position, "RelTime"));
        duration = seconds(tag(position, "TrackDuration"));
        positionAt = heard;
        if (art.isEmpty()) return;               // nothing to show yet: keep what we have
        String song = t + "|" + a + "|" + b;
        if (!art.equals(url)) {
            byte[] image = download(art);
            String made = hex(art);
            synchronized (this) {
                if (name != null && !name.equals(made)) from = name;
                name = made;
                covers.put(made, image);
                while (covers.size() > 3) covers.remove(covers.keySet().iterator().next());
                transition = TRANSITIONS[turn++ % TRANSITIONS.length];
                url = art;
            }
        }
        if (!song.equals(key)) {
            key = song;
            lyrics = null;
            lyrics = findLyrics(t, a, b, duration);
        }
        title = t; artist = a; album = b;
    }

    /** The page's state: the same shape as the Mac's /state. */
    synchronized JSONObject state() throws Exception {
        JSONObject s = new JSONObject();
        boolean have = url != null && name != null;
        long now = System.currentTimeMillis();
        s.put("art", have ? "cover/" + name : JSONObject.NULL);
        s.put("title", have ? title : JSONObject.NULL);
        s.put("artist", have ? artist : JSONObject.NULL);
        s.put("album", have ? album : JSONObject.NULL);
        s.put("transition", have ? transition : JSONObject.NULL);
        s.put("seconds", 7);
        s.put("from", have && from != null && covers.containsKey(from) ? "cover/" + from : JSONObject.NULL);
        s.put("position", have ? position + (playing ? (now - positionAt) / 1000.0 : 0) : JSONObject.NULL);
        s.put("duration", have && duration > 0 ? duration : JSONObject.NULL);
        s.put("lyrics", have && lyrics != null ? lyrics : JSONObject.NULL);
        s.put("bpm", JSONObject.NULL);
        s.put("play", 0);
        for (String k : new String[]{"demo", "next", "liked", "source", "station", "wall", "at", "weather"}) s.put(k, JSONObject.NULL);
        s.put("show", have);
        s.put("now", now / 1000.0);
        JSONObject look;
        try {
            look = new JSONObject(prefs.getString("look", LOOK));
        } catch (Exception e) {
            look = new JSONObject(LOOK);
        }
        s.put("look", look);
        return s;
    }

    synchronized byte[] cover(String wanted) {
        return covers.get(wanted);
    }

    /** Finds the Sonos speaker whose room name is this one: SSDP search, then each answer's description. */
    String search(String room) {
        WifiManager wifi = (WifiManager) context.getSystemService(Context.WIFI_SERVICE);
        WifiManager.MulticastLock lock = wifi.createMulticastLock("jamframe");
        lock.setReferenceCounted(false);
        lock.acquire();
        List<String> hosts = new ArrayList<>();
        try (DatagramSocket socket = new DatagramSocket()) {
            String find = "M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 2\r\n"
                    + "ST: urn:schemas-upnp-org:device:ZonePlayer:1\r\n\r\n";
            byte[] data = find.getBytes("UTF-8");
            socket.send(new DatagramPacket(data, data.length, InetAddress.getByName("239.255.255.250"), 1900));
            long end = System.currentTimeMillis() + 3000;
            byte[] buffer = new byte[2048];
            while (System.currentTimeMillis() < end) {
                socket.setSoTimeout((int) Math.max(1, end - System.currentTimeMillis()));
                DatagramPacket reply = new DatagramPacket(buffer, buffer.length);
                try {
                    socket.receive(reply);
                } catch (java.net.SocketTimeoutException e) {
                    break;
                }
                Matcher m = Pattern.compile("(?im)^location:\\s*http://([^/:\\s]+)").matcher(new String(reply.getData(), 0, reply.getLength(), "UTF-8"));
                if (m.find() && !hosts.contains(m.group(1))) hosts.add(m.group(1));
            }
        } catch (Exception e) {
            Log.i("jamframe", "speaker search failed: " + e);
        } finally {
            lock.release();
        }
        for (String host : hosts) {
            try {
                String description = Watch.get("http://" + host + ":1400/xml/device_description.xml");
                if (tag(description, "roomName").equals(room)) {
                    Log.i("jamframe", "found " + room + " at " + host);
                    return host;
                }
            } catch (Exception e) {
                // not a speaker we can read: try the next
            }
        }
        return null;
    }

    /** The address of the coordinator (its uuid is the x-rincon: name), from the zone group state. */
    String coordinator(String ip, String uuid) throws Exception {
        String reply = soap(ip, "ZoneGroupTopology", "/ZoneGroupTopology/Control", "GetZoneGroupState");
        String groups = tag(reply, "ZoneGroupState");
        Matcher member = Pattern.compile("<ZoneGroupMember [^>]*>").matcher(groups);
        while (member.find()) {
            if (attribute(member.group(), "UUID").equals(uuid)) {
                Matcher host = Pattern.compile("http://([^/:]+)").matcher(attribute(member.group(), "Location"));
                if (host.find()) return host.group(1);
            }
        }
        throw new Exception("coordinator " + uuid + " not found");
    }

    static String attribute(String element, String name) {
        Matcher m = Pattern.compile("\\b" + name + "=\"([^\"]*)\"").matcher(element);
        return m.find() ? m.group(1) : "";
    }

    /** One read-only UPnP call; returns the reply's XML. */
    static String soap(String ip, String service, String path, String action) throws Exception {
        String type = "urn:schemas-upnp-org:service:" + service + ":1";
        String body = "<?xml version=\"1.0\"?><s:Envelope xmlns:s=\"http://schemas.xmlsoap.org/soap/envelope/\" "
                + "s:encodingStyle=\"http://schemas.xmlsoap.org/soap/encoding/\"><s:Body><u:" + action + " xmlns:u=\"" + type + "\">"
                + (service.equals("AVTransport") ? "<InstanceID>0</InstanceID>" : "") + "</u:" + action + "></s:Body></s:Envelope>";
        HttpURLConnection c = (HttpURLConnection) new URL("http://" + ip + ":1400" + path).openConnection();
        c.setConnectTimeout(3000);
        c.setReadTimeout(3000);
        c.setRequestMethod("POST");
        c.setDoOutput(true);
        c.setRequestProperty("Content-Type", "text/xml; charset=\"utf-8\"");
        c.setRequestProperty("SOAPACTION", "\"" + type + "#" + action + "\"");
        try {
            try (OutputStream out = c.getOutputStream()) {
                out.write(body.getBytes("UTF-8"));
            }
            return new String(read(c.getInputStream()), "UTF-8");
        } finally {
            c.disconnect();
        }
    }

    /** The text of the first <name> element, unescaped once, or "" when there is none. */
    static String tag(String xml, String name) {
        Matcher m = Pattern.compile("<" + name + "(?: [^>]*)?>(.*?)</" + name + ">", Pattern.DOTALL).matcher(xml);
        return m.find() ? unescape(m.group(1)) : "";
    }

    /** XML entities back to text; &amp; last so that &amp;lt; stays a literal "&lt;". */
    static String unescape(String s) {
        return s.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", "\"").replace("&apos;", "'")
                .replace("&#39;", "'").replace("&amp;", "&");
    }

    /** "0:03:45" -> seconds; anything else (NOT_IMPLEMENTED) -> 0. */
    static double seconds(String time) {
        String[] part = time.split(":");
        if (part.length != 3) return 0;
        try {
            return Integer.parseInt(part[0]) * 3600 + Integer.parseInt(part[1]) * 60 + Double.parseDouble(part[2]);
        } catch (NumberFormatException e) {
            return 0;
        }
    }

    static String hex(String text) throws Exception {
        StringBuilder out = new StringBuilder();
        for (byte b : MessageDigest.getInstance("SHA-1").digest(text.getBytes("UTF-8"))) out.append(String.format("%02x", b));
        return out.substring(0, 10);
    }

    static byte[] download(String address) throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL(address).openConnection();
        c.setConnectTimeout(4000);
        c.setReadTimeout(6000);
        try {
            return read(c.getInputStream());
        } finally {
            c.disconnect();
        }
    }

    static byte[] read(InputStream in) throws Exception {
        try (InputStream stream = in) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buffer = new byte[8192];
            for (int n; (n = stream.read(buffer)) > 0; ) out.write(buffer, 0, n);
            return out.toByteArray();
        }
    }

    /** Lyrics from lrclib.net, once per song: [[seconds, line], ...] or null. Only the names are sent. */
    static JSONArray findLyrics(String title, String artist, String album, double duration) {
        try {
            HttpURLConnection c = (HttpURLConnection) new URL("https://lrclib.net/api/get?track_name=" + URLEncoder.encode(title, "UTF-8")
                    + "&artist_name=" + URLEncoder.encode(artist, "UTF-8") + "&album_name=" + URLEncoder.encode(album, "UTF-8")).openConnection();
            c.setConnectTimeout(4000);
            c.setReadTimeout(6000);
            c.setRequestProperty("User-Agent", "JamFrame");
            try {
                return parseLyrics(new JSONObject(new String(read(c.getInputStream()), "UTF-8")), duration);
            } finally {
                c.disconnect();
            }
        } catch (Exception e) {
            return null;
        }
    }

    /** Timed lyrics as they are; untimed ones spread evenly over the song (same as watch.py parse_lyrics). */
    static JSONArray parseLyrics(JSONObject found, double duration) throws Exception {
        JSONArray lines = new JSONArray();
        Matcher m = Pattern.compile("\\[(\\d+):(\\d+(?:\\.\\d+)?)\\] ?(.*)").matcher(found.optString("syncedLyrics", ""));
        while (m.find()) {
            lines.put(new JSONArray().put(Integer.parseInt(m.group(1)) * 60 + Double.parseDouble(m.group(2))).put(m.group(3).trim()));
        }
        if (lines.length() > 0) return lines;
        List<String> plain = new ArrayList<>();
        for (String line : found.optString("plainLyrics", "").split("\n")) if (!line.trim().isEmpty()) plain.add(line.trim());
        if (plain.isEmpty() || duration <= 0) return null;
        double start = duration * 0.08, end = duration * 0.95;
        for (int i = 0; i < plain.size(); i++) {
            lines.put(new JSONArray().put(Math.round((start + (end - start) * i / plain.size()) * 10) / 10.0).put(plain.get(i)));
        }
        return lines;
    }
}
