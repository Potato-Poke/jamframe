"""Runs the watcher against a fake BetterFrame. Usage: python check.py"""
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

from PIL import Image

import watch

tv = {"mode": "off", "picture": None, "selected": "owl.jpg", "rotate": True, "pictures": {"owl.jpg": b"x"}}


class FakeTv(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, obj, code=200):
        self.send_response(code)
        self.end_headers()
        self.wfile.write(json.dumps(obj).encode())

    def do_GET(self):
        if self.path == "/api/state":
            self.reply({"mode": tv["mode"], "picture": tv["picture"], "selected_picture": tv["selected"]})
        elif self.path == "/api/settings":
            self.reply({"rotate": tv["rotate"]})
        elif self.path == "/api/pictures":
            self.reply([{"name": n} for n in tv["pictures"]])

    def do_PUT(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        tv["pictures"][self.path.rsplit("/", 1)[1]] = body
        self.reply({})

    def do_DELETE(self):
        del tv["pictures"][self.path.rsplit("/", 1)[1]]
        self.reply({})

    def do_POST(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if u.path == "/api/settings":
            tv["rotate"] = json.loads(body)["rotate"]
        elif u.path == "/api/art":
            if q["picture"] not in tv["pictures"]:
                return self.reply({}, 404)
            tv["mode"], tv["picture"] = "art", q["picture"]
        elif u.path == "/api/picture":
            tv["selected"] = q["name"]
            if tv["mode"] == "art":
                tv["picture"] = q["name"]
        elif u.path == "/api/off":
            tv["mode"], tv["picture"] = "off", None
        self.reply({})


server = HTTPServer(("127.0.0.1", 0), FakeTv)
threading.Thread(target=server.serve_forever, daemon=True).start()

cover = io.BytesIO()
Image.new("RGB", (640, 640), (200, 40, 40)).save(cover, "JPEG")
w = watch.Watcher(watch.Tv("127.0.0.1:%d" % server.server_port), fetch=lambda url: cover.getvalue())
ours = lambda: [n for n in tv["pictures"] if n.startswith(watch.PREFIX)]

# music starts while the TV is off: cover goes up as art, slideshow rotation paused
w.step("http://a/1", now=0)
assert tv["mode"] == "art" and tv["picture"] == ours()[0] and tv["rotate"] is False, tv["mode"]
assert Image.open(io.BytesIO(tv["pictures"][ours()[0]])).size == (3840, 2160)

# next album: new cover shown, old upload deleted
first = ours()[0]
w.step("http://a/2", now=10)
assert len(ours()) == 1 and ours()[0] != first and tv["picture"] == ours()[0]

# a pause shorter than the grace period changes nothing
w.step(None, now=20)
w.step(None, now=20 + watch.GRACE - 1)
assert tv["mode"] == "art" and ours()

# silence past the grace period: TV off again, old picture selected, rotation back, upload gone
w.step(None, now=20 + watch.GRACE)
assert tv["mode"] == "off" and tv["selected"] == "owl.jpg" and tv["rotate"] is True and not ours(), tv

# someone is watching TV: music never takes the screen
tv["mode"] = "tv"
w.step("http://a/3", now=200)
assert tv["mode"] == "tv" and not ours() and tv["rotate"] is True

# TV was showing art: when the music ends the old picture comes back and art stays on
tv["mode"], tv["picture"] = "art", "owl.jpg"
w.step("http://a/3", now=300)
assert tv["picture"] == ours()[0]
w.step(None, now=310)
w.step(None, now=310 + watch.GRACE)
assert tv["mode"] == "art" and tv["picture"] == "owl.jpg" and not ours()

print("ok")

# the animated page: each new cover gets the next transition; settings.json can pin one
import os, tempfile
from display import Display, TRANSITIONS
path = os.path.join(tempfile.mkdtemp(), "settings.json")
d = Display(lambda url: b"jpeg", settings=path)
seen = []
for i in range(len(TRANSITIONS) + 1):
    d.update("http://a/%d" % i)
    seen.append(d.state["transition"])
assert seen == TRANSITIONS + TRANSITIONS[:1] and d.state["seconds"] == 7 and len(d.covers) == len(seen), seen   # all kept: they are in the wall's history
open(path, "w").write('{"transition": "ink", "seconds": 4}')
d.update("http://a/x")
assert (d.state["transition"], d.state["seconds"]) == ("ink", 4)
# a new song on the same album: caption changes, cover and transition stay
d.update("http://a/x", {"title": "One", "artist": "A", "album": "B"})
d.update("http://a/x", {"title": "Two", "artist": "A", "album": "B"})
assert (d.state["transition"], d.state["title"], d.state["album"]) == ("ink", "Two", "B")
d.update(None)
assert d.state == {"art": None}

# lyrics: timed ones as they are; untimed ones spread over the song; the page gets them with the position
d.update("http://a/y", {"title": "One", "artist": "A", "album": "B"})
d.lyrics = watch.parse_lyrics({"syncedLyrics": "[00:12.50] first\n[01:02.00]\n[01:05.10] second"}, 200)
assert d.lyrics == [[12.5, "first"], [62.0, ""], [65.1, "second"]]
spread = watch.parse_lyrics({"syncedLyrics": None, "plainLyrics": "a\n\nb\nc"}, 100)
assert [l[1] for l in spread] == ["a", "b", "c"] and spread[0][0] == 8.0 and spread[-1][0] < 95
assert watch.parse_lyrics({}, 100) is None and watch.seconds("0:03:25") == 205 and watch.seconds("NOT_IMPLEMENTED") is None
d.position = (30, __import__("time").time() - 2)
st = d.page_state()
assert st["lyrics"] == d.lyrics and 31.9 < st["position"] < 32.5
d.update(None)
assert d.page_state()["lyrics"] is None and d.page_state()["position"] is None
print("display ok")

# several rooms: each TV's page gets its own room's cover
import urllib.request
from display import serve
a, b = Display(lambda url: b"A", settings=path), Display(lambda url: b"B", settings=path)
srv = serve({"Playroom": a, "Game Room": b}, port=0, path=path)
get = lambda p: urllib.request.urlopen("http://127.0.0.1:%d%s" % (srv.server_port, p)).read()
a.update("http://a/1")
sa, sb = json.loads(get("/state?room=Playroom")), json.loads(get("/state?room=Game%20Room"))
assert sa["art"] and sb["art"] is None and get("/" + sa["art"]) == b"A"
assert json.loads(get("/state?room=Nowhere"))["art"] is None and {**json.loads(get("/state")), "now": 0} == {**sa, "now": 0}     # "now" is the moment of asking
print("rooms ok")

# the settings page: valid changes are saved and reach the TV page, anything else is refused
def post(body, kind="application/json"):
    req = urllib.request.Request("http://127.0.0.1:%d/settings.json" % srv.server_port, json.dumps(body).encode(),
                                 {"Content-Type": kind})
    try:
        return urllib.request.urlopen(req).status
    except urllib.error.HTTPError as e:
        return e.code
assert post({"brightness": 0.5, "rooms": {"Den": None, "Loft": "10.0.0.9:8080"}}) == 204
now = json.loads(get("/settings.json"))
assert now["brightness"] == 0.5 and now["rooms"]["Loft"] == "10.0.0.9:8080" and now["transition"] == "ink"
assert json.loads(get("/state"))["look"]["brightness"] == 0.5
for bad in ({"seconds": 0}, {"caption": "yes"}, {"rooms": {"Den": "http://x/"}}, {"nope": 1}, [1]):
    assert post(bad) == 400, bad
assert post({"seconds": 5}, kind="text/plain") == 404 and json.loads(get("/settings.json"))["seconds"] == 4

# a room's own settings sit on top of the shared ones; night hours dim; quiet/night windows wrap midnight
from display import look, room_settings, settings, within
assert post({"overrides": {"Playroom": {"mat": "charcoal"}}, "night": {"on": True, "from": "00:00", "to": "00:00", "brightness": 0.2}}) == 204
assert json.loads(get("/state?room=Playroom"))["look"]["mat"] == "charcoal"
assert json.loads(get("/state?room=Game%20Room"))["look"] == dict(look(settings(path)), mat="paper", brightness=0.2)
at = lambda h: __import__("time").mktime((2026, 1, 1, h, 30, 0, 0, 0, -1))
late = {"on": True, "from": "22:00", "to": "07:00"}
assert within(late, at(23)) and within(late, at(3)) and not within(late, at(12)) and not within(dict(late, on=False), at(23))
assert post({"waves": "grooves", "wave_level": 0.8, "wave_color": "ink"}) == 204 and post({"waves": "tsunami"}) == 400
# tempo: a click every half second is 120 beats a minute
import array, tempo
click = array.array("h", [0]) * (tempo.RATE * 12)
for beat in range(24):
    for i in range(400):
        click[beat * tempo.RATE // 2 + i] = 20000 if i % 2 else -20000
assert abs(tempo.tempo_of(click) - 120) < 1.5, tempo.tempo_of(click)
assert tempo.tempo_of(array.array("h", [0]) * tempo.RATE * 3) is None
a.tempo = 96.5
assert json.loads(get("/state?room=Playroom"))["bpm"] == 96.5
assert post({"clock": "analog", "weather": {"on": True, "place": "Portland, Oregon", "unit": "F"}}) == 204
assert json.loads(get("/state"))["look"]["clock"] == "analog" and json.loads(get("/state"))["weather"] is None
assert watch.find_weather({"on": False, "place": "Portland", "unit": "F"}) is None
get("/state?room=Playroom&screen=tv")
assert a.tv_seen > 0 and b.tv_seen == 0
for bad in ({"overrides": {"Den": {"rooms": {}}}}, {"night": {"on": True}}, {"clock": "cuckoo"}, {"weather": {"on": True}}, {"quiet": {"on": True, "from": "25:00", "to": "07:00"}},
            {"fields": ["lyrics"]}, {"pin": "abc"}):
    assert post(bad) == 400, bad

# "play it now" reaches the page; an unknown room is refused
def post_to(where, body, pin=None):
    req = urllib.request.Request("http://127.0.0.1:%d/%s" % (srv.server_port, where), json.dumps(body).encode(),
                                 dict({"Content-Type": "application/json"}, **({"X-Pin": pin} if pin else {})))
    try:
        return urllib.request.urlopen(req).status
    except urllib.error.HTTPError as e:
        return e.code
a.update("http://a/2")
assert post_to("play", {"room": "Playroom", "transition": "sleeve"}) == 204 and post_to("play", {"room": "Nowhere"}) == 400
st = json.loads(get("/state?room=Playroom"))
assert st["play"] == 1 and st["demo"]["transition"] == "sleeve" and st["from"] and st["from"] != st["art"]

# the doorbell: a ring wakes the long poll of a listed room only
assert post({"door": {"stream": "http://cam/", "rooms": ["Playroom"], "seconds": 20}}) == 204
assert post({"door": {"stream": "ftp://x", "rooms": [], "seconds": 20}}) == 400 and post({"door": {"stream": "", "rooms": "x", "seconds": 20}}) == 400
door = lambda room, after: json.loads(get("/door?room=%s&after=%s" % (room, after)))
assert door("Playroom", -1) == {"n": 0, "ring": False, "stream": "http://cam/", "seconds": 20}
assert post_to("door", {"action": "bogus"}) == 400 and post_to("door", {"action": "ring"}) == 204
assert door("Playroom", 0)["ring"] is True and door("Playroom", 0)["n"] == 1 and door("Game%20Room", 0)["ring"] is False
assert door("Playroom", -1)["ring"] is False and door("Playroom", -1)["n"] == 1
print("door ok")

# with a PIN set, changes need it, and the PIN itself is never handed out
assert post({"pin": "2468"}) == 204
assert post({"seconds": 9}) == 403 and post_to("play", {"room": "Playroom"}) == 403
assert post_to("settings.json", {"seconds": 9}, pin="2468") == 204
now = json.loads(get("/settings.json"))
assert now["seconds"] == 9 and now["pin_set"] is True and "pin" not in now
print("settings ok")

# Spotify, against a stand-in for its two servers: sign-in, what is playing, the controls, and a room using it
import os, stat, time
asked = []
class FakeSpotify(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def answer(self, obj, code=200):
        self.send_response(code); self.end_headers()
        self.wfile.write(json.dumps(obj).encode() if obj is not None else b"")
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        asked.append(("POST", self.path, body))
        if self.path == "/api/token":
            ok = "code_verifier=" in body or "refresh_token=R" in body
            return self.answer({"access_token": "A", "refresh_token": "R", "expires_in": 3600} if ok else {}, 200 if ok else 400)
        self.answer(None, 204)
    def do_PUT(self):
        asked.append((self.command, self.path, "")); self.answer(None, 204)
    do_DELETE = do_PUT
    def do_GET(self):
        if self.headers.get("Authorization") != "Bearer A":
            return self.answer({}, 401)
        p = self.path.split("?")[0]
        self.answer({"/v1/me/player": {"is_playing": True, "progress_ms": 61500, "currently_playing_type": "track",
                                        "context": {"uri": "spotify:playlist:p1"},
                                        "item": {"uri": "spotify:track:t1", "name": "One", "duration_ms": 200000,
                                                 "artists": [{"name": "A"}]}},
                     "/v1/me/library/contains": [True],
                     "/v1/me/player/queue": {"queue": [{"name": "Two", "artists": [{"name": "B"}]}]},
                     "/v1/playlists/p1": {"name": "Sunday Morning"}}.get(p, {}))
fake = HTTPServer(("127.0.0.1", 0), FakeSpotify)
threading.Thread(target=fake.serve_forever, daemon=True).start()
os.environ["SPOTIFY_ACCOUNTS"] = "http://127.0.0.1:%d" % fake.server_port
os.environ["SPOTIFY_API"] = "http://127.0.0.1:%d/v1" % fake.server_port
import spotify
keys = os.path.join(tempfile.mkdtemp(), "spotify.json")
sp = spotify.Spotify(keys)
link = sp.login_url("cid", "http://127.0.0.1:1/spotify/callback")
state = parse_qs(urlparse(link).query)["state"][0]
assert "code_challenge=" in link and "S256" in link and not sp.connected
try:
    sp.finish("cid", "http://127.0.0.1:1/spotify/callback", "code", "not-ours"); raise SystemExit("took a stranger's sign-in")
except ValueError:
    pass
sp.pending = {state: "v" * 64}
sp.finish("cid", "http://127.0.0.1:1/spotify/callback", "code", state)
assert sp.connected and stat.S_IMODE(os.stat(keys).st_mode) == 0o600 and spotify.Spotify(keys).connected
sp.poll("cid")
n = sp.now
assert (n["title"], n["artist"], n["progress"], n["liked"], n["next"], n["source"]) == \
    ("One", "A", 61.5, True, {"title": "Two", "artist": "B"}, "Sunday Morning"), n
assert sp.control("cid", "next") and sp.control("cid", "unlike") and sp.now["liked"] is False
assert ("POST", "/v1/me/player/next", "") in asked and any(m == "DELETE" and "spotify%3Atrack%3At1" in p for m, p, _ in asked)

# a room playing the same song takes Spotify's position and extras; a different song takes neither
real_now = watch.now_playing
room = watch.Room("Den", None, lambda url: b"jpeg")
room.speaker = object()
conf = settings(path)
watch.now_playing = lambda *a: ("http://a/9", {"title": "one ", "artist": "A", "album": "B"}, 61, 200, None)
room.tick(conf, sp.now)
st = room.display.page_state()
assert st["next"] == {"title": "Two", "artist": "B"} and st["source"] == "Sunday Morning" and 61.4 < st["position"] < 63
watch.now_playing = lambda *a: ("http://a/9", {"title": "Other", "artist": "A", "album": "B"}, 5, 200, None)
room.tick(conf, sp.now)
assert room.display.page_state()["next"] is None and room.display.page_state()["position"] < 10
watch.now_playing = real_now

# AirPlay from a phone: Sonos has the song but no cover and no position; the cover is looked up, time is our own
class Speaker:
    group = None
    def __init__(self, track):
        self.track = track
    def get_current_transport_info(self):
        return {"current_transport_state": "PLAYING"}
    def get_current_track_info(self):
        return self.track
# a cover found by name counts as sure only when it is from the album named
import tempo as _tempo
_search, _tempo.search = _tempo.search, lambda *a: {"album": {"cover_xl": "http://dz/live.jpg", "title": "Live (Collector's Edition)"}}
assert watch.find_cover("AC/DC", "Nite", "Back in Black", sure=True) is None and watch.find_cover("AC/DC", "Nite", "Back in Black") == "http://dz/live.jpg"
assert watch.find_cover("AC/DC", "Thunderstruck", "Live", sure=True) == "http://dz/live.jpg"
_tempo.search = _search
looked = []
watch.find_cover = lambda artist, title, album="", sure=False: looked.append((artist, title)) or ("http://covers/" + title if title == "Known" else None)
air = {"uri": "x-sonos-vli:RINCON_1:1,airplay:abc", "title": "Known", "artist": "A", "album": "", "album_art": "",
       "position": "0:00:00", "duration": "0:00:00"}
assert watch.now_playing(Speaker(air)) == ("http://covers/Known", {"title": "Known", "artist": "A", "album": ""}, None, None, None)
assert watch.now_playing(Speaker(dict(air, title="Unknown"))) is None and watch.now_playing(Speaker(dict(air, title=""))) is None
assert watch.now_playing(Speaker(dict(air, album_art="http://sonos/art", duration="0:03:20", position="0:01:00")))[0::2] == ("http://sonos/art", 60, None)
assert looked == [("A", "Known"), ("A", "Unknown")]
room = watch.Room("Air", None, lambda url: b"jpeg")
room.speaker = Speaker(air)
room.tick(conf)
room.began = (room.began[0], room.began[1] - 30)        # as if the song began half a minute ago
room.tick(conf)
assert 29.5 < room.display.page_state()["position"] < 32 and room.display.page_state()["art"]

# radio (SiriusXM): the station's name comes along; picture is the song's found cover, else the one sent with the
# song, else the station's logo
class Radio(Speaker):
    class avTransport:
        @staticmethod
        def GetMediaInfo(args):
            return {"CurrentURIMetaData": "<dc:title>CH 25 - Classic Rewind</dc:title><upnp:albumArtURI>http://logo/25.png?a=1&amp;b=2</upnp:albumArtURI>"}
on = {"uri": "x-sonosapi-hls:channel-linear%3aabc?sid=37", "title": "Known", "artist": "A", "album": "B", "album_art": "",
      "position": "0:00:23", "duration": "0:00:00", "metadata": "<upnp:albumArtURI>http://sxm/small_m.jpg</upnp:albumArtURI>"}
assert watch.now_playing(Radio(on)) == ("http://covers/Known", {"title": "Known", "artist": "A", "album": "B"}, 23, None, ("CH 25 - Classic Rewind", "http://logo/25.png?a=1&b=2"))
assert watch.now_playing(Radio(dict(on, title="Unknown")))[0] == "http://sxm/small_m.jpg"
assert watch.now_playing(Radio(dict(on, title="", metadata="")))[0] == "http://logo/25.png?a=1&b=2"
# SiriusXM's app over AirPlay: channel in the album, show in the artist, "Artist - Song" in the title
sxm = dict(air, title="Rolling Stones - Brown Sugar", artist="The Spectrum with Jenny Eliscu", album="Ch 28 · The Spectrum",
           album_art="http://sonos/art", position="", duration="")
assert watch.now_playing(Speaker(sxm)) == ("http://sonos/art", {"title": "Brown Sugar", "artist": "Rolling Stones", "album": ""},
                                           None, None, ("CH 28 - The Spectrum", ""))
talk = watch.now_playing(Speaker(dict(sxm, title="Station break")))
assert talk[1] == {"title": "Station break", "artist": "The Spectrum with Jenny Eliscu", "album": ""} and talk[4][0] == "CH 28 - The Spectrum"
room = watch.Room("Radio", None, lambda url: b"jpeg")
room.speaker = Radio(on)
room.tick(conf)
assert room.display.page_state()["source"] == "CH 25 - Classic Rewind"
assert room.display.page_state()["station"] == {"name": "CH 25 - Classic Rewind", "logo": "http://logo/25.png?a=1&b=2"}

# over HTTP: status never carries the keys; controls and disconnect work, with the PIN that is set
srv2 = serve({"Den": room.display}, port=0, path=path, spotify=sp)
got = json.loads(urllib.request.urlopen("http://127.0.0.1:%d/spotify/status" % srv2.server_port).read())
assert got["connected"] and got["now"]["title"] == "One" and "token" not in json.dumps(got) and got["redirect"].endswith("/spotify/callback")
def spot(action, pin="2468"):
    req = urllib.request.Request("http://127.0.0.1:%d/spotify" % srv2.server_port, json.dumps({"action": action}).encode(),
                                 {"Content-Type": "application/json", "X-Pin": pin})
    try:
        return urllib.request.urlopen(req).status
    except urllib.error.HTTPError as e:
        return e.code
assert spot("pause") == 204 and spot("pause", pin="0") == 403 and spot("explode") == 400
assert spot("disconnect") == 204 and not sp.connected and not os.path.exists(keys)

# TVs of different sizes: with "same real size" on, a bigger TV draws smaller and a smaller one larger; the still
# for an art TV follows the look settings too, and is made again when they change
from display import look as page_look
from treat import treat
base = dict(settings(path), same_size=True)
assert page_look(dict(base, inches=75))["scale"] == 1 and page_look(dict(base, inches=85))["scale"] == 0.882
assert page_look(dict(base, inches=65))["scale"] == 1.154 and page_look(dict(base, inches=65, same_size=False))["scale"] == 1
red = Image.new("RGB", (640, 640), (200, 40, 40))
def cover_edge(img):                       # width of the cover: where the middle row stops being mat
    row = [img.getpixel((x, 1080)) for x in range(0, 3840, 4)]
    return 4 * sum(1 for p in row if abs(p[0] - row[0][0]) + abs(p[1] - row[0][1]) > 60)
sizes = [cover_edge(treat(red, {"scale": s, "grain": False})) for s in (0.882, 1, 1.154)]
assert sizes[0] < sizes[1] < sizes[2] and abs(sizes[1] - 1340) < 30 and abs(sizes[2] - 1545) < 30, sizes
assert treat(red, {"mat": "charcoal", "grain": False}).getpixel((50, 50))[0] < 90 < treat(red, {"grain": False}).getpixel((50, 50))[0]
# the other styles: drawn from the cover in full colour, with the caption readable over them
from PIL import Image as _Image
striped = _Image.new("RGB", (64, 64), (30, 120, 220)); striped.paste((250, 200, 20), (0, 0, 64, 20)); striped.paste((220, 30, 90), (0, 44, 64, 64))
song = {"title": "Song", "artist": "A", "album": "B"}
plain = treat(striped, {"grain": False}, song)
for st in ("blur", "aurora", "pop", "kaleido"):
    out = treat(striped, {"style": st, "grain": False}, song)
    assert out.size == (3840, 2160) and out.getpixel((40, 40)) != plain.getpixel((40, 40)), st
    assert out.getpixel((1920, 1080)) != plain.getpixel((1920, 1080)), st          # the cover itself is not faded
assert treat(striped, {"style": "pop", "grain": False}, song).getpixel((1920 - 1340 // 2 - 30, 1080))[0] > 240   # the white border
assert post({"style": "kaleido"}) in (204, 403) and post({"style": "neon"}) in (400, 403)
tv.update(mode="off", picture=None)
w.step(None, now=5000 + watch.GRACE); w.step(None, now=5001 + 2 * watch.GRACE)
w.look = {"mute": 0.5, "mat": "paper", "cover": 0.62, "grain": True, "scale": 1}
w.step("http://a/7", now=6000)
first = ours()[0]
w.step("http://a/7", now=6003)
assert ours() == [first]                    # nothing changed: not made again
w.look = dict(w.look, scale=0.882)
w.step("http://a/7", now=6006)
assert len(ours()) == 1 and ours()[0] != first
print("spotify ok")

# a Samsung Frame, against a stand-in: only in art mode, the old picture back afterwards, our uploads deleted
class FakeFrame:
    state = {"mode": "on", "current": "MY_F0002", "pictures": ["MY_F0001", "MY_F0002"], "n": 10}
    def __init__(self, address): pass
    def close(self): pass
    def get_artmode(self): return self.state["mode"]
    def get_current(self): return {"content_id": self.state["current"]}
    def upload(self, data, matte=None, portrait_matte=None, file_type=None):
        assert Image.open(io.BytesIO(data)).size == (3840, 2160) and matte == "none" and file_type == "jpg"
        self.state["n"] += 1
        self.state["pictures"].append("MY_F%04d" % self.state["n"])
        return self.state["pictures"][-1]
    def select_image(self, content_id, show=True):
        assert content_id in self.state["pictures"]
        self.state["current"] = content_id
    def delete_list(self, ids):
        self.state["pictures"] = [p for p in self.state["pictures"] if p not in ids]
        return True
fs = FakeFrame.state
fw = watch.FrameWatcher("10.0.0.5", fetch=lambda url: cover.getvalue(), connect=FakeFrame, power=lambda: "on", memory=os.path.join(tempfile.mkdtemp(), "frame.json"))
fw.step("http://a/1", now=0)
assert fs["current"] == "MY_F0011" and fw.ours() == ["MY_F0011"]
fw.step("http://a/2", now=10)                                   # next album: new picture up, the old upload gone
assert fs["current"] == "MY_F0012" and fs["pictures"] == ["MY_F0001", "MY_F0002", "MY_F0012"]
fw.step(None, now=20); fw.step(None, now=20 + watch.GRACE)      # silence: their picture back, ours deleted
assert fs["current"] == "MY_F0002" and fs["pictures"] == ["MY_F0001", "MY_F0002"] and fw.ours() == [] and not fw.before
fs["mode"] = "off"                                              # someone is watching TV: left alone
fw.step("http://a/3", now=300)
assert fs["pictures"] == ["MY_F0001", "MY_F0002"] and not fw.before
fw.rest_until = 0; fs["mode"] = "on"; fw.step("http://a/3", now=400)
fw2 = watch.FrameWatcher("10.0.0.5", connect=FakeFrame, power=lambda: "on", memory=fw.memory)    # a crash, then a fresh start: leftovers cleared
fw2.cleanup()
assert fs["pictures"] == ["MY_F0001", "MY_F0002"]
def unreachable(address): raise TimeoutError("timed out")
fw3 = watch.FrameWatcher("10.0.0.6", connect=unreachable, power=lambda: "on", memory=fw.memory)
for attempt in range(2):                                        # a Frame that is off: an error, and no hammering
    try:
        fw3.step("http://a/1", now=0); raise SystemExit("no error from an unreachable Frame")
    except OSError as e:
        assert "10.0.0.6" in str(e)
assert isinstance(watch.Room("F", "samsung:10.0.0.5", None).watcher, watch.FrameWatcher) and post({"rooms": {"F": "samsung:10.0.0.5"}}, ) in (204, 403)

# captions on stills: the words are printed under the cover, and a new song on the same album remakes the still
plain, worded = treat(red, {"grain": False}), treat(red, {"grain": False}, {"title": "Brown Sugar", "artist": "The Rolling Stones", "album": "Sticky Fingers"})
below = (1250, 1860, 2590, 1960)        # a strip under the cover, clear of its shadow: the artist's line runs through it
assert plain.crop(below).getcolors(1) and not worded.crop(below).getcolors(1)       # one flat colour without, not with
assert treat(red, {"grain": False, "caption": False}, {"title": "Brown Sugar"}).crop(below).getcolors(1)
assert treat(red, {"grain": False, "fields": ["album"]}, {"title": "Brown Sugar", "album": ""}).crop(below).getcolors(1)
long = treat(red, {"grain": False}, {"title": "A very long song title " * 12})
assert long.crop((0, 1760, 1100, 1960)).getcolors(1), "caption ran wider than the cover"
fs.update(mode="on", current="MY_F0002", pictures=["MY_F0001", "MY_F0002"])
fw4 = watch.FrameWatcher("10.0.0.5", fetch=lambda url: cover.getvalue(), connect=FakeFrame, power=lambda: "on", memory=os.path.join(tempfile.mkdtemp(), "frame.json"))
fw4.look = {"caption": True, "fields": ["title", "artist"], "align": "center", "size": "medium"}
fw4.step("http://a/1", now=0, info={"title": "One", "artist": "A", "album": "B"}); first = fs["current"]
fw4.step("http://a/1", now=3, info={"title": "One", "artist": "A", "album": "B"})
assert fs["current"] == first                                   # same song: not uploaded again
fw4.step("http://a/1", now=6, info={"title": "Two", "artist": "A", "album": "B"})
assert fs["current"] != first and len(fs["pictures"]) == 3      # next song, same album: a new still, the old one gone
fw4.look = dict(fw4.look, caption=False); fw4.step("http://a/1", now=9, info={"title": "Three", "artist": "A", "album": "B"}); third = fs["current"]
fw4.step("http://a/1", now=12, info={"title": "Four", "artist": "A", "album": "B"})
assert fs["current"] == third                                   # caption off: the still is the album's again

# waking a sleeping Frame: only when allowed, only when asleep, and on to its art afterwards
fs.update(mode="off", current="MY_F0002", pictures=["MY_F0001", "MY_F0002"])
asleep, knocks = ["standby"], []
FakeFrame.set_artmode = lambda self, mode: fs.update(mode=mode)
def knock():
    knocks.append(1); asleep[0] = "on"; return True         # the stand-in wakes at once, into TV mode
fw5 = watch.FrameWatcher("10.0.0.5", fetch=lambda url: cover.getvalue(), connect=FakeFrame, power=lambda: asleep[0], knock=knock,
                         memory=os.path.join(tempfile.mkdtemp(), "frame.json"))
try:
    fw5.step("http://a/1", now=0); raise SystemExit("an asleep TV was not reported")
except OSError as e:
    assert "asleep" in str(e) and not knocks and fs["mode"] == "off"       # waking not allowed: left asleep
fw5.wake, fw5.rest_until = True, 0
try:
    fw5.step("http://a/1", now=5); raise SystemExit("waking was not reported")
except OSError as e:
    assert "waking" in str(e) and knocks == [1]
fw5.rest_until = 0
real_sleep, time.sleep = time.sleep, lambda s: None
fw5.step("http://a/1", now=12)
time.sleep = real_sleep
assert fs["mode"] == "on" and fs["current"] not in ("MY_F0001", "MY_F0002") and fw5.before == {"picture": "MY_F0002"}
fs.update(mode="off")                                       # later, awake and showing TV, long after any wake-up: someone is watching
fw6 = watch.FrameWatcher("10.0.0.5", fetch=lambda url: cover.getvalue(), connect=FakeFrame, power=lambda: "on", knock=knock,
                         memory=os.path.join(tempfile.mkdtemp(), "frame.json"))
fw6.wake = True
fw6.step("http://a/1", now=0)
assert fs["mode"] == "off" and len(knocks) == 1 and not fw6.before
fw7 = watch.FrameWatcher("10.0.0.5", fetch=lambda url: cover.getvalue(), connect=FakeFrame, power=lambda: "on", knock=knock,
                         memory=os.path.join(tempfile.mkdtemp(), "frame.json"))
fw7.take, fw7.grace = True, 10                              # "take": music switches a TV that is on an input to its art
real_sleep, time.sleep = time.sleep, lambda s: None
fw7.input_busy = lambda: True                               # its Apple TV is playing (sports): left alone
fw7.step("http://a/1", now=0)
assert fs["mode"] == "off" and not fw7.before and not fw7.took
fw7.input_busy, fw7.rest_until = (lambda: False), 0         # idle (screensaver): taken
fw7.step("http://a/1", now=0)
assert fs["mode"] == "on" and fw7.before and fw7.took
fs.update(mode="off"); fw7.rest_until = 0                   # someone switches back mid-album: theirs until the music stops
fw7.step("http://a/2", now=20)
assert fs["mode"] == "off" and not fw7.before
fw7.step(None, now=30); fw7.step(None, now=45)              # quiet for the whole grace
fw7.rest_until = 0
fw7.step("http://a/3", now=50)
time.sleep = real_sleep
assert fs["mode"] == "on" and fw7.took and len(knocks) == 1  # taken again; never woken
shown = fs["current"]; fw7.input_busy, fw7.rest_until = (lambda: True), 0     # sports on its Apple TV, which still says
fw7.step("http://a/4", now=60)                              # art mode "on": no new cover, which would switch the screen to art
assert fs["current"] == shown and not fw7.before
no_mac = watch.FrameWatcher("10.0.0.99", memory=os.path.join(tempfile.mkdtemp(), "frame.json"))
assert no_mac.wake_on_lan() is False and no_mac.ours(key="mac ") is None    # never seen awake: nothing to wake it with
no_mac.ours("aa:bb:cc:dd:ee:ff", key="mac ")
assert no_mac.ours(key="mac ") == "aa:bb:cc:dd:ee:ff" and no_mac.ours() == []

# a Frame's work is done off the loop: the newest state wins, errors come back on the next step, a still made ahead is used
fs.update(mode="on", current="MY_F0002", pictures=["MY_F0001", "MY_F0002"])
fetched, gate = [], threading.Event()
def slow_fetch(url):
    fetched.append(url)
    if url == "http://a/1": gate.wait(10)
    return cover.getvalue()
bg = watch.FrameWatcher("10.0.0.5", fetch=slow_fetch, connect=FakeFrame, power=lambda: "on", memory=os.path.join(tempfile.mkdtemp(), "frame.json"), background=True)
bg.step("http://a/1", now=0)                                    # returns at once, the worker is busy with the first song
while not fetched: time.sleep(0.01)
bg.step("http://a/2", now=3); bg.step("http://a/3", now=6)      # skipped songs: only the newest is kept
gate.set(); bg.wait()
assert fetched == ["http://a/1", "http://a/3"] and bg.art == "http://a/3" and len(bg.ours()) == 1 and fs["current"] == bg.ours()[0]
assert len(fs["pictures"]) == 3                                 # the first song was never uploaded
bg.look = {"caption": True, "fields": ["title", "artist"], "align": "center", "size": "medium"}
fetched.clear()
bg.step("http://a/3", now=9, info={"title": "One", "artist": "A", "album": "B"}); bg.wait()      # restyled: made again
bg.prepare({"title": "Two", "artist": "A", "art": "http://a/4"}); bg.prepare({"title": "Two", "artist": "A", "art": "http://a/4"})
while not any(k[0] == "http://a/4" for k in list(bg.cache)): time.sleep(0.01)
assert fetched[-1] == "http://a/4" and fetched.count("http://a/4") == 1       # once, however often it is asked
fetched.clear()
bg.step("http://a/4", now=12, info={"title": "Two", "artist": "A", "album": "B"}); bg.wait()
assert fetched == [] and bg.art == "http://a/4" and fs["current"] == bg.ours()[0]    # the cached still: nothing fetched
for n in range(5): bg.make("http://a/9%d" % n, {"n": n})
assert len(bg.cache) == 3
fw_err = watch.FrameWatcher("10.0.0.6", connect=unreachable, power=lambda: "on", memory=bg.memory, background=True)
fw_err.step("http://a/1", now=0); fw_err.wait()                  # the failure is the worker's: the loop hears of it on its next round
try:
    fw_err.step("http://a/1", now=3); raise SystemExit("the worker's error was lost")
except OSError as e:
    assert "10.0.0.6" in str(e)
tries = []
def flaky(address):
    tries.append(1)
    if len(tries) == 1: raise ConnectionError("image_selected")   # a leftover event, then the connect
    return FakeFrame(address)
real_sleep, time.sleep = time.sleep, lambda s: None
fw_retry = watch.FrameWatcher("10.0.0.5", fetch=lambda url: cover.getvalue(), connect=flaky, power=lambda: "on", memory=os.path.join(tempfile.mkdtemp(), "frame.json"))
fw_retry.step("http://a/1", now=0)
time.sleep = real_sleep
assert len(tries) == 2 and fw_retry.art == "http://a/1" and not fw_retry.rest_until
print("frame ok")

# Control4, against a stand-in for its cloud and for a controller: sign-in, a refused one, and reading rooms
class FakeC4(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def answer(self, obj, code=200):
        self.send_response(code); self.end_headers(); self.wfile.write(json.dumps(obj).encode())
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
        if self.path == "/authentication/v1/rest":
            good = body["clientInfo"]["userInfo"]["password"] == "right"
            return self.answer({"authToken": {"token": "ACCOUNT"}} if good else {"C4ErrorResponse": {"code": 401}}, 200 if good else 401)
        assert self.headers["Authorization"] == "Bearer ACCOUNT" and body["serviceInfo"]["commonName"] == "control4_ea5_ABC"
        self.answer({"authToken": {"token": "DIRECTOR", "validSeconds": 86400}})
    def do_GET(self):
        if self.path == "/account/v3/rest/accounts":
            return self.answer({"account": {"controllerCommonName": "control4_ea5_ABC"}})
        if self.headers.get("Authorization") != "Bearer DIRECTOR":
            return self.answer({"error": "Unauthorized"}, 401)
        if self.path == "/api/v1/categories/rooms":
            return self.answer([{"id": 10, "name": "Family Room", "type": 8}, {"id": 11, "name": "Kitchen", "type": 8}, {"id": 99, "name": "A light", "type": 7}])
        self.answer(C4_VALUES)
packed = json.dumps({"tracks": [{"track": "8 Days", "artist": "Sharon Jones", "current": True, "duration_ms": 222533, "album_cover_url": "https://i/cover"},
                                {"track": "Next One", "artist": "Sharon Jones"}]}).replace('"', '\\"')
C4_VALUES = [{"id": 10, "varName": "POWER_STATE", "value": 1}, {"id": 11, "varName": "POWER_STATE", "value": 0},
             {"id": 11, "varName": "CURRENT MEDIA INFO", "value": {"$t": ""}},
             {"id": 10, "varName": "CURRENT MEDIA INFO", "value": {"mediainfo": {
                 "title": "8 Days", "artist": "Sharon Jones", "album": "Holiday Soul Party", "channel": "", "medSrcDev": 406,
                 "img": "aHR0cHM6Ly9pLnNjZG4uY28vaW1hZ2UvYWJj", "streamStatus": 'samplerate=44100,status=OK_playing,title="%s"' % packed}}}]
cloud = HTTPServer(("127.0.0.1", 0), FakeC4)
threading.Thread(target=cloud.serve_forever, daemon=True).start()
os.environ["CONTROL4_CLOUD"] = "http://127.0.0.1:%d" % cloud.server_port
import control4
c4path = os.path.join(tempfile.mkdtemp(), "control4.json")
c4 = control4.Control4(c4path)
try:
    c4.sign_in("me@example.com", "wrong", "10.0.0.9"); raise SystemExit("a wrong password was accepted")
except ValueError:
    assert not c4.connected and not os.path.exists(c4path)
c4.sign_in("me@example.com", "right", "10.0.0.9")
assert c4.connected and stat.S_IMODE(os.stat(c4path).st_mode) == 0o600 and control4.Control4(c4path).kept["controller"] == "control4_ea5_ABC"
assert "right" not in json.dumps(c4.status()) and c4.status()["connected"]
import requests as _requests
real_get = _requests.get            # the controller is asked over https; the stand-in speaks http
_requests.get = lambda url, **kw: real_get(url.replace("https://10.0.0.9", "http://127.0.0.1:%d" % cloud.server_port), **kw)
c4.poll()
_requests.get = real_get
assert c4.status()["rooms"] == ["Family Room", "Kitchen"] and c4.find("Family Room") == 10 and c4.find("Nowhere") is None
heard = c4.now_playing(10)
assert heard == {"art": "https://i.scdn.co/image/abc", "info": {"title": "8 Days", "artist": "Sharon Jones", "album": "Holiday Soul Party"},
                 "duration": 222.533, "station": None, "next": {"title": "Next One", "artist": "Sharon Jones"}}, heard
assert c4.now_playing(11) is None and c4.now_playing(99) is None
c4.rooms[10]["CURRENT MEDIA INFO"]["mediainfo"]["streamStatus"] = "status=OK_paused"
assert c4.now_playing(10) is None
c4.rooms[10]["CURRENT MEDIA INFO"]["mediainfo"]["streamStatus"] = 'status=OK_playing,title="%s"' % packed
room = watch.Room("Family Room", None, lambda url: b"jpeg")           # a JamFrame room with no Sonos speaker of that name
room.c4 = c4.find(room.name)
room.tick(conf, None, c4)
st = room.display.page_state()
assert (st["title"], st["next"], st["duration"]) == ("8 Days", {"title": "Next One", "artist": "Sharon Jones"}, 222.533) and room.status()["speaker"]

# a room with a screen can also show the music of a room without one: its own first, then theirs
den = watch.Room("Den", None, lambda url: b"jpeg")                    # no speaker, no Control4 room of its own
lends = dict(conf, hears={"Den": ["Nowhere", "Family Room"]})
find = lambda name: (None, c4.find(name))
den.tick(lends, None, c4, find)
assert den.display.page_state()["title"] == "8 Days" and den.display.page_state()["next"]["title"] == "Next One"
den2 = watch.Room("Den", None, lambda url: b"jpeg"); den2.tick(conf, None, c4, find)
assert den2.display.page_state()["art"] is None                       # without "hears", nothing
den.speaker = Speaker({"uri": "x-sonos-spotify:1", "title": "Own Song", "artist": "A", "album": "B", "album_art": "http://sonos/own",
                       "position": "0:00:10", "duration": "0:03:00"})
den.tick(lends, None, c4, find)
assert den.display.page_state()["title"] == "Own Song" and den.display.page_state()["next"] is None     # its own music wins
assert post({"hears": {"Den": ["Family Room"]}}) in (204, 403) and post({"hears": {"Den": "Family Room"}}) in (400, 403)
c4.disconnect()
assert not c4.connected and not os.path.exists(c4path)
print("control4 ok")

# listening to Control4's network audio: the handshake a server expects, and packets put back into a FLAC file
import c4audio
a_side, b_side = socket.socketpair() if (socket := __import__("socket")) else (None, None)
threading.Thread(target=c4audio.answer, args=(b_side,), daemon=True).start()
a_side.sendall(b'1 PING\n2 session "session_cmd, cmd=(int)0, port=(int)6200;"\n')
a_side.settimeout(2); got = b""
while got.count(b"\n") < 3:
    got += a_side.recv(200)
assert got == b"1 OK PING\r\n2 session session_reply;\r\n2 OK session\r\n", got      # without the middle line the stream dies
a_side.close()
frame1, frame2 = b"\xff\xf8\x5a\x8c" + bytes(range(200)) * 12, b"\xff\xf8\x5a\x8c" + b"\x07" * 900
def pieces(frame, stamp, seq):
    body, out, offset = b"\x00" * 8 + frame, [], 0          # a frame's first piece starts with 8 bytes that are not part of it
    for n, start in enumerate(range(0, len(body), 1360)):
        piece = body[start:start + 1360]
        out.append(struct.pack("!BBHII", 0x80, 96, seq + n, stamp, 1) + struct.pack("!II", 0, offset) + piece)
        offset += len(piece) - (8 if n == 0 else 0)
    return out
import struct
sent = pieces(frame1, 1000, 1) + pieces(frame2, 9640, 3)
made = c4audio.flac(list(reversed(sent[:2])) + sent[2:])           # pieces may arrive out of order
assert made[:4] == b"fLaC" and made[42:] == frame1 + frame2 and len(made) == 42 + len(frame1) + len(frame2)
rate_bits = struct.unpack(">Q", made[18:26])[0]
assert rate_bits >> 44 == 48000 and (rate_bits >> 36) & 31 == 23 and (rate_bits >> 41) & 7 == 1      # 48 kHz, 24-bit, stereo
assert c4audio.flac([]) == b"" and c4audio.flac(sent[1:2]) == b""  # nothing whole: nothing
print("c4audio ok")

# a record in a Control4 room: no name comes with it, so the room is listened to and the song named
import recognise as _recognise
c4b = control4.Control4(os.path.join(tempfile.mkdtemp(), "c4.json"))
c4b.rooms = {64: {"name": "Kitchen", "POWER_STATE": 1, "CURRENT_SELECTED_DEVICE": "411", "CURRENT MEDIA INFO": {"mediainfo": {"deviceid": 411}}}}
c4b.sources = {411: "Turntable", 235: "AppleTV"}
c4b.analogue_stream = lambda room_id: ("10.0.0.7", 0)
heard_calls = []
c4audio.listen = lambda server, stream, seconds, me: heard_calls.append((server, stream)) or b"fLaC-sound"
_recognise.recognise = lambda sound, kind="flac": {"title": "Heartless", "artist": "Nathaniel Rateliff", "album": "South of Here", "art": "http://art/heartless", "offset": 40.0}
_tempo.search = lambda *a: {"duration": 200}
assert c4b.source(64) == "Turntable"
kitchen = watch.Room("Kitchen", None, lambda url: b"jpeg"); kitchen.c4 = 64
by_ear = dict(conf, by_ear=["Turntable"])
kitchen.tick(by_ear, None, c4b)                                       # first round: nothing yet, a listen begins
for wait in range(40):
    if watch.spinners[64].found: break
    time.sleep(0.05)
kitchen.tick(by_ear, None, c4b)
st = kitchen.display.page_state()
assert (st["title"], st["artist"], st["duration"], st["source"]) == ("Heartless", "Nathaniel Rateliff", 200, "Turntable"), st
assert 40 <= st["position"] < 43 and heard_calls == [("10.0.0.7", 0)]
kitchen.tick(by_ear, None, c4b); kitchen.tick(by_ear, None, c4b)
assert len(heard_calls) == 1                                          # it does not listen again until the song should be over
c4b.rooms[64]["CURRENT_SELECTED_DEVICE"] = "235"                      # the room switches to the TV: not listened to
kitchen.tick(by_ear, None, c4b)
assert 64 not in watch.spinners and len(heard_calls) == 1
c4b.rooms[64]["CURRENT_SELECTED_DEVICE"] = "411"
kitchen2 = watch.Room("Kitchen", None, lambda url: b"jpeg"); kitchen2.c4 = 64
kitchen2.tick(dict(conf, by_ear=[]), None, c4b)                       # naming by ear switched off
assert 64 not in watch.spinners and kitchen2.display.page_state()["art"] is None
_tempo.search = _search
print("vinyl ok")

# HomePods: a room follows the HomePod of its name, "Office (2)" included, when nothing else in it plays
import time
from homepod import HomePods, room_of
assert room_of("Office (2)") == "Office" and room_of("Kitchen") == "Kitchen"
pods = HomePods(start=False)
pods.followed, pods.playing = {"Office (2)"}, {"Office (2)": {"title": "Midnight", "artist": "Arc", "album": "Lumin Rain",
                                                             "position": 5, "length": 239, "at": time.time()}}
assert pods.rooms() == {"Office"} and pods.now("Office")["title"] == "Midnight" and pods.now("Kitchen") is None
_cover, watch.find_cover = watch.find_cover, lambda artist, title, album="", sure=False: "http://dz/" + title
office = watch.Room("Office", None, lambda url: b"jpeg"); office.homepod = True
office.tick(conf, None, None, None, pods)
st = office.display.page_state()
assert (st["title"], st["art"] is not None, st["duration"]) == ("Midnight", True, 239) and office.status()["speaker"], st
pods.playing["Office (2)"] = None                                     # paused
office2 = watch.Room("Office", None, lambda url: b"jpeg"); office2.tick(conf, None, None, None, pods)
assert office2.display.page_state()["art"] is None
# covers: Spotify's own for a Spotify song; otherwise only one from the album the HomePod names
heard = {"title": "Notorious", "artist": "Collect 200", "album": "Everything", "position": 1, "length": 9, "at": time.time(), "id": "spotify:track:x1"}
assert watch.from_homepod(heard, lambda uri: "http://sp/" + uri)[0] == "http://sp/spotify:track:x1"
wanted = []
watch.find_cover = lambda artist, title, album="", sure=False: wanted.append(sure) or None
assert watch.from_homepod(heard) is None and wanted == [True]          # never a song of the same name by someone else
watch.find_cover = _cover
print("homepod ok")

# round 2: auto style, snow, night, the wall, rooms changing together, the TV's health, the phone's remote
import random, time, urllib.error, urllib.request
import display as dp
from treat import pick_style, treat as make_still


def jpeg(img):
    out = io.BytesIO()
    img.save(out, "JPEG", quality=95)
    return out.getvalue()


rnd = random.Random(4)
noisy = Image.new("RGB", (32, 32))      # a busy photo: random colour, nothing smooth about it
noisy.putdata([tuple(rnd.randrange(256) for _ in range(3)) for _ in range(32 * 32)])
dark = Image.new("RGB", (64, 64), (14, 12, 22))
blocks = Image.new("RGB", (64, 64), (230, 40, 40))
blocks.paste((40, 70, 230), (32, 0, 64, 64))
plain = Image.new("RGB", (64, 64), (150, 140, 120))     # flat: a simple graphic
soft = Image.new("RGB", (32, 32))       # a soft, muted picture: some texture, little colour
soft.putdata([tuple(v + rnd.randrange(-30, 31) for v in (150, 140, 120)) for _ in range(32 * 32)])
assert pick_style(jpeg(noisy)) in ("print", "pop") and pick_style(jpeg(dark)) == "blur"
assert pick_style(jpeg(blocks)) in ("kaleido", "pop") and pick_style(jpeg(plain)) == "kaleido"
assert pick_style(jpeg(soft)) == "aurora", pick_style(jpeg(soft))
assert all(pick_style(jpeg(i)) != "snow" for i in (noisy, dark, blocks, plain))

# the snow still: 4K, and the same cover always scatters the same flakes
look_snow = {"style": "snow", "grain": False, "caption": False}
one, two = make_still(blocks, look_snow), make_still(blocks, look_snow)
assert one.size == (3840, 2160) and one.tobytes() == two.tobytes()
assert one.tobytes() != make_still(blocks, {"style": "blur", "grain": False, "caption": False}).tobytes()
assert "snow" in dp.STYLES and "auto" not in dp.STYLES

# the wall: after the music, while the room's minutes last, with at least two covers
wpath = os.path.join(tempfile.mkdtemp(), "settings.json")
shade = lambda url: jpeg(Image.new("RGB", (8, 8), (int(url.rsplit("/", 1)[1]) * 9 % 256, 90, 40)))
w1 = Display(shade, settings=wpath, room="Den")
w1.update("http://a/1")
assert w1.page_state()["show"] is True and w1.page_state()["wall"] is None
w1.update(None)
assert w1.page_state()["show"] is False and w1.page_state()["wall"] is None      # one cover is no wall
w1.update("http://a/2"); w1.update("http://a/3"); w1.update(None)
s1 = w1.page_state()
assert s1["art"] is None and s1["show"] is True and len(s1["wall"]) == 3 and s1["wall"][0] == "cover/" + list(w1.covers)[-1], s1
assert all(p[6:] in w1.covers for p in s1["wall"])
w1.ended = time.time() - 121                                  # the room's 2 minutes are up
assert w1.page_state()["wall"] is None and w1.page_state()["show"] is False
save_path = os.path.join(tempfile.mkdtemp(), "s.json")
open(save_path, "w").write('{"overrides": {"Den": {"wall": 0}}}')
w1.settings, w1.ended = save_path, time.time()
assert w1.page_state()["wall"] is None                        # this room has the wall off
w1.settings = wpath
assert len(w1.page_state()["wall"]) == 3
w1.update("http://a/4")
assert w1.ended is None and w1.page_state()["wall"] is None and w1.page_state()["show"] is True
for i in range(5, 20):
    w1.update("http://a/%d" % i)
assert len(w1.history) == 12 and len(w1.covers) == 12 and [n for n, _ in w1.history][0] == list(w1.covers)[-1]
w1.update("http://a/19"); w1.update("http://a/18")            # a cover seen again moves to the front, once
assert len({n for n, _ in w1.history}) == len(w1.history)
w1.history = [(n, t - 4 * 3600) for n, t in w1.history]       # all older than three hours
w1.update("http://a/40")
assert len(w1.history) == 1 and len(w1.covers) <= 4

# rooms change together: the second room reuses the first's start, and a new play of it starts fresh
dp._starts.clear()
ra, rb = Display(shade, settings=wpath), Display(shade, settings=wpath)
ra.update("http://a/7"); rb.update("http://a/7")
assert ra.state["at"] == rb.state["at"] and ra.state["at"] > time.time() + 1.5
assert rb.page_state()["at"] == ra.state["at"] and abs(rb.page_state()["now"] - time.time()) < 1
dp._starts["http://a/7"] = time.time() - 9
rc = Display(shade, settings=wpath); rc.update("http://a/7")
assert rc.state["at"] > time.time() + 1.5
dp._starts["http://a/old"] = time.time() - 120
rc.update("http://a/8")
assert "http://a/old" not in dp._starts

# night: the page is told when the room's night window is on
nconf = dict(dp.DEFAULTS, night={"on": True, "from": "21:00", "to": "07:00", "brightness": 0.3})
clock_at = lambda h: time.mktime((2026, 1, 5, h, 0, 0, 0, 0, -1))
assert dp.look(nconf, clock_at(23))["night"] is True and dp.look(nconf, clock_at(12))["night"] is False
assert dp.look(nconf, clock_at(23))["wall"] == 2 and dp.look(dp.DEFAULTS, clock_at(23))["night"] is False

# server: "auto" gets a real style, /remote, the TV app's health
npath = os.path.join(tempfile.mkdtemp(), "settings.json")
calls = []


def fake_remote(room, action):
    if room != "Den":
        raise ValueError("Only Sonos rooms can be controlled from here.")
    calls.append((room, action))


gray = Display(lambda url: jpeg(dark), settings=npath, room="Den")
srv2 = dp.serve({"Den": gray}, port=0, path=npath, remote=fake_remote)
url2 = lambda p: "http://127.0.0.1:%d/%s" % (srv2.server_port, p)


def post2(where, body, pin=None):
    req = urllib.request.Request(url2(where), json.dumps(body).encode(),
                                 dict({"Content-Type": "application/json"}, **({"X-Pin": pin} if pin else {})))
    try:
        return urllib.request.urlopen(req).status
    except urllib.error.HTTPError as e:
        return e.code


state2 = lambda q="": json.loads(urllib.request.urlopen(url2("state?room=Den" + q)).read())
assert post2("settings.json", {"style": "auto"}) == 204 and post2("settings.json", {"style": "snow"}) == 204
assert post2("settings.json", {"style": "auto"}) == 204 and post2("settings.json", {"wall": 31}) == 400 and post2("settings.json", {"wall": 5}) == 204
assert state2()["look"]["style"] == "print" and state2()["show"] is False and state2()["wall"] is None      # no cover
gray.update("http://a/1")
assert state2()["look"]["style"] == "blur" and state2()["show"] is True and state2()["look"]["wall"] == 5
assert state2()["now"] - time.time() < 2 and state2()["at"] > 0 and state2()["look"]["night"] is False
assert post2("remote", {"room": "Den", "action": "next"}) == 204 and calls == [("Den", "next")]
assert post2("remote", {"room": "Attic", "action": "play"}) == 400 and post2("remote", {"room": "Den", "action": "eject"}) == 400
assert post2("remote", {"room": "Den"}) == 400 and len(calls) == 1
assert post2("settings.json", {"pin": "1234"}) == 204
assert post2("remote", {"room": "Den", "action": "play"}) == 403 and post2("remote", {"room": "Den", "action": "play"}, "1234") == 204
assert gray.tv_up is False
state2("&screen=tv&up=1")
assert gray.tv_up is True and gray.tv_seen > 0
state2("&screen=tv&up=0")
assert gray.tv_up is False

# Room.status: where the music comes from, when the TV app last asked, whether it has a screen up, and the remote
room = watch.Room("Den", None, lambda url: jpeg(dark))
st = room.status()
assert (st["source"], st["seen"], st["up"], st["remote"]) == (None, None, False, False), st
room.speaker, room.display.tv_seen, room.display.tv_up = object(), time.time() - 5, True
st = room.status()
assert st["remote"] is True and st["up"] is True and 4 < st["seen"] < 8
playing = ("http://a/9", {"title": "T", "artist": "A", "album": "B"}, None, None, None)
_now, watch.now_playing = watch.now_playing, lambda player, ignore=(): playing
hearer = watch.Room("Hall", None, lambda url: jpeg(dark))
hear_conf = dict(dp.DEFAULTS, hears={"Hall": ["Den"]})
assert room.listen(hear_conf, None) == playing and room.source == "Sonos"
assert hearer.listen(hear_conf, None, lambda name: (object(), None)) == playing and hearer.source == "Den"
watch.now_playing = lambda player, ignore=(): None
assert room.listen(hear_conf, None) is None and room.source is None
watch.now_playing = _now
# the remote controls the speaker's group coordinator, and only a Sonos room can be controlled
class Player:
    def __init__(self): self.done = []
    def play(self): self.done.append("play")
class Single(Player): group = None
class Grouped(Player): group = type("G", (), {"coordinator": Single()})()
one_room, grouped = watch.Room("One", None, None), watch.Room("Grp", None, None)
one_room.speaker, grouped.speaker = Single(), Grouped()
watch.control({"One": one_room, "Grp": grouped, "Bare": watch.Room("Bare", None, None)}, "One", "play")
watch.control({"Grp": grouped}, "Grp", "play")
assert one_room.speaker.done == ["play"] and grouped.speaker.group.coordinator.done == ["play"] and grouped.speaker.done == []
for rooms_, name in (({"Bare": watch.Room("Bare", None, None)}, "Bare"), ({}, "Nowhere")):
    try:
        watch.control(rooms_, name, "play")
        raise AssertionError("allowed")
    except ValueError as e:
        assert "Sonos" in str(e)
# the watcher's still takes the style picked for the cover when the setting is "auto"
auto_room = watch.Room("Den", None, lambda url: jpeg(dark))
auto_room.display.auto = "blur"
assert dp.look(dict(dp.DEFAULTS, style="auto"))["style"] == "auto"      # the wire keeps "auto" only until the handler resolves it
# the song's link: a Spotify id is exact; otherwise Apple's catalogue by name, first loose match, misses kept
sid = "4uLU6hMCjMI75M1A2tKUQC"
assert watch.find_link("Never Gonna Give You Up", "Rick Astley", "spotify:track:" + sid) == "https://song.link/s/" + sid
asked = []
def apple(term):
    asked.append(term)
    return [{"trackName": "Hello (Live)", "artistName": "Someone Else", "trackId": 1},
            {"trackName": "Hello - Remastered", "artistName": "Lionel Richie feat. A Friend", "trackId": 42}]
assert watch.find_link("Hello (Remix)", "Lionel Richie", search=apple) == "https://song.link/i/42"
assert watch.find_link("Hello (Remix)", "Lionel Richie", search=apple) == "https://song.link/i/42" and len(asked) == 1     # cached
assert watch.find_link("Other", "Nobody", search=apple) is None and watch.find_link("Other", "Nobody", search=apple) is None and len(asked) == 2     # a miss is cached too
assert watch.find_link("Hello", "Lionel Richie", "spotify:episode:" + sid, search=lambda term: []) is None
# the QR code: only for song.link addresses
qr_url = lambda u: "http://127.0.0.1:%d/qr.svg?u=%s" % (srv.server_port, urllib.parse.quote(u, safe=""))
with urllib.request.urlopen(qr_url("https://song.link/s/" + sid)) as r:
    assert r.status == 200 and r.headers["Content-Type"] == "image/svg+xml" and "max-age=86400" in r.headers["Cache-Control"] and b"<svg" in r.read()
for bad in ("https://evil.example/s/x", "https://song.link/" + "a" * 200, ""):
    try:
        urllib.request.urlopen(qr_url(bad))
        raise AssertionError("allowed")
    except urllib.error.HTTPError as e:
        assert e.code == 400, bad
assert a.page_state()["link"] is None and dp.look(dp.DEFAULTS)["qr"] is True
print("round 2 ok")

# the Apple Home switch: turning it on rings the doorbell once, then it turns itself off
import homekit, re
rung = threading.Event()
hk = homekit.start(rung.set, state=os.path.join(tempfile.mkdtemp(), "hk.state"), port=0)
assert hk is not None
time.sleep(0.5)
info = homekit.pairing(hk)
assert info["paired"] is False and re.fullmatch(r"\d{3}-\d{2}-\d{3}", info["code"]) and re.fullmatch(r"X-HM://[0-9A-Z]{9}[0-9A-Z]{4}", info["uri"]), info
switch = hk.accessory.get_service("Switch").get_characteristic("On")
hk.loop.call_soon_threadsafe(switch.client_update_value, True)
assert rung.wait(2), "switch did not ring"
time.sleep(1.5)
assert switch.value is False, "switch stayed on"
print("homekit ok")

# wake-on-LAN: one refused address (macOS refuses 255.255.255.255) must not stop the others
import socket as _socket
class _Sock:
    sent = []
    def __init__(self, *a): pass
    def setsockopt(self, *a): pass
    def sendto(self, packet, to):
        if to[0] == "255.255.255.255":
            raise OSError(49, "Can't assign requested address")
        _Sock.sent.append(to[0])
    def close(self): pass
_real, _socket.socket = _socket.socket, _Sock
try:
    fw8 = watch.FrameWatcher("10.0.0.5", fetch=lambda url: b"", connect=FakeFrame)
    fw8.ours = lambda key="": "aa:bb:cc:dd:ee:ff"
    assert fw8.wake_on_lan() and _Sock.sent == ["10.0.0.255", "10.0.0.5"], _Sock.sent
finally:
    _socket.socket = _real
print("wake ok")

# Control4 frees a room's TV for covers only with music selected: the Apple TV selected (sports) is someone watching
c4w = control4.Control4(path=os.path.join(tempfile.mkdtemp(), "c4.json"))
c4w.rooms = {10: {"name": "Living Room", "POWER_STATE": 1, "CURRENT_SELECTED_DEVICE": "235"},
             64: {"name": "Kitchen", "POWER_STATE": 1, "CURRENT_SELECTED_DEVICE": "100002"},
             11: {"name": "Den", "POWER_STATE": 0, "CURRENT_SELECTED_DEVICE": 0}}
c4w.video = {235: True, 100002: False}
assert c4w.music_selected(10) is False and c4w.music_selected(64) is True and c4w.music_selected(11) is None
print("control4 watching ok")

# a TV left alone says why in the log, once per reason
import contextlib, io
fw9 = watch.FrameWatcher("10.0.0.9", fetch=lambda url: b"", connect=FakeFrame)
fw9.take, fw9.took = True, True
out = io.StringIO()
with contextlib.redirect_stdout(out):
    fw9.leave("it is on an input, and " + fw9.not_taking())
    fw9.leave("it is on an input, and " + fw9.not_taking())
assert out.getvalue().count("leaving it alone") == 1 and "until the music stops" in out.getvalue(), out.getvalue()
fw9.take = False
assert "not set to switch" in fw9.not_taking()
print("leaving alone ok")

# the family dashboard's news: Today boils cached answers down for the TVs (no network here)
from datetime import datetime as _dt, timedelta as _td
import today as _today
import display as _display
_ms = lambda d: _dt.timestamp(d) * 1000
_mon = _dt(2026, 12, 7, 17, 0)                       # a Monday at five
_tue = (_mon + _td(days=1)).date()
_par = "odd" if _tue.isocalendar()[1] % 2 == 1 else "even"
_day = lambda d, *events: {"date": str(d.date()), "isToday": False, "events": list(events)}
_ev = lambda title, at, all_day=False: {"title": title, "time": None, "allDay": all_day, "startMs": _ms(at)}
td = _today.Today("http://127.0.0.1:4000")
assert td.now(_mon) == {"line": [], "glance": {"events": [], "trash": None, "countdown": None, "note": None, "weather": None, "games": []}, "alerts": []}
td.data["trash"] = {"schedules": [{"label": "Trash", "weekday": 2, "parity": "every", "kind": "trash"},
                                  {"label": "recycling", "weekday": 2, "parity": _par, "kind": "recycling"},
                                  {"label": "Yard", "weekday": 2, "parity": "odd" if _par == "even" else "even", "kind": "yard"}]}
assert td.now(_mon)["line"] == ["Trash & recycling tonight"], td.now(_mon)["line"]        # the other parity's yard pickup is not due
assert td.now(_mon.replace(hour=15))["line"] == [] and td.now(_mon.replace(hour=15))["glance"]["trash"] == "Trash & recycling tomorrow"
assert td.now(_dt(2026, 12, 8, 8, 0))["line"] == ["Trash & recycling out this morning"]
assert td.now(_dt(2026, 12, 8, 11, 0))["line"] == [] and td.now(_dt(2026, 12, 4, 9, 0))["glance"]["trash"] == "Trash & recycling Tuesday"
td.data["calendar"] = {"connected": True, "days": [
    _day(_mon, _ev("Soccer practice", _mon.replace(hour=18)), _ev("Earlier", _mon.replace(hour=12)), _ev("Birthday", _mon, True), _ev("Late", _mon.replace(hour=22))),
    _day(_mon + _td(days=1), _ev("Dentist", _mon.replace(day=8, hour=9, minute=15)))]}
now = td.now(_mon)
assert now["line"][0] == "Soccer practice at 6 pm", now["line"]
assert [(e["day"], e["time"], e["title"]) for e in now["glance"]["events"]] == [
    ("Today", "6 pm", "Soccer practice"), ("Today", None, "Birthday"), ("Today", "10 pm", "Late"), ("Tomorrow", "9:15 am", "Dentist")]
assert td.now(_mon.replace(hour=15))["line"] == ["Soccer practice at 6 pm"] and td.now(_mon.replace(hour=14, minute=59))["line"] == []
assert td.now(_mon.replace(hour=14, minute=0))["line"] == [], "more than three hours ahead"
td.data["countdowns"] = {"countdowns": [{"label": "Christmas", "date": "2026-12-08"}, {"label": "Trip", "date": "2026-12-25"}, {"label": "Old", "date": "2026-12-01"}]}
assert td.now(_mon.replace(hour=14))["line"] == ["Christmas tomorrow"] and td.now(_mon.replace(hour=14))["glance"]["countdown"] == "Christmas tomorrow"
assert td.now(_dt(2026, 12, 8, 14))["line"][0] == "Christmas today" and td.now(_dt(2026, 12, 2, 14))["glance"]["countdown"] == "Christmas in 6 days"
td.data["weather"] = {"current": {"temperature": 28, "conditions": "Partly sunny", "icon": "partly"},
                      "days": [{"date": "2026-12-07", "label": "Mon", "high": 42, "low": 28, "conditions": "Chance Rain And Snow Showers", "icon": "rain", "precipChance": 60},
                               {"date": "2026-12-08", "label": "Tue", "high": 40, "low": 30, "conditions": "Snow", "icon": "snow", "precipChance": 70}],
                      "alerts": [{"id": "w1", "event": "Winter Storm Warning", "severity": "Severe", "headline": "Winter Storm Warning until noon", "expires": None},
                                 {"id": "w2", "event": "Wind Advisory", "severity": "Minor", "headline": "Breezy", "expires": None}]}
now = td.now(_mon.replace(hour=14))
assert now["line"] == ["Winter Storm Warning", "Christmas tomorrow"], now["line"]            # a severe alert first; capped at two
assert now["alerts"] == [{"id": "w1", "text": "Winter Storm Warning until noon"}], now["alerts"]
assert now["glance"]["weather"] == {"temp": 28, "conditions": "Partly sunny", "icon": "partly", "high": 42, "low": 28}
td.data["weather"]["alerts"] = []
td.data["countdowns"] = {"countdowns": []}
assert td.now(_mon.replace(hour=14))["line"] == ["Chance rain and snow showers today"], td.now(_mon.replace(hour=14))["line"]
td.data["trash"], td.data["calendar"] = {"schedules": []}, {"days": []}
assert td.now(_mon.replace(hour=19))["line"] == ["Snow tomorrow"], td.now(_mon.replace(hour=19))["line"]
td.data["weather"]["days"][0]["precipChance"] = 10
assert td.now(_mon.replace(hour=14))["line"] == []
td.data["notes"] = {"notes": [{"text": "!Dentist at 4 tomorrow", "author": None, "createdAt": 111}, {"text": "Milk", "author": "Sam", "createdAt": 99}]}
now = td.now(_mon.replace(hour=14))
assert now["line"] == ["Dentist at 4 tomorrow"] and now["glance"]["note"] == "Dentist at 4 tomorrow"
assert now["alerts"] == [{"id": "note-111", "text": "Dentist at 4 tomorrow"}], now["alerts"]
assert _today.Today("http://127.0.0.1:1").refresh() is None                          # nothing answering: no raise
info = {"dashboard": "", "line": True, "alerts": True, "progress": True, "rooms": True, "teams": []}
assert _display.VALID["info"](_display.DEFAULTS["info"]) and _display.VALID["info"]({**info, "dashboard": "http://127.0.0.1:4000"})
assert not _display.VALID["info"]({**info, "dashboard": "ftp://x"}) and not _display.VALID["info"]({**info, "dashboard": "http://x" + "a" * 200})
assert not _display.VALID["info"]({**info, "line": "yes"}) and _display.VALID["idle"]("glance")
assert _display.VALID["info"]({**info, "teams": ["football/nfl:9"]}) and not _display.VALID["info"]({**info, "teams": ["x:9"]})
assert not _display.VALID["info"]({**info, "teams": ["football/nfl:1234567"]}) and not _display.VALID["info"]({**info, "teams": ["hockey/nhl:9"] * 21})
_old = os.path.join(tempfile.mkdtemp(), "settings.json")                # an install from before "teams" existed
json.dump({"info": {k: v for k, v in info.items() if k != "teams"}, "overrides": {"Den": {"info": {k: v for k, v in info.items() if k != "teams"}}}}, open(_old, "w"))
assert _display.settings(_old)["info"] == info and _display.room_settings(_display.settings(_old), "Den")["info"] == info
assert "info" in _display.PAGE and _display.look(_display.settings("/nonexistent"))["info"] == info
fl = watch.Watcher(None); fl.look = {"caption": True, "line": ["Trash tonight"]}
assert fl.style()["line"] == ["Trash tonight"] and "line" not in watch.Watcher(None).style()
# sports: fake ESPN answers, no network
def _game(state, detail, us, them, start, home=True, winner=None):
    mine = {"homeAway": "home" if home else "away", "winner": winner, "team": {"id": "9", "shortDisplayName": "Packers"}}
    theirs = {"homeAway": "away" if home else "home", "team": {"id": "7", "shortDisplayName": "Saints"}}
    if us is not None:
        mine["score"], theirs["score"] = {"displayValue": us}, {"displayValue": them}
    utc = start.astimezone(__import__("datetime").timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    return {"team": {"nextEvent": [{"date": utc, "competitions": [{"status": {"type": {"state": state, "shortDetail": detail}},
                                                                    "competitors": [mine, theirs]}]}]}}
sc = _today.Today("", ["football/nfl:9"])
_put = lambda *a, **k: sc.scores.take("football/nfl:9", _game(*a, **k), at=_mon)
_put("in", "3rd 4:12", "21", "17", _mon - _td(hours=2))
assert sc.now(_mon)["line"] == ["Packers 21\u201317 Saints \u00b7 3rd 4:12"] and sc.now(_mon)["glance"]["games"] == sc.now(_mon)["line"]
sc.data["calendar"] = {"days": [{"date": "2026-12-07", "events": [_ev("Soccer practice", _mon + _td(hours=1))]}]}
assert sc.now(_mon)["line"][1] == "Soccer practice at 6 pm"                                  # the game comes ahead of an event
# a live score that went quiet is dropped:
assert sc.now(_mon + _td(minutes=11))["glance"]["games"] == []
sc.data = {}
_put("post", "Final", "33", "20", _mon - _td(hours=5), home=False, winner=True)
assert sc.now(_mon)["line"] == ["Packers won 33\u201320 at Saints"] and sc.now(_mon)["glance"]["games"] == sc.now(_mon)["line"]
_put("post", "Final", "17", "24", _mon - _td(hours=3), home=True, winner=False)
assert sc.now(_mon)["glance"]["games"] == ["Packers lost 17\u201324 vs Saints"] and sc.now(_mon)["line"] == ["Packers lost 17\u201324 vs Saints"]
_put("post", "Final", "20", "20", _mon - _td(hours=3), home=True)
assert sc.now(_mon)["line"] == ["Packers tied 20\u201320 vs Saints"]
assert sc.now(_mon + _td(hours=4))["line"] == [] and sc.now(_mon + _td(hours=4))["glance"]["games"] != []   # 7 h on: glance only
_put("post", "Final", "33", "20", _mon - _td(hours=13), winner=True)
assert sc.now(_mon)["glance"]["games"] == [] and sc.now(_mon)["line"] == []                # 13 h ago: gone
_put("pre", "12/7 - 8:00 PM EST", None, None, _dt(2026, 12, 7, 20, 0), home=True)
assert sc.now(_mon)["glance"]["games"] == ["Packers vs Saints 8 pm"] and sc.now(_mon)["line"] == []
assert sc.now(_mon.replace(hour=18, minute=0))["line"] == ["Packers vs Saints 8 pm"] and sc.now(_mon.replace(hour=18, minute=1))["line"] == ["Packers vs Saints 8 pm"]
assert sc.now(_mon.replace(hour=20, minute=1))["line"] == []
_put("pre", "12/7 - 12:00 PM", None, None, _dt(2026, 12, 7, 18, 30), home=False)
assert sc.now(_mon)["glance"]["games"] == ["Packers at Saints 6:30 pm"]
_put("pre", "12/8 - 12:00 PM", None, None, _dt(2026, 12, 8, 12, 0), home=False)
assert sc.now(_mon)["glance"]["games"] == []                                                # tomorrow's is not today's
_put("pre", "12/7", None, None, _dt(2026, 12, 7, 12, 0), home=False)
assert sc.now(_mon.replace(hour=9))["glance"]["games"] == ["Packers at Saints noon"]
sc.scores.take("football/nfl:9", {"junk": 1}); assert len(sc.scores.games) == 1             # odd data is ignored
_today.fetch = lambda url: 1 / 0
assert _today.Today("", ["football/nfl:1"]).refresh() is None                               # ESPN failing: no raise
print("today ok")
