"""Flights: a map of planes nearby and read-only JSON for the home network."""

from __future__ import annotations

import gzip
import json
import logging
import os
import re
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from lookups import Lookups
from sky import Sky

log = logging.getLogger("server")
WEB = Path(__file__).parent / "web"
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".svg": "image/svg+xml", ".png": "image/png"}
STATIC = {"/" + p.relative_to(WEB).as_posix(): p for p in WEB.rglob("*") if p.suffix in TYPES}
STATIC["/"] = WEB / "index.html"


def config(env=os.environ):
    lat, lon = float(env["LATITUDE"]), float(env["LONGITUDE"])
    if not (-85 <= lat <= 85 and -180 <= lon <= 180):
        raise ValueError("LATITUDE or LONGITUDE is out of range")
    frames = (env.get("FRAME_ANCESTORS") or "").split()
    for f in frames:
        if not re.fullmatch(r"https?://[A-Za-z0-9.-]+(:\d+)?", f):
            raise ValueError(f"FRAME_ANCESTORS: {f} is not an address like http://10.0.0.5:8101")
    return SimpleNamespace(lat=lat, lon=lon, radius=min(200, max(5, round(float(env.get("RADIUS_KM") or 50)))), frames=frames,
                           port=int(env.get("PORT") or 8104))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None


OPENER = urllib.request.build_opener(NoRedirect)


def download(url: str, limit: int = 5_000_000) -> bytes:
    with OPENER.open(urllib.request.Request(url, headers={"User-Agent": "flights-home-display/1.0"}), timeout=10) as r:
        body = r.read(limit + 1)
    if len(body) > limit:
        raise ValueError("reply is too big")
    return body


class App:
    def __init__(self, cfg, planes=lambda url: json.loads(download(url)), lookup=download):
        self.cfg = cfg
        self.sky, self.look = Sky(cfg, planes), Lookups(lookup)

    def start(self):
        self.sky.start()
        self.look.start()

    def view(self) -> dict:
        d = self.sky.view()
        flying = [p for p in d["planes"] if not p["on_ground"]]
        for i, p in enumerate(flying[:10]):
            self.ask(p, photo=i < 5)
        d["planes"] = [self.known(p) for p in d["planes"]]
        return d

    def ask(self, p, photo=True):
        self.look.want("route", p["callsign"])
        self.look.want("aircraft", p["id"])
        if photo:
            self.look.want("photo", p["id"])

    def known(self, p) -> dict:
        r, photo = self.look.get("route", p["callsign"]) or {}, self.look.get("photo", p["id"])
        return {**p, "airline": r.get("airline"), "origin": r.get("origin"), "destination": r.get("destination"), **self.path(p),
                "model": self.look.get("aircraft", p["id"]),
                "photo": photo and {"url": f"/api/photo/{p['id']}.jpg", "credit": photo["credit"], "link": photo["link"]}}

    def path(self, p):
        """path: the path flown before the trail of recent positions, as [lat, lon], or None if not known. path_takeoff: whether
        it starts with the take-off, rather than where OpenSky's receivers first heard it. A path flown under another callsign
        is an earlier flight, so it is left out."""
        t = self.look.get("track", p["id"])
        if not t or (t["callsign"] and p["callsign"] and t["callsign"] != p["callsign"]):
            return {"path": None, "path_takeoff": False}
        trail = self.sky.trails.get(p["id"]) or [[float("inf")]]
        path = [[lat, lon] for when, lat, lon in t["points"] if when < trail[0][0]] or None
        return {"path": path, "path_takeoff": bool(path and t["takeoff"])}

    # ---- answers
    def flights(self, q):
        """Every plane. ?picked=<id> keeps the chosen plane's path flown up to date."""
        if q.get("picked"):
            self.look.want("track", q["picked"])
        return {**self.view(), "home": {"lat": self.cfg.lat, "lon": self.cfg.lon}, "radius_km": self.cfg.radius}

    def one(self, plane):
        p = next((x for x in self.sky.view()["planes"] if x["id"] == plane), None)
        if p:
            self.ask(p)
            self.look.want("track", p["id"])  # only for a chosen plane: OpenSky allows few asks a day without an account
        return p and self.known(p)

    def nearest(self, q):
        """Small and already worked out, for ESP devices. Keys only change meaning if v goes up."""
        n = int(q.get("n") or 5)
        if not 1 <= n <= 10:
            raise ValueError("n is 1 to 10")
        d = self.view()
        flying = [p for p in d["planes"] if not p["on_ground"]]
        return {"v": 1, "age": d["age"], "stale": d["stale"], "count": len(flying), "planes": [{
            "cs": p["callsign"] or p["registration"], "al": (p["airline"] or "")[:24] or None, "ty": p["type"],
            "fr": p["origin"] and p["origin"]["code"], "to": p["destination"] and p["destination"]["code"], "alt": p["alt_ft"],
            "kt": p["speed_kt"], "km": p["dist_km"], "brg": p["bearing"], "dir": p["from"], "hdg": p["heading"],
            **({"id": p["id"], "by": p["photo"]["credit"][:30]} if p["photo"] else {})} for p in flying[:n]]}


def handler(app):
    csp = ("default-src 'self'; img-src 'self' data: https://tile.openstreetmap.org; style-src 'self' 'unsafe-inline'; "
           "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors " + " ".join(["'self'", *app.cfg.frames]))

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version, sys_version = "flights", ""

        def do_GET(self):
            url = urlsplit(self.path)
            q = {k: v[-1] for k, v in parse_qs(url.query).items()}
            try:
                if url.path in STATIC:
                    p = STATIC[url.path]
                    return self.reply(200, p.read_bytes(), TYPES[p.suffix])
                if m := re.fullmatch(r"/api/photo/([0-9a-f]{6})\.jpg", url.path):
                    photo, left = app.look.get("photo", m[1]), app.look.photo_left(m[1])
                    if photo:
                        return self.reply(200, photo["jpeg"], "image/jpeg", {"Cache-Control": f"private, max-age={left}"})
                    return self.json(404, {"error": "no photo"})
                if url.path == "/api/flights":
                    return self.json(200, app.flights(q))
                if m := re.fullmatch(r"/api/flights/(~?[0-9a-f]{6})", url.path):
                    p = app.one(m[1])
                    return self.json(200 if p else 404, p or {"error": "not in range"})
                if url.path == "/api/nearest":
                    return self.json(200, app.nearest(q))
                if url.path == "/api/health":
                    return self.json(200, {"ok": True, "data_age": app.sky.at and round(app.sky.clock() - app.sky.at)})
                self.json(404, {"error": "not found"})
            except ConnectionError:
                pass
            except ValueError:
                self.json(400, {"error": "bad request"})
            except Exception:
                log.exception("Request failed: %s", url.path)
                self.json(500, {"error": "something went wrong"})

        do_HEAD = do_GET

        def json(self, code, body):
            self.reply(code, json.dumps(body, separators=(",", ":")).encode(), "application/json")

        def reply(self, code, body, kind, headers=None):
            zipped = len(body) > 1500 and "gzip" in self.headers.get("Accept-Encoding", "") and not kind.startswith("image/")
            if zipped:
                body = gzip.compress(body, 5)
            self.send_response(code)
            # The map needs its referrer sent: OpenStreetMap refuses tiles without one.
            for k, v in {"Content-Type": kind, "Content-Length": len(body), "Cache-Control": "no-cache", "Vary": "Accept-Encoding",
                         "X-Content-Type-Options": "nosniff", "Referrer-Policy": "strict-origin-when-cross-origin",
                         "Content-Security-Policy": csp, **(headers or {})}.items():
                self.send_header(k, str(v))
            if zipped:
                self.send_header("Content-Encoding", "gzip")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def log_message(self, *a):
            pass

    return Handler


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    cfg = config()
    app = App(cfg)
    app.start()
    log.info("Listening on port %d, radius %d km", cfg.port, cfg.radius)
    ThreadingHTTPServer(("", cfg.port), handler(app)).serve_forever()


if __name__ == "__main__":
    main()
