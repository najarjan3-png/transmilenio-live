"""Build the isolated fleet catalog from an official dated GTFS ZIP."""
import argparse
import base64
import csv
import gzip
import io
import json
from collections import defaultdict
from pathlib import Path
from zipfile import ZipFile

CODES = {"B16", "B23", "K16", "K23", "K86", "M86", "MK86", "M86-K86", "K301", "17-3"}


def build(path, source):
    with ZipFile(path) as archive:
        def rows(name):
            with archive.open(name + ".txt") as file:
                yield from csv.DictReader(io.TextIOWrapper(file, encoding="utf-8-sig"))

        routes = {row["route_id"]: row["route_short_name"] for row in rows("routes")
                  if row["route_short_name"] in CODES}
        trips = {row["trip_id"]: row for row in rows("trips") if row["route_id"] in routes}
        shape_ids = {row["shape_id"] for row in trips.values()}
        shapes = defaultdict(list)
        for row in rows("shapes"):
            if row["shape_id"] in shape_ids:
                shapes[row["shape_id"]].append((
                    int(row["shape_pt_sequence"]), round(float(row["shape_pt_lat"]), 6),
                    round(float(row["shape_pt_lon"]), 6)))
        times = defaultdict(list)
        for row in rows("stop_times"):
            if row["trip_id"] in trips:
                times[row["trip_id"]].append((
                    int(row["stop_sequence"]), row["stop_id"], row["arrival_time"],
                    row["departure_time"]))
        wanted = {stop[1] for sequence in times.values() for stop in sequence}
        all_stops = {row["stop_id"]: row for row in rows("stops")}
        stops = {}
        for id in sorted(wanted):
            row = all_stops[id]
            parent = all_stops.get(row["parent_station"])
            stops[id] = [row["stop_name"], float(row["stop_lat"]), float(row["stop_lon"]),
                         parent["stop_name"] if parent else None]
        patterns = defaultdict(list)
        trip_index = {}
        for id, trip in sorted(trips.items()):
            calls = sorted(times[id])
            if not calls:
                continue
            pattern = [trip["shape_id"], [[sequence, stop] for sequence, stop, *_ in calls]]
            variants = patterns[trip["route_id"]]
            if pattern not in variants:
                variants.append(pattern)
            trip_index[id] = [trip["route_id"], variants.index(pattern), calls[0][3],
                              [call[2] for call in calls]]
        return {"source": source, "feed": next(rows("feed_info")), "routes": routes,
                "stops": stops, "patterns": patterns, "trips": trip_index,
                "shapes": {id: [[lat, lon] for _, lat, lon in sorted(points)]
                           for id, points in shapes.items()}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("zip", type=Path)
    parser.add_argument("source")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    data = json.dumps(build(args.zip, args.source), ensure_ascii=False, separators=(",", ":"))
    encoded = base64.encodebytes(gzip.compress(data.encode("utf-8"), mtime=0))
    args.output.write_bytes(encoded)



