import csv
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from vdc.cli import main
from vdc.files import csv_bytes
from vdc.service.benchmark import benchmark
from vdc.service.demo import generate
from vdc.service.preflight import inspect_job
from vdc.workflow import run


class InspectionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.input = self.base / "input"
        self.job = self.input / "job.json"
        generate(self.input, 2)

    def edit(self, table, change):
        file = self.input / (table + ".csv")
        with file.open(encoding="utf-8-sig", newline="") as source:
            rows = list(csv.DictReader(source))
        change(rows)
        file.write_bytes(csv_bytes(list(rows[0]), rows))

    def snapshot(self):
        return {
            p.relative_to(self.base): p.read_bytes() for p in self.base.rglob("*") if p.is_file()
        }

    def test_no_files_created_and_decisions_match_run(self):
        before = self.snapshot()
        result = inspect_job(self.job)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(result["state"], "READY")
        self.assertEqual(result["linked_vehicles"], 2)
        self.assertEqual(
            [column["action"] for column in result["columns"]["orders"]],
            ["map", "map", "remove", "remove", "retain", "redact"],
        )
        digest = run(self.job, self.base / "work")["digest"]
        manifest = self.base / "work" / "demo-01" / digest / "manifest.json"
        self.assertEqual(json.loads(manifest.read_bytes())["stats"]["columns"], result["columns"])

    def test_all_problem_columns_reported_without_input_values(self):
        def invalid(rows):
            for row in rows:
                row["SensitiveLabelA"] = "SecretA"
                row["SensitiveLabelB"] = "SecretB"

        for table in ("orders", "faults"):
            self.edit(table, invalid)
        before = self.snapshot()
        with redirect_stdout(io.StringIO()) as out:
            status = main(["inspect", str(self.job)])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(status, 3)
        result = json.loads(out.getvalue())
        self.assertEqual(result["state"], "NEEDS_REVIEW")
        self.assertEqual(len(result["issues"]), 4)
        self.assertIsNone(result["linked_vehicles"])
        for fragment in ("SensitiveLabel", "Secret", "ZZZ90000", "1990000", "示例市", "WO-"):
            self.assertNotIn(fragment, out.getvalue())
        with self.assertRaises(ValueError):
            run(self.job, self.base / "work")
        self.assertEqual(self.snapshot(), before)

    def test_duplicate_master_cannot_support_foreign_key_inference(self):
        self.edit("vehicles", lambda r: r[1].update(vehicle_id=r[0]["vehicle_id"]))
        result = inspect_job(self.job)
        self.assertEqual(result["state"], "NEEDS_REVIEW")
        self.assertEqual(result["columns"]["faults"][2]["action"], "review")
        self.assertIn("车辆键重复", result["issues"][0])

    def test_cross_car_join_cannot_show_ready(self):
        self.edit("faults", lambda r: r[0].update(vehicle_id="CAR-00002"))
        result = inspect_job(self.job)
        self.assertEqual(result["state"], "NEEDS_REVIEW")
        self.assertIn("不同车辆", result["issues"][0])

    def test_duplicate_aliases_block_both_columns(self):
        def duplicate(rows):
            for row in rows:
                row["address"] = row["地址"]

        self.edit("orders", duplicate)
        result = inspect_job(self.job)
        self.assertEqual(
            [x["column"] for x in result["columns"]["orders"] if x["action"] == "review"], [4, 7]
        )

    def test_benchmark_is_reproducible_and_fails_closed(self):
        result = benchmark()
        self.assertEqual(result, benchmark())
        self.assertEqual(result["labeled"], 48)
        self.assertEqual(result["review_only"], 8)
        for method in ("exact_name", "classifier"):
            metrics = result[method]
            self.assertEqual(
                sum(metrics[k]["count"] for k in ("correct", "misclassified", "sent_to_review")), 48
            )
            self.assertEqual(metrics["protected_missed"]["denominator"], 32)
        classifier = result["classifier"]
        self.assertEqual(classifier["unsafe_auto_on_review_only"]["count"], 0)
        self.assertEqual(classifier["misclassified"]["count"], 0)
        self.assertGreaterEqual(classifier["correct"]["count"], 40)
        self.assertNotIn("ZZZ90000", str(result))
