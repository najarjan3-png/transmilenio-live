"""Read official GTFS-RT arrivals once, without credentials."""
import json
import time
import urllib.request
from collections import Counter
from google.transit import gtfs_realtime_pb2

# Verified against GTFS_20261127.zip; experimental, not a permanent catalog.
ROUTES = {"12820":"K23","13271":"B16","13272":"K16","13027":"K86","13040":"K86","13821":"M86","13822":"M86","14066":"M86","14102":"M86","14103":"M86"}
now = int(time.time())
with urllib.request.urlopen("https://gtfs.transmilenio.gov.co/tripupdates.pb", timeout=30) as r:
    data = r.read(64*1024*1024+1)
if len(data)>64*1024*1024: raise ValueError("Feed too large")
feed = gtfs_realtime_pb2.FeedMessage.FromString(data)
age = now-feed.header.timestamp
if not feed.IsInitialized() or not -30 <= age <= 300: raise ValueError("Feed stale or invalid")
counts, samples = Counter(), {}
for entity in feed.entity:
    if not entity.HasField("trip_update"): continue
    trip = entity.trip_update
    code = ROUTES.get(trip.trip.route_id)
    if not code or trip.trip.schedule_relationship not in (0,1,2): continue
    for stop in trip.stop_time_update:
        if stop.schedule_relationship in (1,2) or not stop.HasField("arrival") or not stop.arrival.HasField("time"): continue
        seconds = stop.arrival.time-now
        if not 0 <= seconds <= 1800: continue
        counts[code]+=1
        sample={"route_id":trip.trip.route_id,"stop_id":stop.stop_id,"seconds_until_arrival":seconds,"trip_timestamp":trip.timestamp if trip.HasField("timestamp") else None,"arrival_uncertainty_seconds":stop.arrival.uncertainty if stop.arrival.HasField("uncertainty") else None}
        if code not in samples or seconds<samples[code]["seconds_until_arrival"]: samples[code]=sample
print(json.dumps({"feed_age_seconds":age,"future_arrival_records":dict(counts),"samples":samples,"note":"Absolute arrival times are feed values; not proof of live GPS-based prediction."},indent=2))
if not counts: raise SystemExit(1)
