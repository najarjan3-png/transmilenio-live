"""Run from official-api with python -m unittest discover -s tests."""
from http.client import HTTPConnection
from http.server import HTTPServer
from threading import Thread
import unittest
from unittest.mock import patch

from google.transit import gtfs_realtime_pb2 as rt

from api.fleet import corridors, handler, mark_map_segment, nearest_corridor, route_map, classify_stop, route_catalog
from api._network import make_plan, plan_choices
from api._catalog import manifest, static_route
from api._tracking import geometry, planned_arrival
from api._tracking import _observations, arrival, future_arrival, match, observe, station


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
        data = static_route("12820")
        self.assertIn("Av. Rojas", station(data, "61850")["parent_station_name"])
        vehicle = report()
        self.assertEqual(match(data, vehicle)[2], "route_stop_sequence")
        vehicle.current_stop_sequence = 99
        self.assertIsNone(match(data, vehicle))

    def test_motion_uses_distinct_samples_on_the_same_forward_trip(self):
        _observations.clear()
        self.assertIsNone(observe(report(), "12820", 0, 15, (100, 0, 0), 100))
        self.assertIsNone(observe(report(), "12820", 0, 15, (100, 0, 0), 105))
        self.assertEqual(observe(report(130, 4.651), "12820", 0, 15, (220, 0, 0), 131), (4, 0))
        self.assertEqual(observe(report(160, 4.652), "12820", 0, 16, (340, 0, 0), 161), (4, 0))
        self.assertIsNone(observe(report(190, 4.653), "12820", 0, 15, (460, 0, 0), 191))

    def test_arrival_rejects_past_events_and_skipped_stops(self):
        vehicle = report()
        update = rt.TripUpdate(timestamp=100)
        update.trip.CopyFrom(vehicle.trip)
        update.vehicle.CopyFrom(vehicle.vehicle)
        stop = update.stop_time_update.add(stop_sequence=16, stop_id="61850")
        stop.arrival.time = 150
        eta, _ = arrival(vehicle, update, [16, "61850"], 15, 110, static_route("12820"))
        self.assertEqual(eta["seconds"], 40)
        self.assertIsNone(future_arrival(109, 110, "test", 100))
        stop.schedule_relationship = rt.TripUpdate.StopTimeUpdate.SKIPPED
        self.assertEqual(arrival(vehicle, update, [16, "61850"], 15, 110, static_route("12820")), (None, True))

    def test_dual_route_maps_include_the_corridor_and_split_combined_reports(self):
        k86, k_windows = route_map("K86", route_catalog(manifest(), "K86"))
        m86, m_windows = route_map("M86", route_catalog(manifest(), "M86"))
        self.assertTrue({"74292", "72331", "61881", "73235", "53014"} <=
                        {s["stop_id"] for s in k86["stations"]})
        m_ids = {s["stop_id"] for s in m86["stations"]}
        self.assertTrue({"73239", "61985", "72334", "74292"} <= m_ids)
        self.assertNotIn("53014", m_ids)
        self.assertGreater(len(k86["shapes"]["13179"]), 600)
        self.assertGreater(len(m86["shapes"]["13179"]), 500)

        for sequence, code in [(15, "M86"), (22, "M86"), (23, "K86"), (40, "K86"), (47, "K86")]:
            with self.subTest(sequence=sequence):
                item = {"pattern_id": "13179:0", "matched_stop_sequence": sequence, "progress_m": None}
                mark_map_segment(item, m_windows, False)
                self.assertEqual(item["on_map_segment"], code == "M86")
                mark_map_segment(item, k_windows, False)
                self.assertEqual(item["on_map_segment"], code == "K86")

        boundary = round(m_windows["13179:0"][1])
        item = {"pattern_id": "13179:0", "matched_stop_sequence": 22, "progress_m": boundary + 1}
        mark_map_segment(item, m_windows, False)
        self.assertFalse(item["on_map_segment"])
        mark_map_segment(item, k_windows, False)
        self.assertTrue(item["on_map_segment"])

    def test_prado_grande_and_long_scheduled_duration(self):
        data = static_route("13050")
        stops = [stop_id for _, stop_id in data["patterns"]["13050"][0][1]]
        prado = stops.index("53505")
        self.assertEqual(stops[prado:prado + 3], ["53505", "53506", "53210"])
        _, cumulative, indices = geometry("13050", 0)
        eta = planned_arrival("13050", 0, 1, len(stops) - 1, cumulative[indices[0]],
                              cumulative, indices, 110, 100)
        self.assertGreater(eta["seconds"], 1200)
        self.assertEqual(eta["source"], "scheduled_running_time")

    def test_integrated_corridors_match_the_official_lines(self):
        data, grid = corridors()
        names = {key.rsplit(":", 1)[0] for key in data["shapes"]}
        self.assertTrue({"Autonorte", "NQS Central", "Séptima", "Calle 26", "Calle 80", "Caracas", "Américas", "Suba", "Soacha"} <= names)
        for key, points in data["shapes"].items():
            if key.startswith("Av. 68:"):
                continue
            self.assertIsNotNone(nearest_corridor(*points[len(points) // 2], grid), key)
        self.assertIsNone(nearest_corridor(4.5, -74.3, grid))

    def test_waypoint_planning_and_simulated_closures(self):
        legs = make_plan("6000", "9116", "2200", "", classify_stop)
        self.assertEqual(len(legs), 2)
        self.assertIn("Alcalá", legs[0][-1]["to"])
        closed = make_plan("6000", "9116", "2200", "Calle 26", classify_stop)
        self.assertNotEqual(closed, legs)
        data, _ = corridors()
        self.assertIn("17-3", data["routes"].values())
        self.assertIn("K301", data["routes"].values())

    def test_hayuelos_to_javeriana_connects_the_two_rojas_stop_ids(self):
        steps, = make_plan("50372", "9116", "", "", classify_stop)
        self.assertEqual(steps[-1]["to"], "Av. 39")
        self.assertTrue(any(step.get("kind") == "walk" for step in steps))

    def test_campus_alternatives_preserve_waypoint_under_caracas_exclusion(self):
        options = plan_choices("6000", "9116", "2202", {"Caracas"}, classify_stop, campus_to=True)
        self.assertGreater(len(options), 1)
        for outward, campus in options:
            self.assertEqual(outward[-1]["to"], "Calle 127")
            self.assertEqual(campus[0]["from"], "Calle 127")
            self.assertEqual(campus[-1]["to"], "Javeriana")
            self.assertEqual(campus[-1]["kind"], "walk")

    def test_catalog_supports_all_original_codes_and_c25(self):
        index = manifest()
        self.assertGreater(len(index["routes"]), 1000)
        for code in ("C25", "17-3", "B16", "B23", "K16", "K23", "K301", "K86", "M86"):
            with self.subTest(code=code):
                data = route_catalog(index, code)
                self.assertTrue(route_map(code, data)[0]["stations"])

    def test_upstream_failure_is_not_reported_as_an_empty_fleet(self):
        api = object.__new__(handler)
        with patch.object(api, "reply") as reply:
            with patch("api.fleet.recent_feed", side_effect=OSError("feed unavailable")):
                api.route_request({"q": ["C25"], "view": ["live"]})
            self.assertEqual(reply.call_args.args[0], 502)
            self.assertEqual(reply.call_args.args[1]["error"], "official_feed_unavailable")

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
                    ("/api/fleet?q=M86&view=route", "", 401),
                    ("/api/fleet?q=M86&view=route", "Bearer local-test-only", 200),
                    ("/api/fleet?view=map", "Bearer local-test-only", 200),
                    ("/api/fleet?q=K23&limit=99", "Bearer local-test-only", 400),
                    ("/api/fleet?q=UNKNOWN-TEST", "Bearer local-test-only", 404),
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
