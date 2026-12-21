"""Aggregates for public vehicles. No user identifiers or durable history."""
from collections import Counter, defaultdict
from math import floor, hypot
from statistics import median
from threading import Lock

from api._tracking import fresh, trip_key, xy

# agency.txt from the official GTFS. Unknown agencies remain unclassified.
AGENCIES = {"1": "troncal", "2": "alimentador", "3": "zonal", "4": "zonal",
            "5": "zonal", "6": "dual", "7": "cable"}


def component(index, route):
    return AGENCIES.get(index["routes"].get(route, (None, None, None))[2], "sin_clasificar")


def statistics(feed, index, classify, now):
    latest = {}
    unidentified = 0
    for e in feed.entity:
        if e.is_deleted or not e.HasField("vehicle"):
            continue
        v = e.vehicle
        key = v.vehicle.id
        if not key:
            unidentified += 1
        elif key not in latest or v.timestamp > latest[key].timestamp:
            latest[key] = v
    components, codes, corridors, zones, ages = (Counter() for _ in range(5))
    for v in latest.values():
        rid = v.trip.route_id
        components[component(index, rid)] += 1
        codes[index["routes"].get(rid, ["sin_clasificar"])[0]] += 1
        age = now - v.timestamp
        lat, lon = v.position.latitude, v.position.longitude
        if not v.timestamp or age < -30 or not (3 < lat < 6 and -76 < lon < -72):
            ages["invalid"] += 1
        elif age > 90:
            ages["stale"] += 1
        else:
            ages["under_30s" if age <= 30 else "30_to_90s"] += 1
            name = classify(lat, lon)
            if name:
                corridors[name] += 1
            zones[f"{floor(lat*50)/50:.2f},{floor(lon*50)/50:.2f}"] += 1
    return dict(total=len(latest), missing_id=unidentified, commercial_service=None,
                components={k: components[k] for k in sorted(set(AGENCIES.values()) | set(components))},
                by_route=codes, freshness=ages, fresh_by_corridor=corridors,
                fresh_grid=zones, grid_degrees=0.02, feed_timestamp=feed.header.timestamp,
                catalog_version=index["version"], source=index["source"])


_lock = Lock()
_previous = {}
_snapshot = None


def circulation(rows, timestamp, now):
    """Median displacement speed in local cells, excluding reported station dwell."""
    global _previous, _snapshot
    with _lock:
        if _snapshot and timestamp == _snapshot[0] and now <= _snapshot[1]:
            return _snapshot[2]
        observations, cells = {}, defaultdict(list)
        for key, v, name in rows:
            if not v.vehicle.id or not v.trip.trip_id or not fresh(v.timestamp, now):
                continue
            point = v.position.latitude, v.position.longitude
            stopped = v.HasField("current_status") and v.current_status == v.STOPPED_AT
            ident = trip_key(v)
            prev = _previous.get(ident)
            observations[ident] = (v.timestamp, point, name, stopped)
            if not prev or prev[2] != name or prev[3] or stopped:
                continue
            elapsed = v.timestamp - prev[0]
            if not 15 <= elapsed <= 90 or not fresh(prev[0], now):
                if 0 <= elapsed < 15:
                    observations[ident] = prev
                continue
            speed = hypot(*xy(prev[1], point)) * 3.6 / elapsed
            if speed <= 90:
                cells[name, floor(point[0]*100), floor(point[1]*100)].append((speed, elapsed))
        result = []
        for (name, y, x), values in cells.items():
            if len(values) < 3:
                continue
            speed = median(v for v, _ in values)
            slow = sum(v < 8 and dt >= 40 for v, dt in values)
            result.append(dict(corridor=name, latitude=(y+.5)/100, longitude=(x+.5)/100,
                               sample=len(values), median_kmh=round(speed, 1),
                               stationary=sum(v < 1 and dt >= 40 for v, dt in values),
                               state="possible_delay" if slow >= 3 and speed < 8 else
                               "slow" if speed < 15 else "moving"))
        if not _snapshot or timestamp > _snapshot[0]:
            _previous = observations
            _snapshot = timestamp, now + 10, result
        return result
