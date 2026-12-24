# Route of the chosen plane: design and plan

Date: 2026-12-24. Status: approved 2026-12-24. Size: small.

## Why

Tapping a plane on the map, here or on LumaBoard's Planes screen, should show where it has come from and where it is going.

## What it does

- Tapping a plane draws a solid line from its departure airport to the plane and a dashed line on to its destination.
  Both follow the shortest path over the globe.
- Both airports are marked with their city. The trail of recent positions stays on top.
- The map does not move or zoom (the user's choice), so the lines often run off the edge.
- Only for a tapped plane, not the automatic nearest one. It goes when the choice is cleared or the plane leaves.
- With no known route the map stays as it was. If only one airport is known, only that side is drawn.

## Not included

The path actually flown since take-off: the position sources only give where planes are now.

## Approaches

| Approach | Trade-off |
|---|---|
| **Lines on the current view (picked)** | Nearby planes stay readable, but airports are usually off the map until zoomed out by hand. |
| Zoom out to the whole route | Both airports in view, but nearby planes bunch together on long flights. |

LumaBoard shows this service's page, so it needs no change.

## Plan

1. `app/lookups.py`: `origin` and `destination` gain `lat` and `lon`, `null` if unknown. Test in `tests/test_flights.py`.
2. `app/web/app.js`: `arc(from, to)` gives points along the globe, starting at the plane, with longitudes that don't jump at
   180 degrees. `drawRoute()` draws it with each `drawMarkers()`.
3. Check in a browser with made-up flights: tap, clear, plane leaves, no route, one airport, crossing 180 degrees.
