"""One shared vehicle list for the evaluator and the private workbench."""

import io
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.workbench.test_board import BoardCase, service
from vdc.evaluation.datasets import FORMAT, text_set
from vdc.evaluation.public import work_orders
from vdc.files import TABLES, as_json, csv_rows, parse_json, sha
from vdc.workbench.intake import Upload, inspect_fields

MODELS = ["Alpha", "Beta", "Alpha"]
ROWS = [{"model": m, "model_year": "2025", "make": "Test", "ev_type": "Demo"} for m in MODELS]


def upload(folder):
    return [
        Upload(name, name + ".csv", io.BytesIO((folder / (name + ".csv")).read_bytes()))
        for name in TABLES
    ]


class ExerciseFiles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "source.json"
        self.dest = self.root / "exercise"

    def test_only_model_labels_carry_to_the_example(self):
        self.source.write_bytes(as_json(ROWS))
        self.assertEqual(work_orders(self.source, self.dest), 3)
        second = self.root / "second"
        models = self.dest / "models.json"
        self.assertEqual(work_orders(models, second), 3)
        manifest = parse_json((self.dest / "manifest.json").read_bytes())
        self.assertEqual(manifest["model_set_digest"], text_set(models.read_bytes()).digest)
        self.assertEqual(manifest["source_sha256"], sha(self.source.read_bytes()))
        for name, digest in manifest["files"].items():
            data = (self.dest / name).read_bytes()
            self.assertEqual(sha(data), digest)
            self.assertEqual(data, (second / name).read_bytes())
            self.assertNotIn(b"2025", data)
        headers, rows = csv_rows((self.dest / "vehicles.csv").read_bytes(), "vehicles")
        self.assertEqual(headers[0], "DMS.ChassisNo")
        self.assertEqual([v[-1] for v in rows], MODELS)
        with self.assertRaises(FileExistsError):
            work_orders(self.source, self.dest)

    def test_rejects_extra_data_duplicate_keys_and_unsafe_cells_before_writing(self):
        for body in (
            as_json([dict(ROWS[0], vin="not-an-allowed-column"), *ROWS]),
            as_json([dict(ROWS[0], model="=1+1"), *ROWS]),
            as_json({"format": FORMAT, "models": ["Alpha", "@value"]}),
            as_json({"format": FORMAT, "models": MODELS, "owner": "name"}),
            as_json(ROWS).replace(b'"model":', b'"model":"a","model":', 1),
            as_json([*ROWS, None]),
            b" " * 524289,
        ):
            with self.subTest(size=len(body)):
                self.source.write_bytes(body)
                with self.assertRaises(ValueError):
                    work_orders(self.source, self.dest)
                self.assertFalse(self.dest.exists())


class ExerciseFlow(BoardCase):
    @unittest.skipUnless(shutil.which("opa"), "requires OPA")
    def test_same_header_distinct_keys_evidence_minimization_and_archive(self):
        models = self.root / "models.json"
        models.write_bytes(as_json({"format": FORMAT, "models": MODELS}))
        folder = self.root / "exercise"
        work_orders(models, folder)
        base = {"kind": "service", "authorized": True}
        check = inspect_fields(base, upload(folder))
        self.assertEqual(check["status"], "NEEDS_REVIEW")
        self.assertEqual(len(check["issues"]), 1)
        self.assertIsNone(check["columns"]["orders"][4]["label"])
        options = {
            "annotations": (folder / "来源字段注释.csv").read_text("utf-8-sig"),
            "strategy": {"version": "minor", "model_min": 2},
        }
        check = inspect_fields({**base, **options}, upload(folder))
        self.assertEqual(check["status"], "READY")
        self.assertEqual(check["linked"], 3)
        columns = check["columns"]
        self.assertEqual(columns["vehicles"][1]["label"], "vehicle_id")
        self.assertEqual(columns["orders"][1]["label"], "vin")
        self.assertEqual(columns["faults"][1]["label"], "vehicle_id")
        self.assertEqual(columns["orders"][4]["label"], "phone")
        self.assertEqual(columns["orders"][4]["action"], "remove")
        plan = self.new(service(rules=True, **options), upload(folder))["plan"]
        self.assertEqual(plan["classification"]["metrics"]["linked_orders"], 6)
        self.assertEqual(plan["grading_scope"]["item"], "原始 VIN")
        held = self.run_job()
        self.assertEqual(held["state"], "HOLD")
        # Two contacts per vehicle don't establish the population.
        self.assertCountEqual(
            [q["key"] for q in held["questions"]],
            [
                "source.linked_person",
                "candidate.linked_person",
                "outbound_ytd_people",
                "domestic_people",
            ],
        )
        self.action("supplement", facts={"domestic_people": 4, "outbound_ytd_people": 0})
        self.assertEqual(self.wait()["state"], "SCOPE")
        self.assertEqual(self.run_job()["state"], "BUSINESS")
        for role in ("biz", "legal"):
            orders = self.preview()["rows"]
            vehicles = self.action("preview", role, table="vehicles")["rows"]
            faults = self.action("preview", role, table="faults")["rows"]
            self.assertEqual([v[1] for v in vehicles], ["Alpha", "", "Alpha"])
            self.assertEqual(len({v[0] for v in vehicles}), 3)
            self.assertEqual((len(orders), len(faults)), (6, 6))
            for i, row in enumerate(orders):
                self.assertEqual(row[1], vehicles[i // 2][0])
                self.assertEqual(row[2:], ["3.2.x", "回访电话：[电话]，车机重启。"])
                self.assertIn(row[1], faults[i])
                self.assertIn(row[0], faults[i])
            self.approve(role)
        self.action("archive")
        summary = self.action("report")["markdown"]
        for phrase in (
            "泛化至次版本",
            "来源字段注释",
            "1 种低频车型",
            "3 辆车的不同版本将无法区分",
        ):
            self.assertIn(phrase, summary)
        for text in ("ZZZ90000", "CAR-000001", "DMS.ChassisNo", "19900000001", "WO-000001"):
            self.assertNotIn(text, summary)
        self.assertEqual(self.board.detail(self.key, "owner01")["state"], "ARCHIVED")
