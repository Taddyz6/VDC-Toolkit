"""Read-only field checks and narrow, file-bound VIN clarification."""

import io
import tempfile
import unittest
from pathlib import Path

from vdc.files import read_job, sha
from vdc.service.demo import generate
from vdc.workbench import intake
from vdc.workbench.samples import EXAMPLE

from .test_intake import service, sheet

AMBIGUOUS = EXAMPLE.replace("车架号".encode(), b"vehicle_id")
CHECK = {"kind": "service", "authorized": True}


class FieldTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def tables(self):
        folder = self.root / "example"
        if not folder.exists():
            generate(folder)
        return [
            intake.Upload(p.stem, "irrelevant.csv", io.BytesIO(p.read_bytes()))
            for p in folder.glob("*.csv")
        ]

    def test_single_sheet_summary_uses_source_order_and_effective_omissions(self):
        profile = intake.inspect_fields({**CHECK, "omit": ["note", "model"]}, sheet())
        self.assertEqual(profile["status"], "READY")
        self.assertEqual(profile["issues"], [])
        self.assertEqual(profile["counts"], {"sheet": 3})
        self.assertEqual(profile["linked"], 2)
        self.assertNotIn("proposal", profile)
        cols = profile["columns"]["sheet"]
        self.assertEqual([c["column"] for c in cols], list(range(1, 11)))
        self.assertEqual(cols[1]["format_hits"]["vin"], 3)
        self.assertEqual(cols[4]["format_hits"]["phone"], 3)
        self.assertEqual(
            [cols[i]["action"] for i in (0, 1, 2, 3, 4, 6)],
            ["map", "map", "remove", "retain", "remove", "remove"],
        )
        self.assertNotIn("ZZZ900", str(profile))
        self.assertNotIn("1990000", str(profile))
        self.assertNotIn("WO-00", str(profile))

    def test_three_table_check_matches_formal_preflight_and_requires_contact_definition(self):
        profile = intake.inspect_fields(CHECK, self.tables())
        self.assertEqual(profile["status"], "NEEDS_REVIEW")
        self.assertIsNone(profile["columns"]["orders"][2]["label"])
        self.assertNotIn("contact_col", str(profile))
        self.assertNotIn("proposal", profile)
        passed = intake.inspect_fields({**CHECK, "contact": True}, self.tables())
        self.assertEqual(passed["status"], "READY")
        self.assertEqual(passed["columns"]["orders"][1]["master_hits"], {"vin": 6})
        self.assertEqual(passed["columns"]["faults"][2]["master_hits"], {"vehicle_id": 9})
        self.assertEqual(passed["columns"]["orders"][2]["action"], "remove")
        self.assertEqual(passed["linked"], 3)
        job = intake.create(self.root, "fields-01", service(contact=True), self.tables())
        verified = intake.preflight(job)
        for key in ("columns", "counts", "linked", "issues"):
            self.assertEqual(passed[key], verified[key])

    def test_definition_is_an_explicit_file_bound_fact_not_a_format_decision(self):
        for heading in ("vehicle_id", "车辆编号", "Ｖｅｈｉｃｌｅ－ＩＤ"):
            with self.subTest(heading=heading):
                raw = AMBIGUOUS.replace(b"vehicle_id", heading.encode())
                result = intake.inspect_fields(CHECK, sheet(raw))
                self.assertEqual(result["status"], "NEEDS_REVIEW")
                proposed = result["proposal"]
                self.assertEqual(proposed, {"column": 2, "sha256": sha(raw)})
                col = result["columns"]["sheet"][1]
                self.assertIsNone(col["label"])
                self.assertEqual(col["action"], "review")
                self.assertEqual(col["format_hits"]["vin"], 3)
                accepted = intake.inspect_fields({**CHECK, "vin_definition": proposed}, sheet(raw))
                self.assertEqual(accepted["status"], "READY")
                self.assertEqual(accepted["columns"]["sheet"][1]["label"], "vin")
                self.assertTrue(accepted["columns"]["sheet"][1]["declared"])
                self.assertNotIn("proposal", accepted)
                files = sheet(raw)
                job = intake.create(self.root, "fields-01", service(vin_definition=proposed), files)
                self.assertEqual(
                    files[0].receipt["vin_definition"], {"column": 2, "format_hits": 3}
                )
                self.assertNotIn("ZZZ", str(files[0].receipt))
                self.assertEqual(read_job(job)[1]["vehicles.csv"].count(b"ZZZ900"), 2)
                self.assertEqual(intake.preflight(job)["issues"], [])

    def test_orders_vehicle_id_resolves_only_when_all_values_match_the_same_key_domain(self):
        vin1, vin2 = "ZZZ90000000000001", "ZZZ90000000000002"
        for first, second, expected, hits in (
            (vin1.lower(), vin2, "vin", {"vin": 2}),
            ("CAR-01", "CAR-02", "vehicle_id", {"vehicle_id": 2}),
            (vin1, "CAR-02", None, {"vin": 1, "vehicle_id": 1}),
            ("CAR-01", "UNKNOWN", None, {"vehicle_id": 1}),
        ):
            with self.subTest(expected=expected, hits=hits):
                sources = {
                    "vehicles": f"vin,vehicle_id\n{vin1},CAR-01\n{vin2},CAR-02\n",
                    "orders": f"order_id,vehicle_id,version\nA,{first},1\nB,{second},2\n",
                    "faults": "order_id,fault_code,elapsed_seconds\nA,U01,0\nB,U02,2\n",
                }
                files = [
                    intake.Upload(k, k + ".csv", io.BytesIO(body.encode()))
                    for k, body in sources.items()
                ]
                report = intake.inspect_fields(CHECK, files)
                col = report["columns"]["orders"][1]
                self.assertEqual(col["label"], expected)
                self.assertEqual(col["master_hits"], hits)
                self.assertEqual(report["status"], "READY" if expected else "NEEDS_REVIEW")
                self.assertNotIn("proposal", report)
                self.assertNotRegex(str(report), "CAR-01|ZZZ900|UNKNOWN")

    def test_forged_stale_misplaced_and_cross_table_definitions_are_rejected(self):
        valid = {"column": 2, "sha256": sha(AMBIGUOUS)}
        for invalid in (
            None,
            True,
            {},
            {**valid, "column": True},
            {**valid, "column": 2.0},
            {**valid, "column": 1},
            {**valid, "label": "vin"},
            {**valid, "sha256": "0" * 64},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                intake.create(
                    self.root, "fields-01", service(vin_definition=invalid), sheet(AMBIGUOUS)
                )
        for files in (self.tables(), sheet(AMBIGUOUS.replace(b"Test-A", b"Test-C")), sheet()):
            with self.assertRaises(ValueError):
                intake.inspect_fields({**CHECK, "vin_definition": valid}, files)
        self.assertFalse((self.root / "job.json").exists())

    def test_no_override_for_short_mixed_missing_conflicting_or_unknown_keys(self):
        for body, hint in (
            ("vehicle_id,order_id,version\nCAR-0001,A,1\n", "内部编号"),
            ("vehicle_id,order_id,version\nZZZ90000000000001,A,1\nCAR-02,B,2\n", "混合"),
            ("vehicle_id,order_id,version\nZZZ90000000000001,A,1\n,B,2\n", "空值"),
            (
                "vehicle_id,vin,order_id,version\nZZZ90000000000001,ZZZ90000000000002,A,1\n",
                "车辆键",
            ),
            (
                "vehicle_id,车辆编号,order_id,version\nZZZ90000000000001,ZZZ90000000000002,A,1\n",
                "车辆键",
            ),
            ("private_header,order_id,version\nZZZ90000000000001,A,1\n", "未匹配"),
            ("vin,车架号,order_id,version\nZZZ90000000000001,ZZZ90000000000001,A,1\n", "重复"),
            ("vin,order_id,version\nZZZ90000000000001,A,19900000001\n", "敏感格式"),
            ("vin,order_id,version\nZZZ90000000000001,A,1\nZZZ90000000000002,A,1\n", "重复"),
        ):
            with self.subTest(body=body):
                raw = body.encode()
                result = intake.inspect_fields(CHECK, sheet(raw))
                self.assertEqual(result["status"], "NEEDS_REVIEW")
                self.assertIn(hint, str(result["issues"]))
                self.assertNotIn("proposal", result)
                self.assertNotIn("private_header", str(result))
                self.assertNotIn("ZZZ900", str(result))
                with self.assertRaises(ValueError):
                    intake.create(
                        self.root,
                        "fields-01",
                        service(vin_definition={"column": 1, "sha256": sha(raw)}),
                        sheet(raw),
                    )

    def test_standard_vin_and_local_number_remain_distinct(self):
        raw = b"vehicle_id,order_id,vin,version\nCAR-17,T1,ZZZ90000000000001,2\n"
        result = intake.inspect_fields(CHECK, sheet(raw))
        self.assertEqual(result["status"], "READY")
        self.assertNotIn("proposal", result)
        cols = result["columns"]["sheet"]
        self.assertEqual(
            [(c["label"], c["action"]) for c in cols[::2]],
            [("vehicle_id", "resolve"), ("vin", "map")],
        )

    def test_sensitive_looking_retained_cell_marks_original_column_not_normalized_index(self):
        raw = b"order_id,model,vin,phone,version\nA,X,ZZZ90000000000001,,19900000001\n"
        result = intake.inspect_fields(CHECK, sheet(raw))
        self.assertEqual(result["status"], "NEEDS_REVIEW")
        col = result["columns"]["sheet"][4]
        self.assertIsNone(col["label"])
        self.assertEqual(col["action"], "review")
        self.assertEqual(col["format_hits"]["phone"], 1)
        self.assertIn("合并工单第 5 列", str(result["issues"]))
        self.assertNotIn("19900000001", str(result))
        with self.assertRaises(ValueError):
            intake.create(self.root, "fields-01", service(), sheet(raw))

    def test_no_approval_scope_or_media_accepted_by_read_only_checker(self):
        for invalid in (
            {"authorized": False},
            {"authorized": 1},
            {"rules": False},
            {"kind": "video"},
            {"actor": "owner01"},
            {"business": "biz"},
            {"parent": "vdc-abc"},
            {"omit": ["version"]},
            {"contact": True},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                intake.inspect_fields({**CHECK, **invalid}, sheet())
