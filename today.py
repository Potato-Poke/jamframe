"""What the family dashboard knows about today (calendar, trash, countdowns, notes, weather), boiled down for the TVs.

Today(base, teams).refresh() fetches the dashboard's JSON endpoints and ESPN's teams, keeping the last good answer of each;
Today(base, teams).now() turns what it holds into the short line shown under a song, the glance screen, and urgent alerts.
"""
import json
import re
import urllib.request
from datetime import date, datetime, timedelta, timezone

ENDPOINTS = ("calendar", "trash", "countdowns", "notes", "weather")
BAD = ("Extreme", "Severe")     # weather alert severities that are worth interrupting for


def clock(ms):
    """5 pm, 6:15 pm"""
    t = datetime.fromtimestamp(ms / 1000)
    return "%d%s %s" % (t.hour % 12 or 12, ":%02d" % t.minute if t.minute else "", "pm" if t.hour >= 12 else "am")


def urgent(text):
    return text.startswith("!")


TEAM = re.compile(r"(football|basketball|baseball|hockey|soccer)/[a-z0-9-]{2,40}:\d{1,6}")
ESPN = "https://site.api.espn.com/apis/site/v2/sports/%s/teams/%s"


def when(ms):
    """Like clock, but 12 pm is noon."""
    return "noon" if datetime.fromtimestamp(ms / 1000).strftime("%H:%M") == "12:00" else clock(ms)


def fetch(url):
    """JSON from a web address. requests brings its own root certificates; this Python's urllib has none."""
    import requests
    r = requests.get(url, timeout=5, headers={"User-Agent": "JamFrame"})
    r.raise_for_status()
    return r.json()


class Scores:
    """The games of the teams being followed, as "path:id" strings (football/nfl:9), from ESPN."""
    def __init__(self, teams):
        self.teams = list(teams)
        self.games = {}         # team -> its last good game: {"state", "us", "them", "ours", "theirs", "home", "winner", "detail", "start", "got"}

    def refresh(self):
        """Ask ESPN about each team. One that fails keeps its old game; this never raises."""
        for team in self.teams:
            try:
                path, _, ident = team.partition(":")
                self.take(team, fetch(ESPN % (path, ident)))
            except Exception:
                pass

    def take(self, team, data, at=None):
        """Work the game out of a team's ESPN answer. Anything odd is ignored."""
        try:
            ident = team.partition(":")[2]
            game = data["team"]["nextEvent"][0]
            comp = game["competitions"][0]
            ours = [c for c in comp["competitors"] if c["team"]["id"] == ident][0]
            them = [c for c in comp["competitors"] if c is not ours][0]
            start = datetime.strptime(game["date"], "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None)
            score = lambda c: (c.get("score") or {}).get("displayValue")
            self.games[team] = {"state": comp["status"]["type"]["state"], "detail": comp["status"]["type"].get("shortDetail", ""),
                                "us": score(ours), "them": score(them), "ours": ours["team"]["shortDisplayName"],
                                "theirs": them["team"]["shortDisplayName"], "home": ours["homeAway"] == "home",
                                "winner": ours.get("winner"), "start": start, "got": at or datetime.now()}
        except Exception:
            pass

    def sort(self, at):
        """(live, upcoming today, finals from the last 12 hours): each a list of (when, text, game), earliest first."""
        live, soon, done = [], [], []
        for g in self.games.values():
            s, ms = g["start"], g["start"].timestamp() * 1000
            vs = "vs" if g["home"] else "at"
            if g["state"] == "in" and at - g["got"] < timedelta(minutes=10):     # a live score that stopped updating is not news
                live.append((s, "%s %s\u2013%s %s \u00b7 %s" % (g["ours"], g["us"], g["them"], g["theirs"], g["detail"]), g))
            elif g["state"] == "post" and timedelta(0) <= at - s <= timedelta(hours=12):
                word = "tied" if not g["winner"] and g["us"] == g["them"] else "won" if g["winner"] else "lost"
                done.append((s, "%s %s %s\u2013%s %s %s" % (g["ours"], word, g["us"], g["them"], vs, g["theirs"]), g))
            elif g["state"] == "pre" and s.date() == at.date():
                soon.append((s, "%s %s %s %s" % (g["ours"], vs, g["theirs"], when(ms)), g))
        return [sorted(x, key=lambda y: y[0]) for x in (live, soon, done)]


class Today:
    def __init__(self, base, teams=()):
        self.base = base.rstrip("/")        # "" = no dashboard
        self.data = {}          # endpoint -> its last good answer
        self.scores = Scores(teams)

    def refresh(self):
        """Fetch every endpoint and team. One that fails keeps its old data; this never raises."""
        self.scores.refresh()
        for name in ENDPOINTS if self.base else ():
            try:
                with urllib.request.urlopen("%s/api/%s" % (self.base, name), timeout=5) as r:
                    got = json.load(r)
                if isinstance(got, dict):
                    self.data[name] = got
            except Exception:
                pass

    def pickups(self, day):
        """Labels of the trash schedules due on this date."""
        out = []
        for s in self.data.get("trash", {}).get("schedules", []):
            odd = day.isocalendar()[1] % 2 == 1
            if (day.weekday() + 1) % 7 == s["weekday"] and s.get("parity", "every") in ("every", "odd" if odd else "even") \
                    and s["label"] not in out:
                out.append(s["label"])
        return out

    def now(self, at=None):
        at = at or datetime.now()
        today, tomorrow = at.date(), at.date() + timedelta(days=1)
        d = self.data
        days = {x["date"]: x for x in d.get("calendar", {}).get("days", [])}
        notes = [n for n in d.get("notes", {}).get("notes", []) if n.get("text")]
        urgents = [n for n in notes if urgent(n["text"])]
        weather = d.get("weather") or {}
        bad = [a for a in weather.get("alerts", []) if a.get("severity") in BAD]
        live, soon, done = self.scores.sort(at)
        line = []

        if bad:
            line.append(bad[0]["event"])
        if urgents:
            line.append(urgents[0]["text"].lstrip("! ")[:60])
        line += [text for _, text, _ in live]
        ago, ahead = (at - timedelta(minutes=15)).timestamp() * 1000, (at + timedelta(hours=3)).timestamp() * 1000
        coming = sorted((e for e in days.get(str(today), {}).get("events", [])
                         if not e.get("allDay") and e.get("startMs") and ago <= e["startMs"] <= ahead), key=lambda e: e["startMs"])
        if coming:
            line.append("%s at %s" % (coming[0]["title"], clock(coming[0]["startMs"])))
        line += [text for s, text, _ in soon if timedelta(0) <= s - at <= timedelta(hours=2)]
        line += [text for s, text, _ in done if at - s <= timedelta(hours=6)]     # about three hours after it ended: games run about three
        due = self.pickups(tomorrow) if at.hour >= 16 else []
        if due:
            line.append("%s tonight" % " & ".join(due).capitalize())
        due = self.pickups(today) if at.hour < 10 else []
        if due:
            line.append("%s out this morning" % " & ".join(due).capitalize())
        counts = [(c, (date.fromisoformat(c["date"]) - today).days) for c in d.get("countdowns", {}).get("countdowns", [])]
        for c, n in counts:
            if n in (0, 1):
                line.append("%s %s" % (c["label"], "today" if n == 0 else "tomorrow"))
        forecast = {x["date"]: x for x in weather.get("days", [])}
        late = at.hour >= 18
        rain = forecast.get(str(tomorrow if late else today))
        if rain and rain.get("precipChance", 0) >= 50 and rain.get("conditions"):
            first, _, rest = rain["conditions"].partition(" ")
            line.append("%s %s" % ((first + " " + rest.lower()).strip(), "tomorrow" if late else "today"))

        events = []
        for day, name in ((today, "Today"), (tomorrow, "Tomorrow")):
            for e in days.get(str(day), {}).get("events", []):
                if day == tomorrow or e.get("allDay") or (e.get("startMs") or 0) >= ago:
                    events.append({"title": e["title"], "time": None if e.get("allDay") or not e.get("startMs") else clock(e["startMs"]), "day": name})
        trash = None
        for n in range(8):
            due = self.pickups(today + timedelta(days=n))
            if due:
                when = "today" if n == 0 else "tomorrow" if n == 1 else (today + timedelta(days=n)).strftime("%A")
                trash = "%s %s" % (" & ".join(due).capitalize(), when)
                break
        countdown = None
        for c, n in sorted(counts, key=lambda x: x[1]):
            if 0 <= n <= 30:
                countdown = "%s %s" % (c["label"], "today" if n == 0 else "tomorrow" if n == 1 else "in %d days" % n)
                break
        mine = forecast.get(str(today)) or {}
        now = weather.get("current")
        glance_weather = now and {"temp": now.get("temperature"), "conditions": now.get("conditions"), "icon": now.get("icon"),
                                  "high": mine.get("high"), "low": mine.get("low")}
        alerts = [{"id": a["id"], "text": a.get("headline", a["event"])[:120]} for a in bad]
        alerts += [{"id": "note-%s" % n["createdAt"], "text": n["text"].lstrip("! ")} for n in urgents]
        return {"line": line[:2],
                "glance": {"events": events[:5], "games": [text for _, text, _ in live + soon + done][:6], "trash": trash, "countdown": countdown,
                           "note": notes[0]["text"].lstrip("! ") if notes else None, "weather": glance_weather or None},
                "alerts": alerts}
