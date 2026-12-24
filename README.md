# Flights

Planes nearby on a live map, with an API for home displays. No account or key needed, and nothing is written to disk.

- Positions from [adsb.lol](https://adsb.lol) (ODbL), every 15 seconds, but only while something is asking. adsb.lol allows
  500 asks a day; when it says "too many", [adsb.fi](https://adsb.fi) is used until adsb.lol's limit resets.
- Routes and aircraft from [adsbdb.com](https://www.adsbdb.com). Routes go by callsign, so now and then one is wrong.
- Photos from [planespotters.net](https://www.planespotters.net), kept in memory for 5 minutes at most. **Always show the credit.**
- Tap a plane to see its route: a solid line from where it left and a dashed one to where it's going. These are direct
  lines, not the path flown. The map stays where it is, so zoom out to see the airports.
- Map from OpenStreetMap, drawn with Leaflet (`app/web/leaflet`, BSD licence).
- Read only, with no login. It shows where home is, so keep it on the home network.

## Run it

On any Linux machine with Docker, on any network:

    git clone https://github.com/markbac/flights.git && cd flights
    cp .env.example .env      # then put your position in .env
    docker compose up -d --build

Then open `http://<that machine>:8104/`. To show it inside another page, add that page's address to
`FRAME_ANCESTORS` in `.env`.

## API

**`GET /api/nearest?n=5`** is for ESP devices: the nearest `n` planes in the air (1 to 10), under 1.5 KB for 5.

| Key | Meaning |
|---|---|
| `v` | Format version. Existing keys only change meaning if this goes up |
| `age`, `stale` | Seconds since the positions arrived (`null` if none yet), and whether they are over a minute old |
| `count` | How many planes are in the air in range |
| `planes[].cs`, `al`, `ty` | Callsign, airline, aircraft type |
| `fr`, `to` | Airport codes of the route |
| `alt`, `kt`, `km` | Height in feet, speed in knots, distance in km |
| `brg`, `dir`, `hdg` | Bearing from home in degrees, the same as a compass point, and the way the plane is heading |
| `id`, `by` | Only when there is a photo: get it from `/api/photo/<id>.jpg` and show `by` with it |

Any value can be `null`. An empty `planes` with `stale: true` means there is no data, not an empty sky.

- **`GET /api/flights`**: every plane in range, nearest first, with position, trail, route (with
  the airports' positions, `null` if not known), model, photo
  and `span_m`, the wingspan in metres (from the type, or else roughly from its size class; `null` if neither is known).
- **`GET /api/flights/<id>`**: one plane. Its details are looked up in the background, so ask again a second later.
- **`GET /api/photo/<id>.jpg`**: a photo up to 420 pixels wide, or 404.
- **`GET /api/health`**: the service is running. `data_age` is the age of the positions in seconds.

Data over a minute old is marked `stale`, and planes disappear after three minutes.

## Develop

Tests: `python tests/test_flights.py`. To update a machine over SSH, from Git Bash:

    git archive HEAD | ssh user@docker-host 'tar xf - -C flights && cd flights && docker compose up -d --build'
