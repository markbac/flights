# Path flown by the chosen plane: design

Date: 2026-12-24. Follows `2026-12-24-plane-route-design.md`.

## Why

The route lines were straight from the departure airport to the plane. They should follow the path the plane has
actually flown: solid from the airport, dashed on to the destination.

## Where the path comes from

The position sources only give where planes are now. Free sources of whole tracks, checked from the server on
2026-12-24:

| Source | Result |
|---|---|
| OpenSky `/api/tracks/all?icao24=<hex>&time=0` | Works without an account. Whole flight from take-off, about 6 in 9 planes. |
| adsb.lol trace files | Refused: that host is for people using the map; automated clients need a key. |
| adsb.fi and airplanes.live trace files | Refused (403). |

OpenSky allows few asks a day without an account, so only a tapped plane's path is asked for, kept 10 minutes and
asked again at most every 90 seconds while it stays tapped. After "too many requests" it is left alone for an hour.

## What it does

- Solid: the path flown, then the trail of recent positions, to the plane. Dashed: straight on to the destination.
- A path first heard in the air (out of OpenSky's coverage) is joined to the departure airport by a straight line.
- A path that starts with a take-off far from the looked-up airport shows that route is wrong (adsbdb goes by callsign,
  which airlines reuse). The path is drawn alone, its start marked without a name.
- A path under another callsign, or one that ended over 30 minutes ago, is an earlier flight and is left out.
- No path: straight lines as before.
