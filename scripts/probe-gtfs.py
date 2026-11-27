"""Read-only GTFS-RT diagnostic. Install: python -m pip install gtfs-realtime-bindings
Run: python scripts/probe-gtfs.py
No Croma requests or API keys. Exit nonzero when positions or arrivals are unavailable.
"""
import datetime
import json
import sys
import time
import urllib.request
from google.transit import gtfs_realtime_pb2

BASE = "https://gtfs.transmilenio.gov.co/"
MAX_BYTES = 64 * 1024 * 1024
MAX_AGE = 300

def probe(filename, field):
    result = {"source": BASE + filename, "live": False}
    try:
        req = urllib.request.Request(result["source"], headers={"User-Agent": "TransitBridgeDiagnostic/1.0", "Accept": "application/x-protobuf"})
        with urllib.request.urlopen(req, timeout=20) as response:
            payload = response.read(MAX_BYTES + 1)
            result["http_status"] = response.status
        if len(payload) > MAX_BYTES:
            raise ValueError("Feed exceeds size limit")
        feed = gtfs_realtime_pb2.FeedMessage()
        feed.ParseFromString(payload)
        if not feed.IsInitialized():
            raise ValueError("Incomplete GTFS-RT message")
        timestamp = feed.header.timestamp if feed.header.HasField("timestamp") else None
        age = round(time.time() - timestamp) if timestamp else None
        entities = [e for e in feed.entity if e.HasField(field)]
        result.update(count=len(entities), timestamp=timestamp, age_seconds=age,
                      live=bool(entities and age is not None and -30 <= age <= MAX_AGE))
        if field == "vehicle":
            result["with_coordinates"] = sum(e.vehicle.HasField("position") for e in entities)
            result["live"] = result["live"] and result["with_coordinates"] > 0
    except Exception as exc:
        result["error"] = str(exc)
    return result

if __name__ == "__main__":
    results = [probe("positions.pb", "vehicle"), probe("tripupdates.pb", "trip_update")]
    print(json.dumps({"checked_at": datetime.datetime.now(datetime.timezone.utc).isoformat(), "feeds": results}, indent=2))
    sys.exit(0 if all(r["live"] for r in results) else 1)
