"""Routes and aircraft from adsbdb.com, photos from planespotters.net and the path flown from the OpenSky Network, looked up
in the background.

Answers live in memory for a limited time. Photos are kept for five minutes at most, and always with their credit.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.error
from collections import OrderedDict, deque
from urllib.parse import urlsplit

from sky import number

log = logging.getLogger("lookups")
DAY, HOUR, SOON = 86400, 3600, 300
PHOTO_LIFE, PHOTO_AGAIN = 300, 270
MOST, MOST_PHOTOS, MOST_WAITING = 2000, 60, 200
JPEG_LIMIT = 500_000
KEYS = {"route": re.compile(r"[A-Z0-9]{2,8}"), "aircraft": re.compile(r"[0-9a-f]{6}"), "photo": re.compile(r"[0-9a-f]{6}"),
        "track": re.compile(r"[0-9a-f]{6}")}
# Seconds an answer lasts and when to ask again, and when to ask again after finding nothing. Paths grow as the plane flies.
LIVES = {"photo": (PHOTO_LIFE, PHOTO_AGAIN, HOUR), "track": (600, 90, 600)}
TRACK_POINTS = 400  # at most, along the path flown
TRACK_OLD = 1800  # seconds: a path that ended longer ago is an earlier flight
TAKEOFF = 1000  # metres: a path starting this low starts with the take-off


class Lookups:
    def __init__(self, fetch, clock=time.time):
        self.fetch, self.clock = fetch, clock
        self.cond = threading.Condition()
        self.cache: OrderedDict = OrderedDict()  # (kind, key): [answer, when it runs out, when to ask again]
        self.waiting: deque = deque()
        self.busy: set = set()
        self.resting: dict = {}  # kind -> time it may be asked again, after "too many requests"

    def start(self, workers=3):
        for i in range(workers):
            threading.Thread(target=self._run, name=f"lookups-{i}", daemon=True).start()

    def _run(self):
        while True:
            if not self.step():
                with self.cond:
                    self._tidy()
                    if not self.waiting:
                        self.cond.wait(15)

    def want(self, kind: str, key) -> None:
        """Ask for something to be looked up, unless it is known or on its way."""
        if not key or not KEYS[kind].fullmatch(key):
            return
        k = (kind, key)
        with self.cond:
            e = self.cache.get(k)
            if (e and self.clock() < e[2]) or k in self.busy or len(self.waiting) >= MOST_WAITING \
                    or self.clock() < self.resting.get(kind, 0):
                return
            self.busy.add(k)
            self.waiting.append(k)
            self.cond.notify()

    def get(self, kind: str, key):
        with self.cond:
            e = self.cache.get((kind, key))
            return e[0] if e and self.clock() < e[1] else None

    def step(self) -> bool:
        """Do one waiting lookup. False if there was nothing to do."""
        with self.cond:
            if not self.waiting:
                return False
            k = self.waiting.popleft()
        answer, failed = None, False
        try:
            answer = getattr(self, "_" + k[0])(k[1])
        except urllib.error.HTTPError as e:
            failed = e.code != 404
            if e.code == 429:
                with self.cond:
                    self.resting[k[0]] = self.clock() + HOUR
                log.warning("%s lookups say too many requests; leaving them for an hour", k[0])
        except Exception as e:
            failed = True
            log.info("%s lookup failed: %s", k[0], e)
        with self.cond:
            now, old = self.clock(), self.cache.get(k)
            life, again, nothing = LIVES.get(k[0], (DAY, DAY, HOUR))
            if answer is not None:
                self.cache[k] = [answer, now + life, now + again]
            elif old and old[0] is not None and now < old[1]:
                old[2] = now + (SOON if failed else nothing)  # keep it for the rest of its time, and no longer
            else:
                self.cache[k] = [None, now, now + (SOON if failed else nothing)]
            self.cache.move_to_end(k)
            self.busy.discard(k)
            self._tidy()
        return True

    def _tidy(self):
        now = self.clock()
        for k, e in list(self.cache.items()):
            if now >= e[1]:
                e[0] = None  # frees the photo
                if now >= e[2]:
                    del self.cache[k]
        photos = [k for k in self.cache if k[0] == "photo"]
        for k in photos[:max(0, len(photos) - MOST_PHOTOS)]:
            del self.cache[k]
        while len(self.cache) > MOST:
            self.cache.popitem(last=False)

    # ---- the sources. Each gives None when there is nothing to find
    def _json(self, url):
        return json.loads(self.fetch(url, 1_000_000))

    def _route(self, callsign):
        got = self._json(f"https://api.adsbdb.com/v0/callsign/{callsign}")["response"]
        r = got.get("flightroute") if isinstance(got, dict) else None
        if not r:
            return None

        def place(p):
            p = p or {}
            code = p.get("iata_code") or p.get("icao_code")
            lat, lon = number(p.get("latitude")), number(p.get("longitude"))
            known = lat is not None and lon is not None
            return {"code": code, "city": p.get("municipality") or p.get("name") or code, "lat": round(lat, 4) if known else None,
                    "lon": round(lon, 4) if known else None} if code else None
        return {"airline": (r.get("airline") or {}).get("name"), "origin": place(r.get("origin")),
                "destination": place(r.get("destination"))}

    def _aircraft(self, plane):
        got = self._json(f"https://api.adsbdb.com/v0/aircraft/{plane}")["response"]
        a = got.get("aircraft") if isinstance(got, dict) else None
        return " ".join(x for x in ((a.get("manufacturer") or "").removesuffix(" Company"), a.get("type")) if x) or None if a else None

    def _photo(self, plane):
        photos = self._json(f"https://api.planespotters.net/pub/photos/hex/{plane}").get("photos")
        if not photos:
            return None
        p = photos[0]
        src, credit, link = p["thumbnail_large"]["src"], (p.get("photographer") or "").strip(), p.get("link") or ""
        at = urlsplit(src)
        if at.scheme != "https" or not (at.hostname or "").endswith(".plnspttrs.net") or not credit \
                or not link.startswith("https://www.planespotters.net/"):
            return None
        jpeg = self.fetch(src, JPEG_LIMIT)
        return {"jpeg": jpeg, "credit": credit[:60], "link": link} if jpeg.startswith(b"\xff\xd8\xff") else None

    def _track(self, plane):
        """Where the plane has been on its latest flight, as [time, lat, lon], oldest first. OpenSky's own receivers don't
        cover everywhere, so the path can start late or have gaps."""
        got = self._json(f"https://opensky-network.org/api/tracks/all?icao24={plane}&time=0")
        if not isinstance(got, dict) or not isinstance(got.get("path"), list) or (number(got.get("endTime")) or 0) < self.clock() - TRACK_OLD:
            return None
        points, takeoff = [], None
        for x in got["path"]:
            if isinstance(x, list) and len(x) >= 3 and all(number(v) is not None for v in x[:3]) \
                    and -90 <= x[1] <= 90 and -180 <= x[2] <= 180 and (not points or x[0] > points[-1][0]):
                points.append([x[0], round(x[1], 4), round(x[2], 4)])
                if takeoff is None:
                    alt = number(x[3]) if len(x) > 3 else None
                    takeoff = bool(len(x) > 5 and x[5] is True or alt is not None and alt <= TAKEOFF)
        if len(points) > TRACK_POINTS:
            step = len(points) / (TRACK_POINTS - 1)
            points = [points[int(i * step)] for i in range(TRACK_POINTS - 1)] + [points[-1]]
        callsign = str(got.get("callsign") or "").strip()[:12] or None
        return {"callsign": callsign, "points": points, "takeoff": takeoff} if points else None

    def photo_left(self, plane) -> int:
        """Seconds a photo may still be kept."""
        with self.cond:
            e = self.cache.get(("photo", plane))
            return max(0, int(e[1] - self.clock())) if e else 0
