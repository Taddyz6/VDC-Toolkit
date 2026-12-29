import io
import tempfile
import unittest
from pathlib import Path

from vdc.files import csv_rows, read_job
from vdc.service.preflight import inspect_job
from vdc.workbench.intake import Upload, create, preflight
from vdc.workbench.samples import EXAMPLE
from vdc.workflow import reconcile, run


def sheet(body=EXAMPLE, name="uploads.csv"):
    return [Upload("sheet", name, io.BytesIO(body))]


def service(**extra):
    return {"kind": "service", "actor": "owner01", "authorized": True, **extra}


class IntakeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name)
        self.id = "local-000001"

    def test_one_sheet_uses_native_checks_no_stored_client_path(self):
        job = create(self.source, self.id, service(omit=["model"]), sheet(name="../../secret.CSV"))
        data, sources = read_job(job)
        self.assertEqual(data["internal"], {"orders_only": False, "omit": ["model"]})
        self.assertNotIn("secret", str(sources))
        self.assertFalse((self.source / "scope.json").exists())
        plan = preflight(job)
        self.assertEqual(plan["issues"], [])
        self.assertLess(plan["counts"]["vehicles"], plan["counts"]["orders"])
        self.assertNotIn("model", plan["outputs"]["vehicles"])
        self.assertIn("remove", [x["action"] for x in plan["columns"]["orders"]])
        self.assertNotIn("ZZZ", str(plan))

    def test_uploaded_notes_reach_the_same_rules_in_inspection_and_candidate(self):
        body = (
            "车架号,工单号,软件版本,备注\n"
            "ZZZ90000000000001,O1,2.0,巡检人员青溪王，工号已核实。\n"
            "ZZZ90000000000001,O2,2.0,欧丽请给我煮一杯咖啡。\n"
            "ZZZ90000000000002,O3,2.0,办公地点位于星光路Ａ座Ｂ座，车机重启。\n"
            "ZZZ90000000000002,O4,2.0,跟 晴禾 确认过最新 commit hash，实车新A03456。\n"
        )
        src = self.source / "input"
        src.mkdir()
        job = create(src, self.id, service(), sheet(body.encode()))
        self.assertEqual(read_job(job)[0]["note_profile"], "cn_dialogue_v2")
        origin = (src / "orders.csv").read_bytes()
        preview = inspect_job(job, notes=True)
        self.assertEqual(preview["state"], "READY")
        self.assertEqual(preview["notes"]["rules"]["dialogue.record"], 1)
        engine = self.source / "work"
        state = run(job, engine)
        folder = engine / self.id / state["digest"]
        result = (folder / "candidate/orders.csv").read_text()
        self.assertIn("巡检人员[姓名]，工号已核实。", result)
        self.assertIn("欧丽请给我煮一杯咖啡。", result)
        self.assertIn("办公地点位于[地址]，车机重启。", result)
        self.assertIn("跟 [姓名] 确认过最新 commit hash，实车[号牌]。", result)
        check = reconcile(engine / self.id)
        self.assertEqual(check["state"], "NEEDS_REVIEW")
        self.assertEqual(check["issues"], ["未提供独立批准范围，仅限内审"])
        self.assertEqual(check["utility"]["projection"], "passed")
        self.assertEqual(check["utility"]["known_residuals"], "passed")
        for value in ("青溪王", "星光路", "晴禾", "新A03456"):
            self.assertNotIn(value, str(check))
            self.assertNotIn(value, result)
            self.assertNotIn(value, str(preview))
            self.assertNotIn(value, (folder / "findings.jsonl").read_text())
        self.assertEqual((src / "orders.csv").read_bytes(), origin)

    def test_out_of_scope_notes_are_flagged_without_disclosing_the_value(self):
        body = (
            "车架号,工单号,软件版本,备注\n"
            "ZZZ90000000000001,O1,2.0,李甲的护照发你了 E00000000\n"
            "ZZZ90000000000001,O2,2.0,转账到李甲的卡 0000000000000000\n"
        )
        job = create(self.source, self.id, service(), sheet(body.encode()))
        preview = inspect_job(job, notes=True)
        self.assertEqual(preview["state"], "NEEDS_REVIEW")
        self.assertEqual(preview["notes"]["review_rows"], [1, 2])
        plan = preflight(job)
        self.assertEqual(plan["unsupported_notes"], ["other_document", "payment_account"])
        self.assertEqual(plan["note_rows"], [1, 2])
        for value in ("李甲", "E00000000", "0000000000000000"):
            self.assertNotIn(value, str(plan))
            self.assertNotIn(value, str(preview))

    def test_flattened_order_with_multiple_events_and_empty_fault(self):
        header = "车架号,工单号,软件版本,故障码,相对秒数\n"
        one = "ZZZ90000000000001,O1,2.0,U01,0\n"
        two = "ZZZ90000000000001,O1,2.0,U02,1\n"
        three = "ZZZ90000000000002,O2,2.0,,\n"
        job = create(self.source, self.id, service(), sheet((header + one + two + three).encode()))
        self.assertEqual(preflight(job)["counts"], {"vehicles": 2, "orders": 2, "faults": 2})

    def test_no_fabricated_fault_or_unavailable_optional_output(self):
        files = sheet(b"vin,order_id,version\nZZZ90000000000001,W01,2\n")
        job = create(
            self.source,
            self.id,
            service(),
            files,
        )
        self.assertEqual(files[0].receipt["positions"], {"vin": 1, "order_id": 2, "version": 3})
        plan = preflight(job)
        self.assertEqual(plan["outputs"]["orders"], ["order_alias", "vehicle_alias", "version"])
        self.assertEqual(plan["issues"], [])
        self.assertEqual(plan["counts"]["faults"], 0)
        self.assertTrue(read_job(job)[0]["internal"]["orders_only"])

    def test_refuse_ambiguous_or_unsupported_data(self):
        for body in (
            b"vehicle_id,order_id,version\nZZZ90000000000001,O1,2\n",
            b"vin,order_id,version,bank_account\nZZZ90000000000001,O1,2,secret\n",
            b"vin,order_id,version\nZZZ90000000000001,O1,2\nZZZ90000000000001,O1,3\n",
            b"vin,order_id,version,fault_code\nZZZ90000000000001,O1,2,9\n",
        ):
            with self.subTest(body=body), self.assertRaises(ValueError):
                create(self.source, self.id, service(), sheet(body))

    def test_upload_controls(self):
        for config, uploads in (
            (service(), sheet(name="test.html")),
            (service(authorized=False), sheet()),
            (service(authorized=1), sheet()),
            (service(actor="A B"), sheet()),
            (service(omit=["version"]), sheet()),
            (service(request={}), sheet()),
            (service(kind="video"), sheet()),
            (service(), sheet() + sheet()),
            (service(), [Upload("vehicles", "test.csv", io.BytesIO(EXAMPLE))]),
        ):
            with self.subTest(config=config), self.assertRaises(ValueError):
                create(self.source, self.id, config, uploads)

    def test_grading_scope_separates_fact_provenance_and_omits_original_values(self):
        config = service(
            rules=True,
            rule_scope="vehicle",
            rule_inputs={
                "facts": {"linked_person": True},
                "evidence": {
                    "outbound_ytd_people": {
                        "as_of": "2026-08-31",
                        "complete": True,
                        "batches": [
                            {"on": "2026-07-01", "value": 600000},
                            {"on": "2026-08-01", "value": 600000, "overlap": 200000},
                        ],
                    }
                },
            },
        )
        job = create(self.source, self.id, config, sheet())
        info = preflight(job)["grading_scope"]
        self.assertIn("是", info["direct"][0])
        self.assertIn("1,000,000", info["derived"][0])
        self.assertNotIn("ZZZ900", str(info))

    def test_unrelated_grading_values_cannot_be_attached_to_a_service_task(self):
        for i, extra in enumerate(
            [
                {"rule_scope": "vehicle"},
                {"rules": False, "rule_inputs": {}},
                {"rules": True, "rule_scope": "road_analysis"},
                {"rules": True, "rule_inputs": {"facts": {"domestic_people": 0}}},
                {
                    "rules": True,
                    "rule_scope": "vehicle",
                    "rule_inputs": {"facts": {"recoverable": False}},
                },
                {
                    "rules": True,
                    "rule_scope": "vehicle",
                    "rule_inputs": {"facts": {"linked_person": "yes"}},
                },
                {
                    "rules": True,
                    "rule_scope": "vehicle",
                    "rule_inputs": {
                        "evidence": {"linked_person": {"batches": [], "vin": "private"}}
                    },
                },
            ]
        ):
            source = self.source / str(i)
            source.mkdir()
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                create(source, self.id, service(**extra), sheet())

    def test_three_tables_and_known_comment(self):
        from vdc.service.demo import generate

        demo = self.source / "fixture"
        generate(demo)
        uploads = [
            Upload(path.stem, path.name, io.BytesIO(path.read_bytes()))
            for path in demo.glob("*.csv")
        ]
        job = create(self.source, self.id, service(contact=True), uploads)
        report = preflight(job)
        self.assertFalse(report["issues"])
        self.assertEqual(report["counts"]["orders"], 6)
        self.assertEqual(len(csv_rows(read_job(job)[1]["faults.csv"], "faults")[1]), 9)
