"""One-shot route validation; no Croma or credentials."""
import csv, io, json, re, tempfile, time, urllib.request, urllib.parse, zipfile
from collections import Counter
from google.transit import gtfs_realtime_pb2

def get(url, timeout=30):
    return urllib.request.urlopen(url, timeout=timeout)

items, token = [], None
while True:
    params = {"fields":"items(name,updated,size),nextPageToken","maxResults":"1000"}
    if token: params["pageToken"] = token
    with get("https://storage.googleapis.com/storage/v1/b/gtfs-estaticos/o?" + urllib.parse.urlencode(params)) as r:
        page = json.load(r)
    items.extend(page.get("items", []))
    token = page.get("nextPageToken")
    if not token: break
def date_key(item):
    m = re.search(r"(\d{4})-?(\d{2})-?(\d{2})", item["name"])
    return ("".join(m.groups()) if m else "", item.get("updated",""))
latest = max((i for i in items if i["name"].lower().endswith(".zip")), key=date_key)
print("Static source:", latest["name"], flush=True)
with tempfile.TemporaryFile() as f:
    with get("https://storage.googleapis.com/gtfs-estaticos/" + urllib.parse.quote(latest["name"]), 90) as r:
        total = 0
        while chunk := r.read(1024*1024):
            total += len(chunk)
            if total > 350*1024*1024: raise ValueError("Archive too large")
            f.write(chunk)
    f.seek(0)
    with zipfile.ZipFile(f) as z:
        def rows(name):
            with z.open(name) as file:
                yield from csv.DictReader(io.TextIOWrapper(file, encoding="utf-8-sig"))
        routes = {r["route_id"]:r for r in rows("routes.txt")}
        wanted = {"K86","M86","K23","K16","B16"}
        matches = {k:r for k,r in routes.items() if (r.get("route_short_name") or "").strip().upper() in wanted}
        trips = {t["trip_id"]:t["route_id"] for t in rows("trips.txt") if t["route_id"] in matches}
        stops = {s["stop_id"]:s.get("stop_name") for s in rows("stops.txt")}
with get("https://gtfs.transmilenio.gov.co/positions.pb") as r:
    feed = gtfs_realtime_pb2.FeedMessage.FromString(r.read(64*1024*1024))
age = time.time() - feed.header.timestamp
if not feed.IsInitialized() or not -30 <= age <= 300: raise ValueError("Feed stale or invalid")
counts, fresh, samples = Counter(), Counter(), {}
for e in feed.entity:
    if not e.HasField("vehicle"): continue
    v = e.vehicle
    route = v.trip.route_id or trips.get(v.trip.trip_id)
    if route not in matches: continue
    counts[route] += 1
    bus_age = round(time.time()-v.timestamp) if v.HasField("timestamp") else None
    if bus_age is None or not -30 <= bus_age <= 300 or not v.HasField("position"): continue
    fresh[route] += 1
    samples.setdefault(route, {"lat":v.position.latitude,"lon":v.position.longitude,"age_seconds":bus_age,"reported_stop":stops.get(v.stop_id)})
print(json.dumps({"static":latest["name"],"feed_age_seconds":round(age),"routes":[{"id":k,"code":r["route_short_name"],"name":r.get("route_long_name"),"vehicles":counts[k],"fresh_vehicles":fresh[k],"sample":samples.get(k)} for k,r in matches.items()],"unmatched_codes":sorted(wanted-{r["route_short_name"].strip().upper() for r in matches.values()})},ensure_ascii=False,indent=2))
if not matches or not sum(fresh.values()): raise SystemExit(1)
