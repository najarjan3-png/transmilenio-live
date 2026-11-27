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
        trips = {t["trip_id"]:t["route_id"] for t in rows("trips.txt")}
        stops = {s["stop_id"]:s.get("stop_name") for s in rows("stops.txt")}
def feed(name):
    with get("https://gtfs.transmilenio.gov.co/"+name) as r:
        data=r.read(64*1024*1024+1)
    if len(data)>64*1024*1024: raise ValueError("oversized feed")
    f=gtfs_realtime_pb2.FeedMessage.FromString(data)
    if not f.IsInitialized() or not f.header.HasField("timestamp") or not -30 <= time.time()-f.header.timestamp <= 300: raise ValueError("stale feed")
    return f
positions=feed("positions.pb")
updates=feed("tripupdates.pb")
counts=Counter()
examples=[]
for e in positions.entity:
    if not e.HasField("vehicle"): continue
    v=e.vehicle
    direct=v.trip.route_id
    mapped=trips.get(v.trip.trip_id,"")
    if direct in matches or mapped in matches:
        counts[(direct,mapped)]+=1
    if mapped in matches and direct!=mapped and len(examples)<12:
        examples.append({"direct":direct,"mapped":mapped,"mapped_code":routes[mapped]["route_short_name"]})
stats=Counter()
for e in updates.entity:
    if not e.HasField("trip_update"): continue
    t=e.trip_update
    direct=t.trip.route_id
    mapped=trips.get(t.trip.trip_id,"")
    stats["all_trips"]+=1
    if direct: stats["route_id_present"]+=1
    if mapped: stats["static_trip_match"]+=1
    if direct not in matches and mapped not in matches: continue
    stats["priority_trips"]+=1
    for s in t.stop_time_update:
        stats["stop_updates"]+=1
        for field in ("arrival","departure"):
            if s.HasField(field):
                a=getattr(s,field)
                if a.HasField("time"): stats[field+"_time"]+=1
                if a.HasField("delay"): stats[field+"_delay"]+=1
print(json.dumps({"route_pairs":[{"direct":a,"mapped":b,"count":n,"direct_code":routes.get(a,{}).get("route_short_name"),"mapped_code":routes.get(b,{}).get("route_short_name")} for (a,b),n in counts.items()],"mismatches":examples,"trip_update_fields":dict(stats)},indent=2))
