# Flights service: design

Date: 2026-12-24. Status: approved 2026-12-24. Size: project.

## Why

Flights are wanted on LumaBoard now and on ESP32 displays later, and homelab-unified has its own version. One small
service should fetch and work out the data, and each display should only draw it. Displays should not depend on each
other.

## Goals

- Show planes near home on a live map that works on the wall screen, a phone and a PC.
- Give LumaBoard a "nearest plane" card and a full-screen map.
- Show a photo of the plane as soon as it is tapped, because it was found in the background.
- Give ESP devices a small reply that needs no calculation.
- Need no account or key.

## Not included

- History. Nothing about flights is written to disk.
- Alerts and an ADS-B receiver.
- Making photos smaller for ESP devices. They can use the photo as it is (420 pixels wide or less).
- Changing homelab-unified or the existing ESP32 weather display. Both can move over later.

## What would make it a failure

- The board becoming slow or showing errors because the flights service or adsb.lol is down.
- Old positions shown as if they were live.

## Approaches

| Approach | Trade-off |
|---|---|
| **A small service of its own (picked)** | Any display can use it and none depends on another. One more container to run. |
| Inside LumaBoard | Nothing new to run, but ESP devices would depend on the board. The user rejected this. |
| homelab-unified's `/api/flights` | Already written, but needs an OpenSky account, isn't working now (no location set), and ties displays to an admin tool. |

## Data sources

- **Positions:** adsb.lol, `https://api.adsb.lol/v2/point/<lat>/<lon>/<radius nm>`. No key. Checked from 195 on
  2026-12-24. Data licence ODbL, so the map credits adsb.lol. It refuses HTTP/1.0.
- **Routes and aircraft:** adsbdb.com, looked up by callsign and by aircraft address. Routes go by callsign and are
  sometimes wrong or missing, so a missing route is normal and is shown as nothing.
- **Registration:** use adsb.lol's when it has one. A check on 2026-12-24 found adsbdb still listing an aircraft's old
  registration.
- **Photos:** planespotters.net, looked up by aircraft address. No key. Checked from 195 on 2026-12-24 (0.15 seconds). The
  photographer's name and a link to the photo's page are always shown with it.
- **Map background:** OpenStreetMap tiles, credited on the map. Leaflet is served by this service, not a CDN.

## Privacy

adsb.lol gets the position rounded to 0.1 degree (about 10 km), as Weather Station does. The service asks for a slightly
larger circle, then works out distance and bearing from the exact position, which stays in `.env` on 195. The exact
position is never committed, and neither are real coordinates in tests or examples.

## The service

Python with only the standard library, in the same style as Weather Station. Code in `D:\MyStuff\flights`, stack
`/opt/stacks/flights`, port 8104, read-only container, non-root user, no login, home network only.

Settings in `.env`: `LATITUDE`, `LONGITUDE`, `RADIUS_KM` (default 50, limits 5 to 200), `TZ`, and `FRAME_ANCESTORS`, the
pages allowed to show the map inside them (the board's addresses).

**Fetching.** One background thread asks adsb.lol every 15 seconds, but only while something has asked for flights in the
last 2 minutes. However many displays there are, adsb.lol sees one request at a time. After an error it waits longer each
time, up to 5 minutes. The first request after a quiet spell waits up to 5 seconds for fresh data.

**Trails.** Positions from the last 5 minutes are kept in memory for planes still in range. They start again after a
restart or a quiet spell.

**Lookups.** Routes and aircraft details are fetched in the background for the nearest 10 planes and any plane tapped.
They never delay a reply. Found answers are kept in memory for 24 hours, "not found" for 1 hour, and failures are retried
after 5 minutes. The memory cache holds at most 2,000 entries.

**Photos.** Fetched in the background for the nearest 5 airborne planes and any plane tapped, and kept in memory for at most
5 minutes, the limit the user gave on 2026-12-24 after being asked to check the photo site's rules. A photo still in use is
fetched again just before it runs out. Nothing is written to disk. At most 60 are held. Only JPEGs under 500 KB from the
photo site's own picture server are accepted. Displays get them from `/api/photo/<id>.jpg`, so the photo site sees only 195.

## API

All replies are JSON and read-only. Units are in the field names.

**`GET /api/flights`**: `at` (time of the positions), `stale`, `home`, `radius_km`, and `planes`, nearest first. Each plane
has `id`, `callsign`, `registration`, `type`, `lat`, `lon`, `alt_ft`, `on_ground`, `speed_kt`, `climb_fpm`, `heading`,
`dist_km`, `bearing`, `from` (such as NW), `trail`, and when known `airline`, `origin`, `destination`, `model` and `photo`
(`url`, on this service, `credit` and `link`). Unknown
values are `null`.

**`GET /api/flights/<id>`**: one plane, and asks for its route and details to be looked up.

**`GET /api/nearest?n=5`**: for ESP devices. The nearest `n` airborne planes (1 to 10) with short keys, already rounded, and
under 1.5 KB for 5 planes:

```json
{"v":1,"age":6,"stale":false,"count":14,
 "planes":[{"cs":"ABC123","al":"Example Air","ty":"A320","fr":"MAN","to":"DUB","alt":12000,"kt":310,"km":6.4,"brg":305,"dir":"NW","hdg":120}]}
```

`v` changes only if existing keys change meaning, so flashed devices keep working.

**`GET /api/photo/<id>.jpg`**: the photo, or 404 if there is none yet. Whoever shows it must show the credit too. In
`/api/nearest`, a plane with a photo also has `id` and `by` (the credit).

**`GET /api/health`**: whether the service is running. adsb.lol being down does not make the container unhealthy.

## When the source is down

| Age of the last good data | What displays get |
|---|---|
| Up to 60 seconds | Normal reply |
| 60 seconds to 3 minutes | The same planes, `stale: true`; displays fade them and show the age |
| Over 3 minutes | No planes, `stale: true`; displays say "Flight data unavailable" |

"No planes nearby" and "Flight data unavailable" must always look different.

## Map page

```
+--------------------------------------------------+
|                          /\  ABC123              |
|        ----->            12,000 ft               |
|                   (o) home                       |
|                                   \              |
|                                    v             |
|  [ Example Air ABC123   Manchester > Dublin    ] |
|  [ A320   12,000 ft climbing   4 miles NW      ] |
+--------------------------------------------------+
   Updated 6 s ago        (c) OpenStreetMap, adsb.lol
```

- Icons are sized by wingspan (asked for on 2026-12-24): a table of common types, or else the broadcast size class. The scale is
  softened so that light aircraft can still be seen and tapped.
- Plane icons point the way they are heading and are coloured by height, with a small key.
- Tapping a plane shows its details and trail. Tap targets are at least 44 px for the wall screen.
- The details include the photo with its credit. The page loads the nearest 5 planes' photos ahead of time and the browser
  keeps them, so they appear at once. A plane tapped before its photo is ready shows its details straight away and the
  photo fills in, without moving the text. With no photo, the space shows a plain plane outline.
- Planes on the ground are hidden, with a switch to show them.
- Heights in feet, distances in miles, speeds in mph. The API stays in the units above.
- It polls every 15 seconds and stops while the page is hidden.
- OpenStreetMap refuses tiles with no referrer, so the page must send its origin (`strict-origin-when-cross-origin`).

## LumaBoard

- Settings: on or off, the service's address, and whether to show the card and the map screen. Off by default.
- LumaBoard's server reads `/api/flights`, caches it for 10 seconds and passes it on as `/api/planes`, with a 3-second
  limit. The card asks only while the dashboard is showing.
- Card: airline and callsign, route, type, height, distance, direction and a small photo with its credit. Tapping it opens the map screen. With nothing
  nearby it says "No planes nearby".
- The map screen shows the service's own page, using the way LumaBoard already shows other pages. It is loaded only while
  that screen is showing, so a hidden map doesn't keep fetching.
- LumaBoard's public documentation uses made-up flights only.

## Tests

No network and made-up coordinates:

- reading adsb.lol replies: missing position, height given as "ground", blank callsign
- distance, bearing and compass direction, including due north
- rounding of the position sent out, and exact filtering by radius
- fetching stops when nobody asks, one fetch is shared between displays, and waits grow after errors
- the three age stages above
- a missing or failed photo lookup still gives full details, and the credit is always present with a photo
- lookups never delay a reply, and the cache stays within its limit
- `/api/nearest` size, limits and rounding
- LumaBoard: service off, slow, or down leaves the rest of the board working
- the map page in a browser at 1920 x 1080 and phone size

## Order of work

1. Service and API, tested locally, then deployed to 195
2. Map page
3. LumaBoard card and map screen
4. DNS name `flights.1lg.uk`, Homepage tile and documentation. The DNS step needs the user to run the two sudo commands.

## Done when

The map shows live planes on the wall screen, the card matches the map's nearest plane, stopping the flights container
leaves the board working with a clear message, and `/api/nearest` is documented for ESP projects.

## Left to the builder

File layout, icon drawing, exact colours, and where the card sits on the dashboard.

## Calls made without asking

Port 8104, 50 km radius, 15-second updates, miles and feet on screen, ground planes hidden, and photos
loaded ahead for the nearest 5 planes.
