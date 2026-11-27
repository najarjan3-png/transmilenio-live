"""Static station-to-station planning for the bundled official GTFS network."""
import base64
from functools import lru_cache
import gzip
import heapq
import json
from math import ceil, hypot
from pathlib import Path
from collections import defaultdict


@lru_cache(maxsize=1)
def network():
    path = Path(__file__).resolve().parents[1] / "network.b64"
    return json.loads(gzip.decompress(base64.b64decode(path.read_bytes())))


@lru_cache(maxsize=1)
def station_index():
    return {group: {"id": group, "name": name} for name, _, _, group in network()["stops"].values()}


def make_plan(origin, destination, via, closure, classify):
    excluded = frozenset([closure]) if isinstance(closure, str) and closure else frozenset(closure)
    graph = planning_graph(excluded, classify)
    waypoints = [origin, via, destination] if via else [origin, destination]
    legs = []
    for start, end in zip(waypoints, waypoints[1:]):
        path = plan_leg(start, end, graph)
        if path is None:
            return None
        legs.append(path)
    return legs


@lru_cache(maxsize=5)
def planning_graph(closure, classify):
    data = network()
    stop_rows = data["stops"]
    blocked = {id for id, (_, lat, lon, _) in stop_rows.items()
               if closure and classify(lat, lon) in closure}
    graph = defaultdict(list)
    platforms = defaultdict(list)
    for route_id, patterns in data["patterns"].items():
        code, name = data["routes"][route_id]
        if not code:
            continue
        for pindex, pattern in enumerate(patterns):
            nodes = [(route_id, pindex, i) for i in range(len(pattern))]
            for index, (_, stop) in enumerate(pattern):
                _, _, _, group = stop_rows[stop]
                if stop in blocked:
                    continue
                node = nodes[index]
                platforms[group].append(stop)
                graph[(group,)].append((node, 12, None))
                graph[node].append(((group,), 0, None))
                if index + 1 >= len(pattern):
                    continue
                next_stop = pattern[index + 1][1]
                if next_stop in blocked:
                    continue
                target = stop_rows[next_stop][3]
                graph[node].append((nodes[index + 1], 1, (code, name, group, target)))
    # Nearby platforms with different GTFS parent IDs can be used as an
    # outdoor interchange. Keep these links distinct from an in-station transfer.
    for index, (origin, from_ids) in enumerate(platforms.items()):
        start = [stop_rows[id][1:3] for id in set(from_ids)]
        for destination, to_ids in list(platforms.items())[index + 1:]:
            finish = [stop_rows[id][1:3] for id in set(to_ids)]
            meters = round(min(hypot((a - c) * 111195, (b - d) * 110830)
                               for a, b in start for c, d in finish))
            if meters > 240:
                continue
            cost = 5 + ceil(meters / 30)
            graph[(origin,)].append(((destination,), cost, ("walk", origin, destination, meters)))
            graph[(destination,)].append(((origin,), cost, ("walk", destination, origin, meters)))
    return graph


def plan_leg(origin, destination, graph):
    start, goal = (origin,), (destination,)
    queue, best, parents = [(0, start)], {start: 0}, {}
    while queue:
        cost, node = heapq.heappop(queue)
        if node == goal:
            break
        if best[node] != cost:
            continue
        for target, weight, ride in graph[node]:
            total = cost + weight
            if total >= best.get(target, float("inf")):
                continue
            best[target] = total
            parents[target] = node, ride
            heapq.heappush(queue, (total, target))
    if goal not in best:
        return None
    steps = []
    node = goal
    while node != start:
        node, ride = parents[node]
        steps.append((node, ride))
    rides = []
    stations = station_index()
    previous_pattern = None
    for node, ride in reversed(steps):
        if ride is None:
            continue
        if ride[0] == "walk":
            _, group, target, meters = ride
            rides.append({"kind": "walk", "from": stations[group]["name"],
                          "to": stations[target]["name"], "meters": meters})
            previous_pattern = None
            continue
        code, name, group, target = ride
        pattern = node[:2]
        if pattern == previous_pattern:
            rides[-1]["to"] = stations[target]["name"]
            rides[-1]["stops"] += 1
        else:
            rides.append({"route": code, "direction": name, "from": stations[group]["name"],
                          "to": stations[target]["name"], "stops": 1})
        previous_pattern = pattern
    return rides

