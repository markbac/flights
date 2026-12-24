"""Planes nearby, from adsb.lol (or adsb.fi while adsb.lol is busy). Polls only while somebody is asking, and keeps
nothing on disk."""

from __future__ import annotations

import logging
import math
import re
import threading
import time
import urllib.error

log = logging.getLogger("sky")
EVERY = 15  # seconds between polls
QUIET = 120  # stop polling this long after the last request
FRESH, GONE = 60, 180  # seconds: normal up to the first, no planes shown after the second
TRAIL = 300
HEX = re.compile(r"~?[0-9a-f]{6}")
# Wingspans in metres, to draw each plane at a fitting size. Types not listed go by the size class they broadcast.
SPANS = {t: m for m, types in {
    80: "A388", 68: "A225 AN22", 73: "A124", 72: "B778 B779", 68.4: "B748", 64.4: "B744", 65: "A359 A35K B77W B77L", 61: "B772 B773",
    64: "A332 A333 A338 A339", 60: "A342 A343 B788 B789 B78X", 63.5: "A345 A346", 52: "MD11 C17", 48: "B762 B763 B764", 45: "A306 A310",
    42: "A400", 40: "C130 C30J", 38: "B752 B753", 36: "A318 A319 A320 A321 A19N A20N A21N B736 B737 B738 B739 B37M B38M B39M",
    35: "BCS1 BCS3 E195 E295 E290", 29: "E190 F100 B733 B734 B735 GLF5 GLEX GL5T", 28: "DH8D GLF6", 26: "E170 E75L E75S B461 B462 B463 RJ85 RJ1H",
    27: "AT75 AT76 AT72 AT45 AT43", 24: "CRJ9 CRJX CRJ7", 21: "CRJ2 E145 E135 SF34 F2TH FA7X CL60", 17: "BE20 B350 C56X C680 PC12 PC24",
    14: "C25A C25B C25C C510 C525 E55P", 11: "C172 C152 C182 P28A SR20 SR22 DA40 PA28 EC35 EC45 A109 A139", 9: "RV7 RV8 R44 R22"}.items()
    for t in types.split()}
CLASSES = {"A1": 11, "A2": 20, "A3": 35, "A4": 38, "A5": 60, "A6": 12, "A7": 12, "B1": 16, "B4": 9}
DIRS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]


def compass(bearing: float) -> str:
    return DIRS[int((bearing + 22.5) % 360 // 45)]


def number(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def whole(v):
    return None if number(v) is None else round(v)


def away(lat1, lon1, lat2, lon2) -> tuple[float, float]:
    """Distance in km and bearing in degrees from the first place to the second."""
    a, b, d = math.radians(lat1), math.radians(lat2), math.radians(lon2 - lon1)
    h = math.sin((b - a) / 2) ** 2 + math.cos(a) * math.cos(b) * math.sin(d / 2) ** 2
    turn = math.atan2(math.sin(d) * math.cos(b), math.cos(a) * math.sin(b) - math.sin(a) * math.cos(b) * math.cos(d))
    return 12742 * math.asin(math.sqrt(h)), math.degrees(turn) % 360


# Free sources with the same reply. adsb.lol allows 500 asks a day; when it says "too many" the next one is used
# until adsb.lol's limit resets.
SOURCES = (
    ("adsb.lol", "https://api.adsb.lol/v2/point/{lat}/{lon}/{nm}"),
    ("adsb.fi", "https://opendata.adsb.fi/api/v3/lat/{lat}/lon/{lon}/dist/{nm}"),
)
REST = 3600  # seconds to leave a source alone after "too many" when it doesn't say for how long


def query(lat: float, lon: float, radius_km: float, source: int = 0) -> str:
    """The address to ask. The position is rounded to about 10 km, so the circle is made 8 km bigger to still cover ours."""
    return SOURCES[source][1].format(lat=round(lat, 1), lon=round(lon, 1), nm=math.ceil((radius_km + 8) / 1.852))


def rest_for(err) -> float | None:
    """Seconds to leave a source alone after this error, or None if it wasn't a "too many requests"."""
    if not isinstance(err, urllib.error.HTTPError) or err.code != 429:
        return None
    try:
        return max(60.0, min(86400.0, float((err.headers or {}).get("x-ratelimit-reset") or REST)))
    except (TypeError, ValueError):
        return float(REST)


def parse(reply, lat: float, lon: float, radius_km: float) -> list[dict]:
    """Planes within the radius, nearest first. Anything malformed or without a recent position is left out."""
    if not isinstance(reply, dict) or not isinstance(reply.get("ac"), list):
        raise ValueError("not a reply from adsb.lol")
    out = []
    for a in reply["ac"]:
        if not isinstance(a, dict) or not HEX.fullmatch(str(a.get("hex"))):
            continue
        y, x = number(a.get("lat")), number(a.get("lon"))
        if y is None or x is None or (number(a.get("seen_pos")) or 0) > 60:
            continue
        km, bearing = away(lat, lon, y, x)
        if km > radius_km:
            continue
        ground = a.get("alt_baro") == "ground"
        text = {k: str(a.get(j) or "").strip()[:12] or None for k, j in (("callsign", "flight"), ("registration", "r"), ("type", "t"))}
        climb = number(a.get("baro_rate"))
        span = SPANS.get((text["type"] or "").upper()) or CLASSES.get(str(a.get("category")))
        out.append({"id": a["hex"], **text, "lat": round(y, 5), "lon": round(x, 5), "alt_ft": 0 if ground else whole(a.get("alt_baro")),
                    "on_ground": ground, "speed_kt": whole(a.get("gs")),
                    "climb_fpm": whole(climb if climb is not None else a.get("geom_rate")),
                    "span_m": span, "heading": whole(a.get("track") if number(a.get("track")) is not None else a.get("true_heading")),
                    "dist_km": round(km, 1), "bearing": round(bearing) % 360, "from": compass(bearing)})
    return sorted(out, key=lambda p: p["dist_km"])


class Sky(threading.Thread):
    def __init__(self, cfg, fetch, clock=time.time):
        super().__init__(name="sky", daemon=True)
        self.cfg, self.fetch, self.clock = cfg, fetch, clock
        self.cond = threading.Condition()
        self.asked = None  # when somebody last wanted planes
        self.next = 0.0
        self.at = None  # time of the last good reply
        self.fails = 0
        self.planes: list[dict] = []
        self.trails: dict[str, list] = {}
        self.resting: dict[int, float] = {}  # source -> time it may be asked again

    def due(self):
        """Seconds until the next poll, or None while nobody is asking."""
        now = self.clock()
        if self.asked is None or now - self.asked > QUIET:
            return None
        return self.next - now

    def run(self):
        while True:
            with self.cond:
                wait = self.due()
                if wait is None or wait > 0:
                    self.cond.wait(wait)
                    continue
            self.poll()

    def ask(self):
        """The reply from the first source that isn't resting. Raises the last error if none answers."""
        now, last = self.clock(), None
        ready = [i for i in range(len(SOURCES)) if self.resting.get(i, 0) <= now] or [min(self.resting, key=self.resting.get)]
        for i in ready:
            try:
                return parse(self.fetch(query(self.cfg.lat, self.cfg.lon, self.cfg.radius, i)), self.cfg.lat, self.cfg.lon,
                             self.cfg.radius)
            except Exception as e:
                rest, last = rest_for(e), e
                if rest is not None:
                    self.resting[i] = now + rest
                    log.warning("%s says too many requests; leaving it for %d min", SOURCES[i][0], rest // 60)
        raise last

    def poll(self):
        try:
            planes = self.ask()
        except Exception as e:  # the source can be down in any number of ways
            with self.cond:
                self.fails += 1
                wait = min(300, EVERY * 2 ** min(self.fails, 6))
                self.next = self.clock() + wait
                self.cond.notify_all()
            log.warning("No flight data, trying again in %d s: %s", wait, e)
            return
        with self.cond:
            now = self.clock()
            old = self.trails if self.at is not None and now - self.at <= FRESH else {}
            self.trails = {p["id"]: [x for x in old.get(p["id"], []) if now - x[0] <= TRAIL]
                           + [(now, round(p["lat"], 4), round(p["lon"], 4))] for p in planes}
            self.planes, self.at, self.fails, self.next = planes, now, 0, now + EVERY
            self.cond.notify_all()

    def view(self, wait=True) -> dict:
        """What is known now. After a quiet spell it waits a few seconds for fresh positions."""
        with self.cond:
            self.asked = self.clock()
            self.cond.notify_all()

            def ready():
                return self.fails or (self.at is not None and self.clock() - self.at <= 2 * EVERY)
            if wait:
                self.cond.wait_for(ready, 5)
            age = None if self.at is None else max(0, self.clock() - self.at)
            planes = [] if age is None or age > GONE else [
                {**p, "trail": [[x[1], x[2]] for x in self.trails.get(p["id"], [])]} for p in self.planes]
            return {"at": None if self.at is None else int(self.at), "age": None if age is None else round(age),
                    "stale": age is None or age > FRESH, "planes": planes}
