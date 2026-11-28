"""Build or refresh all official route shards and the network used by the planner."""
import argparse
import csv
import gzip
import hashlib
import io
import json
import re
import tempfile
from collections import defaultdict
from pathlib import Path
from urllib.parse import quote, urlencode
from urllib.request import urlopen
from zipfile import ZipFile

BUCKET = "https://storage.googleapis.com/gtfs-estaticos/"
LIST = "https://storage.googleapis.com/storage/v1/b/gtfs-estaticos/o"
SCHEMA = 1


def latest():
    page, objects = None, []
    while True:
        args = {"fields": "items(name,generation,size),nextPageToken", "maxResults": 1000}
        if page:
            args["pageToken"] = page
        with urlopen(LIST + "?" + urlencode(args), timeout=25) as response:
            result = json.load(response)
        objects.extend(x for x in result.get("items", []) if re.fullmatch(r"GTFS_\d{8}\.zip", x["name"]))
        page = result.get("nextPageToken")
        if not page:
            item = max(objects, key=lambda x: (x["name"], int(x["generation"])))
            return BUCKET + quote(item["name"]), item["generation"], int(item["size"])


def rows(archive, name):
    with archive.open(name + ".txt") as file:
        yield from csv.DictReader(io.TextIOWrapper(file, encoding="utf-8-sig"))


def write(path, data):
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    path.write_bytes(gzip.compress(payload, compresslevel=5, mtime=0) if path.suffix == ".gz" else payload)


def seconds(value):
    h, m, s = map(int, value.split(":"))
    return h * 3600 + m * 60 + s


def build(path, output, source, version):
    root = output / version
    root.mkdir(parents=True, exist_ok=True)
    with ZipFile(path) as archive:
        route_rows = {r["route_id"]: r for r in rows(archive, "routes")}
        codes = {id: (row["route_short_name"].strip() or id).upper() for id, row in route_rows.items()}
        trips = {r["trip_id"]: r for r in rows(archive, "trips") if r["route_id"] in codes}
        shapes = defaultdict(list)
        for row in rows(archive, "shapes"):
            shapes[row["shape_id"]].append((int(row["shape_pt_sequence"]),
                                           round(float(row["shape_pt_lat"]), 6), round(float(row["shape_pt_lon"]), 6)))
        calls = defaultdict(list)
        for row in rows(archive, "stop_times"):
            if row["trip_id"] in trips:
                calls[row["trip_id"]].append((int(row["stop_sequence"]), row["stop_id"],
                                               row["arrival_time"], row["departure_time"]))
        raw_stops = {r["stop_id"]: r for r in rows(archive, "stops")}
        feed = next(rows(archive, "feed_info"))
    stop_ids = {stop_id for seq in calls.values() for _, stop_id, *_ in seq}
    stops, grouped = {}, {}
    for id in sorted(stop_ids):
        row = raw_stops[id]
        parent = raw_stops.get(row["parent_station"])
        lat, lon = float(row["stop_lat"]), float(row["stop_lon"])
        stops[id] = [row["stop_name"], lat, lon, parent["stop_name"] if parent else None]
        grouped[id] = [parent["stop_name"] if parent else row["stop_name"], lat, lon,
                       row["parent_station"] if parent else id]

    by_route = defaultdict(list)
    for id, trip in trips.items():
        by_route[trip["route_id"]].append(id)
    names = {id: [codes[id], row["route_long_name"], row["agency_id"]] for id, row in route_rows.items()}
    network = {"routes": {id: entry[:2] for id, entry in names.items()},
               "stops": grouped, "patterns": {}, "times": {}}
    files = {}
    for route_id, code in codes.items():
        patterns, times, trip_index, pattern_ids, route_shapes, wanted = [], [], {}, {}, {}, set()
        for trip_id in by_route[route_id]:
            seq = sorted(calls.pop(trip_id, ()))
            if not seq:
                continue
            call_list = tuple((order, id) for order, id, *_ in seq)
            shape = trips[trip_id]["shape_id"]
            key = (shape, call_list)
            if key not in pattern_ids:
                pattern_ids[key] = len(patterns)
                patterns.append([shape, call_list])
                try:
                    times.append([seconds(row[2]) for row in seq])
                except ValueError:
                    times.append([])
                wanted.update(id for _, id in call_list)
                if shape not in route_shapes:
                    route_shapes[shape] = [[lat, lon] for _, lat, lon in sorted(shapes[shape])]
            trip_index[trip_id] = [route_id, pattern_ids[key], seq[0][3], [row[2] for row in seq]]
        file = hashlib.sha256(route_id.encode()).hexdigest()[:24] + ".json.gz"
        files[route_id] = file
        write(root / file, {"source": source, "feed": feed, "routes": {route_id: code},
                           "patterns": {route_id: patterns}, "stops": {id: stops[id] for id in sorted(wanted)},
                           "trips": trip_index, "shapes": route_shapes})
        network["patterns"][route_id] = [pattern[1] for pattern in patterns]
        network["times"][route_id] = times
    write(root / "network.json.gz", network)
    write(output / "manifest.json", {"version": version, "source": source, "routes": names, "files": files})
    print(f"Published {len(codes)} route IDs and {len(set(codes.values()))} codes from {source}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--zip", type=Path)
    parser.add_argument("--source")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if args.zip:
        source = args.source or BUCKET + args.zip.name
        build(args.zip, args.output, source, f"v{SCHEMA}-local")
        return
    source, generation, size = latest()
    version = f"v{SCHEMA}-{generation}"
    manifest = args.output / "manifest.json"
    if manifest.exists() and json.loads(manifest.read_text(encoding="utf-8"))["version"] == version:
        print("Official generation unchanged")
        return
    if not 0 < size <= 450 * 1024 * 1024:
        raise ValueError("Unexpected archive size")
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "gtfs.zip"
        with urlopen(f"{source}?generation={generation}", timeout=90) as response, archive.open("wb") as file:
            count = 0
            while chunk := response.read(1024 * 1024):
                count += len(chunk)
                if count > size:
                    raise ValueError("Oversized archive")
                file.write(chunk)
        if count != size:
            raise ValueError("Incomplete archive")
        build(archive, args.output, source, version)


if __name__ == "__main__":
    main()
