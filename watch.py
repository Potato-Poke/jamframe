"""Show the album cover of whatever a Sonos room is playing in the TV's art mode.

Music starts -> the muted cover goes up in BetterFrame's art mode.
Music stops  -> the TV goes back to the picture (or the off state) it had before.

Rooms come from settings.json: Sonos room name -> address of that room's TV, or null for no TV yet.
    "rooms": {"Playroom": "192.168.1.50", "Game Room": null}
Each room is followed on its own; rooms grouped in Sonos show the same cover. Every room's animated
page (see display.py) is served at http://<this-computer>:8765/?room=<room name>.
Rooms and everything else adjustable are edited at http://<this-computer>:8765/settings, live.

Usage: python watch.py
"""
import functools
import hashlib
import html
import re
import json
import os
import signal
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from display import Display, look, room_settings, within
import tempo
from tempo import find_tempo
from treat import treat_bytes

POLL = 3        # jamframe: polling, not UPnP event subscriptions; switch if 3 s lag ever matters
PREFIX = "nowplaying-"
TV_AUDIO = "x-sonos-htastream:"   # the soundbar playing the TV's own sound
# jamframe: prefixes as I know them, not yet tried against a real line-in or station
SOURCES = {"linein": ("x-rincon-stream:",), "radio": ("x-sonosapi-stream:", "x-rincon-mp3radio:")}


GRACE = 60


class Tv:
    """The slice of BetterFrame's REST API that we use."""

    def __init__(self, address):
        self.base = "http://" + (address if ":" in address else address + ":8080")

    def call(self, method, path, body=None):
        if isinstance(body, dict):
            body = json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=body, method=method)
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read() or b"null")


class Watcher:
    def __init__(self, tv, fetch=None):
        self.tv = tv
        self.fetch = fetch or download
        self.before = None   # the TV's state when we took over; None = not showing anything
        self.shown = None    # picture name we put on the TV
        self.art = None      # cover URL behind self.shown
        self.quiet_since = None
        self.grace = GRACE   # seconds of silence before the TV is restored
        self.look = None     # how the still is made: display.look() of the TV's room
        self.made = None     # what the still on the TV was made with: see style()
        self.info = None     # the song's title, artist and album, for the still's caption

    def cleanup(self, keep=None):
        """Delete covers we uploaded, including ones a crashed run left behind."""
        for p in self.tv.call("GET", "/api/pictures"):
            if p["name"].startswith(PREFIX) and p["name"] != keep:
                self.tv.call("DELETE", "/api/pictures/" + urllib.parse.quote(p["name"]))

    def step(self, art, now=None, info=None):
        """art: cover URL of the music playing right now, or None. info: its title, artist and album."""
        now = time.time() if now is None else now
        self.info = info if art else None
        if art:
            self.quiet_since = None
            if art != self.art or self.style() != self.made:      # a new cover, or the same one restyled
                self.show(art)
        elif self.before:
            self.quiet_since = self.quiet_since or now
            if now - self.quiet_since >= self.grace:
                self.restore()

    def prepare(self, ahead):
        """The next song is known: a Frame makes its still in advance. Nothing to do here."""

    def style(self, look=None, info=None):
        """Everything the still depends on: when any of it changes, the still is made again.
        look, info: instead of the current ones, for a still made ahead of time."""
        look, info, made = look or self.look or {}, info or self.info, {}
        for k in ("style", "mute", "mat", "cover", "grain", "scale", "caption", "align", "fields", "size"):
            made[k] = look.get(k)
        if look.get("line"):                         # today's news from the dashboard, under the caption
            made["line"] = look["line"]
        if look.get("caption") and info:             # a captioned still is the song's, not just the album's
            made["words"] = {k: info.get(k, "") for k in ("title", "artist", "album") if k in (look.get("fields") or [])}
        if look.get("qr") and info and info.get("title"):     # only what is already known: see link()
            made["link"] = _links.get((info["title"], info.get("artist", "")))
        return made

    def link(self, info=None, look=None):
        """Look up the song's song.link address (a network call, cached) so that style() has it. Called before a
        still is made, so a still is not made once without its QR code and again with it."""
        info, look = info or self.info, look or self.look or {}
        if look.get("qr") and info and info.get("title"):
            find_link(info["title"], info.get("artist", ""))

    def still(self, art, made, data=None):
        look = {k: v for k, v in made.items() if v is not None and k not in ("words", "link")}
        return treat_bytes(data or self.fetch(art), look, made.get("words"), made.get("link"))

    def show(self, art):
        state = self.tv.call("GET", "/api/state")
        if self.before and state["mode"] != "art":
            self.release()            # someone switched to TV mid-album: let go
        if state["mode"] == "tv":
            return                    # never take the screen from someone watching TV
        if not self.before:
            self.before = {
                "mode": state["mode"],
                "picture": state.get("selected_picture"),
                "rotate": self.tv.call("GET", "/api/settings").get("rotate", True),
            }
            # or the slideshow would rotate away from the cover, and shuffle it in later
            self.tv.call("POST", "/api/settings", {"rotate": False})
        made = self.style()
        name = PREFIX + hashlib.sha1((art + json.dumps(made, sort_keys=True)).encode()).hexdigest()[:10] + ".jpg"
        self.tv.call("PUT", "/api/pictures/" + name, self.still(art, made))
        self.made = made
        self.tv.call("POST", "/api/art?picture=" + name)
        self.shown, self.art = name, art
        self.cleanup(keep=name)
        print("showing", art, flush=True)

    def restore(self):
        """Music is over: put the TV back the way it was."""
        before, shown = self.before, self.shown
        state = self.tv.call("GET", "/api/state")
        if state["mode"] == "art" and state.get("picture") == shown:
            if before["picture"]:
                self.tv.call("POST", "/api/picture?name=" + urllib.parse.quote(before["picture"]))
            if before["mode"] == "off":
                self.tv.call("POST", "/api/off")
        self.release()
        print("restored", flush=True)

    def release(self):
        if self.before:
            self.tv.call("POST", "/api/settings", {"rotate": self.before["rotate"]})
        self.before = self.shown = self.art = self.quiet_since = None
        self.cleanup()


def download(url):
    """Cover bytes. requests (installed with soco) brings its own root certificates; this Python's urllib has none."""
    import requests
    r = requests.get(url, timeout=10)
    r.raise_for_status()
    return r.content


FRAMES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "frame.json")


class NotReady(OSError):
    """The Frame took the connection but its art app never answered: it is showing an input (an Apple TV), not its art."""


def frame_art():
    """samsungtvws's SamsungTVArt, opened the way a 2019 Frame needs: it may say "clientConnect" (another app on its
    art channel) before "ready", or pass on an art-mode event before the connect answer; the library takes either
    for a refusal."""
    from samsungtvws.art import SamsungTVArt
    from samsungtvws.connection import SamsungTVWSConnection
    from samsungtvws.event import MS_CHANNEL_READY_EVENT
    from samsungtvws import connection
    # A Frame tells every new client about art-mode events (d2d_service_message: "art_mode_changed",
    # "image_selected") and may do so before the connect answer, which the library takes for a refusal.
    if "d2d_service_message" not in connection.IGNORE_EVENTS_AT_STARTUP:
        connection.IGNORE_EVENTS_AT_STARTUP = tuple(connection.IGNORE_EVENTS_AT_STARTUP) + ("d2d_service_message",)

    class Art(SamsungTVArt):
        deadline = None

        def _websocket_event(self, event, response):
            # A TV that keeps sending events (one just woken does) would keep both reading loops in open()
            # going for ever, each read inside its own timeout: this ends them. Every message passes here.
            if self.deadline and time.time() > self.deadline:
                raise NotReady("the TV did not get ready within 20 s")
            return super()._websocket_event(event, response)

        def open(self):
            self.deadline = time.time() + 20
            # the TV's pings reset each read's timeout, so a TV that never says "ready" would be waited on for ever:
            # past the deadline the connection is closed under the read
            late = threading.Timer(20, lambda: self.connection and self.connection.close())
            late.start()
            try:
                SamsungTVWSConnection.open(self)
                for _ in range(5):
                    event, frame = self._recv_frame()
                    if event == MS_CHANNEL_READY_EVENT:
                        return self.connection
            except Exception as e:
                if time.time() > self.deadline:
                    raise NotReady("the TV did not get ready within 20 s") from e
                raise
            finally:
                late.cancel()
                self.deadline = None
            self.close()
            raise OSError("no ready from the TV: %s" % frame)

        def _send_art_request(self, *args, **kwargs):
            # The same for every question once open: the library reads until the answer comes, and a Frame whose
            # art app stalls (seen just after it was switched from an input) never answers, holding the room for ever
            self.deadline = time.time() + 30
            late = threading.Timer(30, lambda: self.connection and self.connection.close())
            late.start()
            try:
                return super()._send_art_request(*args, **kwargs)
            except Exception as e:
                if time.time() > self.deadline:
                    raise NotReady("the TV's art app did not answer within 30 s") from e
                raise
            finally:
                late.cancel()
                self.deadline = None
    return Art


def apple_tv_busy(name):
    """Is the Apple TV called this (as a room is) playing or paused? True, False (idle: home screen, screensaver),
    or None when there is none of that name. No pairing: an Apple TV tells anyone on the home network.
    Unsure (it did not answer) counts as busy: the TV is left alone."""
    import asyncio
    import pyatv
    from pyatv.const import DeviceState

    async def ask():
        loop = asyncio.get_running_loop()
        found = [c for c in await pyatv.scan(loop, timeout=3)
                 if c.name == name and "Apple TV" in (c.device_info.model_str or "")]
        if not found:
            return None
        atv = await pyatv.connect(found[0], loop)
        try:
            state = (await atv.metadata.playing()).device_state
        finally:
            atv.close()
        print("%s: the Apple TV is %s" % (name, state.name.lower()), flush=True)
        return state not in (DeviceState.Idle, DeviceState.Stopped)
    try:
        return asyncio.run(asyncio.wait_for(ask(), 15))
    except Exception as e:
        print("%s: could not ask the Apple TV (%s): leaving the TV alone" % (name, e or type(e).__name__), flush=True)
        return True


def locked(method):
    """One thing at a time on a Frame: a show, a restore and a cleanup never overlap."""
    @functools.wraps(method)
    def run(self, *args, **kwargs):
        with self.lock:
            return method(self, *args, **kwargs)
    return run


class FrameWatcher(Watcher):
    """The same job on a Samsung Frame, through its own art mode: the cover is uploaded as one of "My Photos",
    shown, and afterwards the picture that was up is put back and ours deleted. Nothing is installed on the TV.
    It only ever acts while the TV is showing art: a Frame that is being watched, or is off, is left alone.
    background: step() only hands the state to a worker thread, which acts on the newest one: a song change takes
    seconds, and the loop that calls step() has other rooms to serve. What goes wrong there comes back from the next step()."""

    def __init__(self, address, fetch=None, connect=None, memory=FRAMES, power=None, knock=None, background=False):
        super().__init__(None, fetch)
        self.address, self.memory = address, memory
        self.connect = connect      # address -> an open samsungtvws SamsungTVArt (or a stand-in, in check.py)
        self.rest_until, self.why = 0, None
        self.wake = False           # may music wake this TV when it is asleep? (settings' "wake")
        self.woke = 0               # when we last sent it a wake-up
        self.take = False           # may music switch this TV to its art while it is on something else? (settings' "take")
        self.took = False           # we did so in this run of music: if someone switches away again, it is theirs
        self.input_busy = None      # () -> True if the TV's Apple TV is playing or paused, False if idle, None if it has none
        self.hush = None            # when the music stopped, for letting go of "took"
        self.left = None            # why the TV was last left alone, for the log: see leave()
        self.c4_music = None        # what Control4 last said of music in this room (see Room.tick): its change lets go of "took"
        self.power = power or self.ask_power
        self.knock = knock or self.wake_on_lan
        self.background, self.lock = background, threading.RLock()
        self.cond = threading.Condition()   # guards wanted, busy and failed
        self.wanted, self.busy, self.failed = None, False, None    # the newest (art, now, info) not yet taken; at work; the error to report
        self.worker = None
        self.cache, self.cache_lock = {}, threading.Lock()         # (cover URL, made as json) -> still (JPEG), the last three
        self.prepared = None        # what the next song's still was last made for

    def step(self, art, now=None, info=None):
        now = time.time() if now is None else now
        if art:
            self.hush = None
        else:                               # quiet for the whole grace: the next music may take the TV again
            self.hush = self.hush or now
            if now - self.hush >= self.grace:
                self.took = False
        if not self.background:
            return super().step(art, now, info)
        with self.cond:
            self.wanted = (art, now, info)  # a state not yet taken is dropped: only the newest matters
            if not self.worker:
                self.worker = threading.Thread(target=self.work, daemon=True)
                self.worker.start()
            self.cond.notify_all()
            failed, self.failed = self.failed, None
        if failed:
            raise failed                    # what the worker met since the last step, where the loop expects it

    def work(self):
        while True:
            with self.cond:
                while self.wanted is None:
                    self.cond.wait()
                (art, now, info), self.wanted, self.busy = self.wanted, None, True
            failed = None
            try:
                Watcher.step(self, art, now, info)
            except OSError as e:
                failed = e
            except Exception as e:
                failed = OSError("Samsung Frame: %s" % e)
            with self.cond:
                self.busy, self.failed = False, failed
                self.cond.notify_all()

    def wait(self):
        """Until the worker has caught up with every step() so far (for check.py)."""
        with self.cond:
            self.cond.wait_for(lambda: self.wanted is None and not self.busy, 30)

    def superseded(self, art):
        """A different cover has been asked for since: what is being done for this one is not wanted."""
        with self.cond:
            return self.wanted is not None and self.wanted[0] != art

    def make(self, art, made, took=None):
        """The still for this cover and style, from the cache or made now (and kept: the last three)."""
        key = (art, json.dumps(made, sort_keys=True))
        with self.cache_lock:
            if key in self.cache:
                if took is not None:
                    took.append(("cached", 0))
                return self.cache[key]
        at = time.time()
        cover = self.fetch(art)
        fetched = time.time()
        picture = self.still(art, made, cover)
        if took is not None:
            took += [("fetch", fetched - at), ("still", time.time() - fetched)]
        with self.cache_lock:
            self.cache[key] = picture
            while len(self.cache) > 3:
                del self.cache[next(iter(self.cache))]
        return picture

    def prepare(self, ahead):
        """ahead: the next song ({title, artist} and maybe art), or None. Its still is made now, in the background,
        for show() to find: the cover is Spotify's, or looked up by name."""
        if not ahead or not ahead.get("title") or not self.before:
            return
        info = {"title": ahead["title"], "artist": ahead.get("artist", ""), "album": ahead.get("album", "")}
        made = self.style(self.look, info)      # the album is not known: a caption with it is then another still
        wanted = (ahead.get("art"), info["title"], info["artist"], json.dumps(made, sort_keys=True))
        if wanted == self.prepared:
            return
        self.prepared = wanted

        def ready(art=ahead.get("art")):
            try:
                art = art or find_cover(info["artist"], info["title"])
                self.link(info, self.look)
                if art:
                    self.make(art, self.style(self.look, info))     # with its QR code, now that it is known
            except Exception as e:              # only a head start: show() does it all itself when this fails
                print("could not prepare %s: %s" % (info["title"], e), flush=True)
        threading.Thread(target=ready, daemon=True).start()

    def leave(self, reason):
        """Log why this TV is being left alone: once each time the reason changes, so a TV that seems stuck says why."""
        if reason != self.left:
            self.left = reason
            print("Samsung Frame at %s: leaving it alone: %s" % (self.address, reason), flush=True)

    def not_taking(self):
        """Why may_take() said no, in words."""
        if not self.take:
            return "this room is not set to switch it to its art (settings: take)"
        if self.took:
            return "it was switched away after music took it: it stays so until the music stops or Control4 picks music again"
        return "someone is watching"

    def may_take(self):
        """Switch this TV to its art? When we woke it a moment ago, or when the room asks ("take"), once per run of
        music, and the room's Apple TV is idle (its home screen or screensaver). One playing or paused (sports on
        it, music on the speakers) is someone's: left alone. A room with no Apple TV of its name: taken."""
        if time.time() - self.woke < 120:
            return True
        return self.take and not self.took and not (self.input_busy and self.input_busy())

    def ask_power(self):
        """ "on", "standby", or None when the TV answers nothing (older Frames leave the network when off).
        While it is awake, its hardware address is noted: waking it later needs that, and a sleeping TV cannot say."""
        try:
            device = json.loads(urllib.request.urlopen("http://%s:8001/api/v2/" % self.address, timeout=2).read())["device"]
        except (OSError, ValueError, KeyError):
            return None
        if device.get("wifiMac") and self.ours(key="mac ") != device["wifiMac"]:
            self.ours(device["wifiMac"], key="mac ")
        return device.get("PowerState", "on")

    def wake_on_lan(self):
        """Send the TV a wake-on-LAN packet, the standard "switch on" over a network. False without its address."""
        import socket
        mac = self.ours(key="mac ")
        if not mac:
            return False
        packet = b"\xff" * 6 + bytes.fromhex(mac.replace(":", "").replace("-", "")) * 16
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sent = False
        try:
            # each on its own: macOS refuses 255.255.255.255, and a TV off the network refuses its own address
            for to in ("255.255.255.255", self.address.rsplit(".", 1)[0] + ".255", self.address):
                try:
                    s.sendto(packet, (to, 9))
                    sent = True
                except OSError:
                    pass
        finally:
            s.close()
        return sent

    def frame(self):
        """An open connection to the TV. After a failure, the next tries are refused for a while without
        knocking: a Frame that is off answers nothing, and waiting on it would hold up every other room."""
        if time.time() < self.rest_until:
            raise OSError(self.why)
        for again in (True, False):
            try:
                if self.connect:
                    return self.connect(self.address)
                import urllib3
                urllib3.disable_warnings()      # the TV's own certificate is self-signed; there is nothing to check it against
                tv = frame_art()(self.address, port=8002, timeout=8, name="JamFrame",
                                  token_file=os.path.join(os.path.dirname(self.memory), "frame-token-" + self.address))
                tv.open()
                return tv
            except Exception as e:              # the library raises its own errors, the socket's, and plain ones
                if again and not isinstance(e, (TimeoutError, NotReady)):
                    time.sleep(0.3)             # a 2019 Frame may send a leftover event (d2d "image_selected") before the connect: once more
                    continue
                self.rest_until, self.why = time.time() + 30, "Samsung Frame at %s: %s" % (self.address, e or type(e).__name__)
                raise (NotReady if isinstance(e, NotReady) else OSError)(self.why)

    def art_key(self):
        """Press Power on the TV's remote channel: a Frame that is on but showing an input goes to its art.
        Only with the pass the TV gave when it allowed JamFrame (frame-token-<address>), so it never asks again.
        False if there is none or the TV refused."""
        import base64
        import ssl
        import websocket
        if self.connect:                    # under test: no TV
            return False
        try:
            with open(os.path.join(os.path.dirname(self.memory), "frame-token-" + self.address)) as f:
                token = f.read().strip()
        except OSError:
            return False
        ws = websocket.create_connection("wss://%s:8002/api/v2/channels/samsung.remote.control?name=%s&token=%s" % (
            self.address, base64.b64encode(b"JamFrame").decode(), token), timeout=8, sslopt={"cert_reqs": ssl.CERT_NONE})
        try:
            if json.loads(ws.recv()).get("event") != "ms.channel.connect":
                return False
            ws.send(json.dumps({"method": "ms.remote.control", "params": {
                "Cmd": "Click", "DataOfCmd": "KEY_POWER", "Option": "false", "TypeOfRemote": "SendRemoteKey"}}))
            time.sleep(1)
        finally:
            ws.close()
        print("Samsung Frame at %s: on an input, pressed Power for its art" % self.address, flush=True)
        return True

    def ours(self, keep=..., key=""):
        """The pictures we have uploaded to this TV and not yet deleted; with keep, set that list.
        With key "mac ", the TV's hardware address instead, kept in the same file."""
        try:
            with open(self.memory) as f:
                known = json.load(f)
        except (OSError, ValueError):
            known = {}
        if keep is not ...:
            known[key + self.address] = keep
            with open(self.memory, "w") as f:
                json.dump(known, f)
        return known.get(key + self.address, None if key else [])

    @locked
    def cleanup(self, keep=None):
        """Delete covers we uploaded, including ones a crashed run left behind."""
        stale = [i for i in self.ours() if i != keep]
        if stale and time.time() < self.rest_until:     # it just failed, or is being watched: later, not every round
            raise OSError(self.why or "Samsung Frame at %s: busy, tidying up later" % self.address)
        if stale:
            tv = self.frame()
            try:
                tv.delete_list(stale)
            except Exception as e:
                raise OSError("Samsung Frame: %s" % e)
            finally:
                tv.close()
        self.ours([keep] if keep else [])

    @locked
    def show(self, art):
        if time.time() < self.rest_until:
            if self.why:
                raise OSError(self.why)
            return                              # it is being watched: asked again shortly, quietly
        began, took = time.time(), []           # where the time goes, for the log
        self.link()
        made, still, ready = self.style(), [], {}

        def prepare():                          # the still is made while the TV is being talked to
            try:
                ready["picture"] = self.make(art, made, still)
            except Exception as e:
                ready["error"] = e
        maker = threading.Thread(target=prepare, daemon=True)
        maker.start()
        if self.input_busy and self.input_busy():
            # Someone is watching: Control4 has a video source (the Apple TV) selected in this room, or the room's
            # Apple TV is playing or paused. Hands off entirely, before waking it and even to show a cover: a Frame
            # on its Apple TV input can still say art mode is "on", and showing a picture then switches the screen
            # to art, so every new song would take the TV back.
            self.rest_until, self.why = time.time() + 30, None
            if self.before:
                self.before = self.shown = self.art = self.made = self.quiet_since = None
            self.leave("Control4 has a video source selected in this room" if self.c4_music is False
                       else "its Apple TV is playing or paused, or did not answer")
            return
        if self.power() != "on":                # asleep: wake it if we may, and come back when it has had time
            if self.wake and self.knock():
                self.woke = time.time()
                self.rest_until, self.why = time.time() + 6, "Samsung Frame at %s: waking it" % self.address
            else:
                self.rest_until, self.why = time.time() + 30, "Samsung Frame at %s: it is asleep" % self.address
            raise OSError(self.why)
        try:
            tv = self.frame()
        except NotReady:                        # on the Apple TV (or another input): its art app is not running
            if not self.may_take():
                self.leave("it is on an input, and " + self.not_taking())
                raise
            if not self.art_key():
                raise
            self.took = self.take
            time.sleep(6)                       # the art app takes a few seconds to start
            self.rest_until = 0
            tv = self.frame()
        took.append(("connect", time.time() - began))
        try:
            at = time.time()
            mode = tv.get_artmode()             # asked once: each answer takes about a second on a 2019 Frame
            if mode != "on" and self.may_take():
                tv.set_artmode("on")            # we woke it a moment ago, or this room asks: on to its art
                self.took = self.take
                time.sleep(2)
                mode = tv.get_artmode()
            took.append(("art mode", time.time() - at))
            if mode != "on":                    # someone is watching TV (or just switched to it mid-album)
                self.leave("its art mode is off, and " + self.not_taking())
                self.rest_until, self.why = time.time() + 15, None
                if self.before:
                    self.before = self.shown = self.art = self.made = self.quiet_since = None
                return
            if not self.before:
                self.before = {"picture": tv.get_current().get("content_id")}
            waited = time.time()
            maker.join()
            if "error" in ready:
                raise ready["error"]
            took += still + [("wait", time.time() - waited)]
            if self.superseded(art):            # skipped meanwhile: not worth uploading
                return
            at = time.time()
            new = tv.upload(ready["picture"], matte="none", portrait_matte="none", file_type="jpg")    # our mat is in the picture
            took.append(("upload", time.time() - at))
            self.ours(self.ours() + [new])      # written down before it is shown, in case we stop right here
            at = time.time()
            tv.select_image(new, show=True)
            took.append(("select", time.time() - at))
            self.shown, self.art, self.made, self.left = new, art, made, None
        except OSError:
            raise
        except Exception as e:
            raise OSError("Samsung Frame: %s" % e)
        finally:
            tv.close()
        at = time.time()
        self.cleanup(keep=self.shown)
        took.append(("cleanup", time.time() - at))
        print("showing", art, "with a QR code" if made.get("link") else "without a QR code",
              "in %.1f s (%s)" % (time.time() - began, ", ".join("%s %.1f" % t for t in took)), flush=True)

    @locked
    def restore(self):
        """Music is over: put back the picture that was up."""
        tv = self.frame()
        try:
            showing = tv.get_artmode() == "on" and tv.get_current().get("content_id") == self.shown
            if showing and self.before["picture"]:
                tv.select_image(self.before["picture"], show=True)
        except Exception as e:
            raise OSError("Samsung Frame: %s" % e)
        finally:
            tv.close()
        self.release()
        print("restored", flush=True)

    @locked
    def release(self):
        self.before = self.shown = self.art = self.made = self.quiet_since = None
        self.cleanup()


def seconds(clock):
    """ "0:03:25" -> 205; None for anything else (radio reports NOT_IMPLEMENTED)."""
    try:
        h, m, s = (int(x) for x in clock.split(":"))
        return h * 3600 + m * 60 + s
    except (AttributeError, ValueError):
        return None


def parse_lyrics(found, duration):
    """An lrclib.net record -> [[seconds, line], ...], or None.
    Timed lyrics are used as they are. Untimed ones are spread evenly over the song: close enough to follow."""
    timed = re.findall(r"\[(\d+):(\d+(?:\.\d+)?)\] ?(.*)", found.get("syncedLyrics") or "")
    if timed:
        return [[int(m) * 60 + float(s), text.strip()] for m, s, text in timed]
    plain = [line.strip() for line in (found.get("plainLyrics") or "").splitlines() if line.strip()]
    if not plain or not duration:
        return None
    start, end = duration * 0.08, duration * 0.95
    return [[round(start + (end - start) * i / len(plain), 1), line] for i, line in enumerate(plain)]


def find_lyrics(info, duration):
    """Look the song up at lrclib.net (free, no account). Only the song, artist and album names are sent."""
    import requests
    try:
        r = requests.get("https://lrclib.net/api/get", timeout=6, headers={"User-Agent": "JamFrame"},
                         params={"track_name": info["title"], "artist_name": info["artist"], "album_name": info["album"]})
        return parse_lyrics(r.json(), duration) if r.ok else None
    except (OSError, ValueError):
        return None


SKIES = [((0,), "clear", "Clear"), ((1, 2), "partly", "Partly cloudy"), ((3,), "cloud", "Cloudy"),
         ((45, 48), "fog", "Fog"), ((51, 53, 55, 56, 57), "rain", "Drizzle"), ((61, 63, 65, 66, 67, 80, 81, 82), "rain", "Rain"),
         ((71, 73, 75, 77, 85, 86), "snow", "Snow"), ((95, 96, 99), "storm", "Thunderstorm")]   # WMO weather codes
_weather = {"for": None, "at": 0, "now": None}


def find_weather(wanted):
    """The weather for settings' {"on", "place", "unit"}, from open-meteo.com (free, no account; it is sent the
    place name, then its coordinates). Asked at most every 15 minutes. None when off, {"error": ...} when it fails."""
    if not wanted["on"] or not wanted["place"].strip():
        return None
    key = (wanted["place"], wanted["unit"])
    if _weather["for"] == key and time.time() - _weather["at"] < 900:
        return _weather["now"]
    import requests
    try:
        name, _, region = (part.strip() for part in wanted["place"].partition(","))
        places = requests.get("https://geocoding-api.open-meteo.com/v1/search", timeout=6,
                              params={"name": name, "count": 10}).json().get("results") or []
        if not places:
            now = {"error": "No place called “%s” found." % wanted["place"]}
        else:
            match = lambda p: region.lower() in (p.get("admin1", "") + " " + p.get("country", "") + " " + p.get("country_code", "")).lower()
            place = next((p for p in places if region and match(p)), places[0])
            w = requests.get("https://api.open-meteo.com/v1/forecast", timeout=6, params={
                "latitude": place["latitude"], "longitude": place["longitude"], "current": "temperature_2m,weather_code,is_day",
                "daily": "temperature_2m_max,temperature_2m_min", "forecast_days": 1, "timezone": "auto",
                "temperature_unit": "fahrenheit" if wanted["unit"] == "F" else "celsius"}).json()
            sky = next((s for s in SKIES if w["current"]["weather_code"] in s[0]), SKIES[2])
            now = {"temp": round(w["current"]["temperature_2m"]), "sky": sky[1], "text": sky[2],
                   "night": not w["current"]["is_day"], "high": round(w["daily"]["temperature_2m_max"][0]),
                   "low": round(w["daily"]["temperature_2m_min"][0]),
                   "place": ", ".join(x for x in (place["name"], place.get("admin1")) if x)}
    except (OSError, ValueError, KeyError, IndexError):
        if _weather["for"] == key and _weather["now"]:
            return _weather["now"]       # a failed refresh: the last reading is better than none
        now = {"error": "The weather service is not answering."}
    _weather.update({"for": key, "at": time.time(), "now": now})
    return now


_covers = {}     # (artist, title, album) -> (cover URL or None, the album it is from, when asked)


def find_cover(artist, title, album="", sure=False):
    """A sharp cover for a song that arrived without one, or with a small one, as radio does: Deezer's, found
    by name (it is sent the song, artist and album names). None when it has no match; asked again after ten minutes.
    sure: only a cover from the album named. Songs sit on many records, and a live album's cover is the wrong one."""
    key = (artist, title, album)
    if key not in _covers or (not _covers[key][0] and time.time() - _covers[key][2] > 600):
        try:
            hit = tempo.search(artist, title, album) or {}
            _covers[key] = ((hit.get("album") or {}).get("cover_xl"), (hit.get("album") or {}).get("title", ""), time.time())
        except (OSError, ValueError):
            _covers[key] = (None, "", time.time())
    url, from_album = _covers[key][:2]
    plain = lambda text: re.sub(r"[^a-z0-9]", "", text.lower())
    same = album and from_album and (plain(album) in plain(from_album) or plain(from_album) in plain(album))
    return url if url and (same or not sure) else None


_links = {}      # (title, artist) -> its song.link URL, or None when there is none (misses are kept too)


def itunes_search(term):
    """Apple's song matches for a search, as the iTunes Search API lists them."""
    import requests
    return requests.get("https://itunes.apple.com/search", timeout=6, params={"term": term, "entity": "song", "limit": 5}).json().get("results") or []


def find_link(title, artist, uri="", search=itunes_search):
    """The song.link page of a song, where a phone picks Spotify or Apple Music; None when it cannot be found.
    A Spotify track id (uri: "spotify:track:<id>") is exact. Without one Apple's catalogue is searched by name and
    the first result whose song and artist loosely match is taken: a wrong song is worse than no code."""
    found = re.fullmatch(r"spotify:track:([0-9A-Za-z]{22})", uri or "")
    if found:
        return "https://song.link/s/" + found[1]
    key = (title, artist)
    if key not in _links:
        plain = lambda text: re.sub(r"[^a-z0-9]", "", re.sub(r"[(\[].*?[)\]]|\bfeat\b.*|\bft\b.*", "", text.lower()))
        near = lambda a, b: bool(a and b and (a in b or b in a))
        try:
            hits = search(("%s %s" % (title, artist)).strip())
            _links[key] = next(("https://song.link/i/%s" % h["trackId"] for h in hits
                                if near(plain(title), plain(h.get("trackName", ""))) and near(plain(artist), plain(h.get("artistName", "")))), None)
        except (OSError, ValueError, KeyError):
            return None      # not cached: a network blip should not hide the code for the whole song
    return _links[key]


RADIO = ("x-sonosapi-hls:", "x-sonosapi-stream:", "x-sonosapi-radio:", "x-rincon-mp3radio:")   # SiriusXM is the first
_stations = {}   # stream URI -> (station name, its logo URL)
art_in = lambda didl: html.unescape((re.search(r"<upnp:albumArtURI>([^<]+)<", didl or "") or [None, ""])[1])


def station(player, uri):
    """(name, logo URL) of the radio station a player is tuned to, e.g. ("CH 25 - Classic Rewind", "https://...")."""
    if uri not in _stations:
        meta = player.avTransport.GetMediaInfo([("InstanceID", 0)]).get("CurrentURIMetaData") or ""
        name = html.unescape((re.search(r"<dc:title>([^<]+)<", meta) or [None, ""])[1])
        _stations[uri] = (name, art_in(meta))
    return _stations[uri]


def now_playing(room, ignore=()):
    """(cover URL, {title, artist, album}, seconds in, length, station) if the room is playing music, else None.
    Seconds in and length are None when the source does not say (AirPlay, radio); station is the radio
    station's (name, logo URL), None for anything else.
    ignore: names from SOURCES that do not count as music."""
    player = room.group.coordinator if room.group else room
    if player.get_current_transport_info()["current_transport_state"] != "PLAYING":
        return None
    track = player.get_current_track_info()
    skip = (TV_AUDIO,) + tuple(p for name in ignore for p in SOURCES.get(name, ()))
    if track.get("uri", "").startswith(skip):
        return None
    info = {k: track.get(k) or "" for k in ("title", "artist", "album")}
    on_air = station(player, track["uri"]) if track.get("uri", "").startswith(RADIO) else None
    # SiriusXM's app over AirPlay packs it differently: the album is the channel ("Ch 28 · The Spectrum"), the
    # artist is the show, and the song is "Artist - Song". Unpacked, lyrics and tempo can find the song too.
    channel = None if on_air else re.fullmatch(r"Ch\.? ?(\d+) ?[·\-–] ?(.+)", info["album"])
    if channel:
        on_air = ("CH %s - %s" % channel.groups(), "")          # no logo comes over AirPlay
        artist, dash, song = info["title"].partition(" - ")
        info = {"title": song, "artist": artist, "album": ""} if dash else dict(info, album="")
    # Best picture first: what Sonos has; a sharp cover found by name, if it is from the right album; the one
    # the station sent with the song (small, but right); any cover found by name; the station's logo, as during
    # talk and adverts.
    sent, named = art_in(track.get("metadata")), (info["artist"], info["title"], info["album"])
    art = (track.get("album_art") or (info["title"] and sent and find_cover(*named, sure=True)) or sent
           or (info["title"] and find_cover(*named)) or (on_air and on_air[1]))
    if not art:
        return None
    length, at = seconds(track.get("duration")), seconds(track.get("position"))
    # radio gives no length but does count from the start of each song; all zeros means the source says nothing
    return art, info, at if length or at else None, length or None, on_air


class Spinner:
    """Names the record a Control4 room is playing, by listening: a few seconds of the room's audio, taken off
    the network (c4audio) and put to Shazam (recognise). It listens when a record starts and again when the
    song should be over, not all the time. One song found carries a while: a quiet passage or a crackly groove
    is no reason to blank the screen."""
    hearing = threading.Lock()      # one listen at a time: an audio client has one pair of ports

    def __init__(self):
        self.found = None           # {"art", "info", "offset", "heard", "duration"} of the song last named
        self.again, self.misses, self.busy = 0, 0, False

    def tick(self, control4, room_id):
        """Called every round while the room plays something with no name. Returns what to show, or None."""
        if not self.busy and time.time() >= self.again:
            self.busy = True
            threading.Thread(target=self.listen, args=(control4, room_id), daemon=True).start()
        return self.found

    def listen(self, control4, room_id):
        import socket

        import c4audio
        from recognise import recognise
        try:
            where = control4.analogue_stream(room_id)
            if not where:               # nothing on the network: the room has it to itself, or the needle is up
                self.again = time.time() + 30
                return
            probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            probe.connect((where[0], 6000))     # no packet is sent: this only finds our address on that network
            me = probe.getsockname()[0]
            probe.close()
            with Spinner.hearing:
                began = time.time()
                sound = c4audio.listen(where[0], where[1], 9, me)
            song = sound and recognise(sound)
            if not song:
                self.misses += 1
                self.again = time.time() + 25
                if self.misses >= 6:    # some minutes of nothing we know: the side is over, or it is not music
                    self.found = None
                return
            hit = tempo.search(song["artist"], song["title"], song["album"]) or {}
            length = hit.get("duration") or None
            art = song["art"] or find_cover(song["artist"], song["title"], song["album"])
            self.misses = 0
            self.found = art and {"art": art, "info": {k: song[k] for k in ("title", "artist", "album")},
                                  "offset": max(0, song["offset"]), "heard": began, "duration": length}
            left = length - max(0, song["offset"]) - (time.time() - began) if length else 0
            # again as this song should end, and at least once a minute: a record changed mid-song shows soon
            self.again = time.time() + (max(20, min(left + 8, 60)) if length else 60)
            print("heard:", song["title"], "by", song["artist"], flush=True)
        except OSError as e:
            self.again = time.time() + 60
            print("listening failed:", e, flush=True)
        finally:
            self.busy = False

    def stop(self):
        self.found, self.again, self.misses = None, 0, 0


spinners = {}    # Control4 room id -> its Spinner


def from_homepod(heard, cover=None):
    """homepod.HomePods.now() as now_playing() gives it. No cover comes with AirPlay from a phone. A Spotify song's
    comes from Spotify when it is linked (cover: HomePods.cover); any other is found by name, and only taken when
    it is from the album the HomePod names: a song of the same name is often someone else's."""
    if not heard:
        return None
    info = {k: heard[k] for k in ("title", "artist", "album")}
    spotify = cover and heard.get("id", "").startswith("spotify:track:") and cover(heard["id"])
    art = spotify or find_cover(info["artist"], info["title"], info["album"], sure=True)
    at = heard["position"] if heard["position"] is None else heard["position"] + time.time() - heard["at"]
    return art and (art, info, at, heard["length"] or None, None)


class Room:
    """One Sonos room: its animated page, and its TV's BetterFrame if it has one."""

    def __init__(self, name, tv_address, fetch):
        self.name, self.tv = name, tv_address
        self.speaker = None      # found later: a speaker may be off, or not bought yet
        self.c4 = None           # or the Control4 room of this name, when there is no Sonos speaker called it
        self.homepod = False     # whether a HomePod of this name is being followed
        self.ahead = None        # the next song, when the room's source says
        self.source = None       # where the music comes from now: "Sonos", "Control4", "record", "HomePod", or another room's name
        self.display = Display(fetch, room=name)
        self.watcher = (None if not tv_address
                        else FrameWatcher(tv_address[len("samsung:"):], fetch, background=True) if tv_address.startswith("samsung:")
                        else Watcher(Tv(tv_address), fetch))
        self.held, self.heard = (None, None), 0   # the page keeps the cover through pauses shorter than the grace too
        self.clean = False
        self.error = None        # why the last round failed, for the settings page
        self.song = None         # the song self.display.lyrics was looked up for
        self.beat = None         # the song self.display.tempo was looked up for
        self.linking = None      # (title, artist, Spotify uri) self.display.link was looked up for
        self.uri = ""            # the Spotify uri of what a HomePod plays, when it says
        self.began = (None, 0)   # (song, when we first saw it): our own clock for sources that give no position

    def listen(self, conf, control4, find=None, homepods=None):
        """What this room should show, as now_playing() gives it: its own music, from its Sonos speaker, its
        Control4 room or its HomePod; failing that, the music of the rooms it also hears (settings' "hears"), in
        order. find: room name -> (Sonos speaker or None, Control4 room id or None), for those other rooms.
        homepods: the homepod.HomePods being followed, if any."""
        names = [self.name] + [name for name in conf["hears"].get(self.name, []) if find]
        sources = [(self.speaker, self.c4)] + [find(name) for name in names[1:]]
        for (speaker, room_id), name in zip(sources, names):
            self.ahead, kind, self.uri = None, "Sonos", ""
            if speaker:
                playing = now_playing(speaker, conf["ignore"])
            else:
                kind = "Control4"
                found = control4.now_playing(room_id) if control4 and room_id is not None else None
                info = found and found["info"]
                art = found and (found["art"] or find_cover(info["artist"], info["title"], info["album"]))
                playing = art and (art, info, None, found["duration"], found["station"] and (found["station"], ""))
                self.ahead = playing and found["next"]
                named = control4.source(room_id) if control4 and room_id is not None and not found else None
                if named and named in conf["by_ear"]:           # a record: no name comes with it, so listen
                    spun = spinners.setdefault(room_id, Spinner()).tick(control4, room_id)
                    playing = spun and (spun["art"], spun["info"], spun["offset"] + time.time() - spun["heard"],
                                        spun["duration"], (named, ""))
                    kind = "record"
                elif room_id in spinners:
                    spinners.pop(room_id).stop()
            if not playing and homepods:
                heard = homepods.now(name)
                playing, kind = from_homepod(heard, homepods.cover), "HomePod"
                self.uri = heard and heard.get("id") or ""
            if playing:
                self.source = kind if name == self.name else name
                return playing
        self.source = None
        return None

    def tick(self, conf, spot=None, control4=None, find=None, homepods=None, line=None):
        """conf: all settings. spot: what the linked Spotify account is playing (spotify.Spotify.now), if anything.
        control4: the linked control4.Control4, if any. find, homepods: see listen().
        line: today.Today.now()'s line items, drawn on a Frame's still when settings' info.line is on."""
        mine = room_settings(conf, self.name)
        if self.watcher and not self.clean:
            try:
                self.watcher.cleanup()
                self.clean = True
            except Exception:           # TV off or busy: tidy up on a later round, but still hear the music now
                pass
        playing = self.listen(conf, control4, find, homepods)
        if within(mine["quiet"]):
            playing, self.heard, self.source = None, 0, None
        if playing and playing[1] != self.began[0]:
            self.began = (playing[1], time.time())
        self.display.position = playing and ((playing[2], time.time()) if playing[2] is not None
                                             else (time.time() - self.began[1], time.time())) or None
        if playing:
            self.held, self.heard = playing[:2], time.time()
            song = mine["lyrics"] != "off" and playing[1]
            if song != self.song:        # looked up once per song, found or not
                self.song = song
                self.display.lyrics = find_lyrics(song, playing[3]) if song and song["title"] else None
            self.display.duration, self.display.extra = playing[3], {}
            if playing[4]:               # on radio: the station is where the song comes from
                self.display.extra = {"source": playing[4][0], "station": {"name": playing[4][0], "logo": playing[4][1]}}
            if self.ahead:               # Control4 knows the next song without Spotify's help
                self.display.extra["next"] = self.ahead
            if spot and spot["playing"] and spot["title"].strip().lower() == playing[1]["title"].strip().lower():
                # the same song: Spotify knows where it is to the millisecond, and what comes after
                self.display.position = (spot["progress"], spot["at"])
                self.display.duration = spot["duration"] or playing[3]
                self.display.extra = {k: spot[k] for k in ("next", "liked", "source")}
            uri = self.uri
            if spot and spot["playing"] and spot["title"].strip().lower() == playing[1]["title"].strip().lower():
                uri = spot["uri"]
            named = mine["qr"] and playing[1]["title"] and (playing[1]["title"], playing[1]["artist"], uri)
            if named != self.linking:    # the lookup is a network call: not in this loop
                self.linking, self.display.link = named, None
                if named:
                    def look_up(display=self.display, wanted=named):
                        found = find_link(*wanted)
                        if self.linking == wanted:
                            display.link = found
                    threading.Thread(target=look_up, daemon=True).start()
            beat = mine["waves"] != "off" and playing[1]
            if beat != self.beat:        # the tempo takes a second or two to work out: not in this loop
                self.beat, self.display.tempo = beat, None
                if beat and beat["title"]:
                    def look_up(display=self.display, wanted=beat):
                        found = find_tempo(wanted["artist"], wanted["title"])
                        if self.beat == wanted:
                            display.tempo = found
                    threading.Thread(target=look_up, daemon=True).start()
        self.display.update(*(self.held if time.time() - self.heard < mine["grace"] else (None, None)))
        if self.watcher:
            seen = look(mine)
            if seen["style"] == "auto":      # the still is made in the style picked for this cover
                seen["style"] = self.display.auto or "print"
            if mine["info"]["line"] and line:
                seen["line"] = line
            self.watcher.grace, self.watcher.look, self.watcher.wake = mine["grace"], seen, mine["wake"]
            self.watcher.take = mine["take"]
            if control4 and self.c4 is not None:     # Control4 knows: only music selected frees the TV
                def busy(c4=control4, room=self.c4, name=self.name, w=self.watcher):
                    music = c4.music_selected(room)     # off or unsure: ask the Apple TV, as without Control4
                    if music is True and getattr(w, "c4_music", None) is not True:
                        w.took = False                  # music just chosen in this room: a fresh run, the TV may be taken
                    w.c4_music = music
                    return music is False or (music is None and apple_tv_busy(name))
                self.watcher.input_busy = busy
            elif not self.watcher.input_busy:
                self.watcher.input_busy = lambda name=self.name: apple_tv_busy(name)
            self.watcher.step(playing and playing[0], info=playing and playing[1])
            self.watcher.prepare(playing and self.display.extra.get("next"))

    def status(self):
        return {"speaker": bool(self.speaker) or self.c4 is not None or self.homepod, "playing": self.display.info if self.display.url else None,
                "art": self.display.url,     # the cover's address, for other screens (the kitchen dashboard)
                "tv": self.tv, "error": self.error, "app": time.time() - self.display.tv_seen < 15,
                "source": self.source, "seen": time.time() - self.display.tv_seen if self.display.tv_seen else None,
                "up": self.display.tv_up, "remote": bool(self.speaker)}


def control(rooms, name, action):
    """The phone's buttons: play, pause, next or previous on a room's Sonos speaker (its group's coordinator)."""
    room = rooms.get(name)
    if not room or not room.speaker:
        raise ValueError("Only Sonos rooms can be controlled from here.")
    player = room.speaker.group.coordinator if room.speaker.group else room.speaker
    try:
        getattr(player, action)()
    except (OSError, soco_errors()) as e:
        raise ValueError(str(e))


def soco_errors():
    import soco
    return soco.exceptions.SoCoException


if __name__ == "__main__":
    import soco

    from display import PORT, advertise, serve, settings

    rooms, displays, speakers = {}, {}, {}   # by Sonos room name; speakers are the ones found so far

    def let_go(room):
        if room.watcher and room.watcher.before:
            room.watcher.restore()

    weather = {}     # read by the pages; refreshed in the loop below so a slow answer never holds a page up
    today = {}       # the family dashboard: {"it": today.Today, "at": when it was last asked}, refreshed in a thread
    def dash():
        try:
            return today["it"].now() if today.get("it") else None
        except Exception:        # odd data from the dashboard: no news, not a stopped loop
            return None

    from control4 import Control4
    from today import Today
    from spotify import Spotify
    from homepod import HomePods
    spot, c4, pods = Spotify(), Control4(), HomePods()
    c4_rooms = set()
    names = type("Names", (), {"__iter__": lambda self: iter(set(speakers) | c4_rooms | pods.rooms())})()     # offered on the settings page
    server = serve(displays, speakers=names, status=lambda: {name: r.status() for name, r in list(rooms.items())},
          weather=lambda: weather.get("now"), today=dash, spotify=spot, control4=c4, remote=lambda name, action: control(rooms, name, action))
    import homekit
    server.homekit = homekit.start(server.ring)     # "Doorbell ring" in Apple Home, for an Eve rule
    advertise(PORT)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))   # so `finally` runs under launchd too
    import faulthandler
    faulthandler.register(signal.SIGUSR1, all_threads=True)    # `kill -USR1 <pid>`: every thread's stack, into the log
    print("settings at http://localhost:%d/settings" % PORT, flush=True)
    looked = 0
    try:
        while True:
            conf = settings()        # re-read every round: the settings page changes it
            weather["now"] = find_weather(conf["weather"])
            address, teams = conf["info"]["dashboard"].rstrip("/"), conf["info"]["teams"]
            if (address, teams) != ((today["it"].base, today["it"].scores.teams) if today.get("it") else ("", [])):
                today.update(it=Today(address, teams) if address or teams else None, at=0)
            if today.get("it") and time.time() - today["at"] > 60:
                today["at"] = time.time()
                threading.Thread(target=today["it"].refresh, daemon=True).start()
            if c4.connected:
                c4.poll()
            client = conf["spotify"]["client_id"]
            if client and spot.connected:
                spot.poll(client)
            pods.cover = (lambda uri, client=client: spot.cover(client, uri)) if client and spot.connected else None
            for name in [n for n, r in rooms.items() if n not in conf["rooms"] or conf["rooms"][n] != r.tv]:
                room = rooms.pop(name)       # removed, or given a different TV
                del displays[name]
                try:
                    let_go(room)
                except OSError as e:
                    print("%s: could not restore its TV: %s" % (name, e), flush=True)
            for name, tv in conf["rooms"].items():
                if name not in rooms:
                    rooms[name] = Room(name, tv, download)
                    displays[name] = rooms[name].display
                    looked = 0
                    print("following:", name, flush=True)
            for r in rooms.values():         # a room with no Sonos speaker of its name may be a Control4 room
                r.c4 = None if r.speaker else c4.find(r.name)
            c4_rooms.clear(); c4_rooms.update(c4.status()["rooms"])
            for r in rooms.values():
                r.homepod = r.name in pods.rooms()
            if (not speakers or any(not r.speaker and r.c4 is None and not r.homepod for r in rooms.values())) and time.time() - looked > 60:
                looked = time.time()
                try:                         # one speaker that does not answer must not stop the rest
                    speakers.update({z.player_name: z for z in soco.discover(timeout=3) or []})
                except (OSError, soco.exceptions.SoCoException) as e:
                    print("looking for Sonos speakers: %s" % e, flush=True)
            for r in rooms.values():
                if not r.speaker and r.name in speakers:
                    r.speaker = speakers[r.name]
                    print("found speaker:", r.name, flush=True)
                try:
                    r.tick(conf, spot.now, c4, lambda name: (speakers.get(name), c4.find(name)), pods,
                           (dash() or {}).get("line"))
                    r.error = None
                except (OSError, soco.exceptions.SoCoException) as e:
                    if str(e) != r.error:    # TV asleep, speaker rebooting, Wi-Fi blip: say it once, keep trying
                        print("%s: retrying after: %s" % (r.name, e), flush=True)
                    r.error = str(e)
            time.sleep(POLL)
    finally:
        for r in rooms.values():
            let_go(r)
