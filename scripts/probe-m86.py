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
# Inspect combined route names and codes, not just exact matches.
pattern=re.compile(r"(?<![A-Z0-9])[KM]86(?![0-9])",re.I)
candidates={k:r for k,r in routes.items() if pattern.search(" ".join([r.get("route_short_name",""),r.get("route_long_name","")]))}
counts=Counter()
samples={}
unknown=Counter()
for e in positions.entity:
    if not e.HasField("vehicle"): continue
    v=e.vehicle
    direct=v.trip.route_id
    mapped=trips.get(v.trip.trip_id,"")
    if direct not in routes: unknown[direct]+=1
    if direct not in candidates and mapped not in candidates: continue
    key=(direct,mapped)
    counts[key]+=1
    if key not in samples:
        samples[key]=[]
    if len(samples[key])<5:
        samples[key].append({"vehicle_id":v.vehicle.id,"label":v.vehicle.label,"trip_id":v.trip.trip_id,"direction_id":v.trip.direction_id if v.trip.HasField("direction_id") else None,"stop":stops.get(v.stop_id),"stop_id":v.stop_id,"latitude":v.position.latitude if v.HasField("position") else None,"longitude":v.position.longitude if v.HasField("position") else None,"bearing":v.position.bearing if v.HasField("position") and v.position.HasField("bearing") else None})
tripcounts=Counter()
for e in updates.entity:
    if e.HasField("trip_update"):
        t=e.trip_update.trip
        if t.route_id in candidates:
            tripcounts[(t.route_id,t.schedule_relationship)]+=1
print(json.dumps({"catalog":latest["name"],"candidates":[{"id":k,"code":r.get("route_short_name"),"name":r.get("route_long_name")} for k,r in candidates.items()],"vehicle_groups":[{"direct":a,"mapped":b,"count":n,"samples":samples[(a,b)]} for (a,b),n in counts.items()],"trip_groups":[{"route_id":k,"relationship":s,"count":n} for (k,s),n in tripcounts.items()],"unknown_route_ids":unknown.most_common(30)},ensure_ascii=False,indent=2))
