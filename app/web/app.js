"use strict";
const EVERY = 15000;
const $ = (id) => document.getElementById(id);
// Inside another page (LumaBoard) links would replace the map or open windows over the wall screen, so they are plain text there.
const framed = window.top !== window;
const BANDS = [[3000, "#d1495b", "Under 3,000 ft"], [10000, "#e07b00", "3,000 to 10,000"], [25000, "#0a8f5b", "10,000 to 25,000"], [Infinity, "#2f6fde", "Above 25,000"]];
const GROUND = "#777";
const SHAPE = "M16 2c1.300 0 2.200 1.600 2.200 3.500V11l10 6.200V20l-10-3v6.300l3 2.200V28L16 26.500 10.800 28v-2.500l3-2.200V17l-10 3v-2.800l10-6.200V5.500C13.800 3.600 14.700 2 16 2z";
let planes = [], picked = null, showGround = false, stale = true, timer, latest = 0, ring, moved = false;
const markers = new Map(), preloaded = new Map();
let trail, route;

/** Make an element. Text is never parsed as HTML. */
function h(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) k.startsWith("on") ? e.addEventListener(k.slice(2), v) : e.setAttribute(k, v);
  e.append(...kids.flat().filter((k) => k || k === 0));
  return e;
}
function shape(color, turn) {
  const NS = "http://www.w3.org/2000/svg", s = document.createElementNS(NS, "svg"), p = document.createElementNS(NS, "path");
  s.setAttribute("viewBox", "0 0 32 32");
  s.setAttribute("aria-hidden", "true");
  p.setAttribute("d", SHAPE);
  p.setAttribute("fill", color);
  if (color !== "currentColor") { p.setAttribute("stroke", "#fff"); p.setAttribute("stroke-width", "1.2"); }
  p.setAttribute("transform", `rotate(${turn || 0} 16 16)`);
  s.append(p);
  return s;
}
/** Icon width in pixels. It follows the wingspan, gently: true scale would make small planes too small to see. */
const size = (p) => Math.round(4 + 5.8 * Math.sqrt(Math.min(80, Math.max(9, p.span_m || 30))));
const whole = (n) => Math.round(n).toLocaleString("en-GB");
const color = (p) => p.on_ground ? GROUND : BANDS.find((b) => (p.alt_ft ?? 0) < b[0])[1];
const miles = (p) => { const m = p.dist_km * 0.621371; return `${m < 10 ? m.toFixed(1) : Math.round(m)} miles ${p.from}`; };
const height = (p) => p.on_ground ? "On the ground" : p.alt_ft === null ? "Height unknown" : `${whole(p.alt_ft)} ft${p.climb_fpm > 250 ? ", climbing" : p.climb_fpm < -250 ? ", descending" : ""}`;
const title = (p) => [p.airline, p.callsign || p.registration || "Unknown flight"].filter(Boolean).join(" ");
const shown = () => planes.filter((p) => showGround || !p.on_ground);

const map = L.map("map", { zoomControl: false, attributionControl: false, zoomSnap: 0.5 }).setView([54, -2], 6);
L.control.zoom({ position: "topleft" }).addTo(map);
const credit = L.control.attribution({ prefix: false }).addTo(map);
credit.addAttribution(framed ? "© OpenStreetMap contributors · Flights: adsb.lol (ODbL), adsb.fi, adsbdb.com, OpenSky Network"
  : '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> contributors · Flights: <a href="https://adsb.lol" target="_blank" rel="noopener">adsb.lol</a> (ODbL), <a href="https://adsb.fi" target="_blank" rel="noopener">adsb.fi</a>, <a href="https://www.adsbdb.com" target="_blank" rel="noopener">adsbdb.com</a>, <a href="https://opensky-network.org" target="_blank" rel="noopener">OpenSky Network</a>');
L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 17 }).addTo(map);
map.on("click", () => pick(null));
/** Keep the whole circle in view as the page changes size, until somebody moves the map. */
const fit = () => { map.invalidateSize({ pan: false }); if (ring && !moved) map.fitBounds(ring.getBounds(), { animate: false }); };
new ResizeObserver(fit).observe($("map"));
for (const e of ["pointerdown", "wheel", "keydown"]) $("map").addEventListener(e, (x) => { if (!x.target.closest(".plane")) moved = true; }, { passive: true });
$("key").append(...BANDS.map((b) => { const s = h("span", {}, b[2]); s.style.setProperty("--c", b[1]); return s; }));
$("ground").onclick = () => { showGround = !showGround; $("ground").setAttribute("aria-pressed", showGround); draw(); };

function drawMarkers() {
  const seen = new Set();
  for (const p of shown()) {
    seen.add(p.id);
    const drawing = shape(color(p), p.heading);
    drawing.style.setProperty("--size", size(p));
    const icon = L.divIcon({ className: "plane" + (p.id === picked ? " picked" : ""), iconSize: [48, 48], html: drawing });
    let m = markers.get(p.id);
    if (m) m.setLatLng([p.lat, p.lon]).setIcon(icon);
    else {
      m = L.marker([p.lat, p.lon], { icon, bubblingMouseEvents: false }).addTo(map).on("click", () => pick(p.id));
      markers.set(p.id, m);
    }
    m.getElement()?.setAttribute("aria-label", `${title(p)}, ${height(p)}, ${miles(p)}`);
    m.setZIndexOffset(p.id === picked ? 1000 : 0);
  }
  for (const [id, m] of markers) if (!seen.has(id)) { m.remove(); markers.delete(id); }
  drawRoute();
  trail?.remove();
  const p = current();
  trail = p && p.trail.length > 1 ? L.polyline(p.trail, { color: color(p), weight: 4, opacity: 0.7, interactive: false }).addTo(map) : null;
}
/** Points along the shortest path over the globe. Longitudes carry on past 180 instead of jumping to the other side. */
function arc([lat1, lon1], [lat2, lon2]) {
  const rad = Math.PI / 180, STEPS = 64;
  const xyz = (lat, lon) => [Math.cos(lat * rad) * Math.cos(lon * rad), Math.cos(lat * rad) * Math.sin(lon * rad), Math.sin(lat * rad)];
  const a = xyz(lat1, lon1), b = xyz(lat2, lon2), points = [[lat1, lon1]];
  const d = Math.acos(Math.min(1, Math.max(-1, a[0] * b[0] + a[1] * b[1] + a[2] * b[2])));
  if (d < 1e-6) return points;
  for (let i = 1; i <= STEPS; i++) {
    const f = Math.sin(d * (1 - i / STEPS)), g = Math.sin(d * i / STEPS), [x, y, z] = a.map((v, j) => v * f + b[j] * g);
    const last = points[i - 1][1], lon = Math.atan2(y, x) / rad;
    points.push([Math.atan2(z, Math.hypot(x, y)) / rad, lon + 360 * Math.round((last - lon) / 360)]);
  }
  return points;
}
/** Rough distance in km, for telling whether two points are near each other. */
function km([lat1, lon1], [lat2, lon2]) {
  const x = (lon2 - lon1) * Math.cos((lat1 + lat2) * Math.PI / 360);
  return 111.2 * Math.hypot(lat2 - lat1, x);
}
/** The same points with longitudes that don't jump at 180 degrees, ending at the given longitude. */
function unwrap(points, end) {
  const out = points.map(([lat, lon]) => [lat, lon]);
  let next = end;
  for (let i = out.length - 1; i >= 0; i--) next = out[i][1] += 360 * Math.round((next - out[i][1]) / 360);
  return out;
}
/** The way the plane has come, and whether it starts at the departure airport: the path flown where it is known, otherwise
 * straight from the airport. A path heard first in the air (OpenSky's receivers don't cover everywhere) is joined to the
 * airport by a straight line. One that takes off somewhere else shows the route looked up is wrong, so it stands alone. */
function flown(p) {
  const here = [p.lat, p.lon], from = p.origin?.lat != null ? [p.origin.lat, p.origin.lon] : null;
  if (!p.path?.length) return from && { line: arc(here, from).reverse(), atOrigin: true };
  const line = [...p.path, ...p.trail, here], near = from && km(from, line[0]) <= 20;
  if (from && !near && !p.path_takeoff) line.unshift(...arc(line[0], from).reverse().slice(0, -1));
  return { line: unwrap(line, p.lon), atOrigin: !!from && (near || !p.path_takeoff) };
}
/** The tapped plane's route: solid along the way it has come, dashed on to where it's going. The map stays where it is. */
function drawRoute() {
  route?.remove();
  route = null;
  const p = picked && current();
  if (!p) return;
  route = L.layerGroup().addTo(map);
  const came = flown(p), to = p.destination?.lat != null && arc([p.lat, p.lon], [p.destination.lat, p.destination.lon]);
  for (const [points, stop, name, dashArray] of [[came?.line, came?.line[0], came?.atOrigin && p.origin.city, null],
    [to, to && to.at(-1), p.destination?.city, "8 10"]]) {
    if (!points || points.length < 2) continue;
    L.polyline(points, { className: "way", weight: 3, opacity: 0.8, dashArray, interactive: false }).addTo(route);
    const dot = L.circleMarker(stop, { className: "airport", radius: 6, weight: 3, fillOpacity: 1, interactive: false }).addTo(route);
    if (name) dot.bindTooltip(h("span", {}, name), { permanent: true, direction: "top", offset: [0, -6] });
  }
}
/** The tapped plane, or else the nearest one flying. */
const current = () => shown().find((p) => p.id === picked) || planes.find((p) => !p.on_ground) || null;

function draw() {
  if (picked && !shown().some((p) => p.id === picked)) picked = null; // it has left
  document.body.classList.toggle("stale", stale);
  drawMarkers();
  const p = current(), panel = $("panel");
  panel.className = p ? "" : "empty";
  if (!p) return panel.replaceChildren(stale ? "Flight data unavailable" : "No planes nearby");
  const pic = h("div", { class: "pic" }), ready = p.photo && preload(p);
  if (ready?.complete && ready.naturalWidth) pic.append(Object.assign(ready.cloneNode(), { alt: `Photo of ${p.registration || "the plane"}` }));
  else pic.append(shape("currentColor", 45));
  const words = p.photo && pic.querySelector("img") ? `© ${p.photo.credit}, planespotters.net` : "";
  panel.replaceChildren(
    h("figure", {}, pic, h("figcaption", { title: words }, words && (framed ? words : h("a", { href: p.photo.link, target: "_blank", rel: "noopener" }, words)))),
    h("div", { class: "facts" }, h("div", { class: "which" }, picked ? "Chosen plane" : "Nearest plane"), h("h1", {}, title(p)),
      p.origin && p.destination && h("div", { class: "route" }, `${p.origin.city} to ${p.destination.city}`),
      h("p", {}, [p.model || p.type, p.registration].filter(Boolean).join(" · ")),
      h("p", {}, [height(p), p.speed_kt !== null && `${whole(p.speed_kt * 1.15078)} mph`, miles(p)].filter(Boolean).join(" · "))),
    picked ? h("button", { type: "button", onclick: () => pick(null) }, "Show nearest") : "");
}
/** Fetch a photo ahead of time, and draw again when it arrives if it's the one showing. Kept for five minutes at most. */
function preload(p) {
  let img = preloaded.get(p.id);
  if (!img || img.failed || Date.now() - img.since > 300000) {
    img = Object.assign(new Image(), { since: Date.now() });
    img.onload = () => current()?.id === p.id && draw();
    img.onerror = () => { img.failed = true; };
    img.src = p.photo.url;
    preloaded.set(p.id, img);
  }
  return img;
}
async function pick(id) {
  picked = id;
  draw();
  if (!id) return;
  for (const wait of [0, 700, 1500, 3000]) { // its details may still be on their way
    await new Promise((r) => setTimeout(r, wait));
    if (picked !== id) return;
    try {
      const r = await fetch("/api/flights/" + id);
      if (!r.ok) return;
      const p = await r.json(), i = planes.findIndex((x) => x.id === id);
      if (i < 0 || picked !== id) return;
      const more = p.photo && !planes[i].photo || p.airline !== planes[i].airline || p.model !== planes[i].model
        || p.origin?.code !== planes[i].origin?.code || p.destination?.code !== planes[i].destination?.code
        || !!p.path !== !!planes[i].path;
      planes[i] = p;
      if (more) draw();
      if (p.photo && p.model && p.airline && p.path) return;
    } catch { return; }
  }
}
function status() {
  const age = latest && Math.round((Date.now() - latest) / 1000), n = planes.filter((p) => !p.on_ground).length;
  $("status").className = stale ? "bad" : "";
  $("status").textContent = !latest || (stale && !planes.length) ? "Flight data unavailable"
    : stale ? `Last updated ${age < 120 ? age + " s" : Math.round(age / 60) + " min"} ago` : `${n ? `${n} plane${n === 1 ? "" : "s"} flying` : "No planes nearby"} · ${age} s ago`;
}
async function load() {
  clearTimeout(timer);
  if (document.hidden) return;
  try {
    const r = await fetch("/api/flights" + (picked ? "?picked=" + encodeURIComponent(picked) : ""), { signal: AbortSignal.timeout(12000) });
    if (!r.ok) throw new Error(r.status);
    const d = await r.json();
    if (!ring) {
      const home = [d.home.lat, d.home.lon];
      ring = L.circle(home, { radius: d.radius_km * 1000, fill: false, color: "#888", weight: 1, dashArray: "4 6", interactive: false }).addTo(map);
      L.marker(home, { icon: L.divIcon({ className: "", iconSize: [18, 18], html: h("div", { class: "home" }) }), interactive: false, keyboard: false }).addTo(map);
      fit();
    }
    ({ planes, stale } = d);
    latest = d.at === null ? 0 : Date.now() - d.age * 1000;
    for (const id of preloaded.keys()) if (!planes.some((p) => p.id === id)) preloaded.delete(id);
    planes.filter((p) => p.photo).slice(0, 8).forEach(preload);
  } catch { // the service itself can't be reached
    const age = latest ? Date.now() - latest : Infinity;
    stale = age > 60000;
    if (age > 180000) planes = [];
  }
  draw();
  status();
  // Ask again sooner at first, while the nearest plane's details are being looked up.
  const p = current();
  timer = setTimeout(load, p && !p.model && !p.photo && load.early < 3 ? (load.early++, 2000) : EVERY);
}
load.early = 0;
document.addEventListener("visibilitychange", load);
setInterval(status, 1000);
load();
