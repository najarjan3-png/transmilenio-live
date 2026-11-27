import json
import os
import threading
import unittest
from http.server import HTTPServer
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from unittest.mock import patch
from official_http import Handler

class HttpTests(unittest.TestCase):
    def setUp(self):
        self.env=patch.dict(os.environ,{"TRANSIT_BRIDGE_TOKEN":"local-test-only"})
        self.env.start()
        self.server=HTTPServer(("127.0.0.1",0),Handler)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.env.stop()
    def call(self,path,token=None):
        req=Request("http://127.0.0.1:"+str(self.server.server_port)+path)
        if token: req.add_header("Authorization","Bearer "+token)
        try:
            with urlopen(req,timeout=30) as r: return r.status,json.load(r)
        except HTTPError as e: return e.code,json.load(e)
    def test_auth(self):
        self.assertEqual(self.call("/api/official/fleet?q=K23")[0],401)
        self.assertEqual(self.call("/api/official/fleet?q=K23","wrong")[0],401)
    def test_bad_route(self):
        self.assertEqual(self.call("/api/official/fleet?q=invalid","local-test-only")[0],400)
    def test_limit(self):
        self.assertEqual(self.call("/api/official/fleet?q=K23&limit=999","local-test-only")[0],400)
    def test_valid(self):
        with patch("official_http.query",return_value={"ok":True,"route":"K23","count":1}) as q:
            status,body=self.call("/api/official/fleet?q=K23","local-test-only")
            self.assertEqual(status,200)
            self.assertEqual(body["count"],1)
            q.assert_called_once_with("K23",20)
    def test_failure(self):
        with patch("official_http.query",side_effect=ValueError("stale")):
            self.assertEqual(self.call("/api/official/fleet?q=K23","local-test-only")[0],502)
    def test_live(self):
        status,body=self.call("/api/official/fleet?q=K23&limit=3","local-test-only")
        self.assertEqual(status,200,body)
        self.assertTrue(body["ok"])
        self.assertEqual(body["route"],"K23")
        self.assertLessEqual(len(body["vehicles"]),3)
        print("Live HTTP response:",json.dumps(body))
if __name__=="__main__": unittest.main()
