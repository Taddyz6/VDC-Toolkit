import json
import unittest

from vdc.labs import checks
from vdc.labs.checks import _crop, _fixture, _inventory, _Point, _trips, run_checks


class LabsTests(unittest.TestCase):
    def test_reports_are_repeatable_and_contain_no_payloads(self):
        report = run_checks()
        serialized = json.dumps(report, allow_nan=False)
        self.assertEqual(json.loads(serialized), run_checks())
        self.assertIs(report["synthetic"], True)
        self.assertEqual(set(report), {"synthetic", "point_cloud", "trips", "mcap"})
        for private_value in ("note.txt", "text/plain", "vdc-labs", "xyz"):
            self.assertNotIn(private_value, serialized)

    def test_cloud_keeps_partially_covered_cluster(self):
        cloud = run_checks()["point_cloud"]
        self.assertEqual((cloud["points_before"], cloud["points_after"]), (6, 3))
        self.assertEqual((cloud["clusters_before"], cloud["clusters_after"]), (3, 2))
        self.assertEqual(cloud["partly_removed_clusters"], 1)
        self.assertTrue(cloud["retained_attributes_match"])

    def test_closed_box_and_point_attributes(self):
        points = [
            _Point((1, 1, 0), 1, 45, 3),
            _Point((0, 2, 2), 2, 55, 2),
            _Point((1, 2, -1), 2, 65, 0),
        ]
        self.assertEqual(_crop(points, (0, 0, 0), (2, 2, 2)), [points[-1]])
        with self.assertRaises(ValueError):
            _crop(points, (1, 0, 0), (0, 1, 1))

    def test_arrivals_use_last_stop_and_hour_boundary(self):
        report = run_checks()["trips"]
        self.assertEqual(
            report["origin_destination"], [{"origin": "A", "destination": "C", "trips": 4}]
        )
        self.assertEqual(
            report["hourly_arrivals"],
            [
                {"hour": 8, "destination": "C", "trips": 2},
                {"hour": 9, "destination": "C", "trips": 2},
            ],
        )
        self.assertEqual(report["suppressed_od_groups"], 1)
        self.assertEqual(report["suppressed_arrival_groups"], 1)

    def test_sparse_suppression_applies_per_table(self):
        result = _trips([[(0, "A"), (59, "B")], [(0, "A"), (60, "B")]], minimum=2)
        self.assertEqual(result["suppressed_arrival_groups"], 2)
        self.assertEqual(result["hourly_arrivals"], [])
        self.assertEqual(result["suppressed_od_groups"], 0)
        self.assertEqual(result["origin_destination"][0]["trips"], 2)

    def test_invalid_trips_rejected(self):
        for route in ([], [(0, "A")], [(2, "A"), (2, "B")], [(1, "A"), (1440, "B")]):
            with self.subTest(route=route), self.assertRaises(ValueError):
                _trips([route], minimum=2)
        with self.assertRaises(ValueError):
            _trips([], minimum=1)

    def test_mcap_counts_cover_duplicates_missing_topics_and_attachments(self):
        report = run_checks()["mcap"]
        self.assertEqual(report["messages"], {"/camera/front": 3, "/lidar": 3, "/radar": 3})
        self.assertEqual(
            report["duplicate_timestamps"], {"/camera/front": 0, "/lidar": 1, "/radar": 0}
        )
        self.assertEqual(report["missing_cameras"], ["/camera/rear"])
        self.assertEqual(report["attachments"], 1)
        self.assertEqual(report["camera_radar_unpaired"], 0)
        self.assertEqual(report["camera_radar_max_drift_ns"], 15_000_000)
        self.assertEqual(report["over_tolerance"], 1)
        self.assertEqual(_inventory(_fixture(), 15_000_000)["over_tolerance"], 0)

    def test_mcap_rejects_damaged_data_or_invalid_tolerance(self):
        raw = _fixture()
        for damaged in (raw[1:], raw[:-1], raw.replace(b"note.txt", b"xxxx.txt")):
            with self.assertRaises(ValueError):
                _inventory(damaged, 0)
        with self.assertRaises(ValueError):
            _inventory(raw, -1)

    def test_mcap_pairs_by_synthetic_sequence_and_rejects_unknown_records(self):
        data = _fixture()
        section = data[: -len(checks._TRAILER) - len(checks._data_end(b""))]
        message = checks._record(
            checks._MESSAGE, checks._MESSAGE_HEADER.pack(3, 1, 1_000_000, 1_000_000) + b"{}"
        )
        section = section.replace(message, b"")
        report = _inventory(section + checks._data_end(section) + checks._TRAILER, 0)
        self.assertEqual(report["camera_radar_unpaired"], 1)
        self.assertEqual(report["over_tolerance"], 2)
        section += checks._record(0x80, b"")
        with self.assertRaises(ValueError):
            _inventory(section + checks._data_end(section) + checks._TRAILER, 0)
