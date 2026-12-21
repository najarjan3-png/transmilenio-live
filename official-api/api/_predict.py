"""Compare complete itineraries without assigning a wait to a missing bus."""
from collections import defaultdict
from math import ceil
import re

from api._tracking import fresh, trip_key, updates_for, distance


def boarding_index(data, rows, updates, wanted, now):
    """Match exact platform sequences. Ambiguous variants stay unpriced."""
    out = defaultdict(list)
    selected = [(k, v) for k, v in rows if v.trip.route_id in wanted and fresh(v.timestamp, now)]
    official = updates_for(updates, {trip_key(v) for _, v in selected}, now) if (
        updates and fresh(updates.header.timestamp, now)) else {}
    for key, v in selected:
        rid = v.trip.route_id
        if not v.stop_id or not v.HasField("current_stop_sequence"):
            continue
        ref = [v.current_stop_sequence, v.stop_id]
        variants = [(p, stops.index(ref)) for p, stops in enumerate(data["patterns"][rid]) if ref in stops]
        if len(variants) != 1:
            continue
        p, start = variants[0]
        stops = data["patterns"][rid][p]
        times = data["times"][rid][p]
        update = official.get(trip_key(v)) if all(trip_key(v)) else None
        if update and update.trip.schedule_relationship not in (0, 1):
            continue
        events = {e.stop_sequence: e for e in update.stop_time_update if e.HasField("stop_sequence")} if update else {}
        for i in wanted[rid].get(p, ()):
            if i < start:
                continue
            seq, sid = stops[i]
            event = events.get(seq)
            if event and (event.schedule_relationship != 0 or (event.stop_id and event.stop_id != sid)):
                continue
            if event and event.arrival.HasField("time"):
                at = event.arrival.time
                source = "official_trip_update"
                observed = min(v.timestamp, update.timestamp)
            elif times and i > start:
                # A reference can lag behind the vehicle. Do not extrapolate from
                # a distant platform, or from a platform the GPS has passed.
                pos = (v.position.latitude, v.position.longitude)
                if distance(pos, data["stops"][v.stop_id][1:3]) > 120:
                    continue
                at = v.timestamp + times[i] - times[start]
                source, observed = "scheduled_running_time", v.timestamp
            else:
                continue
            if now < at <= now + 3600:
                out[rid, p, i].append(dict(vehicle_id=key, arrival_at=at,
                    source=source, reported_at=observed, valid_until=min(at, observed+90)))
    return {k: sorted(v, key=lambda a: a["arrival_at"]) for k, v in out.items()}


def compare(options, data, rows, updates, now, walk_speed, transfer, access, egress):
    wanted = defaultdict(lambda: defaultdict(set))
    for legs in options:
        for leg in legs:
            for step in leg:
                if "route" in step:
                    wanted[step["route_id"]][step["pattern"]].add(step["start"])
    arrivals = boarding_index(data, rows, updates, wanted, now)
    results = []
    for number, legs in enumerate(options):
        walking, riding, waits, rides = access, 0, 0, 0
        missing, candidates = set(), []
        for leg in legs:
            for step in leg:
                if step.get("kind") == "walk":
                    walking += ceil(step["meters"] / walk_speed)
                    continue
                rid, p, start = step["route_id"], step["pattern"], step["start"]
                times = data["times"][rid][p]
                ready = now + walking + riding + waits + rides * transfer
                bus = next((a for a in arrivals.get((rid, p, start), ()) if a["arrival_at"] >= ready), None)
                if not bus or missing:
                    missing.add("wait")
                else:
                    waits += ceil(bus["arrival_at"] - ready)
                    candidates.append(dict(bus, route=step["route"], stop_id=data["patterns"][rid][p][start][1]))
                duration = times[step["end"]] - times[start] if times else 0
                if duration <= 0:
                    missing.add("ride")
                riding += max(0, duration)
                rides += 1
        walking += egress
        changes = max(0, rides-1)
        total = walking + riding + waits + changes * transfer
        results.append(dict(option=number, total_seconds=None if missing else total,
            walk_seconds=walking, ride_seconds=None if "ride" in missing else riding,
            wait_seconds=None if "wait" in missing else waits, transfers=changes,
            transfer_seconds=changes * transfer, missing=sorted(missing), boardings=candidates,
            confidence="insufficient" if missing else "low" if not candidates or any(
                a["source"] != "official_trip_update" for a in candidates) else "medium",
            valid_until=min((a["valid_until"] for a in candidates), default=None)))
    results.sort(key=lambda r: (r["total_seconds"] is None, r["total_seconds"] or 0, r["transfers"]))
    complete = [r for r in results if r["total_seconds"] is not None]
    reason = None
    if len(complete) >= 2:
        best, second = complete[:2]
        savings = second["total_seconds"] - best["total_seconds"]
        extra = best["wait_seconds"] - second["wait_seconds"]
        reason = (f"Conviene esperar {extra} s más. " if extra > 0 and savings else "") + (
            f"La opción {best['option']+1} ahorra {savings} s frente a la opción {second['option']+1}, "
            "incluidas caminatas, esperas y conexiones." if savings else "Empate en tiempo estimado.")
    return dict(estimates=results, recommended=complete[0]["option"] if reason else None,
                reason=reason, evaluated_at=int(now), walk_mps=walk_speed, transfer_buffer_s=transfer,
                scope="complete_options_only", ride_source="scheduled_running_time")


def airport(data, rows, updates, now):
    stops = {sid: s for sid, s in data["stops"].items()
             if re.fullmatch(r"aeropuer?to\s+el\s*dorado", s[0], re.I)}
    wanted = defaultdict(lambda: defaultdict(set))
    connections = defaultdict(set)
    for rid, patterns in data["patterns"].items():
        for p, calls in enumerate(patterns):
            for i, (_, sid) in enumerate(calls):
                if sid in stops:
                    wanted[rid][p].add(i)
                    connections[sid].add(data["routes"][rid][0])
    arrivals = boarding_index(data, rows, updates, wanted, now)
    vehicles = defaultdict(list)
    for key, v in rows:
        if v.trip.route_id in wanted and fresh(v.timestamp, now):
            vehicles[v.trip.route_id].append(dict(vehicle_id=key, reported_at=v.timestamp,
                direction_id=v.trip.direction_id if v.trip.HasField("direction_id") else None))
    services = []
    for rid, variants in wanted.items():
        code, name = data["routes"][rid]
        calls = data["patterns"][rid]
        visits = [(p, i, calls[p][i][1]) for p, indexes in variants.items() for i in indexes]
        eta = [dict(a, stop_id=sid, destination=data["stops"][calls[p][-1][1]][0])
               for p, i, sid in visits for a in arrivals.get((rid, p, i), ())]
        services.append(dict(route_id=rid, code=code, name=name, vehicles=vehicles[rid],
            stops=sorted({sid for _, _, sid in visits}),
            arrivals=sorted(eta, key=lambda a:a["arrival_at"])[:5]))
    return dict(services=sorted(services, key=lambda x:x["code"]),
        stations=[dict(stop_id=sid, name=s[0], group=s[3], connections=sorted(connections[sid]))
                  for sid,s in stops.items() if connections[sid]])
