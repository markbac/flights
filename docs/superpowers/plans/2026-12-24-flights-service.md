# Flights Service Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A small service that serves planes nearby to a map page, LumaBoard and ESP devices.

**Architecture:** One thread polls adsb.lol only while someone is asking. Workers look up routes, aircraft and photos into
time-limited memory caches. A read-only web server answers from memory, so a slow source never delays a reply.

**Tech Stack:** Python 3.13 standard library, plain JavaScript, Leaflet 1.9.4 kept in the repo.

**Spec:** `docs/superpowers/specs/2026-12-24-flights-service-design.md`

## Global Constraints

- adsb.lol gets the position rounded to 0.1 degree. The exact position stays in `.env`. No real coordinates in the repo.
- Nothing is written to disk. Photos are kept for at most 5 minutes and always shown with their credit.
- Port 8104. Radius 50 km by default, 5 to 200 allowed. Poll every 15 s, only within 2 minutes of the last request.
- Normal up to 60 s old, `stale` to 3 minutes, then no planes.

## Review Focus

- adsb.lol down at start-up: "Flight data unavailable", never "No planes nearby".
- A malformed plane in the reply: skipped, the rest still shown.
- Plane IDs and callsigns are outside text: checked before going into an address, and shown as plain text.
- A tapped plane leaves the area: the panel goes back to the nearest plane.
- LumaBoard with the service stopped: the rest of the board is unaffected.

### Task 1: `app/sky.py` - positions

**Produces:** `parse(reply, lat, lon, radius_km) -> list[dict]`; `query(lat, lon, radius_km) -> str`;
`Sky(cfg, fetch)` with `.start()`, `.poll()`, `.view(wait=True) -> dict` (`at`, `age`, `stale`, `planes`)

- [ ] Tests, see them fail, implement, see them pass, commit

### Task 2: `app/lookups.py` - routes, aircraft and photos

**Produces:** `Lookups(fetch, clock)` with `.want(kind, key)`, `.get(kind, key)`, `.step() -> bool`, `.start()`; kinds `route`,
`aircraft`, `photo`

- [ ] Tests, see them fail, implement, see them pass, commit

### Task 3: `app/server.py` - API

**Produces:** the routes in the spec

- [ ] Tests, see them fail, implement, see them pass, commit

### Task 4: `app/web/` - map page, checked in a browser with made-up planes

### Task 5: Dockerfile, compose, README, deploy to 195

### Task 6: LumaBoard card and map screen (in the lumaboard repo)

### Task 7: DNS and Homepage entries
