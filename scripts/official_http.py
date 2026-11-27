"""Local HTTP prototype. Not a production deployment.
Run with TRANSIT_BRIDGE_TOKEN set and gtfs-realtime-bindings installed.
"""
import hmac
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlsplit, parse_qs
from official_query import query, ROUTES

class Handler(BaseHTTPRequestHandler):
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
        token=os.environ.get("TRANSIT_BRIDGE_TOKEN","")
        if not token:
            return self.reply(503,{"ok":False,"error":"bridge_not_configured"})
        supplied=self.headers.get("Authorization","").encode()
        if not hmac.compare_digest(supplied,("Bearer "+token).encode()):
            return self.reply(401,{"ok":False,"error":"unauthorized"})
        url=urlsplit(self.path)
        if url.path!="/api/official/fleet":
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

if __name__=="__main__":
    HTTPServer(("127.0.0.1",8765),Handler).serve_forever()
