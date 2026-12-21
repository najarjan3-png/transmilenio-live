"""Public read-only service for official GTFS public transport data."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from http.server import BaseHTTPRequestHandler
import json
import math
import re
from api._insights import component, circulation, statistics
from api._predict import airport, compare
import time
from pathlib import Path
from threading import Lock, BoundedSemaphore
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen
from unicodedata import normalize, combining

from google.protobuf.message import DecodeError
from google.transit import gtfs_realtime_pb2 as rt

from api._network import plan_choices, network, station_index
from api._catalog import CatalogUnavailable, manifest, route_shard
from api._tracking import distance, enrich, fresh, geometry, station, trip_key, updates_for

BASE = "https://gtfs.transmilenio.gov.co/"
SOURCE = BASE + "positions.pb"
ARRIVALS = BASE + "tripupdates.pb"
MAX_BYTES = 64 * 1024 * 1024
REFRESH_SECONDS = 30
_feed_cache = {}
_planning_slots = BoundedSemaphore(2)
_feed_locks = {url: Lock() for url in (SOURCE, ARRIVALS)}


def read_feed(url):
    with urlopen(url, timeout=12 if url == SOURCE else 4) as response:
        payload = response.read(MAX_BYTES + 1)
    if len(payload) > MAX_BYTES:
        raise ValueError("Feed too large")
    try:
        feed = rt.FeedMessage.FromString(payload)
    except DecodeError as exc:
        raise ValueError("Invalid official feed payload") from exc
    if (not feed.IsInitialized() or not feed.header.HasField("timestamp")
            or feed.header.incrementality != rt.FeedHeader.FULL_DATASET
            or not fresh(feed.header.timestamp, time.time(), 300)):
        raise ValueError("Feed stale or invalid")
    return feed


def recent_feed(url):
    # Share upstream samples among route requests on this instance.
    with _feed_locks[url]:
        cached = _feed_cache.get(url)
        reuse_seconds = 15 if url == SOURCE else 20
        if cached and time.monotonic() - cached[0] < reuse_seconds:
            return cached[1]
        feed = read_feed(url)
        _feed_cache[url] = (time.monotonic(), feed)
        return feed


def optional_updates():
    try:
        return recent_feed(ARRIVALS)
    except Exception:
        return None


def reports(feed, routes, now):
    found = {}
    for entity in feed.entity:
        if entity.is_deleted or not entity.HasField("vehicle"):
            continue
        vehicle = entity.vehicle
        if ((routes is not None and vehicle.trip.route_id not in routes) or not vehicle.HasField("position")
                or not vehicle.HasField("timestamp") or not fresh(vehicle.timestamp, now, 300)):
            continue
        lat, lon = vehicle.position.latitude, vehicle.position.longitude
        if not (math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        key = vehicle.vehicle.id or entity.id
        if key and (key not in found or vehicle.timestamp > found[key].timestamp):
            found[key] = vehicle
    return sorted(found.items(), key=lambda entry: (-entry[1].timestamp, entry[0]))



# The feed publishes through-services under combined names. Split each
# pattern at the official turning stop on the Seventh Avenue corridor.
DUAL_CODES = {"K86", "M86"}
DUAL_NAMES = DUAL_CODES | {"MK86", "M86-K86"}
TURN_STOP = "74292"
DISPLAY_LABELS = {"K86": "Carrera 7 con calle 107A → Calle 26 → Portal El Dorado y Aeropuerto",
                  "M86": "Portal El Dorado → Carrera 7 con calle 107A"}
DISPLAY_SHAPES = {"K86": {"13027", "13179", "13821"}, "M86": {"13179", "13821"}}


def route_catalog(index, code):
    names = DUAL_NAMES if code in DUAL_CODES else {code}
    ids = [id for id, entry in index["routes"].items() if entry[0] in names]
    if not ids:
        return None
    def load(id):
        return route_shard(index["version"], index["files"][id])
    if len(ids) == 1:
        return load(ids[0])
    with ThreadPoolExecutor(max_workers=8) as executor:
        parts = list(executor.map(load, ids))
    result = {"source": parts[0]["source"], "feed": parts[0]["feed"]}
    for key in ("routes", "patterns", "stops", "trips", "shapes"):
        result[key] = {id: value for part in parts for id, value in part[key].items()}
    return result


def directional_calls(code, calls):
    turn = next((i for i, (_, id) in enumerate(calls) if id == TURN_STOP), None)
    if code == "M86":
        return (0, turn) if turn is not None else None
    if turn is None:
        return 0, len(calls) - 1
    if turn < len(calls) - 1:
        return turn, len(calls) - 1


def route_map(code, data):
    shapes, stop_ids, windows = {}, set(), {}
    label = DISPLAY_LABELS.get(code)
    for route in sorted(data["routes"]):
        for index, (shape, calls) in enumerate(data["patterns"][route]):
            points = data["shapes"].get(shape, [])
            if label:
                bounds = directional_calls(code, calls)
                path = geometry(route, index)
                if bounds is None or path is None:
                    continue
                start, end = bounds
                _, distances, indices = path
                first, last = indices[start], indices[end]
                points = points[first:last + 1]
                begins_at_turn = code == "K86" and calls[start][1] == TURN_STOP
                windows[f"{route}:{index}"] = (distances[first], distances[last],
                    calls[start][0] + int(begins_at_turn), calls[end][0], begins_at_turn)
                calls = calls[start:end + 1]
                if shape not in DISPLAY_SHAPES[code]:
                    continue
            if len(points) > len(shapes.get(shape, [])):
                shapes[shape] = points
            stop_ids.update(id for _, id in calls)
    result = {"route": code, "static_source": data["source"],
              "stations": [station(data, id) for id in sorted(stop_ids)], "shapes": shapes}
    if label:
        result["display_label"] = label
    return result, windows


def mark_map_segment(item, windows, exclusive):
    window = windows.get(item.get("pattern_id"))
    if window is None:
        item["on_map_segment"] = exclusive and item.get("pattern_id") is None
        return
    first, last, initial_sequence, final_sequence, begins_at_turn = window
    progress = item["progress_m"]
    sequence = item["matched_stop_sequence"]
    if progress is not None:
        lower = round(first) + (1 if begins_at_turn else 0)
        item["on_map_segment"] = lower <= progress <= round(last)
    else:
        item["on_map_segment"] = initial_sequence <= sequence <= final_sequence
    if item["on_map_segment"]:
        item["map_final_stop_sequence"] = final_sequence


def query(code, limit, data, compact=False):
    routes = data["routes"]
    with ThreadPoolExecutor(max_workers=2) as executor:
        positions = executor.submit(recent_feed, SOURCE)
        updates = executor.submit(optional_updates)
        feed, update_feed = positions.result(), updates.result()
    map_data, windows = route_map(code, data) if code in DUAL_CODES or not compact else ({"route": code, "static_source": data["source"]}, {})
    now = time.time()
    found = reports(feed, routes, now)
    selected = found if code in DUAL_CODES else found[:limit]
    usable_updates = update_feed is not None and fresh(update_feed.header.timestamp, now)
    by_trip = updates_for(update_feed, {trip_key(v) for _, v in selected}, now) if usable_updates else {}

    vehicles = []
    for key, vehicle in selected:
        item = {"component": component(manifest(), vehicle.trip.route_id), "vehicle_id": key, "route_id": vehicle.trip.route_id,
                "vehicle_label": vehicle.vehicle.label or None,
                "latitude": vehicle.position.latitude, "longitude": vehicle.position.longitude,
                "reported_at": vehicle.timestamp, "age_seconds": max(0, round(now - vehicle.timestamp)),
                "fresh": fresh(vehicle.timestamp, now), "stop_id": vehicle.stop_id or None,
                "station_status": rt.VehiclePosition.VehicleStopStatus.Name(vehicle.current_status)}
        enrich(item, vehicle, by_trip.get(trip_key(vehicle)), now, data)
        if code in DUAL_CODES:
            name = data["routes"][vehicle.trip.route_id]
            exclusive = code == "K86" and name in {"K86", "M86-K86"}
            exclusive |= code == "M86" and all(
                calls[-1][1] == TURN_STOP for _, calls in data["patterns"][vehicle.trip.route_id])
            mark_map_segment(item, windows, exclusive)
            if not item["on_map_segment"]:
                continue
        vehicles.append(item)

    return {**map_data, "ok": True, "source": SOURCE, "catalog_date": data["source"].rsplit("/", 1)[-1].removeprefix("GTFS_").removesuffix(".zip"),
            "status": "vehicles_reported" if vehicles else "no_vehicles_reported",
            "feed_timestamp": feed.header.timestamp,
            "trip_updates_timestamp": update_feed.header.timestamp if usable_updates else None,
            "refresh_seconds": REFRESH_SECONDS, "count": len(vehicles) if code in DUAL_CODES else len(found),
            "vehicles": vehicles[:limit],
            "note": "Positions are reported. ETA may be absent or estimated from recent GPS progress."}


@lru_cache(maxsize=1)
def corridors():
    data = json.loads((Path(__file__).resolve().parents[1] / "corridors.json").read_text(encoding="utf-8"))
    grid = defaultdict(list)
    for key, points in data["shapes"].items():
        corridor = key.rsplit(":", 1)[0]
        if corridor == "Av. 68":
            continue
        for (lat, lon), (end_lat, end_lon) in zip(points, points[1:]):
            dx, dy = (end_lon - lon) * 110830, (end_lat - lat) * 111195
            length = dx * dx + dy * dy
            if not length:
                continue
            segment = corridor, lat, lon, dx, dy, length
            for row in range(math.floor((min(lat, end_lat) - .00065) * 500),
                             math.floor((max(lat, end_lat) + .00065) * 500) + 1):
                for col in range(math.floor((min(lon, end_lon) - .00065) * 500),
                                 math.floor((max(lon, end_lon) + .00065) * 500) + 1):
                    grid[row, col].append(segment)
    return data, grid


def nearest_corridor(lat, lon, grid):
    candidates = grid.get((math.floor(lat * 500), math.floor(lon * 500)), ())
    best, nearest = 65 ** 2, None
    for name, start_lat, start_lon, dx, dy, length in candidates:
        x, y = (lon - start_lon) * 110830, (lat - start_lat) * 111195
        fraction = max(0, min(1, (x * dx + y * dy) / length))
        offset = (x - fraction * dx) ** 2 + (y - fraction * dy) ** 2
        if offset < best:
            best, nearest = offset, name
    return nearest


def operational_corridors():
    return {key.rsplit(":", 1)[0] for key in corridors()[0]["shapes"]} - {"Av. 68"}


def classify_stop(lat, lon):
    return nearest_corridor(lat, lon, corridors()[1])


def bus_stations(vehicle_id):
    data = network()
    feed = recent_feed(SOURCE)
    now = time.time()
    rows = reports(feed, None, now)
    matches = [v for key, v in rows if key == vehicle_id]
    if not matches:
        matches = [v for _, v in rows if v.vehicle.label and v.vehicle.label.casefold() == vehicle_id.casefold()]
    vehicle = matches[0] if len(matches) == 1 else None
    if vehicle is None:
        return None
    position = vehicle.position.latitude, vehicle.position.longitude
    patterns = data["patterns"].get(vehicle.trip.route_id, [])
    reference = [vehicle.current_stop_sequence, vehicle.stop_id]
    matched = [pattern for pattern in patterns if reference in pattern]
    stop_ids = {stop for pattern in (matched or patterns) for _, stop in pattern}
    groups = {}
    for stop in stop_ids:
        name, lat, lon, group = data["stops"][stop]
        meters = round(distance(position, (lat, lon)))
        if group not in groups or meters < groups[group]["meters"]:
            groups[group] = {"name": name, "meters": meters}
    current = fresh(vehicle.timestamp, now)
    return {"vehicle_id": vehicle.vehicle.id or vehicle_id, "vehicle_label": vehicle.vehicle.label,
            "route_id": vehicle.trip.route_id, "route": data["routes"].get(vehicle.trip.route_id, [None])[0],
            "latitude": position[0], "longitude": position[1], "fresh": current,
            "reported_at": vehicle.timestamp, "age_seconds": max(0, round(now-vehicle.timestamp)),
            "status": "current" if current else "stale", "feed_timestamp": feed.header.timestamp,
            "stations": sorted(groups.values(), key=lambda stop: stop["meters"]) if current else []}


def line_details(code):
    data = network()
    feed = recent_feed(SOURCE)
    now = time.time()
    routes = {id for id, (name, _) in data["routes"].items() if name == code}
    stops = {}
    vehicles = []
    for id in routes:
        for pattern in data["patterns"].get(id, []):
            for _, stop_id in pattern:
                name, lat, lon, _ = data["stops"][stop_id]
                stops[stop_id] = {"stop_id": stop_id, "name": name, "latitude": lat, "longitude": lon}
    for key, v in reports(feed, routes, now):
        if not fresh(v.timestamp, now) or not v.stop_id or not v.HasField("current_stop_sequence"):
            continue
        route = v.trip.route_id
        reference = [v.current_stop_sequence, v.stop_id]
        matches = {}
        for index, pattern in enumerate(data["patterns"].get(route, [])):
            if reference in pattern:
                start = pattern.index(reference)
                matches.setdefault(tuple(map(tuple, pattern[start:])), (index, start))
        upcoming = []
        if len(matches) == 1:
            suffix, (index, start) = next(iter(matches.items()))
            times = data["times"][route][index]
            position = v.position.latitude, v.position.longitude
            for offset, (sequence, id) in enumerate(suffix):
                stop = stops[id].copy()
                seconds = times[start + offset] - times[start] if times else 0
                arrival = {"arrival_at": v.timestamp + seconds, "seconds": math.ceil(v.timestamp + seconds - now), "reported_at": v.timestamp,
                           "source": "scheduled_running_time"} if v.timestamp + seconds > now else None
                stop.update(stop_sequence=sequence, route_distance_m=None, arrival=arrival,
                            straight_line_distance_m=round(distance(position, (stop["latitude"], stop["longitude"]))))
                upcoming.append(stop)
        vehicles.append({"vehicle_id": key, "reported_at": v.timestamp, "upcoming_stations": upcoming})
    return {"stations": sorted(stops.values(), key=lambda stop: stop["name"]), "vehicles": vehicles}


def integrated_map(view):
    data, grid = corridors()
    result = {"route": "CORREDORES", "display_label": "Red troncal de Bogotá",
              "stations": []}
    if view in ("route", ""):
        result["shapes"] = data["shapes"]
    if view == "route":
        return result
    feed = recent_feed(SOURCE)
    now = time.time()
    buses, samples = [], []
    index = manifest()
    routes = {rid: r[0] for rid,r in index["routes"].items() if r[2] in {"1","6"} or rid in data["routes"]}
    for key, vehicle in reports(feed, routes, now):
        if not fresh(vehicle.timestamp, now):
            continue
        lat, lon = vehicle.position.latitude, vehicle.position.longitude
        name = nearest_corridor(lat, lon, grid)
        if name:
            route_id = vehicle.trip.route_id
            samples.append((key, vehicle, name))
            buses.append({"vehicle_id": key, "route_code": routes[route_id],
                          "component": component(index, route_id),
                          "corridor": name, "latitude": lat, "longitude": lon,
                          "reported_at": vehicle.timestamp, "fresh": True, "upcoming_stations": []})
    return {**result, "circulation": circulation(samples, feed.header.timestamp, now), "ok": True, "source": SOURCE, "feed_timestamp": feed.header.timestamp,
            "refresh_seconds": REFRESH_SECONDS, "vehicles": buses, "count": len(buses)}


class handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def reply(self, status, body):
        self.send_body(status, json.dumps(body, ensure_ascii=False, separators=(",",":"), allow_nan=False).encode(),
                       "application/json; charset=utf-8")

    def send_body(self, status, data, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self' 'unsafe-inline'; worker-src 'self'; manifest-src 'self'; img-src 'self'; "
                         "style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        if status == 200 and getattr(self, "share", 0):
            self.send_header("Vercel-CDN-Cache-Control", f"public, s-maxage={self.share}")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if len(self.path) > 2048 or self.path.count("&") > 48:
            return self.reply(400, {"error": "invalid_route_query"})
        url = urlsplit(self.path)
        if url.path == "/":
            page = Path(__file__).resolve().parents[1] / "tracker.html"
            return self.send_body(200, page.read_bytes(), "text/html; charset=utf-8")
        if url.path != "/api/fleet":
            return self.reply(404, {"ok": False, "error": "not_found"})
        params = parse_qs(url.query)
        if any(len(val) > 100 for values in params.values() for val in values):
            return self.reply(400, {"error":"invalid_route_query"})
        view = params.get("view", [""])[0]
        self.share = 120 if view in ("catalog", "spec", "route") else 10 if view in ("stats", "airport") else 0
        if params.get("view") == ["spec"]:
            spec = Path(__file__).resolve().parents[1] / "openapi.json"
            return self.send_body(200, spec.read_bytes(), "application/json; charset=utf-8")
        if params.get("view") == ["map"]:
            page = Path(__file__).resolve().parents[1] / "tracker.html"
            return self.send_body(200, page.read_bytes(), "text/html; charset=utf-8")
        expensive = view in ("plan","compare")
        if expensive and not _planning_slots.acquire(blocking=False):
            return self.reply(429, {"error":"busy"})
        try:
            return self.route_request(params)
        except (CatalogUnavailable, KeyError, IndexError, TypeError):
            return self.reply(503, {"ok": False, "error": "catalog_unavailable"})

        finally:
            if expensive:
                _planning_slots.release()

    def route_request(self, params):
        code = params.get("q", [""])[0].strip().upper()
        view = params.get("view", [""])[0]
        if view not in ("", "live", "route", "catalog", "network", "line", "plan", "bus", "airport", "stats", "compare"):
            return self.reply(400, {"error": "invalid_route_query"})
        if view in ("", "live", "route", "line") and not re.fullmatch(r"[A-Z0-9-]{1,80}", code):
            return self.reply(400, {"error": "invalid_route_query"})
        if view in ("stats", "airport"):
            try:
                feed = recent_feed(SOURCE)
                now = time.time()
                index = manifest()
                if view == "stats":
                    return self.reply(200, statistics(feed, index, classify_stop, now))
                updates = optional_updates()
                data = network()
                now = time.time()
                result = airport(data, reports(feed, data["routes"], now), updates, now)
                return self.reply(200, dict(result, feed_timestamp=feed.header.timestamp,
                                             catalog_version=index["version"]))
            except (OSError, ValueError):
                return self.reply(502, {"error": "official_feed_unavailable"})
        if view == "catalog":
            index = manifest()
            codes = defaultdict(set)
            for code, name, _ in index["routes"].values():
                if name:
                    codes[code].add(name)
                else:
                    codes[code]
            return self.reply(200, {"source": index["source"], "version": index["version"],
                                    "routes": [{"code": code, "names": sorted(names)}
                                               for code, names in sorted(codes.items())]})
        if view == "network":
            search = params.get("search", [""])[0][:100]
            def fold(value):
                return "".join(c for c in normalize("NFD", value.casefold()) if not combining(c))
            stations = sorted(station_index().values(), key=lambda stop: stop["name"])
            if search:
                text = fold(search)
                stations = [stop for stop in stations if text in fold(stop["name"])][:50]
            return self.reply(200, {"stations": stations})
        if view in ("plan","compare"):
            try:
                speed = float(params.get("walk_mps", ["1.2"])[0])
                transfer, access, egress = [int(params.get(k,[default])[0]) for k,default in
                    (("transfer_s",120),("access_s",0),("egress_s",0))]
                if not (0.4 <= speed <= 2 and 0 <= min(transfer,access,egress) and max(transfer,access,egress) <= 3600):
                    raise ValueError()
            except ValueError:
                return self.reply(400, {"error":"invalid_itinerary"})
            origin = params.get("origin", [""])[0]
            destination = params.get("destination", [""])[0]
            via = params.get("via", [""])[0]
            second_via = params.get("via2", [""])[0]
            closure = params.get("closure", [""])[0]
            outward = set(params.get("avoid", []))
            first_only = set(params.get("avoid_first", []))
            no_alight = set(params.get("no_alight", []))
            no_alight_return = set(params.get("no_alight_return", []))
            returning = set(params.get("avoid_return", []))
            stations = station_index()
            if (origin not in stations or destination not in stations or (via and via not in stations)
                    or (second_via and second_via not in stations)
                    or not (outward | returning | first_only | no_alight | no_alight_return | ({closure} if closure else set())) <= operational_corridors()):
                return self.reply(400, {"error": "invalid_itinerary"})
            closed = {closure} if closure else set()
            options = plan_choices(origin, destination, via, outward | closed, classify_stop, second_via, first_only, no_alight)
            result = {"legs": options[0] if options else None, "alternatives": options[1:]}
            if view == "compare":
                try:
                    feed = recent_feed(SOURCE)
                    updates = optional_updates()
                    now = time.time()
                    result["comparison"] = compare(options, network(), reports(feed, None, now),
                                                   updates, now, speed, transfer, access, egress)
                    result["feed_timestamp"] = feed.header.timestamp
                except (OSError, ValueError):
                    result["comparison_error"] = "official_feed_unavailable"
            result["catalog_version"] = manifest()["version"]
            if params.get("return") == ["1"]:
                options = plan_choices(destination, origin, "", returning | closed, classify_stop, no_alight=no_alight_return)
                result["return_legs"] = options[0] if options else None
                result["return_alternatives"] = options[1:]
            return self.reply(200, result)
        if view == "bus":
            if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", params.get("id",[""])[0]):
                return self.reply(400, {"error":"invalid_bus_query"})
            try:
                result = bus_stations(params.get("id", [""])[0])
            except (OSError, ValueError):
                return self.reply(502, {"error": "official_feed_unavailable"})
            return self.reply(200 if result else 404, result or {"error": "bus_unavailable"})
        if view == "line":
            if not any(entry[0] == code for entry in manifest()["routes"].values()):
                return self.reply(404, {"error":"route_not_found"})
            try:
                return self.reply(200, line_details(code))
            except (OSError, ValueError):
                return self.reply(502, {"error": "official_feed_unavailable"})
        if code == "CORREDORES":
            try:
                return self.reply(200, integrated_map(params.get("view", [""])[0]))
            except (OSError, ValueError):
                return self.reply(502, {"ok": False, "error": "official_feed_unavailable"})
        if not code or len(code) > 80:
            return self.reply(400, {"ok": False, "error": "invalid_route_query"})
        index = manifest()
        if not any(entry[0] == code for entry in index["routes"].values()):
            return self.reply(404, {"ok": False, "error": "route_not_found", "route": code})
        data = route_catalog(index, code)
        if view == "route":
            return self.reply(200, {**route_map(code, data)[0], "catalog_version": index["version"]})
        try:
            limit = int(params.get("limit", ["20"])[0])
            if not 1 <= limit <= 50:
                raise ValueError()
        except ValueError:
            return self.reply(400, {"ok": False, "error": "invalid_limit"})
        try:
            result = query(code, limit, data, compact=view == "live")
        except CatalogUnavailable:
            raise
        except (OSError, ValueError):
            return self.reply(502, {"ok": False, "error": "official_feed_unavailable"})
        result["catalog_version"] = index["version"]
        if params.get("compact") == ["1"]:
            stop_id = params.get("stop", [""])[0]
            for bus in result["vehicles"]:
                upcoming = bus["upcoming_stations"]
                bus["upcoming_stations"] = [s for s in upcoming if s["stop_id"] == stop_id] if stop_id else upcoming[:3]
            result["compact"] = True
        if params.get("view") == ["live"]:
            result.pop("stations", None)
            result.pop("shapes", None)
        return self.reply(200, result)
