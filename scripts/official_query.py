"""Prototype read-only fleet query, using verified route IDs from 2026-11-27.
Run: python scripts/official_query.py K23
Requires gtfs-realtime-bindings. No Croma credentials.
"""
import argparse
import json
import math
import time
import urllib.request
from google.transit import gtfs_realtime_pb2

ROUTES = {"K23":{"12820"},"B16":{"13271"},"K16":{"13272"},"K86":{"13027","13040"},"M86":{"13821","13822","14066","14102","14103"}}
SOURCE = "https://gtfs.transmilenio.gov.co/positions.pb"

def query(code, limit=20):
    code=code.strip().upper()
    if code not in ROUTES: raise ValueError("Route not in experimental catalog")
    with urllib.request.urlopen(SOURCE, timeout=20) as r:
        payload=r.read(64*1024*1024+1)
    if len(payload)>64*1024*1024: raise ValueError("Feed too large")
    feed=gtfs_realtime_pb2.FeedMessage.FromString(payload)
    now=time.time()
    if not feed.IsInitialized() or not feed.header.HasField("timestamp") or not -30<=now-feed.header.timestamp<=300:
        raise ValueError("Feed stale or invalid")
    found={}
    for entity in feed.entity:
        if not entity.HasField("vehicle"): continue
        v=entity.vehicle
        if v.trip.route_id not in ROUTES[code] or not v.HasField("position") or not v.HasField("timestamp"): continue
        age=now-v.timestamp
        lat,lon=v.position.latitude,v.position.longitude
        if not -30<=age<=300 or not math.isfinite(lat) or not math.isfinite(lon) or not -90<=lat<=90 or not -180<=lon<=180: continue
        key=v.vehicle.id or entity.id
        if not key: continue
        item={"vehicle_id":key,"route_id":v.trip.route_id,"latitude":lat,"longitude":lon,"reported_at":v.timestamp,"age_seconds":max(0,round(age)),"stop_id":v.stop_id or None}
        if key not in found or item["reported_at"]>found[key]["reported_at"]: found[key]=item
    buses=sorted(found.values(),key=lambda x:x["reported_at"],reverse=True)
    return {"ok":True,"source":SOURCE,"route":code,"catalog_date":"2026-11-27","feed_timestamp":feed.header.timestamp,"count":len(buses),"vehicles":buses[:max(1,min(50,limit))],"note":"No matching fresh reports does not establish that a route is out of service. Positions are reported, not exact current locations."}

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("route",choices=sorted(ROUTES))
    parser.add_argument("--limit",type=int,default=20)
    args=parser.parse_args()
    try: print(json.dumps(query(args.route,args.limit),ensure_ascii=False,indent=2))
    except Exception as exc:
        print(json.dumps({"ok":False,"error":str(exc)}))
        raise SystemExit(1)
