"""Protected, read-only official GTFS fleet endpoint."""
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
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

from api._tracking import catalog, enrich, fresh, geometry, station, trip_key, updates_for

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



# These public route labels are directional views of GTFS patterns that can
# contain an entire round trip. Stop IDs are from the bundled official feed.
DISPLAY_ENDS = {"K86": ("53014", "Aeropuerto El Dorado"),
                "M86": ("74292", "Carrera 7 con calle 107A")}
DISPLAY_SHAPES = {"K86": {"13027", "13040"}, "M86": {"14066", "13821"}}


@lru_cache(maxsize=5)
def route_map(code):
    data = catalog()
    shapes, stop_ids, windows = {}, set(), {}
    end = DISPLAY_ENDS.get(code)
    for route, name in data["routes"].items():
        if name != code:
            continue
        for index, (shape, calls) in enumerate(data["patterns"][route]):
            points = data["shapes"][shape]
            if end:
                stop_index = next((i for i, (_, id) in enumerate(calls) if id == end[0]), None)
                path = geometry(route, index)
                if stop_index is None or path is None:
                    continue
                _, distances, indices = path
                first, last = indices[0], indices[stop_index]
                points = points[first:last + 1]
                calls = calls[:stop_index + 1]
                windows[f"{route}:{index}"] = (distances[first], distances[last], calls[-1][0])
                if shape not in DISPLAY_SHAPES[code]:
                    continue
            shapes[shape] = points
            stop_ids.update(id for _, id in calls)
    result = {"route": code, "static_source": data["source"],
              "stations": [station(data, id) for id in sorted(stop_ids)], "shapes": shapes}
    if end:
        result["display_label"] = "Portal El Dorado → " + end[1]
    return result, windows


def mark_map_segment(item, windows):
    window = windows.get(item.get("pattern_id"))
    progress = item["progress_m"]
    if not window or progress is None:
        item["on_map_segment"] = False
        return
    first, last, final_sequence = window
    item["on_map_segment"] = first - 1 <= progress <= last + 1
    if item["on_map_segment"]:
        item["map_final_stop_sequence"] = final_sequence


def query(code, limit=20):
    data = catalog()
    routes = {id for id, short_name in data["routes"].items() if short_name == code}
    if not routes:
        raise ValueError("Unsupported route")
    with ThreadPoolExecutor(max_workers=2) as executor:
        positions = executor.submit(read_feed, SOURCE)
        updates = executor.submit(optional_updates)
        feed, update_feed = positions.result(), updates.result()
    map_data, windows = route_map(code)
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
        enrich(item, vehicle, by_trip.get(trip_key(vehicle)), now, data)
        if code in DISPLAY_ENDS:
            mark_map_segment(item, windows)
        vehicles.append(item)

    return {**map_data, "ok": True, "source": SOURCE, "catalog_date": "2026-11-27",
            "feed_timestamp": feed.header.timestamp,
            "trip_updates_timestamp": update_feed.header.timestamp if usable_updates else None,
            "refresh_seconds": 30, "count": len(found), "vehicles": vehicles,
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
        if params.get("view") == ["route"]:
            return self.reply(200, route_map(code)[0])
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
