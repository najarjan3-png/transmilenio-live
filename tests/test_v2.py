import json
import unittest
from http.server import HTTPServer
from threading import Thread
from unittest.mock import patch
from urllib.request import urlopen
from urllib.error import HTTPError

from api import fleet
from api._tracking import fresh, observe, _observations, future_arrival
from api._predict import compare
from api._insights import statistics, circulation
from test_tracking import report


def sample():
    feed = fleet.rt.FeedMessage()
    feed.header.timestamp = 101
    for i in range(4):
        row = feed.entity.add(id=str(i))
        row.vehicle.CopyFrom(report(100))
        row.vehicle.vehicle.id = str(i)
        row.vehicle.vehicle.label = 'T'+str(i)
    return feed


class Quality(unittest.TestCase):
    def test_fresh(self):
        self.assertTrue(fresh(10,100))
        self.assertFalse(fresh(9,100))
        self.assertIsNone(future_arrival(101,100,'test',9))
        self.assertIsNone(future_arrival(100,100,'test',99))

    def test_new_vehicle_cannot_create_motion(self):
        _observations.clear()
        self.assertIsNone(observe(report(), '12820',0,1,(80,0,0),100))
        other=report(125,4.651)
        other.vehicle.id='different'
        self.assertIsNone(observe(other,'12820',0,1,(190,0,0),125))

    def test_stats_deduplication(self):
        f=sample()
        f.entity.add().CopyFrom(f.entity[0])
        s=statistics(f,fleet.manifest(),lambda *_:'test',110)
        self.assertEqual(s['total'],4)
        self.assertEqual(sum(s['components'].values()),4)
        self.assertIsNone(s['commercial_service'])
        self.assertEqual(statistics(f,fleet.manifest(),lambda *_:'test',195)['freshness']['stale'],4)

    def test_circulation(self):
        f=sample()
        def rows():
            return [(e.id,e.vehicle,'road') for e in f.entity]
        self.assertFalse(circulation(rows(),101,101))
        for e in f.entity:
            e.vehicle.timestamp=145
        f.entity[0].vehicle.current_status=1
        result=circulation(rows(),146,146)
        self.assertEqual(result[0]['sample'],3)
        self.assertEqual(result[0]['state'],'possible_delay')
        f.entity[1].vehicle.current_status=1
        for e in f.entity:
            e.vehicle.timestamp=190
        self.assertFalse(circulation(rows(),191,191))

    def test_wait_for_faster_bus(self):
        options=[[[dict(route=r,route_id=r,pattern=0,start=0,end=1)]] for r in ['A','B']]
        data={'times':{'A':[[0,600]],'B':[[0,200]]},'patterns':{r:[[[1,'S'],[2,'D']]] for r in 'AB'}}
        self.assertIsNone(compare(options,data,[],None,100,1,60,30,15)['recommended'])
        feeds={(r,0,0):[dict(arrival_at=t,source='official_trip_update',valid_until=170)] for r,t in [('A',150),('B',220)]}
        with patch('api._predict.boarding_index',return_value=feeds):
            result=compare(options,data,[],None,100,1,60,30,15)
        self.assertEqual(result['recommended'],1)
        self.assertEqual(result['estimates'][0]['total_seconds'],335)
        self.assertIn('esperar',result['reason'])

    def test_http(self):
        with HTTPServer(('127.0.0.1',0),fleet.handler) as server:
            Thread(target=server.serve_forever,daemon=True).start()
            with urlopen('http://127.0.0.1:%d/'%server.server_port) as root:
                self.assertIn(b"TransmiChat",root.read())
            def get(query,code=200):
                try:
                    res=urlopen('http://127.0.0.1:%d/api/fleet?'%server.server_port+query,timeout=15)
                except HTTPError as exc:
                    res=exc
                with res:
                    self.assertEqual(res.status,code,query)
                    return json.load(res)
            try:
                self.assertEqual(get('view=live',400)['error'],'invalid_route_query')
                self.assertEqual(get('q=NO-SERVICE-XY',404)['error'],'route_not_found')
                self.assertEqual(get('q=B23&limit=51',400)['error'],'invalid_limit')
                self.assertEqual(get('view=compare&walk_mps=nan',400)['error'],'invalid_itinerary')
                with patch('api.fleet.manifest',side_effect=fleet.CatalogUnavailable):
                    self.assertEqual(get('view=catalog',503)['error'],'catalog_unavailable')
                with patch('api.fleet.recent_feed',side_effect=OSError):
                    self.assertEqual(get('view=bus&id=A',502)['error'],'official_feed_unavailable')
                with patch('api.fleet.recent_feed',return_value=sample()),patch('api.fleet.time.time',return_value=120):
                    self.assertEqual(get('view=bus&id=T2')['vehicle_id'],'2')
                    self.assertEqual(get('view=bus&id=X',404)['error'],'bus_unavailable')
                    self.assertEqual(get('view=live&q=C25')['status'],'no_vehicles_reported')
                    self.assertEqual(get('view=stats')['total'],4)
                    self.assertTrue(get('view=airport')['services'])
                    plan=get('view=compare&origin=52340&destination=50426&return=1')
                    self.assertIn('comparison',plan)
                    self.assertIn('return_legs',plan)
                    self.assertTrue(get('view=plan&origin=52340&destination=50426&closure=Caracas')['legs'])
                with patch('api.fleet.recent_feed',return_value=sample()),patch('api.fleet.time.time',return_value=210):
                    self.assertFalse(get('view=bus&id=T1')['fresh'])
            finally:
                server.shutdown()
