"""Serves the animated now-playing page (display/index.html), its settings page, and tells pages what to show.

One Display per room. A TV opens /?room=<Sonos room name>; its page polls /state?room=... .
Everything adjustable lives in settings.json (see LOOK and DEFAULTS) and is edited at /settings.
A room uses the top-level settings unless "overrides" has its own value for that room.
The file is re-read as it is needed, so changes apply without a restart.

Preview without Sonos: python display.py cover1.jpg cover2.jpg ...   (cycles through the files)
"""
import hashlib
import hmac
import io
import json
import os
import random
import re
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import segno

import homekit

from treat import pick_style

HERE = os.path.dirname(os.path.abspath(__file__))
TRANSITIONS = ["develop", "inmat", "ink", "sleeve", "fade"]
# "print": a muted cover on a mat. The rest are drawn from the cover, in its full colour: "blur" (blown up and
# blurred, as CarPlay does), "aurora" (its colours as moving light), "pop" (screen-printed rows), "kaleido",
# and "snow" (a dark blur with snow falling behind the cover). In settings, "auto" picks one for each cover.
STYLES = ["print", "blur", "aurora", "pop", "kaleido", "snow"]
LEAD = 2.5          # seconds between a cover arriving and its transition starting, so rooms can change together
RECENT = 3 * 3600   # how far back the wall of covers goes
FIELDS = ["title", "artist", "album"]
CAPTION = FIELDS + ["source", "liked"]     # the last two come from Spotify: the playlist, and a heart on liked songs
LYRICS = ["off", "backdrop", "margin", "line", "typewriter"]
CLOCKS = ["classic", "modern", "analog", "words"]
WAVES = ["off", "ripples", "grooves", "emboss", "rays", "strings"]
PORT = int(os.environ.get("PORT", "8765"))
SETTINGS = os.path.join(HERE, "settings.json")

LOOK = {                    # every one of these can be overridden per room
    "transition": "rotate", # "rotate" (each in turn), "shuffle", or one of TRANSITIONS
    "seconds": 7,           # length of a cover transition
    "caption": True,        # text under the cover
    "align": "center",      # "left" or "center"
    "fields": FIELDS,       # what the caption shows: any of CAPTION
    "upnext": "off",        # the next song, from Spotify: "off", "end" (the last 20 seconds) or "always"
    "station": "logo",      # on radio, the station in a corner: "off", "name", or "logo" (its logo and name)
    "size": "medium",       # caption: "small", "medium", "large"
    "mute": 0.5,            # 0 = the cover as it is, 1 = a very faded print
    "style": "print",       # what is behind the cover: one of STYLES, or "auto" (picked from each cover)
    "mat": "paper",         # "paper", "white", "charcoal", or "cover" (tinted by the cover)
    "cover": 0.62,          # cover edge as a share of screen height
    "inches": 75,           # the TV's size, corner to corner: set per room
    "same_size": False,     # True: everything is as big in real inches on this TV as on a 75-inch one
    "take": False,          # True: music switches this room's Samsung Frame to its art even while it shows an input (once per run of music)
    "wake": False,          # True: music wakes this room's Samsung Frame when it is asleep (never when it is being watched)
    "grain": True,
    "brightness": 1,
    "night": {"on": False, "from": "21:00", "to": "07:00", "brightness": 0.3},
    "qr": True,             # a small QR code in a corner while music plays: it opens the song on a phone
    "shift": False,         # move the picture a few pixels now and then (burn-in)
    "grace": 60,            # seconds of silence before a screen is given back
    "idle": "black",        # with no music: "black", "last" (keep the cover up), "clock" or "glance" (the clock and the day's news)
    "clock": "classic",     # the clock's face: one of CLOCKS
    "quiet": {"on": False, "from": "22:00", "to": "07:00"},   # never show anything in these hours
    "lyrics": "off",        # how the song's words are shown: one of LYRICS
    "waves": "off",         # sound waves coming off the cover while music plays: one of WAVES
    "wave_level": 0.6,      # how strong they are, 0.1 - 1
    "wave_color": "edges",  # "edges": each wave takes the colours along the cover's sides; "ink": one colour
    "wall": 2,              # minutes after the music stops to show a wall of the covers played; 0 = off
    "info": {"dashboard": "", "line": True, "alerts": True, "progress": True, "rooms": True, "teams": []},
                            # the family dashboard's address ("" = none), the ESPN teams followed ("football/nfl:9"), and what the TV shows from them and about the song
}
DEFAULTS = {
    **LOOK,
    "rooms": {},            # Sonos room name -> its art TV: "192.168.1.50" (TCL with BetterFrame),
                            # "samsung:192.168.1.60" (Samsung Frame), or None
    "overrides": {},        # Sonos room name -> {some LOOK settings}
    "hears": {},            # room name -> other rooms whose music it shows when it has none of its own:
                            # {"Living Room": ["Kitchen"]} puts the kitchen's music on the living room TV
    "ignore": [],           # sources that never take a screen: "linein", "radio"
    "pin": "",              # digits; when set, changing settings needs it
    "weather": {"on": False, "place": "", "unit": "F"},   # shown with the clock, and in a corner of a kept cover
    "spotify": {"client_id": ""},   # of your app at developer.spotify.com; see spotify.py
    "by_ear": ["Turntable"],        # Control4 sources with no song of their own, named by listening: see recognise.py
    "door": {"stream": "", "rooms": [], "seconds": 30},   # the doorbell camera: a page the TV loads (go2rtc's player),
                                                          # the rooms whose TV shows it, and how long it stays
}
REFERENCE = 75      # inches: the TV size the look settings are judged on when "same_size" is on
PAGE = ["caption", "align", "fields", "size", "style", "mute", "mat", "cover", "grain", "shift", "qr", "idle", "lyrics", "clock", "waves", "wave_level", "wave_color", "wall", "upnext", "station", "info"]   # what a TV page needs

number = lambda v, lo, hi: type(v) in (int, float) and lo <= v <= hi
clock = lambda v: isinstance(v, str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v)
window = lambda v, more=(): (isinstance(v, dict) and set(v) == {"on", "from", "to", *more}
                             and isinstance(v["on"], bool) and clock(v["from"]) and clock(v["to"]))
subset = lambda v, allowed: isinstance(v, list) and all(x in allowed for x in v)
VALID = {
    "transition": lambda v: v in TRANSITIONS + ["rotate", "shuffle"],
    "seconds": lambda v: number(v, 1, 30),
    "caption": lambda v: isinstance(v, bool),
    "align": lambda v: v in ("left", "center"),
    "fields": lambda v: subset(v, CAPTION),
    "upnext": lambda v: v in ("off", "end", "always"),
    "station": lambda v: v in ("off", "name", "logo"),
    "size": lambda v: v in ("small", "medium", "large"),
    "mute": lambda v: number(v, 0, 1),
    "style": lambda v: v in STYLES + ["auto"],
    "mat": lambda v: v in ("paper", "white", "charcoal", "cover"),
    "cover": lambda v: number(v, 0.3, 0.8),
    "inches": lambda v: number(v, 20, 150),
    "same_size": lambda v: isinstance(v, bool),
    "wake": lambda v: isinstance(v, bool),
    "take": lambda v: isinstance(v, bool),
    "grain": lambda v: isinstance(v, bool),
    "brightness": lambda v: number(v, 0.05, 1),
    "night": lambda v: window(v, ("brightness",)) and number(v["brightness"], 0.05, 1),
    "shift": lambda v: isinstance(v, bool),
    "qr": lambda v: isinstance(v, bool),
    "grace": lambda v: number(v, 0, 3600),
    "idle": lambda v: v in ("black", "last", "clock", "glance"),
    "clock": lambda v: v in CLOCKS,
    "weather": lambda v: (isinstance(v, dict) and set(v) == {"on", "place", "unit"} and isinstance(v["on"], bool)
                          and isinstance(v["place"], str) and len(v["place"]) <= 80 and v["unit"] in ("F", "C")),
    "quiet": window,
    "lyrics": lambda v: v in LYRICS,
    "waves": lambda v: v in WAVES,
    "wave_level": lambda v: number(v, 0.1, 1),
    "wave_color": lambda v: v in ("edges", "ink"),
    "wall": lambda v: number(v, 0, 30),
    "info": lambda v: (isinstance(v, dict) and set(v) == {"dashboard", "line", "alerts", "progress", "rooms", "teams"}
                       and isinstance(v["dashboard"], str) and len(v["dashboard"]) <= 200 and re.fullmatch(r"(https?://\S+)?", v["dashboard"])
                       and all(isinstance(v[k], bool) for k in ("line", "alerts", "progress", "rooms"))
                       and isinstance(v["teams"], list) and len(v["teams"]) <= 20
                       and all(isinstance(t, str) and re.fullmatch(r"(football|basketball|baseball|hockey|soccer)/[a-z0-9-]{2,40}:\d{1,6}", t) for t in v["teams"])),
    "rooms": lambda v: isinstance(v, dict) and all(
        isinstance(name, str) and 0 < len(name) <= 64
        and (tv is None or isinstance(tv, str) and re.fullmatch(r"(samsung:)?[A-Za-z0-9.-]{1,253}(:\d{1,5})?", tv))
        for name, tv in v.items()),
    "overrides": lambda v: isinstance(v, dict) and all(
        isinstance(name, str) and isinstance(o, dict) and all(k in LOOK and VALID[k](x) for k, x in o.items())
        for name, o in v.items()),
    "ignore": lambda v: subset(v, ("linein", "radio")),
    "by_ear": lambda v: isinstance(v, list) and all(isinstance(x, str) and 0 < len(x) <= 64 for x in v),
    "hears": lambda v: isinstance(v, dict) and all(
        isinstance(name, str) and isinstance(others, list) and all(isinstance(o, str) and 0 < len(o) <= 64 for o in others)
        for name, others in v.items()),
    "spotify": lambda v: (isinstance(v, dict) and set(v) == {"client_id"} and isinstance(v["client_id"], str)
                          and re.fullmatch(r"[0-9A-Za-z]{0,64}", v["client_id"])),
    "door": lambda v: (isinstance(v, dict) and set(v) == {"stream", "rooms", "seconds"} and isinstance(v["stream"], str)
                       and len(v["stream"]) <= 500 and re.fullmatch(r"(https?://\S+)?", v["stream"])
                       and isinstance(v["rooms"], list) and all(isinstance(x, str) and 0 < len(x) <= 64 for x in v["rooms"])
                       and number(v["seconds"], 5, 300)),
    "pin": lambda v: isinstance(v, str) and re.fullmatch(r"\d{0,12}", v),
}


def settings(path=SETTINGS):
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    data = {**DEFAULTS, **(data if isinstance(data, dict) else {})}
    fill = lambda v: {**DEFAULTS["info"], **v} if isinstance(v, dict) else v      # an info saved before "teams" existed
    data["info"] = fill(data["info"])
    if isinstance(data.get("overrides"), dict):
        data["overrides"] = {r: {**o, "info": fill(o["info"])} if isinstance(o, dict) and "info" in o else o for r, o in data["overrides"].items()}
    return data


def save(changes, path=SETTINGS):
    """Merge changes (from the settings page) into the file. ValueError if any of it is not a valid setting."""
    if not isinstance(changes, dict) or not all(k in VALID and VALID[k](v) for k, v in changes.items()):
        raise ValueError("not a valid setting")
    with open(path + ".tmp", "w") as f:
        json.dump({**settings(path), **changes}, f, indent=2)
    os.replace(path + ".tmp", path)


def room_settings(conf, room):
    return {**conf, **conf["overrides"].get(room, {})}


def within(hours, now=None):
    """Is the clock inside an {"on", "from", "to"} window? Windows may run past midnight."""
    t, a, b = time.strftime("%H:%M", time.localtime(now)), hours["from"], hours["to"]
    return hours["on"] and (a <= t < b if a < b else t >= a or t < b)


def look(conf, now=None):
    """What a TV page needs out of a room's settings, night dimming applied.
    scale: how much bigger or smaller than usual to draw, so that sizes match in real inches across TVs."""
    night = conf["night"]
    return dict({k: conf[k] for k in PAGE}, brightness=night["brightness"] if within(night, now) else conf["brightness"],
                scale=round(REFERENCE / conf["inches"], 3) if conf["same_size"] else 1, night=bool(within(night, now)))


_starts = {}        # cover URL -> when its transition starts (time.time()); shared, so rooms change together


def start_for(url):
    """When a transition to this cover should start: the same moment in every room that gets it within seconds."""
    now = time.time()
    for u in [u for u, t in _starts.items() if now - t > 60]:
        del _starts[u]
    if url not in _starts or not now - _starts[url] < 8:
        _starts[url] = now + LEAD
    return _starts[url]


def advertise(port):
    """Announce this watcher on the network (zeroconf) so the TV app can find it if this computer's address changes.
    Never fatal: a failure prints one line."""
    global _zeroconf
    try:
        from zeroconf import ServiceInfo, Zeroconf
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.connect(("192.168.1.1", 9))       # no packet is sent: this only finds our address on the network
        except OSError:
            probe.connect(("8.8.8.8", 9))
        me = probe.getsockname()[0]
        probe.close()
        host = socket.gethostname().split(".")[0] or "mac"
        info = ServiceInfo("_jamframe._tcp.local.", "JamFrame on %s._jamframe._tcp.local." % host, port=port,
                           addresses=[socket.inet_aton(me)], server=host + ".local.")
        _zeroconf = Zeroconf()
        _zeroconf.register_service(info)
        print("advertising as JamFrame on %s (%s:%d)" % (host, me, port), flush=True)
    except Exception as e:
        print("could not advertise on the network:", e, flush=True)


_zeroconf = None


class Display:
    def __init__(self, fetch, settings=SETTINGS, room=None):
        self.fetch = fetch          # cover URL -> image bytes
        self.settings = settings
        self.room = room
        self.url = None             # cover URL currently shown
        self.info = None            # its caption: {"title", "artist", "album"}
        self.covers = {}            # name -> bytes; only what the page may still ask for, newest last
        self.state = {"art": None}
        self.turn = 0
        self.last = None
        self.plays, self.demo = 0, None   # "play it now" from the settings page
        self.lyrics = None          # [[seconds, line], ...] of the song playing, when wanted and found
        self.position = None        # (seconds into the song, time.time() it was read), while playing
        self.tv_seen = 0            # when the JamFrame TV app last asked for this room
        self.tempo = None           # beats a minute of the song playing, when wanted and found
        self.duration = None        # its length in seconds
        self.tv_up = False          # whether the TV app says its screen is up
        self.auto = None            # the style picked for the current cover, for settings' "auto"
        self.history = []           # [(cover name, when it was shown)], newest first: what the wall shows
        self.ended = None           # when the music stopped, after a cover
        self.link = None            # song.link page of the song playing, when wanted and found
        self.extra = {}             # next, liked, source (from Spotify, when it is playing this song); station (on radio)

    def pick(self):
        s = room_settings(settings(self.settings), self.room)
        t = s["transition"]
        if t == "shuffle":
            t = random.choice([x for x in TRANSITIONS if x != self.last])
        elif t not in TRANSITIONS:      # "rotate", or a typo
            t = TRANSITIONS[self.turn % len(TRANSITIONS)]
            self.turn += 1
        self.last = t
        seconds = s["seconds"]
        return {"transition": t, "seconds": seconds if isinstance(seconds, (int, float)) and seconds > 0 else 7}

    def play(self, transition=None):
        """Have the page run a transition now, from the previous cover to the current one."""
        self.demo = dict(self.pick(), **({"transition": transition} if transition in TRANSITIONS else {}))
        self.plays += 1

    def update(self, url, info=None):
        """url: cover of the music playing now, or None. info: its title, artist and album."""
        if (url, info) == (self.url, self.info):
            return
        if not url:
            if self.url:
                self.ended = time.time()
            self.state = {"art": None}
        else:
            if url != self.url:     # a new song on the same album keeps the cover: no transition
                name = hashlib.sha1(url.encode()).hexdigest()[:10]
                self.covers.pop(name, None)
                self.covers[name] = self.fetch(url)
                try:
                    self.auto = pick_style(self.covers[name])
                except Exception:       # not an image we can read: the plain style
                    self.auto = "print"
                now = time.time()
                self.history = [(n, t) for n, t in [(name, now)] + self.history if n != name or t == now]
                self.history = [(n, t) for n, t in self.history if now - t < RECENT][:12]
                keep = {n for n, _ in self.history} | set(list(self.covers)[-3:])
                for old in [n for n in self.covers if n not in keep]:
                    del self.covers[old]
                self.ended = None
                self.state = dict(self.pick(), art="cover/" + name, at=start_for(url))
            self.state = {**self.state, "title": "", "artist": "", "album": "", **(info or {})}
        self.url, self.info = url, info

    def wall(self):
        """Paths of the covers to show as a wall, newest first, while the wall is on; else None."""
        minutes = room_settings(settings(self.settings), self.room)["wall"]
        if self.url or self.ended is None or not minutes or time.time() - self.ended >= minutes * 60:
            return None
        names = [n for n, t in self.history if n in self.covers and time.time() - t < RECENT]
        return ["cover/" + n for n in names[:12]] if len(names) >= 2 else None

    def page_state(self):
        names = list(self.covers)
        at = self.position and self.position[0] + time.time() - self.position[1]
        wall = self.wall()
        return {"at": None, **self.state, "now": time.time(), "show": bool(self.state.get("art") or wall), "wall": wall, "play": self.plays, "demo": self.demo,
                "from": "cover/" + names[-2] if len(names) > 1 else None,
                "lyrics": self.lyrics if self.url else None, "position": at if self.url else None,
                "bpm": self.tempo if self.url else None, "duration": self.duration if self.url else None,
                "link": self.link if self.url else None,
                **{k: self.extra.get(k) if self.url else None for k in ("next", "liked", "source", "station")}}


def serve(displays, port=PORT, speakers=(), path=SETTINGS, status=None, weather=None, today=None, spotify=None, control4=None, remote=None):
    """displays: room name -> Display. With no ?room= the first room answers.
    speakers: names of the Sonos rooms found, offered on the settings page.
    status: () -> what each room is doing, for the settings page.
    weather: () -> the weather now, or None; see watch.find_weather.
    today: () -> the family dashboard's news (today.Today.now), or None.
    spotify: a spotify.Spotify, for signing in and the controls on the settings page.
    control4: a control4.Control4, for signing in from the settings page.
    remote: (room, action) -> None, for the phone's buttons; action is "play", "pause", "next" or "previous".
    It raises ValueError("...") when the room cannot be controlled."""

    def page(name):
        with open(os.path.join(HERE, "display", name), "rb") as f:
            return f.read(), "text/html; charset=utf-8"

    as_json = lambda obj: (json.dumps(obj).encode(), "application/json")
    bell = threading.Condition()
    ring = {"n": 0, "at": 0.0}      # how many times the doorbell has rung, and when last; guarded by bell

    def doorbell():
        with bell:
            ring["n"] += 1
            ring["at"] = time.time()
            bell.notify_all()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            url = urlparse(self.path)
            room = parse_qs(url.query).get("room", [None])[0]
            name = url.path[7:] if url.path.startswith("/cover/") else None
            cover = next((d.covers[name] for d in list(displays.values()) if name in d.covers), None)
            conf = settings(path)
            client, back = conf["spotify"]["client_id"], "http://127.0.0.1:%d/spotify/callback" % self.server.server_port
            if spotify and url.path in ("/spotify/login", "/spotify/callback"):
                try:
                    if url.path == "/spotify/login":
                        if not client:
                            raise ValueError("no Client ID saved yet")
                        to = spotify.login_url(client, back)
                    else:
                        query = parse_qs(url.query)
                        spotify.finish(client, back, query.get("code", [""])[0], query.get("state", [""])[0])
                        to = "/settings"
                except ValueError as e:
                    return self.send_error(400, str(e))
                self.send_response(302)
                self.send_header("Location", to)
                self.end_headers()
                return
            if url.path == "/":
                body, kind = page("index.html")
            elif url.path == "/settings":
                body, kind = page("settings.html")
            elif url.path == "/door.html":       # plays the doorbell camera in the TV's doorbell window
                body, kind = page("door.html")
            elif url.path == "/qr.svg":      # a phone scans it off the TV; only song.link addresses, so this is no open generator
                target = parse_qs(url.query).get("u", [""])[0]
                if not target.startswith("https://song.link/") or len(target) > 200:
                    return self.send_error(400, "not a song.link address")
                # colours from the page (the cover's own, dark on light); anything else falls back to black on white
                colour = lambda k, plain: "#" + (lambda v: v if re.fullmatch(r"[0-9a-f]{6}", v) else plain)(parse_qs(url.query).get(k, [""])[0])
                out = io.BytesIO()
                segno.make(target, error="m").save(out, kind="svg", border=2, scale=4, dark=colour("d", "111111"),
                                                   light=colour("l", "ffffff"), xmldecl=False)
                body, kind = out.getvalue(), "image/svg+xml"
            elif url.path == "/homekit":      # the Apple Home switch (homekit.py): paired, or the code to pair with
                body, kind = as_json(homekit.pairing(getattr(self.server, "homekit", None)))
            elif url.path == "/homekit.svg":  # that code as a QR code, for the Home app's camera
                info = homekit.pairing(getattr(self.server, "homekit", None))
                if not info.get("uri"):
                    return self.send_error(404)
                out = io.BytesIO()
                segno.make(info["uri"], error="m").save(out, kind="svg", border=2, scale=5, xmldecl=False)
                body, kind = out.getvalue(), "image/svg+xml"
            elif url.path == "/apple-touch-icon.png":     # the icon iOS puts on the home screen
                with open(os.path.join(HERE, "display", "apple-touch-icon.png"), "rb") as f:
                    body, kind = f.read(), "image/png"
            elif url.path == "/settings.json":      # never hands out the PIN itself
                body, kind = as_json({**{k: v for k, v in conf.items() if k != "pin"}, "pin_set": bool(conf["pin"]),
                                      "transitions": TRANSITIONS, "speakers": sorted(speakers)})
            elif url.path == "/status":
                body, kind = as_json(status() if status else {})
            elif url.path == "/state":
                room = room or next(iter(list(displays)), None)
                d = displays.get(room)
                query = parse_qs(url.query)
                if d and query.get("screen") == ["tv"]:
                    d.tv_seen = time.time()
                    if "up" in query:
                        d.tv_up = query["up"] == ["1"]
                seen = look(room_settings(conf, room))
                if seen["style"] == "auto":     # the page only ever gets a real style
                    seen["style"] = d.auto if d and d.url and d.auto else "print"
                rooms = status() if status and d and d.url else {}
                key = lambda o: o and (o.get("title"), o.get("artist"))
                mine = key(rooms.get(room, {}).get("playing"))
                also = [n for n, o in rooms.items() if n != room and mine and key(o["playing"]) == mine]
                body, kind = as_json({**(d.page_state() if d else {"art": None, "show": False, "wall": None}), "look": seen,
                                      "weather": weather() if weather else None, "today": today() if today else None, "also": also})
            elif url.path == "/spotify/status":
                body, kind = as_json(dict(spotify.status() if spotify else {"connected": False}, configured=bool(client), redirect=back))
            elif url.path == "/control4/status":
                body, kind = as_json(control4.status() if control4 else {"connected": False})
            elif url.path == "/door":
                # long poll: the TV says the last ring it knows of and is answered when there is a newer one
                after = parse_qs(url.query).get("after", ["-1"])[0]
                with bell:
                    if re.fullmatch(r"\d{1,9}", after):
                        bell.wait_for(lambda: ring["n"] > int(after), 25)
                    n, at = ring["n"], ring["at"]
                door = settings(path)["door"]      # fresh: the wait may have been long
                heard = re.fullmatch(r"\d{1,9}", after) and n > int(after) and room in door["rooms"] and time.time() - at < 20
                body, kind = as_json({"n": n, "ring": bool(heard), "stream": door["stream"], "seconds": door["seconds"]})
            elif url.path == "/weather":
                body, kind = as_json(weather() if weather else None)
            elif cover:
                body, kind = cover, "image/jpeg"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "max-age=86400" if url.path == "/qr.svg" else "no-store" if kind != "image/jpeg" else "max-age=3600")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            # JSON only: a web page elsewhere cannot send that here without a preflight we never answer
            if self.path not in ("/settings.json", "/play", "/spotify", "/control4", "/remote", "/door") or self.headers.get("Content-Type") != "application/json":
                return self.send_error(404)
            pin = settings(path)["pin"]
            if pin and not hmac.compare_digest(pin.encode(), (self.headers.get("X-Pin") or "").encode()):
                return self.send_error(403)
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                if self.path == "/play":
                    displays[body["room"]].play(body.get("transition"))
                elif self.path == "/door":
                    if body["action"] != "ring":
                        raise ValueError("not an action")
                    doorbell()
                elif self.path == "/remote":
                    if not remote or body["action"] not in ("play", "pause", "next", "previous"):
                        raise ValueError("not an action")
                    remote(body["room"], body["action"])
                elif self.path == "/control4":
                    if not control4:
                        raise ValueError("no Control4 link")
                    if body["action"] == "disconnect":
                        control4.disconnect()
                    else:
                        address = str(body["address"])
                        if not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", address):
                            raise ValueError("not an address")
                        control4.sign_in(str(body["username"]), str(body["password"]), address)
                elif self.path == "/spotify":
                    if not spotify:
                        raise ValueError("no Spotify link")
                    if body["action"] == "disconnect":
                        spotify.disconnect()
                    elif not spotify.control(settings(path)["spotify"]["client_id"], body["action"]):
                        return self.send_error(502, spotify.error or "Spotify did not take it")
                else:
                    save(body, path)
            except (ValueError, KeyError, TypeError) as e:
                return self.send_error(400, str(e))
            self.send_response(204)
            self.end_headers()

    server = ThreadingHTTPServer(("", port), Handler)
    server.ring = doorbell      # for the Apple Home switch: watch.py starts it and sets server.homekit
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    files = sys.argv[1:] or sys.exit(__doc__)
    display = Display(lambda path: open(path, "rb").read())
    serve({"demo": display})
    print("open http://localhost:%d" % PORT, flush=True)
    every = float(os.environ.get("EVERY", "12"))
    while True:
        for f in files:
            display.update(f)
            time.sleep(every)
