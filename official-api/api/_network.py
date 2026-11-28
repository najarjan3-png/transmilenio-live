"""Static station-to-station planning for the bundled official GTFS network."""
from functools import lru_cache
import heapq
from math import ceil, floor, hypot
from collections import defaultdict


from api._catalog import manifest, static_network


def network():
    return static_network(manifest()["version"])


def station_index():
    return indexed_stations(manifest()["version"])


@lru_cache(maxsize=2)
def indexed_stations(version):
    return {group: {"id": group, "name": name} for name, _, _, group in static_network(version)["stops"].values()}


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


def planning_graph(closure, classify, no_alight=frozenset()):
    return build_graph(manifest()["version"], closure, classify, no_alight)


@lru_cache(maxsize=3)
def build_graph(version, closure, classify, no_alight):
    data = static_network(version)
    stop_rows = data["stops"]
    blocked = {id for id, (_, lat, lon, _) in stop_rows.items()
               if closure and classify(lat, lon) in closure}
    no_exit = {id for id, (_, lat, lon, _) in stop_rows.items()
               if no_alight and classify(lat, lon) in no_alight}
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
                if stop not in no_exit:
                    graph[node].append(((group,), 0, None))
                if index + 1 >= len(pattern):
                    continue
                next_stop = pattern[index + 1][1]
                if next_stop in blocked:
                    continue
                target = stop_rows[next_stop][3]
                graph[node].append((nodes[index + 1], 1, (code, name, group, target)))
    # Index platforms in 240 m cells to keep the full zonal network practical.
    cells = defaultdict(list)
    links = {}
    for group, ids in platforms.items():
        for id in set(ids):
            _, lat, lon, _ = stop_rows[id]
            y, x = lat * 111195, lon * 110830
            row, col = floor(y / 240), floor(x / 240)
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    for other, oy, ox in cells.get((row + dy, col + dx), ()):
                        if other == group:
                            continue
                        meters = round(hypot(y - oy, x - ox))
                        if meters <= 240:
                            key = tuple(sorted((group, other)))
                            links[key] = min(links.get(key, 240), meters)
            cells[row, col].append((group, y, x))
    for (origin, destination), meters in links.items():
        cost = 5 + ceil(meters / 30)
        graph[(origin,)].append(((destination,), cost, ("walk", origin, destination, meters)))
        graph[(destination,)].append(((origin,), cost, ("walk", destination, origin, meters)))
    return graph


def plan_choices(origin, destination, via, exclusions, classify, campus_from=False, campus_to=False, second_via="", first_only=(), no_alight=()):
    graph = planning_graph(frozenset(exclusions), classify, frozenset(no_alight))
    first_graph = planning_graph(frozenset(exclusions) | frozenset(first_only), classify, frozenset(no_alight)) if first_only else None
    stops = station_index()

    def endpoint_options(id, campus):
        options = [(id, None)]
        if campus:
            # Av. 39 represents the campus in the planner. The Septima stops
            # are separate boarding options and require an outdoor walk.
            for alternate in ("73073", "73076", "71379", "71414"):
                if graph.get((alternate,)):
                    options.append((alternate, stops[alternate]["name"]))
        return options

    def key(legs):
        return tuple(tuple((ride.get("route"), ride["from"], ride["to"]) for ride in leg)
                     for leg in legs)

    found = {}
    for start, from_walk in endpoint_options(origin, campus_from):
        for end, to_walk in endpoint_options(destination, campus_to):
            points = [start, *filter(None, (via, second_via)), end]
            pairs = list(zip(points, points[1:]))
            def solve(index, a, b, avoid=""):
                if index == 0 and first_graph is not None:
                    if via or second_via:
                        return plan_leg(a, b, first_graph, avoid)
                    return plan_leg(a, b, graph, avoid, initial_graph=first_graph)
                return plan_leg(a, b, graph, avoid)
            base = [solve(i, a, b) for i, (a, b) in enumerate(pairs)]
            if any(leg is None for leg in base):
                continue
            variants = [base]
            for index, (a, b) in enumerate(pairs):
                initial_codes = list(dict.fromkeys(step["route"] for step in base[index] if "route" in step))
                pending = [frozenset({code}) for code in initial_codes]
                examined = set()
                while pending and len(examined) < 6:
                    banned = pending.pop(0)
                    if banned in examined:
                        continue
                    examined.add(banned)
                    replacement = solve(index, a, b, banned)
                    if replacement is None:
                        continue
                    variants.append([*base[:index], replacement, *base[index + 1:]])
                    if len(banned) < 2:
                        pending.extend(banned | {step["route"]} for step in replacement if "route" in step)
            for variant in variants:
                legs = [leg.copy() for leg in variant]
                if from_walk:
                    legs[0].insert(0, {"kind": "walk", "from": "Javeriana", "to": from_walk, "meters": None})
                if to_walk:
                    legs[-1].append({"kind": "walk", "from": to_walk, "to": "Javeriana", "meters": None})
                found.setdefault(key(legs), legs)

    def rank(legs):
        return sum(12 + step["stops"] if step.get("route") else
                   5 + ceil((step.get("meters") or 450) / 30)
                   for leg in legs for step in leg)

    return sorted(found.values(), key=rank)[:7]


def plan_leg(origin, destination, graph, avoid_route="", initial_graph=None):
    banned = {avoid_route} if isinstance(avoid_route, str) else avoid_route
    start = ((origin,), 0 if initial_graph is not None else 2, False)
    goal = (destination,)
    queue, best, parents = [(0, start)], {start: 0}, {}
    finish = None
    while queue:
        cost, state = heapq.heappop(queue)
        node, phase, walked = state
        if node == goal:
            finish = state
            break
        if best[state] != cost:
            continue
        edges = (initial_graph if phase < 2 else graph).get(node, ())
        for target, weight, ride in edges:
            if ride and ride[0] in banned:
                continue
            if ride and ride[0] == "walk" and walked:
                continue
            next_walked = (ride[0] == "walk") if ride else walked
            next_phase = phase
            if phase == 0 and ride and ride[0] != "walk":
                next_phase = 1
            elif phase == 1 and len(node) == 3 and len(target) == 1:
                next_phase = 2
            target_state = (target, next_phase, next_walked)
            total = cost + weight
            if total >= best.get(target_state, float("inf")):
                continue
            best[target_state] = total
            parents[target_state] = state, ride
            heapq.heappush(queue, (total, target_state))
    if finish is None:
        return None
    steps = []
    state = finish
    while state != start:
        node, _, _ = state
        state, ride = parents[state]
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

