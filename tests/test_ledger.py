"""Exercise the public batch tally contract with synthetic, local-only records."""

import csv
import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from vdc.cli import main
from vdc.ledger import tally


def vin(n):
    return f"ZZZ90000{n:09d}"


class LedgerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "ledger.json"
        self.master = self.path.with_name("master.csv")
        self.collection = self.path.with_name("collection.csv")
        self.job = {
            "processing_authorized": True,
            "authorization_ref": "demo-ref",
            "coverage_confirmed": True,
            "expected_batches": ["A", "B"],
            "rule_facts": {"scene": "product_test", "item": "test_video"},
        }
        self.manifest()
        self.write_master([(vin(1), "007"), (vin(2), "7"), (vin(3), "CAR-003")])
        self.write_collection([("A", vin(1), "yes"), ("B", "7", "yes")])

    def manifest(self, **changes):
        self.path.write_text(json.dumps(self.job | changes), encoding="utf-8")

    def write_master(self, rows):
        with self.master.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["vin", "vehicle_id"])
            writer.writerows(rows)

    def write_collection(self, rows):
        with self.collection.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["batch_id", "vehicle_id", "operated_in_cn"])
            writer.writerows(rows)

    def assert_review(self):
        result = tally(self.path)
        self.assertEqual(result["state"], "NEEDS_REVIEW")
        self.assertIsNone(result["domestic_vehicles"])
        self.assertTrue(result["issues"])
        for raw in ("ZZZ90000", "CAR-003", "PRIVATE-KEY", "demo-ref"):
            self.assertNotIn(raw, json.dumps(result))

    def test_repeated_rows_overlapping_batches_and_leading_zeros(self):
        self.write_collection(
            [
                ("A", vin(1), "yes"),
                ("A", vin(1), "yes"),
                ("B", "007", "yes"),
                ("B", "7", "yes"),
                ("B", "CAR-003", "no"),
            ]
        )
        before = {f.name: f.read_bytes() for f in self.path.parent.iterdir()}
        result = tally(self.path, opa="not-installed")
        self.assertEqual(result["state"], "COUNTED")
        self.assertEqual(result["domestic_vehicles"], 2)
        self.assertEqual(result["issues"], [])
        self.assertIsNone(result["rule_check"])
        self.assertEqual([batch["distinct"] for batch in result["batches"]], [1, 2])
        self.assertNotIn("ZZZ90000", json.dumps(result))
        self.assertEqual({f.name: f.read_bytes() for f in self.path.parent.iterdir()}, before)

    def test_source_digest_bound_to_inputs_and_preserves_internal_key_case(self):
        self.write_master([(vin(1), "car"), (vin(2), "CAR")])
        self.write_collection([("A", vin(1).lower(), "yes"), ("B", "CAR", "yes")])
        first = tally(self.path)
        self.assertEqual(first["domestic_vehicles"], 2)
        self.assertEqual(first, tally(self.path))
        self.write_collection([("A", vin(1), "yes"), ("B", "car", "yes")])
        second = tally(self.path)
        self.assertEqual(second["domestic_vehicles"], 1)
        self.assertNotEqual(first["source_digest"], second["source_digest"])

    def test_cli_flags_unexpected_batch_without_disclosing_keys(self):
        self.write_collection(
            [("A", vin(1), "yes"), ("B", "007", "yes"), ("C", "PRIVATE-KEY", "yes")]
        )
        with redirect_stdout(io.StringIO()) as out:
            status = main(["tally", str(self.path)])
        self.assertEqual(status, 3)
        self.assertIsNone(json.loads(out.getvalue())["domestic_vehicles"])
        self.assertNotIn("PRIVATE-KEY", out.getvalue())

    def test_all_foreign_is_known_zero(self):
        self.write_collection([("A", vin(2), "no"), ("B", "7", "no")])
        result = tally(self.path)
        self.assertEqual(result["state"], "COUNTED")
        self.assertEqual(result["domestic_vehicles"], 0)

    def test_unknown_status_missing_key_or_mixed_batch_withholds_total(self):
        for row in (
            ("B", "CAR-003", "unknown"),
            ("B", "PRIVATE-KEY", "yes"),
            ("A", "CAR-003", "yes"),
        ):
            with self.subTest(row=row):
                self.write_collection([("A", vin(1), "yes"), ("B", "7", "yes"), row])
                self.assert_review()

    def test_master_needs_unique_and_unambiguous_keys(self):
        for extra in (
            (vin(3), "7"),
            (vin(1), "CAR-003"),
            (vin(3), vin(1)),
        ):
            with self.subTest(extra=extra):
                self.write_master([(vin(1), "007"), (vin(2), "7"), extra])
                self.assert_review()

    def test_missing_or_unconfirmed_batches_cannot_be_counted(self):
        self.manifest(expected_batches=["A", "B", "C"])
        self.assert_review()
        self.manifest(coverage_confirmed=False)
        self.assert_review()

    def test_manifest_requires_authorization_and_supported_facts(self):
        for bad in (
            {"processing_authorized": False},
            {"processing_authorized": 1},
            {"authorization_ref": " "},
            {"expected_batches": []},
            {"expected_batches": ["A", "A"]},
            {"coverage_confirmed": "true"},
            {"domestic_vehicles": 0},
            {"rule_facts": self.job["rule_facts"] | {"domestic_vehicles": None}},
            {"rule_facts": {"scene": "domestic_pi", "item": "personal_info"}},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.manifest(**bad)
                tally(self.path)
        del self.job["processing_authorized"]
        self.manifest()
        with self.assertRaises(ValueError):
            tally(self.path)

    def test_invalid_collection_is_an_error(self):
        for data in (
            b"batch_id,vehicle_id\nA,007\n",
            b"batch_id,vehicle_id,operated_in_cn\nA,007\n",
            b"batch_id,vehicle_id,operated_in_cn\nA,007,PRIVATE-KEY\n",
            b"\xff",
        ):
            with self.subTest(data=data), self.assertRaises(ValueError) as raised:
                self.collection.write_bytes(data)
                tally(self.path)
            self.assertNotIn("PRIVATE-KEY", str(raised.exception))

    @unittest.skipUnless(shutil.which("opa"), "OPA 1.x 未在 PATH 中")
    def test_vehicle_tally_only_counts_for_applicable_items(self):
        for scene, item, rule in (
            ("driving_automation", "operation_set", "F5"),
            ("driving_automation", "image_features", "D7"),
            ("platform", "charging_status", "P4"),
        ):
            with self.subTest(scene=scene, item=item):
                self.manifest(rule_facts={"scene": scene, "item": item})
                result = tally(self.path, with_policy=True)
                self.assertEqual(result["domestic_vehicles"], 2)
                row = next(r for r in result["grading"]["rows"] if r["id"] == rule)
                self.assertIn("2 台", row["observed"])
                self.assertIn("主表", str(result["grading"]["sources"]))
                self.assertNotIn(vin(1), str(result))
        for scene, item in (
            ("driving_automation", "algorithm_file"),
            ("platform", "asset_config"),
            ("product_test", "camera_video"),
        ):
            with self.subTest(scene=scene, item=item), self.assertRaises(ValueError):
                self.manifest(rule_facts={"scene": scene, "item": item})
                tally(self.path)

    @unittest.skipUnless(shutil.which("opa"), "OPA required")
    def test_incomplete_coverage_keeps_policy_hit_and_missing_count(self):
        self.manifest(
            coverage_confirmed=False,
            rule_facts={"scene": "perception", "item": "camera_video", "plate_short_px": 16},
        )
        result = tally(self.path, with_policy=True)
        self.assertEqual(result["state"], "NEEDS_REVIEW")
        self.assertIsNone(result["domestic_vehicles"])
        check = result["rule_check"]
        self.assertEqual(check["state"], "hit")
        self.assertEqual(check["hits"], ["R6"])
        self.assertIn("domestic_vehicles", check["missing"])

    @unittest.skipUnless(shutil.which("opa"), "OPA 1.x 未在 PATH 中")
    def test_opa_uses_distinct_vehicles_at_threshold(self):
        self.write_master((vin(i), str(i)) for i in range(100000))
        rows = [("A", vin(i), "yes") for i in range(60000)]
        rows.extend(("B", str(i), "yes") for i in range(40000, 100000))
        for expected, inputs, hits in ((99999, rows[:-1], []), (100000, rows, ["R7"])):
            with self.subTest(expected=expected):
                self.write_collection(inputs)
                result = tally(self.path, with_policy=True)
                self.assertEqual(result["domestic_vehicles"], expected)
                self.assertEqual(result["rule_check"]["hits"], hits)
                self.assertNotIn("domestic_vehicles", result["rule_check"]["missing"])
