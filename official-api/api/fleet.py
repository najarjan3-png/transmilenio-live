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


import hmac
import os
from http.server import BaseHTTPRequestHandler
from urllib.parse import urlsplit, parse_qs
class handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass
    def reply(self, status, body):
        data=json.dumps(body,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type","application/json; charset=utf-8")
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Length",str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    def do_GET(self):
        # Vercel mode requires project-level Vercel Authentication with ALL deployments protected.
        # Never use this mode on a public project. Other deployments require a bearer token.
        if os.environ.get("TRANSIT_AUTH_MODE") != "vercel" or os.environ.get("VERCEL") != "1":
            token=os.environ.get("TRANSIT_BRIDGE_TOKEN","")
            if not token:
                return self.reply(503,{"ok":False,"error":"bridge_not_configured"})
            supplied=self.headers.get("Authorization","").encode()
            if not hmac.compare_digest(supplied,("Bearer "+token).encode()):
                return self.reply(401,{"ok":False,"error":"unauthorized"})
        url=urlsplit(self.path)
        if url.path!="/api/fleet":
            return self.reply(404,{"ok":False,"error":"not_found"})
        params=parse_qs(url.query)
        code=params.get("q",[""])[0].strip().upper()
        if code not in ROUTES:
            return self.reply(400,{"ok":False,"error":"unsupported_route","supported":sorted(ROUTES)})
        try:
            limit=int(params.get("limit",["20"])[0])
            if not 1<=limit<=50: raise ValueError()
        except ValueError:
            return self.reply(400,{"ok":False,"error":"invalid_limit"})
        try:
            result=query(code,limit)
        except Exception:
            return self.reply(502,{"ok":False,"error":"official_feed_unavailable"})
        return self.reply(200,result)

