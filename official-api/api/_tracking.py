"""Match official GTFS-RT reports to the isolated GTFS static catalog."""
from bisect import bisect_left
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from hashlib import sha256
import json
import math
from statistics import median
from threading import Lock

from google.transit import gtfs_realtime_pb2 as rt

from api._catalog import manifest, route_shard

BOGOTA = timezone(timedelta(hours=-5))
FRESH_SECONDS = 90
_observations = {}
_observations_lock = Lock()


def geometry(route_id, pattern_index):
    data = manifest()
    return geometry_for(data["version"], data["files"][route_id], route_id, pattern_index)


def fresh(timestamp, now, max_age=FRESH_SECONDS):
    return -30 <= now - timestamp <= max_age


def xy(origin, point):
    lat, lon = origin
    return ((point[1] - lon) * 111195 * math.cos(math.radians(lat)),
            (point[0] - lat) * 111195)


def distance(a, b):
    return math.hypot(*xy(a, b))


def station(data, stop_id):
    row = data["stops"].get(stop_id)
    if row is None:
        return None
    name, lat, lon, parent = row
    return {"stop_id": stop_id, "name": name, "parent_station_name": parent,
            "latitude": lat, "longitude": lon}


def coordinates(stop):
    return stop[1:3]


@lru_cache(maxsize=128)
def geometry_for(version, file, route_id, pattern_index):
    data = route_shard(version, file)
    shape_id, calls = data["patterns"][route_id][pattern_index]
    points = data["shapes"].get(shape_id, [])
    cumulative = [0.0]
    for previous, current in zip(points, points[1:]):
        cumulative.append(cumulative[-1] + distance(previous, current))
    # Match each stop in trip order. A repeated stop must advance along the shape.
    indices = []
    start = 0
    for _, stop_id in calls:
        if start >= len(points):
            return None
        stop = coordinates(data["stops"][stop_id])
        index = min(range(start, len(points)), key=lambda i: distance(stop, points[i]))
        if distance(stop, points[index]) > 120:
            return None
        indices.append(index)
        start = index + 1
    return points, cumulative, indices


def project(position, route_id, pattern_index, call_index, stopped):
    shape = geometry(route_id, pattern_index)
    if not shape or (call_index == 0 and not stopped):
        return None
    points, cumulative, indices = shape
    end = indices[call_index]
    if stopped:
        offset = distance(position, points[end])
        return (cumulative[end], None, offset) if offset <= 100 else None
    start = indices[call_index - 1]
    best = None
    for i in range(start, end):
        x, y = xy(position, points[i])
        x2, y2 = xy(position, points[i + 1])
        dx, dy = x2 - x, y2 - y
        length_sq = dx * dx + dy * dy
        if not length_sq:
            continue
        fraction = max(0, min(1, -(x * dx + y * dy) / length_sq))
        offset = math.hypot(x + fraction * dx, y + fraction * dy)
        progress = cumulative[i] + fraction * (cumulative[i + 1] - cumulative[i])
        bearing = round(math.degrees(math.atan2(dx, dy))) % 360
        if best is None or offset < best[0]:
            best = offset, progress, bearing
    if best and best[0] <= 100:
        return best[1], best[2], best[0]


def match(data, vehicle):
    if not vehicle.HasField("current_stop_sequence") or not vehicle.stop_id:
        return None
    route_id = vehicle.trip.route_id
    trip = data["trips"].get(vehicle.trip.trip_id)
    if trip and trip[0] != route_id:
        return None
    patterns = data["patterns"].get(route_id, [])
    indices = [trip[1]] if trip else range(len(patterns))
    matches = []
    for index in indices:
        _, calls = patterns[index]
        position = bisect_left(calls, [vehicle.current_stop_sequence, ""])
        if position < len(calls) and calls[position] == [vehicle.current_stop_sequence, vehicle.stop_id]:
            matches.append((index, position))
    if not matches:
        return None
    # Some scheduled variants omit initial stops but share the remaining shape and calls.
    suffixes = {(patterns[i][0], tuple(map(tuple, patterns[i][1][j:]))) for i, j in matches}
    if len(suffixes) == 1:
        index, position = max(matches, key=lambda match: match[1])
        return (index, position, "static_trip" if trip else "route_stop_sequence")


def trip_key(message):
    trip = message.trip
    return (trip.route_id, trip.trip_id, trip.start_date, trip.start_time, message.vehicle.id)


def updates_for(feed, keys, now):
    updates = {}
    for entity in feed.entity:
        if entity.is_deleted or not entity.HasField("trip_update"):
            continue
        entry = entity.trip_update
        key = trip_key(entry)
        if key not in keys or not entry.HasField("timestamp") or not fresh(entry.timestamp, now):
            continue
        previous = updates.get(key)
        if previous is None or entry.timestamp > previous.timestamp:
            updates[key] = entry
    return updates


def arrival(vehicle, update, call, call_index, now, data):
    if update is None or not all(trip_key(vehicle)):
        return None, False
    if update.trip.schedule_relationship not in (rt.TripDescriptor.SCHEDULED, rt.TripDescriptor.ADDED):
        return None, True
    sequence, stop_id = call
    for event in update.stop_time_update:
        if event.HasField("stop_sequence") and event.stop_sequence != sequence:
            continue
        if event.stop_id and event.stop_id != stop_id:
            continue
        if not event.stop_id and not event.HasField("stop_sequence"):
            continue
        if event.schedule_relationship in (rt.TripUpdate.StopTimeUpdate.SKIPPED,
                                            rt.TripUpdate.StopTimeUpdate.NO_DATA):
            return None, True
        if event.arrival.HasField("time"):
            return future_arrival(event.arrival.time, now, "official_trip_update",
                                  update.timestamp), True

    trip = data["trips"].get(vehicle.trip.trip_id)
    if (not trip or trip[0] != vehicle.trip.route_id or trip[2] != vehicle.trip.start_time
            or update.trip.schedule_relationship != rt.TripDescriptor.SCHEDULED
            or vehicle.trip.schedule_relationship != rt.TripDescriptor.SCHEDULED
            or not update.HasField("delay")):
        return None, False
    date = vehicle.trip.start_date
    info = data["feed"]
    if not info["feed_start_date"] <= date <= info["feed_end_date"]:
        return None, False
    try:
        service_day = datetime.strptime(date, "%Y%m%d").replace(tzinfo=BOGOTA)
        hours, minutes, seconds = map(int, trip[3][call_index].split(":"))
    except ValueError:
        return None, False
    scheduled = service_day + timedelta(hours=hours, minutes=minutes, seconds=seconds)
    return future_arrival(int(scheduled.timestamp()) + update.delay, now,
                          "static_schedule_adjusted_by_official_delay", update.timestamp), False


def future_arrival(timestamp, now, source, observed_at):
    if 0 < timestamp - now <= 1800 and fresh(observed_at, now):
        return {"arrival_at": timestamp, "seconds": math.ceil(timestamp - now),
                "source": source, "reported_at": observed_at}


def service_seconds(value):
    hours, minutes, seconds = map(int, value.split(":"))
    return hours * 3600 + minutes * 60 + seconds


def running_times(route, pattern_index):
    data = manifest()
    return running_times_for(data["version"], data["files"][route], route, pattern_index)


@lru_cache(maxsize=128)
def running_times_for(version, file, route, pattern_index):
    rows = [row[3] for row in route_shard(version, file)["trips"].values() if row[:2] == [route, pattern_index]]
    durations = []
    for row in rows:
        try:
            times = [service_seconds(value) for value in row]
        except ValueError:
            continue
        durations.append([b - a for a, b in zip(times, times[1:])])
    return tuple(median(values) for values in zip(*durations))


def planned_arrival(route, pattern_index, call_index, index, progress, cumulative, indices, now, reported_at):
    times = running_times(route, pattern_index)
    if index > len(times):
        return None
    remaining = list(times[max(0, call_index - 1):index])
    if not remaining or any(seconds <= 0 for seconds in remaining):
        return None
    if call_index:
        start, end = (cumulative[indices[i]] for i in (call_index - 1, call_index))
        if end > start:
            remaining[0] *= max(0, min(1, (end - progress) / (end - start)))
    seconds = math.ceil(sum(remaining))
    if reported_at + seconds > now and fresh(reported_at, now):
        return {"arrival_at": reported_at + seconds, "seconds": math.ceil(reported_at + seconds - now),
                "source": "scheduled_running_time", "reported_at": reported_at}


def enrich(item, vehicle, update, now, data):
    item.update(station_reference=station(data, vehicle.stop_id), upcoming_stations=[],
                direction=None, pattern_match=None, progress_m=None)
    if vehicle.trip.HasField("direction_id"):
        item["direction_id"] = vehicle.trip.direction_id
    if vehicle.position.HasField("bearing") and 0 <= vehicle.position.bearing < 360:
        item["direction"] = {"bearing_deg": vehicle.position.bearing, "source": "vehicle_report"}
    if not fresh(vehicle.timestamp, now):
        return item
    matched = match(data, vehicle)
    if matched is None:
        return item
    pattern_index, call_index, match_source = matched
    route = vehicle.trip.route_id
    _, calls = data["patterns"][route][pattern_index]
    item["pattern_match"] = match_source
    item["pattern_id"] = f"{route}:{pattern_index}"
    key = trip_key(vehicle)
    if all(key):
        item["tracking_id"] = sha256(json.dumps(key).encode()).hexdigest()[:24]
    item["matched_stop_sequence"] = calls[call_index][0]
    item["destination"] = station(data, calls[-1][1])
    position = item["latitude"], item["longitude"]
    stopped = vehicle.HasField("current_status") and vehicle.current_status == rt.VehiclePosition.STOPPED_AT
    projection = project(position, route, pattern_index, call_index, stopped)
    if not stopped and call_index + 1 < len(calls):
        # Compare the two adjacent shape sections. Live reports can still reference
        # the station just passed, so the reference is not treated as the next stop.
        following = project(position, route, pattern_index, call_index + 1, False)
        shape = geometry(route, pattern_index)
        if following and shape:
            _, cumulative, indices = shape
            if following[0] > cumulative[indices[call_index]] + 25:
                if not projection or following[2] + 20 < projection[2]:
                    call_index += 1
                    projection = following
                elif abs(following[2] - projection[2]) < 20:
                    return item
    if projection:
        progress, bearing, _ = projection
        item["progress_m"] = round(progress)
        if bearing is not None and item["direction"] is None:
            item["direction"] = {"bearing_deg": bearing, "source": "gtfs_shape_toward_station"}
        _, cumulative, indices = geometry(route, pattern_index)
    motion = observe(vehicle, route, pattern_index, call_index, projection, now)
    with _observations_lock:
        history = _observations.get(key, ())
    speeds = []
    if history and history[-1][0] == vehicle.timestamp:
        for a,b in zip(history, history[1:]):
            detail = movement(a,b)
            if detail:
                speeds.append(detail[0])
            else:
                speeds.clear()
        for sample in reversed(history[:-1]):
            if distance(sample[3], position) > 12:
                break
            item["stationary_seconds"] = vehicle.timestamp - sample[0]
    if update and update.HasField("delay"):
        item["official_delay_seconds"] = update.delay
    if motion and not stopped:
        item["observed_speed_kmh"] = round(motion[0] * 3.6)
    if motion and (item["direction"] is None or item["direction"]["source"] != "vehicle_report"):
        item["direction"] = {"bearing_deg": motion[1], "source": "consecutive_vehicle_reports"}
    for index in range(call_index, len(calls)):
        stop = station(data, calls[index][1])
        stop["stop_sequence"] = calls[index][0]
        stop["straight_line_distance_m"] = round(distance(position, (stop["latitude"], stop["longitude"])))
        stop["route_distance_m"] = round(cumulative[indices[index]] - progress) if projection else None
        stop["arrival"], blocked = arrival(vehicle, update, calls[index], index, now, data)
        stop["gps_eta_allowed"] = not stopped and not blocked and stop["arrival"] is None
        if motion and stop["gps_eta_allowed"]:
            meters = stop["route_distance_m"]
            if meters and meters >= 25:
                projected_at = vehicle.timestamp + meters / motion[0]
                if 0 < projected_at - now <= 600:
                    stop["arrival"] = future_arrival(
                        round(projected_at), now, "recent_gps_progress", vehicle.timestamp)
        if not stop["arrival"] and not blocked and projection:
            stop["arrival"] = planned_arrival(route, pattern_index, call_index, index, progress,
                                              cumulative, indices, now, vehicle.timestamp)
        eta = stop["arrival"]
        if eta:
            eta["valid_until"] = min(eta["arrival_at"], vehicle.timestamp + 90, eta["reported_at"] + 90)
            eta["confidence"] = "medium" if eta["source"] == "official_trip_update" else "low"
            if eta["source"] == "recent_gps_progress" and len(speeds) >= 3:
                bounds = [round(vehicle.timestamp + meters / v) for v in (max(speeds), min(speeds))]
                if bounds[0] > now:
                    eta.update(range_at=bounds, range_method="observed_speed_envelope",
                               samples=len(speeds), confidence="medium")
        item["upcoming_stations"].append(stop)
    return item


def observe(vehicle, route, pattern_index, call_index, projection, now):
    """Use distinct GPS timestamps on the same active trip and ordered shape."""
    key = trip_key(vehicle)
    if not projection or not all(key):
        return None
    current = (vehicle.timestamp, (route, pattern_index, call_index), projection[0],
               (vehicle.position.latitude, vehicle.position.longitude))
    with _observations_lock:
        for expired in [k for k, pair in _observations.items() if not fresh(pair[-1][0], now)]:
            del _observations[expired]
        pair = tuple(a for a in _observations.get(key, ()) if fresh(a[0], now))
        if pair and pair[-1][1][:2] != current[1][:2]:
            pair = ()
        if not pair or current[0] > pair[-1][0]:
            sample = (*pair[-5:], current)
            if key in _observations or len(_observations) < 500:
                _observations[key] = sample
        elif current[0] == pair[-1][0]:
            sample = pair
        else:
            return None
    if len(sample) < 2:
        return None
    return movement(*sample[-2:])


def movement(previous, current):
    elapsed = current[0] - previous[0]
    delta = current[2] - previous[2]
    if (previous[1][:2] != current[1][:2] or previous[1][2] > current[1][2]
            or not 8 <= elapsed <= 90 or delta < 25):
        return None
    speed = delta / elapsed
    if not 1.5 <= speed <= 25:
        return None
    east, north = xy(previous[3], current[3])
    if math.hypot(east, north) < 20:
        return None
    return speed, round(math.degrees(math.atan2(east, north))) % 360
