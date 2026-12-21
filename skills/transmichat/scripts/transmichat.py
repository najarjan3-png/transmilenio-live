#!/usr/bin/env python3
"""Portable, read-only TransmiChat client, Python 3.9+."""
import argparse
import json
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen

BASE = "https://transmichat-publico.vercel.app/api/fleet"


def current(data, now):
    """Never trust a cached freshness bit. Suppress expired predictions."""
    if isinstance(data, list):
        return [current(v, now) for v in data]
    if not isinstance(data, dict):
        return data
    if "arrival_at" in data:
        if not 0 < data.get("arrival_at",0)-now or now >= data.get("valid_until",data.get("reported_at",0)+90):
            return None
        data["seconds"] = round(data["arrival_at"]-now)
    if "vehicle_id" in data and "reported_at" in data:
        age = now - data["reported_at"]
        data["fresh"] = -30 <= age <= 90 and data.get("fresh",True)
        if not data["fresh"] and "upcoming_stations" in data:
            data["upcoming_stations"]=[]
    if "estimates" in data and any(e.get("valid_until") and now>=e["valid_until"] for e in data["estimates"]):
        return {"status":"expired"}
    for k,v in data.items():
        data[k]=current(v,now)
    if "arrivals" in data:
        data["arrivals"]=[a for a in data["arrivals"] if a]
    return data


def main():
    p=argparse.ArgumentParser(description="TransmiChat · Datos públicos de transporte en Bogotá")
    p.add_argument("view",choices="live route catalog network plan compare stats airport spec line bus".split())
    p.add_argument("q",nargs="?")
    for name in "search id origin destination via via2 closure stop".split():
        p.add_argument("--"+name)
    for name in "avoid avoid_first avoid_return no_alight no_alight_return".split():
        p.add_argument("--"+name.replace("_","-"),action="append")
    for name in "access_s egress_s transfer_s".split():
        p.add_argument("--"+name.replace("_","-"),type=int)
    p.add_argument("--walk-mps",type=float)
    p.add_argument("--limit",type=int)
    for name in ["compact","return"]:
        p.add_argument("--"+name,action="store_const",const=1)
    args=vars(p.parse_args())
    if args["view"] in ("live","route","line") and not args["q"]:
        p.error("Falta el código de ruta.")
    if args["view"]=="live" and args["limit"] is None:
        args["limit"]=50
    if args["view"]=="bus" and not args["id"]:
        p.error("Falta --id.")
    if args["view"] in ("compare","plan") and not (args["origin"] and args["destination"]):
        p.error("Usa --origin y --destination con ID oficiales.")
    query=urlencode({k:v for k,v in args.items() if v is not None},doseq=True)
    try:
        try:
            res=urlopen(BASE+"?"+query,timeout=30)
        except HTTPError as error:
            res=error
        with res:
            data=json.load(res)
            print(json.dumps(dict(http_status=res.status,data=current(data,time.time())),ensure_ascii=False))
            return int(res.status>=400)
    except (URLError,OSError,ValueError):
        print(json.dumps(dict(http_status=None,error="connection_or_invalid_response")))
        return 1


if __name__=="__main__":
    sys.exit(main())
