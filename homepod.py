"""What the HomePods on the network are playing, read with pyatv. No pairing: a HomePod tells anyone on the
home network what it plays, whether from Siri, Apple Music or AirPlay from a phone.

A JamFrame room follows the HomePod of its name: "Office" follows "Office", or "Office (2)" as Apple names a
second device in a room. Only HomePods count, so an Apple TV of the same name is never taken for one.
pyatv is held at 0.14: later versions need pydantic 2, and shazamio (records) needs pydantic 1.
"""
import asyncio
import re
import threading
import time

POLL = 3        # seconds between asks over an open connection; pyatv answers from what the HomePod pushed
LOOK = 60       # seconds between searches of the network for HomePods


def room_of(name):
    """The room a HomePod is in, by its name: "Office (2)" -> "Office"."""
    return re.sub(r" \(\d+\)$", "", name)


class HomePods:
    def __init__(self, start=True):
        self.playing = {}       # HomePod name -> {"title", "artist", "album", "position", "length", "at", "id"}, or None
        self.followed = set()   # names of the HomePods we hold a connection to
        self.cover = None       # set while Spotify is linked: "spotify:track:<id>" -> that song's album cover
        if start:
            threading.Thread(target=lambda: asyncio.run(self.run()), daemon=True).start()

    def rooms(self):
        return {room_of(name) for name in self.followed}

    def now(self, room):
        """What the HomePod of this room is playing, or None."""
        for name, playing in list(self.playing.items()):
            if playing and room_of(name) == room:
                return playing
        return None

    async def run(self):
        import pyatv
        while True:
            try:
                for conf in await pyatv.scan(asyncio.get_running_loop(), timeout=5):
                    if "HomePod" in conf.device_info.model_str and conf.name not in self.followed:
                        self.followed.add(conf.name)
                        asyncio.ensure_future(self.follow(conf))
            except Exception as e:      # a network blip: look again next round
                print("homepod search failed:", e, flush=True)
            await asyncio.sleep(LOOK)

    async def follow(self, conf):
        import pyatv
        from pyatv.const import DeviceState
        print("found HomePod:", conf.name, flush=True)
        try:
            atv = await pyatv.connect(conf, asyncio.get_running_loop())
            try:
                while True:
                    p = await atv.metadata.playing()
                    self.playing[conf.name] = None if p.device_state != DeviceState.Playing or not p.title else {
                        "title": p.title, "artist": p.artist or "", "album": p.album or "",
                        "position": p.position, "length": p.total_time, "at": time.time(),
                        "id": (p.content_identifier or "").split("#")[0]}     # "spotify:track:<id>" when it is Spotify
                    await asyncio.sleep(POLL)
            finally:
                atv.close()
        except Exception as e:          # asleep, unplugged, given a new address: found again by the next search
            print("HomePod %s: %s" % (conf.name, e), flush=True)
        self.playing.pop(conf.name, None)
        self.followed.discard(conf.name)
