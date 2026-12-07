"""What the family dashboard knows about today (calendar, trash, countdowns, notes, weather), boiled down for the TVs.

Today(base).refresh() fetches the dashboard's JSON endpoints and keeps the last good answer of each;
Today(base).now() turns what it holds into the short line shown under a song, the glance screen, and urgent alerts.
"""
import json
import urllib.request
from datetime import date, datetime, timedelta

ENDPOINTS = ("calendar", "trash", "countdowns", "notes", "weather")
BAD = ("Extreme", "Severe")     # weather alert severities that are worth interrupting for


def clock(ms):
    """5 pm, 6:15 pm"""
    t = datetime.fromtimestamp(ms / 1000)
    return "%d%s %s" % (t.hour % 12 or 12, ":%02d" % t.minute if t.minute else "", "pm" if t.hour >= 12 else "am")


def urgent(text):
    return text.startswith("!")


class Today:
    def __init__(self, base):
        self.base = base.rstrip("/")
        self.data = {}          # endpoint -> its last good answer

    def refresh(self):
        """Fetch every endpoint. One that fails keeps its old data; this never raises."""
        for name in ENDPOINTS:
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
        line = []

        if bad:
            line.append(bad[0]["event"])
        if urgents:
            line.append(urgents[0]["text"].lstrip("! ")[:60])
        ago, soon = (at - timedelta(minutes=15)).timestamp() * 1000, (at + timedelta(hours=3)).timestamp() * 1000
        coming = sorted((e for e in days.get(str(today), {}).get("events", [])
                         if not e.get("allDay") and e.get("startMs") and ago <= e["startMs"] <= soon), key=lambda e: e["startMs"])
        if coming:
            line.append("%s at %s" % (coming[0]["title"], clock(coming[0]["startMs"])))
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
                "glance": {"events": events[:5], "trash": trash, "countdown": countdown,
                           "note": notes[0]["text"].lstrip("! ") if notes else None, "weather": glance_weather or None},
                "alerts": alerts}
