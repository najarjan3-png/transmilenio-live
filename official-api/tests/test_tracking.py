"""Run from official-api with python -m unittest discover -s tests."""
from http.client import HTTPConnection
from http.server import HTTPServer
from threading import Thread
import unittest
from unittest.mock import patch

from google.transit import gtfs_realtime_pb2 as rt

from api.fleet import handler
from api._tracking import _observations, arrival, catalog, future_arrival, match, observe, station


def report(timestamp=100, latitude=4.65):
    vehicle = rt.VehiclePosition()
    vehicle.trip.route_id = "12820"
    vehicle.trip.trip_id = "live-trip"
    vehicle.trip.start_date = "20261127"
    vehicle.trip.start_time = "15:00:00"
    vehicle.vehicle.id = "test-bus"
    vehicle.current_stop_sequence = 16
    vehicle.stop_id = "61850"
    vehicle.timestamp = timestamp
    vehicle.position.latitude = latitude
    vehicle.position.longitude = -74.11
    return vehicle


class TrackingTest(unittest.TestCase):
    def test_station_and_reference_sequence(self):
        data = catalog()
        self.assertIn("Av. Rojas", station(data, "61850")["parent_station_name"])
        vehicle = report()
        self.assertEqual(match(data, vehicle)[2], "route_stop_sequence")
        vehicle.current_stop_sequence = 99
        self.assertIsNone(match(data, vehicle))

    def test_motion_uses_distinct_samples_on_same_segment(self):
        _observations.clear()
        self.assertIsNone(observe(report(), "12820", 0, 15, (100, 0, 0), 100))
        self.assertIsNone(observe(report(), "12820", 0, 15, (100, 0, 0), 105))
        self.assertEqual(observe(report(130, 4.651), "12820", 0, 15, (220, 0, 0), 131), (4, 0))
        self.assertIsNone(observe(report(160), "12820", 0, 16, (300, 0, 0), 161))

    def test_arrival_rejects_past_events_and_skipped_stops(self):
        vehicle = report()
        update = rt.TripUpdate(timestamp=100)
        update.trip.CopyFrom(vehicle.trip)
        update.vehicle.CopyFrom(vehicle.vehicle)
        stop = update.stop_time_update.add(stop_sequence=16, stop_id="61850")
        stop.arrival.time = 150
        eta, _ = arrival(vehicle, update, [16, "61850"], 15, 110, catalog())
        self.assertEqual(eta["seconds"], 40)
        self.assertIsNone(future_arrival(109, 110, "test", 100))
        stop.schedule_relationship = rt.TripUpdate.StopTimeUpdate.SKIPPED
        self.assertEqual(arrival(vehicle, update, [16, "61850"], 15, 110, catalog()), (None, True))

    @patch.dict("os.environ", {"TRANSIT_AUTH_MODE": "vercel", "VERCEL": "0",
                              "TRANSIT_BRIDGE_TOKEN": "local-test-only"})
    def test_auth_covers_api_and_map(self):
        with HTTPServer(("127.0.0.1", 0), handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                for path, token, expected in [
                    ("/api/fleet?q=K23", "", 401),
                    ("/api/fleet?view=map", "", 401),
                    ("/api/fleet?view=map", "Bearer local-test-only", 200),
                    ("/api/fleet?q=K23&limit=99", "Bearer local-test-only", 400),
                ]:
                    with self.subTest(path=path, expected=expected):
                        conn = HTTPConnection(*server.server_address, timeout=5)
                        try:
                            conn.request("GET", path, headers={"Authorization": token})
                            response = conn.getresponse()
                            response.read()
                            self.assertEqual(response.status, expected)
                            self.assertEqual(response.getheader("Cache-Control"), "no-store")
                        finally:
                            conn.close()
            finally:
                server.shutdown()
                thread.join()
