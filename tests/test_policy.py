"""Synthetic rule checks. The wrapper tests run even without an OPA binary."""

import json
import shutil
import subprocess
import unittest
from typing import ClassVar
from unittest.mock import patch

from vdc.policy import evaluate


class PolicyWrapperTests(unittest.TestCase):
    @patch("vdc.policy.subprocess.run")
    def test_rejects_bad_facts_before_starting_opa(self, run):
        for data in (
            [],
            {"private": "sensitive"},
            {"item": []},
            {"scene": 1},
            {"domestic_people": True},
            {"face_short_px": 32.5},
            {"domestic_vehicles": -1},
            {"linked_person": 1},
            {"geo_inferred": "false"},
            {"days": "30"},
            {"domestic_people": 2**53},
            {"source_real_hours": 2**53},
            {"source_images": 1.0},
            {"source_real_hours": True},
            {"source_real_hours": -0.5},
            {"source_real_hours": float("nan")},
            {"source_real_hours": float("inf")},
        ):
            with self.subTest(data=data), self.assertRaises(ValueError) as raised:
                evaluate(data)
            self.assertNotIn("sensitive", str(raised.exception))
        run.assert_not_called()

    @patch("vdc.policy.subprocess.run")
    def test_stdin_only_and_fixed_policy(self, run):
        result = {"state": "unknown", "hits": [], "missing": ["scene_item_review"]}
        run.return_value.stdout = json.dumps(result).encode()
        facts = {"scene": "private_test", "item": None}
        self.assertEqual(evaluate(facts, opa="/trusted/opa"), result)
        args, kwargs = run.call_args
        self.assertEqual(args[0][:2], ["/trusted/opa", "eval"])
        self.assertIn("--stdin-input", args[0])
        self.assertNotIn("private_test", str(args))
        self.assertEqual(json.loads(kwargs["input"]), facts)
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
        self.assertTrue(kwargs["check"])
        self.assertGreater(kwargs["timeout"], 0)

    @patch("vdc.policy.subprocess.run")
    def test_bad_opa_results_never_return_clear(self, run):
        for value in (
            None,
            [],
            {},
            {"state": "allow", "hits": [], "missing": []},
            {"state": "hit", "hits": ["private_test"], "missing": []},
            {"state": "unknown", "hits": [], "missing": [["private_test"]]},
            {"state": "clear_for_tested_rules", "hits": [], "missing": ["domestic_people"]},
            {"state": "hit", "hits": ["PI"], "missing": [], "release": True},
        ):
            run.return_value.stdout = json.dumps(value).encode()
            with self.subTest(value=value), self.assertRaises(ValueError) as raised:
                evaluate({})
            self.assertNotIn("private_test", str(raised.exception))
        run.return_value.stdout = b"private_test"
        with self.assertRaises(ValueError) as raised:
            evaluate({})
        self.assertNotIn("private_test", str(raised.exception))

    @patch("vdc.policy.subprocess.run")
    def test_subprocess_failures_are_redacted(self, run):
        for error in (
            FileNotFoundError("private_test"),
            PermissionError("private_test"),
            subprocess.TimeoutExpired("private_test", 10),
            subprocess.CalledProcessError(1, "private_test", output=b"private_test"),
        ):
            run.side_effect = error
            with self.subTest(error=type(error)), self.assertRaises(ValueError) as raised:
                evaluate({})
            self.assertNotIn("private_test", str(raised.exception))

    @patch("vdc.policy.subprocess.run")
    def test_inconsistent_or_malformed_trace_never_looks_like_a_valid_explanation(self, run):
        facts = {"scene": "domestic_pi", "item": "personal_info", "domestic_people": 100001}
        positive = {"state": "hit", "hits": ["PI"], "missing": []}
        for trace in (
            {},
            {"VIN": {"value": True, "missing": []}},
            {"PI": {"value": False, "missing": []}},
            {"PI": {"value": None, "missing": ["domestic_people"]}},
            {"PI": {"value": 1, "missing": []}},
            {"PI": {"value": True, "missing": ["private"]}},
        ):
            run.return_value.stdout = json.dumps({"decision": positive, "checks": trace}).encode()
            with self.subTest(trace=trace), self.assertRaises(ValueError):
                evaluate(facts, explain=True)

    @patch("vdc.policy.subprocess.run")
    @patch("vdc.policy.file_digest", return_value="different")
    def test_changed_loaded_catalog_stops_evaluation(self, digest, run):
        with self.assertRaises(ValueError):
            evaluate({})
        run.assert_not_called()


@unittest.skipUnless(shutil.which("opa"), "OPA 1.x 未在 PATH 中")
class OpaIntegrationTests(unittest.TestCase):
    road: ClassVar[dict] = {
        "scene": "product_test",
        "item": "test_video",
        "area": False,
        "area_inferred": False,
        "geo_inferred": False,
        "traffic": True,
        "prefecture_economy": True,
        "days": 29,
        "law": False,
        "law_inferred": False,
        "face_short_px": 31,
        "plate_short_px": 15,
        "domestic_vehicles": 99999,
        "source_real_hours": 1999.5,
        "source_images": 9999999,
    }

    def assert_decision(self, facts, hits=(), missing=()):
        state = "hit" if hits else "unknown" if missing else "clear_for_tested_rules"
        self.assertEqual(
            evaluate(facts),
            {"state": state, "hits": sorted(hits), "missing": sorted(missing)},
        )

    def test_unknown_and_mismatched_scopes(self):
        for facts in (
            {},
            {"scene": "domestic_pi"},
            {"item": "camera_video"},
            self.road | {"scene": "perception", "face_short_px": 50},
            self.road | {"scene": "road_analysis", "item": "camera_picture"},
        ):
            with self.subTest(facts=facts):
                self.assert_decision(facts, missing=["scene_item_review"])

    def test_all_road_rules_and_equal_thresholds(self):
        for base in (self.road, self.road | {"scene": "perception", "item": "camera_picture"}):
            self.assert_decision(base)
            for field, value, code in (
                ("area", True, "R1"),
                ("area_inferred", True, "R1"),
                ("geo_inferred", True, "R2"),
                ("days", 30, "R3"),
                ("law", True, "R4"),
                ("law_inferred", True, "R4"),
                ("face_short_px", 32, "R5"),
                ("plate_short_px", 16, "R6"),
                ("domestic_vehicles", 100000, "R7"),
                ("source_real_hours", 2000, "R8"),
                ("source_images", 10000000, "R9"),
            ):
                with self.subTest(scene=base["scene"], field=field):
                    self.assert_decision(base | {field: value}, [code])
                    self.assert_decision(base | {field: None}, missing=[field])

    def test_short_circuit_and_retained_missing_facts(self):
        self.assert_decision(self.road | {"area": True, "area_inferred": None}, ["R1"])
        self.assert_decision(self.road | {"days": None, "traffic": False})
        self.assert_decision(self.road | {"days": 30, "traffic": None}, missing=["traffic"])
        self.assert_decision(
            self.road | {"geo_inferred": None, "plate_short_px": 16, "source_real_hours": 2002},
            ["R6", "R8"],
            ["geo_inferred"],
        )

    def test_vehicle_identifiers_require_linkage_and_count(self):
        base = {"scene": "vehicle", "linked_person": True, "outbound_ytd_people": 1000000}
        for item in ("raw_vin", "iccid", "imei", "imsi", "msisdn"):
            self.assert_decision(base | {"item": item}, ["VIN"])
        raw = base | {"item": "raw_vin"}
        self.assert_decision(raw | {"outbound_ytd_people": 999999})
        self.assert_decision(raw | {"linked_person": False, "outbound_ytd_people": None})
        masked = base | {"item": "pseudonym_vin"}
        self.assert_decision(masked, missing=["recoverable"])
        self.assert_decision(masked | {"recoverable": False})
        self.assert_decision(masked | {"recoverable": True}, ["VIN"])

    def test_people_threshold_is_exclusive_and_zero_is_known(self):
        base = {"scene": "domestic_pi", "item": "personal_info"}
        self.assert_decision(base, missing=["domestic_people"])
        self.assert_decision(base | {"domestic_people": 0})
        self.assert_decision(base | {"domestic_people": 100000})
        self.assert_decision(base | {"domestic_people": 100001}, ["PI"])
