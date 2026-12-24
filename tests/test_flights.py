"""python tests/test_flights.py"""
import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent.parent / "app"))
import lookups  # noqa: E402
import server  # noqa: E402
import sky  # noqa: E402

LAT, LON = 10.04, 20.04  # made up, in the middle of nowhere


def ac(i=1, dlat=0.05, **k):
    return {"hex": f"40000{i}", "flight": "TST12  ", "r": "G-TEST", "t": "A320", "alt_baro": 12000, "gs": 310.4, "track": 120.4,
            "baro_rate": -64, "lat": LAT + dlat, "lon": LON, "seen_pos": 1, **k}


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


class Parsing(unittest.TestCase):
    def test_fields(self):
        p = sky.parse({"ac": [ac()]}, LAT, LON, 50)[0]
        self.assertEqual((p["id"], p["callsign"], p["alt_ft"], p["on_ground"], p["speed_kt"], p["heading"], p["from"]),
                         ("400001", "TST12", 12000, False, 310, 120, "N"))
        self.assertAlmostEqual(p["dist_km"], 5.6, 1)
        self.assertEqual(p["bearing"], 0)

    def test_odd_planes(self):
        got = sky.parse({"ac": [ac(1, alt_baro="ground"), ac(2, flight="   ", alt_baro=None), {"hex": "400003"}, None, ac(4, lat="x"),
                                ac(5, hex="../x"), ac(6, seen_pos=90), ac(7, gs=None, track=None)]}, LAT, LON, 50)
        self.assertEqual([p["id"] for p in got], ["400001", "400002", "400007"])
        self.assertEqual((got[0]["on_ground"], got[0]["alt_ft"]), (True, 0))
        self.assertEqual((got[1]["callsign"], got[1]["alt_ft"]), (None, None))
        self.assertEqual((got[2]["speed_kt"], got[2]["heading"]), (None, None))

    def test_nearest_first_and_exact_radius(self):
        got = sky.parse({"ac": [ac(1, 0.4), ac(2, 0.1), ac(3, 0.46)]}, LAT, LON, 50)
        self.assertEqual([p["id"] for p in got], ["400002", "400001"])

    def test_wingspan(self):
        got = sky.parse({"ac": [ac(1, t="C172"), ac(2, t="A388", category="A5"), ac(3, t="ZZZZ", category="A5"), ac(4, t=None),
                                ac(5, t="ZZZZ", category=["x"])]}, LAT, LON, 50)
        self.assertEqual([p["span_m"] for p in got], [11, 80, 60, None, None])
        self.assertTrue(all(9 <= m <= 80 for m in sky.SPANS.values()))

    def test_compass(self):
        self.assertEqual([sky.compass(x) for x in (0, 22, 23, 180, 315, 337, 338, 359.9)],
                         ["N", "N", "NE", "S", "NW", "NW", "N", "N"])

    def test_position_sent_is_rounded_and_still_covers_the_circle(self):
        self.assertEqual(sky.query(10.0499, 20.0499, 50), "https://api.adsb.lol/v2/point/10.0/20.0/32")

    def test_not_a_reply(self):
        for bad in ({}, {"ac": None}, []):
            with self.assertRaises(ValueError):
                sky.parse(bad, LAT, LON, 50)


class Polling(unittest.TestCase):
    def setUp(self):
        self.clock, self.asked, self.reply = Clock(), [], {"ac": [ac()]}

        def fetch(url):
            self.asked.append(url)
            if isinstance(self.reply, Exception):
                raise self.reply
            return self.reply
        self.sky = sky.Sky(SimpleNamespace(lat=LAT, lon=LON, radius=50), fetch, self.clock)

    def test_only_polls_while_asked(self):
        self.assertIsNone(self.sky.due())
        self.sky.view(wait=False)
        self.assertLessEqual(self.sky.due(), 0)
        self.sky.poll()
        self.assertEqual(self.sky.due(), 15)
        for _ in range(5):
            self.sky.view(wait=False)
        self.assertEqual(self.sky.due(), 15)
        self.clock.t += 121
        self.assertIsNone(self.sky.due())

    def test_waits_longer_after_errors(self):
        self.reply = OSError("down")
        waits = []
        for _ in range(7):
            self.sky.view(wait=False)
            self.sky.poll()
            waits.append(self.sky.due())
        self.assertEqual(waits, [30, 60, 120, 240, 300, 300, 300])
        self.reply = {"ac": []}
        self.sky.poll()
        self.assertEqual(self.sky.due(), 15)

    def test_uses_the_next_source_while_one_is_busy(self):
        import urllib.error
        busy = urllib.error.HTTPError("u", 429, "Too Many Requests", {"x-ratelimit-reset": "600"}, None)

        def fetch(url):
            self.asked.append(url)
            if "adsb.lol" in url:
                raise busy
            return {"ac": [ac()]}
        self.sky.fetch = fetch
        self.sky.view(wait=False)
        self.sky.poll()
        self.assertEqual(len(self.sky.view(False)["planes"]), 1)
        self.assertEqual(["adsb.lol" in u for u in self.asked], [True, False])
        self.clock.t += 15
        self.sky.poll()  # adsb.lol is left alone until its limit resets
        self.assertEqual(["adsb.lol" in u for u in self.asked], [True, False, False])
        self.clock.t += 600
        self.sky.poll()
        self.assertTrue("adsb.lol" in self.asked[3])

    def test_ages(self):
        self.assertEqual([self.sky.view(False)[k] for k in ("at", "stale", "planes")], [None, True, []])
        self.sky.poll()
        got = []
        for age in (0, 60, 61, 180, 181):
            self.clock.t = self.sky.at + age
            v = self.sky.view(False)
            got.append((v["stale"], len(v["planes"])))
        self.assertEqual(got, [(False, 1), (False, 1), (True, 1), (True, 1), (True, 0)])

    def test_trails(self):
        for i in range(30):
            self.reply = {"ac": [ac(1, 0.01 * i)]}
            self.sky.poll()
            self.clock.t += 15
        trail = self.sky.view(False)["planes"][0]["trail"]
        self.assertEqual(len(trail), 21)  # five minutes
        self.assertEqual(trail[-1], [round(LAT + 0.29, 4), round(LON, 4)])
        self.clock.t += 200
        self.sky.poll()
        self.assertEqual(len(self.sky.view(False)["planes"][0]["trail"]), 1)

    def test_first_request_waits_for_data_but_not_when_down(self):
        self.sky.start()
        self.assertEqual(len(self.sky.view()["planes"]), 1)
        self.sky.fails = 1
        self.sky.at = None
        self.assertEqual(self.sky.view()["planes"], [])


ROUTE = {"response": {"flightroute": {"airline": {"name": "Example Air"}, "origin": {"iata_code": "AAA", "municipality": "Aville",
                                                                 "latitude": 11.12341, "longitude": -20.5},
                                      "destination": {"iata_code": "", "icao_code": "BBBB", "municipality": "Btown"}}}}
PHOTO = {"photos": [{"thumbnail_large": {"src": "https://t.plnspttrs.net/1/2_280.jpg"}, "photographer": "A <b>Person</b>",
                     "link": "https://www.planespotters.net/photo/2/x?utm_source=api"}]}
JPEG = b"\xff\xd8\xff" + b"0" * 100


def track(end, callsign="TST12   ", n=3):
    """An OpenSky path that ended at this time: n points, a minute apart, with an odd one and one out of order."""
    path = [[end - 60 * (n - 1 - i), LAT - 1 + i * 0.01, LON + 0.123456, 3000, 90, False] for i in range(n)]
    return {"icao24": "400001", "callsign": callsign, "startTime": path[0][0], "endTime": end,
            "path": [path[0], [end, None, 1, 0, 0, False], "x", [path[0][0] - 5, 1, 1], *path[1:]]}


def http(code):
    return urllib.error.HTTPError("https://x", code, "", {}, None)


class LookingUp(unittest.TestCase):
    def setUp(self):
        self.clock, self.asked = Clock(), []
        self.replies = {"callsign": ROUTE, "photos/hex": PHOTO, "plnspttrs": JPEG,
                        "aircraft": {"response": {"aircraft": {"manufacturer": "Airbus", "type": "A320 214"}}}}
        self.look = lookups.Lookups(self.fetch, self.clock)

    def fetch(self, url, limit=0):
        self.asked.append(url)
        r = next(v for k, v in self.replies.items() if k in url)
        if isinstance(r, Exception):
            raise r
        return r if isinstance(r, bytes) else json.dumps(r).encode()

    def run_all(self):
        while self.look.step():
            pass

    def test_found(self):
        for kind, key in (("route", "TST12"), ("aircraft", "400001"), ("photo", "400001")):
            self.assertIsNone(self.look.get(kind, key))
            self.look.want(kind, key)
            self.look.want(kind, key)  # once is enough
        self.run_all()
        self.assertEqual(len(self.asked), 4)
        self.assertEqual(self.look.get("route", "TST12"), {"airline": "Example Air", "origin": {"code": "AAA", "city": "Aville", "lat": 11.1234,
                                                                                                  "lon": -20.5},
                                                           "destination": {"code": "BBBB", "city": "Btown", "lat": None,
                                                                           "lon": None}})
        self.assertEqual(self.look.get("aircraft", "400001"), "Airbus A320 214")
        self.assertEqual(self.look.get("photo", "400001")["jpeg"], JPEG)

    def tries(self, kind, after):
        """Whether asking again after this many seconds makes a new request."""
        self.look.want(kind, "400001")
        self.run_all()
        n = len(self.asked)
        self.clock.t += after
        self.look.want(kind, "400001")
        self.run_all()
        return len(self.asked) > n

    def test_path_flown(self):
        self.replies["opensky"] = track(self.clock.t - 100)
        self.look.want("track", "400001")
        self.run_all()
        self.assertIn("opensky-network.org/api/tracks/all?icao24=400001&time=0", self.asked[0])
        t = self.look.get("track", "400001")
        self.assertEqual((t["callsign"], t["takeoff"]), ("TST12", False))
        self.assertEqual([x[0] for x in t["points"]], [self.clock.t - 220, self.clock.t - 160, self.clock.t - 100])
        self.assertEqual(t["points"][0][1:], [round(LAT - 1, 4), round(LON + 0.123456, 4)])
        self.assertFalse(self.tries("track", 80))
        self.assertTrue(self.tries("track", 91))  # it grows as the plane flies

    def test_path_flown_from_the_ground(self):
        self.replies["opensky"] = r = track(self.clock.t)
        r["path"][0][3] = 300
        self.look.want("track", "400001")
        self.run_all()
        self.assertTrue(self.look.get("track", "400001")["takeoff"])

    def test_path_flown_limits(self):
        self.replies["opensky"] = track(self.clock.t - 1801)  # an earlier flight
        self.look.want("track", "400001")
        self.run_all()
        self.assertIsNone(self.look.get("track", "400001"))
        self.clock.t += 601
        self.replies["opensky"] = track(self.clock.t, n=1000)
        self.look.want("track", "400001")
        self.run_all()
        points = self.look.get("track", "400001")["points"]
        self.assertEqual((len(points), points[-1][0]), (lookups.TRACK_POINTS, self.clock.t))

    def test_path_flown_too_many_requests(self):
        self.replies["opensky"] = http(429)
        self.look.want("track", "400001")
        self.run_all()
        n = len(self.asked)
        self.clock.t += 3500
        self.look.want("track", "400002")
        self.run_all()
        self.assertEqual(len(self.asked), n)  # leaves OpenSky alone for an hour
        self.look.want("route", "TST12")  # other lookups carry on
        self.run_all()
        self.assertEqual(len(self.asked), n + 1)

    def test_how_long_answers_last(self):
        self.assertFalse(self.tries("aircraft", 86000))
        self.assertTrue(self.tries("aircraft", 86401))
        self.replies["aircraft"] = http(404)
        self.clock.t += 86401
        self.assertFalse(self.tries("aircraft", 3500))
        self.assertTrue(self.tries("aircraft", 3601))
        self.clock.t += 3601
        self.replies["aircraft"] = http(500)
        self.assertFalse(self.tries("aircraft", 290))
        self.assertTrue(self.tries("aircraft", 301))

    def test_photos_last_five_minutes(self):
        self.look.want("photo", "400001")
        self.run_all()
        self.clock.t += 280
        self.look.want("photo", "400001")  # still in use, so fetched again before it runs out
        self.assertIsNotNone(self.look.get("photo", "400001"))
        self.run_all()
        self.assertEqual(len(self.asked), 4)
        self.clock.t += 299
        self.assertIsNotNone(self.look.get("photo", "400001"))
        self.clock.t += 2
        self.assertIsNone(self.look.get("photo", "400001"))
        self.look.want("route", "TST12")
        self.run_all()
        self.assertFalse(any(k[0] == "photo" for k in self.look.cache))  # not even kept in memory

    def test_a_failed_refresh_does_not_extend_a_photo(self):
        self.look.want("photo", "400001")
        self.run_all()
        self.replies["photos/hex"] = http(500)
        self.clock.t += 280
        self.look.want("photo", "400001")
        self.run_all()
        self.clock.t += 21
        self.assertIsNone(self.look.get("photo", "400001"))

    def test_photos_refused(self):
        for change in ({"thumbnail_large": {"src": "https://evil.example/a.jpg"}}, {"photographer": ""},
                       {"thumbnail_large": {"src": "http://10.0.0.1/.plnspttrs.net/"}}):
            self.setUp()
            self.replies["photos/hex"] = {"photos": [{**PHOTO["photos"][0], **change}]}
            self.look.want("photo", "400001")
            self.run_all()
            self.assertIsNone(self.look.get("photo", "400001"))
            self.assertEqual(len(self.asked), 1)
        self.setUp()
        self.replies["plnspttrs"] = b"<html>"
        self.look.want("photo", "400001")
        self.run_all()
        self.assertIsNone(self.look.get("photo", "400001"))

    def test_odd_keys_never_go_into_an_address(self):
        for kind, key in (("route", "A/../B"), ("route", None), ("aircraft", "~400001"), ("photo", "x?y")):
            self.look.want(kind, key)
        self.run_all()
        self.assertEqual(self.asked, [])

    def test_limits(self):
        for i in range(2100):
            self.look.want("route", f"T{i}")
            self.look.step()
        self.assertLessEqual(len(self.look.cache), 2000)
        for i in range(70):
            self.look.want("photo", f"{i:06x}")
            self.look.step()
        self.assertLessEqual(sum(k[0] == "photo" for k in self.look.cache), 60)


class Web(unittest.TestCase):
    def setUp(self):
        self.reply = {"ac": [ac(i, 0.02 * i, flight=f"TST{i}") for i in range(1, 9)] + [ac(9, 0.001, alt_baro="ground")]}
        cfg = server.config({"LATITUDE": str(LAT), "LONGITUDE": str(LON), "FRAME_ANCESTORS": "http://board.test http://10.1.1.1:8101"})
        self.app = server.App(cfg, lambda url: self.reply, LookingUp.fetch.__get__(self))
        self.asked, self.replies = [], {"callsign": ROUTE, "photos/hex": PHOTO, "plnspttrs": JPEG, "aircraft": http(404)}
        self.app.sky.poll()
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), server.handler(self.app))
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)

    def get(self, path):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.http.server_port}{path}", timeout=5) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.headers, e.read()

    def json(self, path):
        return json.loads(self.get(path)[2])

    def test_flights(self):
        d = self.json("/api/flights")
        self.assertEqual((len(d["planes"]), d["stale"], d["radius_km"], d["home"]), (9, False, 50, {"lat": LAT, "lon": LON}))
        self.assertIsNone(d["planes"][1]["airline"])  # looked up in the background, not waited for
        self.assertEqual(self.asked, [])
        while self.app.look.step():
            pass
        p = self.json("/api/flights")["planes"][1]
        self.assertEqual((p["airline"], p["origin"]["city"], p["model"], p["photo"]["url"]),
                         ("Example Air", "Aville", None, "/api/photo/400001.jpg"))
        self.assertTrue(p["photo"]["credit"] and p["photo"]["link"])
        self.assertEqual(sum("photos/hex" in u for u in self.asked), 5)

    def test_one_plane(self):
        self.assertEqual(self.json("/api/flights/400008")["callsign"], "TST8")
        while self.app.look.step():
            pass
        self.assertIsNotNone(self.json("/api/flights/400008")["photo"])
        self.assertEqual(self.get("/api/flights/abcdef")[0], 404)

    def test_path_flown(self):
        import time
        self.assertIsNone(self.json("/api/flights")["planes"][1]["path"])
        self.replies["opensky"] = track(time.time() + 30, callsign="TST1")  # it carries on into the trail
        self.json("/api/flights/400001")
        while self.app.look.step():
            pass
        p = self.json("/api/flights")["planes"][1]
        self.assertEqual(p["path"], [[round(LAT - 1, 4), round(LON + 0.1235, 4)], [round(LAT - 0.99, 4), round(LON + 0.1235, 4)]])
        self.assertEqual((len(p["trail"]), p["path_takeoff"]), (1, False))
        self.assertTrue(any("opensky" in u for u in self.asked))
        self.replies["opensky"] = track(time.time(), callsign="OTHER1")  # the plane's flight before this one
        self.app.look.cache.clear()
        self.json("/api/flights?picked=400001")
        while self.app.look.step():
            pass
        self.assertIsNone(self.json("/api/flights")["planes"][1]["path"])
        self.assertIsNone(self.json("/api/flights?picked=../x")["planes"][1]["path"])

    def test_photo(self):
        self.assertEqual(self.get("/api/photo/400001.jpg")[0], 404)
        self.app.look.want("photo", "400001")
        self.app.look.step()
        code, head, body = self.get("/api/photo/400001.jpg")
        self.assertEqual((code, head["Content-Type"], body), (200, "image/jpeg", JPEG))
        self.assertLessEqual(int(head["Cache-Control"].split("max-age=")[1]), 300)

    def test_nearest(self):
        self.json("/api/flights")
        while self.app.look.step():
            pass
        body = self.get("/api/nearest")[2]
        d = json.loads(body)
        self.assertLess(len(body), 1500)
        self.assertEqual((d["v"], d["count"], len(d["planes"]), d["stale"]), (1, 8, 5, False))  # none on the ground
        p = d["planes"][0]
        self.assertEqual((p["cs"], p["al"], p["fr"], p["to"], p["alt"], p["kt"], p["dir"], p["id"]),
                         ("TST1", "Example Air", "AAA", "BBBB", 12000, 310, "N", "400001"))
        self.assertEqual(len(self.json("/api/nearest?n=8")["planes"]), 8)
        for bad in ("0", "11", "x"):
            self.assertEqual(self.get("/api/nearest?n=" + bad)[0], 400)

    def test_page_headers(self):
        code, head, _ = self.get("/")
        self.assertEqual(code, 200)
        self.assertIn("frame-ancestors 'self' http://board.test http://10.1.1.1:8101", head["Content-Security-Policy"])
        self.assertEqual(head["Referrer-Policy"], "strict-origin-when-cross-origin")
        self.assertEqual(self.get("/../server.py")[0], 404)
        self.assertEqual(self.get("/api/health")[0], 200)

    def test_settings(self):
        env = {"LATITUDE": "1", "LONGITUDE": "2"}
        self.assertEqual(server.config({**env, "RADIUS_KM": "999"}).radius, 200)
        self.assertEqual(server.config(env).radius, 50)
        for bad in ({"LATITUDE": "91"}, {"FRAME_ANCESTORS": "http://a; script-src *"}):
            with self.assertRaises(ValueError):
                server.config({**env, **bad})


if __name__ == "__main__":
    unittest.main()
