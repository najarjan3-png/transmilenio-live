"""Protected, read-only official GTFS fleet endpoint."""
from concurrent.futures import ThreadPoolExecutor
import hmac
from http.server import BaseHTTPRequestHandler
import json
import math
import os
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen

from google.transit import gtfs_realtime_pb2 as rt

from api._tracking import catalog, enrich, fresh, station, trip_key, updates_for

BASE = "https://gtfs.transmilenio.gov.co/"
SOURCE = BASE + "positions.pb"
ARRIVALS = BASE + "tripupdates.pb"
MAX_BYTES = 64 * 1024 * 1024


def read_feed(url):
    with urlopen(url, timeout=12) as response:
        payload = response.read(MAX_BYTES + 1)
    if len(payload) > MAX_BYTES:
        raise ValueError("Feed too large")
    feed = rt.FeedMessage.FromString(payload)
    if (not feed.IsInitialized() or not feed.header.HasField("timestamp")
            or feed.header.incrementality != rt.FeedHeader.FULL_DATASET
            or not fresh(feed.header.timestamp, time.time(), 300)):
        raise ValueError("Feed stale or invalid")
    return feed


def optional_updates():
    try:
        return read_feed(ARRIVALS)
    except Exception:
        return None


def reports(feed, routes, now):
    found = {}
    for entity in feed.entity:
        if entity.is_deleted or not entity.HasField("vehicle"):
            continue
        vehicle = entity.vehicle
        if (vehicle.trip.route_id not in routes or not vehicle.HasField("position")
                or not vehicle.HasField("timestamp") or not fresh(vehicle.timestamp, now, 300)):
            continue
        lat, lon = vehicle.position.latitude, vehicle.position.longitude
        if not (math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        key = vehicle.vehicle.id or entity.id
        if key and (key not in found or vehicle.timestamp > found[key].timestamp):
            found[key] = vehicle
    return sorted(found.items(), key=lambda entry: (-entry[1].timestamp, entry[0]))


def query(code, limit=20):
    data = catalog()
    routes = {id for id, short_name in data["routes"].items() if short_name == code}
    if not routes:
        raise ValueError("Unsupported route")
    with ThreadPoolExecutor(max_workers=2) as executor:
        positions = executor.submit(read_feed, SOURCE)
        updates = executor.submit(optional_updates)
        feed, update_feed = positions.result(), updates.result()
    now = time.time()
    found = reports(feed, routes, now)
    selected = found[:limit]
    usable_updates = update_feed is not None and fresh(update_feed.header.timestamp, now)
    by_trip = updates_for(update_feed, {trip_key(v) for _, v in selected}, now) if usable_updates else {}

    vehicles = []
    for key, vehicle in selected:
        item = {"vehicle_id": key, "route_id": vehicle.trip.route_id,
                "latitude": vehicle.position.latitude, "longitude": vehicle.position.longitude,
                "reported_at": vehicle.timestamp, "age_seconds": max(0, round(now - vehicle.timestamp)),
                "fresh": fresh(vehicle.timestamp, now), "stop_id": vehicle.stop_id or None,
                "station_status": rt.VehiclePosition.VehicleStopStatus.Name(vehicle.current_status)}
        vehicles.append(enrich(item, vehicle, by_trip.get(trip_key(vehicle)), now, data))

    stop_ids = {id for route in routes for _, calls in data["patterns"][route] for _, id in calls}
    return {"ok": True, "source": SOURCE, "route": code, "catalog_date": "2026-11-27",
            "static_source": data["source"], "feed_timestamp": feed.header.timestamp,
            "trip_updates_timestamp": update_feed.header.timestamp if usable_updates else None,
            "refresh_seconds": 30, "count": len(found), "vehicles": vehicles,
            "stations": [station(data, id) for id in sorted(stop_ids)],
            "shapes": {id: data["shapes"][id] for id in
                       sorted({shape for route in routes for shape, _ in data["patterns"][route]})},
            "note": "Positions are reported. ETA may be absent or estimated from recent GPS progress."}


class handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def reply(self, status, body):
        self.send_body(status, json.dumps(body, ensure_ascii=False).encode(),
                       "application/json; charset=utf-8")

    def send_body(self, status, data, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; "
                         "style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        # Vercel mode requires Vercel Authentication on ALL project deployments.
        if os.environ.get("TRANSIT_AUTH_MODE") != "vercel" or os.environ.get("VERCEL") != "1":
            token = os.environ.get("TRANSIT_BRIDGE_TOKEN", "")
            if not token:
                return self.reply(503, {"ok": False, "error": "bridge_not_configured"})
            supplied = self.headers.get("Authorization", "").encode()
            if not hmac.compare_digest(supplied, ("Bearer " + token).encode()):
                return self.reply(401, {"ok": False, "error": "unauthorized"})
        url = urlsplit(self.path)
        if url.path != "/api/fleet":
            return self.reply(404, {"ok": False, "error": "not_found"})
        params = parse_qs(url.query)
        if params.get("view") == ["map"]:
            page = Path(__file__).resolve().parents[1] / "tracker.html"
            return self.send_body(200, page.read_bytes(), "text/html; charset=utf-8")
        code = params.get("q", [""])[0].strip().upper()
        supported = sorted(set(catalog()["routes"].values()))
        if code not in supported:
            return self.reply(400, {"ok": False, "error": "unsupported_route", "supported": supported})
        try:
            limit = int(params.get("limit", ["20"])[0])
            if not 1 <= limit <= 50:
                raise ValueError()
        except ValueError:
            return self.reply(400, {"ok": False, "error": "invalid_limit"})
        try:
            result = query(code, limit)
        except Exception:
            return self.reply(502, {"ok": False, "error": "official_feed_unavailable"})
        return self.reply(200, result)
