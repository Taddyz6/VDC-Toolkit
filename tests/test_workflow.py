import csv
import io
import json
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from vdc import workflow
from vdc.cli import main
from vdc.files import as_json, csv_bytes, read_job, sha
from vdc.service.demo import generate


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "data"
        generate(self.source)
        self.job = self.source / "job.json"
        self.work = self.root / "work"
        self.task = self.work / "demo-01"
        self.dest = self.root / "release"

    def build(self):
        status = workflow.run(self.job, self.work)
        self.digest = status["digest"]
        self.folder = self.task / self.digest
        self.candidate = self.folder / "candidate"
        return status

    def update_job(self, **updates):
        data = json.loads(self.job.read_bytes())
        self.job.write_bytes(as_json({**data, **updates}))

    def update_table(self, name, edit):
        table = self.source / (name + ".csv")
        records = rows(table)
        edit(records)
        table.write_bytes(csv_bytes(list(records[0]), records))

    def approve(self):
        for role, who in (("business", "userA"), ("compliance", "userB")):
            workflow.review(self.task, self.digest, role, who, "approve")

    def test_three_tables_crosswalk_and_exclusions(self):
        self.update_table(
            "vehicles",
            lambda r: r.append(
                {"VIN": "ZZZ90000000000999", "vehicle_id": "C0999", "车型": "排除车型"}
            ),
        )
        status = self.build()
        self.assertEqual(status["counts"], {"vehicles": 3, "orders": 6, "faults": 9})
        self.assertEqual(workflow.verify(self.task)["state"], "REVIEW")
        orders = rows(self.candidate / "orders.csv")
        faults = rows(self.candidate / "faults.csv")
        self.assertEqual(orders[0]["vehicle_alias"], orders[1]["vehicle_alias"])
        self.assertNotEqual(orders[1]["vehicle_alias"], orders[2]["vehicle_alias"])
        self.assertEqual(orders[1]["note"], "交车点：[地址]，升级后再次重启。")
        self.assertNotEqual(orders[0]["order_alias"], orders[1]["order_alias"])
        self.assertEqual([f["elapsed_seconds"] for f in faults[:3]], ["0", "3600", "3612"])
        for i, f in enumerate(faults):
            order = orders[i // 3 * 2 + int(i % 3 > 0)]
            self.assertEqual(f["order_alias"], order["order_alias"])
            self.assertEqual(f["vehicle_alias"], order["vehicle_alias"])
        for file in [
            *self.candidate.iterdir(),
            self.folder / "report.md",
            self.folder / "manifest.json",
        ]:
            text = file.read_text(encoding="utf-8-sig")
            for secret in (
                "ZZZ90000",
                "CAR-00001",
                "WO-000001",
                "199.0000.0001",
                "测试路",
                "排除车型",
            ):
                self.assertNotIn(secret, text)

    def test_rerun_is_stable_and_separate_jobs_do_not_link(self):
        first = self.build()
        one = rows(self.candidate / "vehicles.csv")[0]["vehicle_alias"]
        self.assertEqual(first, self.build())
        self.update_job(job_id="another")
        with self.assertRaisesRegex(ValueError, "job_id"):
            workflow.run(self.job, self.work)
        approval = self.source / "scope.json"
        updated = json.loads(approval.read_bytes()) | {
            "job_id": "another",
            "source_ref": "SECOND-DEMO",
        }
        approval.write_bytes(as_json(updated))
        result = workflow.run(self.job, self.work)
        other = rows(self.work / "another" / result["digest"] / "candidate/vehicles.csv")
        self.assertNotEqual(one, other[0]["vehicle_alias"])

    def test_source_changes_invalidate_approval(self):
        self.build()
        self.approve()
        old = self.digest
        self.update_table("orders", lambda r: r[0].update(备注="重启后已恢复"))
        with self.assertRaises(ValueError):
            workflow.export(self.task, old, self.dest)
        self.assertEqual(self.build()["reviews"], {})
        self.assertNotEqual(self.digest, old)
        with self.assertRaises(ValueError):
            workflow.review(self.task, old, "business", "userC", "approve")
        self.assertFalse(self.dest.exists())

    def test_scope_change_requires_new_id(self):
        self.build()
        self.update_job(recipient="another-team")
        with self.assertRaisesRegex(ValueError, "范围"):
            self.build()

    def test_restoring_a_previous_job_cannot_restore_old_approvals(self):
        before = self.job.read_bytes()
        first = self.build()
        self.approve()
        self.update_job(corrections=[])
        self.assertNotEqual(first["digest"], self.build()["digest"])
        self.job.write_bytes(before)
        self.assertEqual(self.build(), first)
        with sqlite3.connect(self.task / "state.sqlite3") as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM review_history").fetchone()[0], 2)
        with self.assertRaises(ValueError):
            workflow.export(self.task, self.digest, self.dest)

    def test_configured_rules_cannot_be_silently_removed(self):
        before = self.job.read_bytes()
        self.update_job(rule_facts={"scene": "domestic_pi", "item": "personal_info"})
        with patch(
            "vdc.workflow.evaluate",
            return_value={"state": "unknown", "hits": [], "missing": ["domestic_people"]},
        ):
            self.assertEqual(self.build()["state"], "HOLD")
        self.job.write_bytes(before)
        with self.assertRaisesRegex(ValueError, "移除规则事实"):
            self.build()

    def test_manual_edit_sidecars_and_tamper_check(self):
        note = "南湾村，升级后重启"
        self.update_table("orders", lambda data: data[0].update(备注=note))
        self.update_job(
            corrections=[
                {
                    "row": 1,
                    "start": 0,
                    "end": 3,
                    "label": "address",
                    "source_sha256": sha(note.encode()),
                }
            ]
        )
        self.build()
        self.assertEqual(rows(self.candidate / "orders.csv")[0]["note"], "[地址]，升级后重启")
        actions = self.folder / "actions.jsonl"
        self.assertIn('"origin":"manual"', actions.read_text())
        for path in self.folder.glob("*.json*"):
            self.assertNotIn("南湾村", path.read_text())
        self.approve()
        actions.write_text("")
        with self.assertRaises(ValueError):
            workflow.export(self.task, self.digest, self.dest)

    def test_review_and_export_lock(self):
        self.build()
        with self.assertRaises(ValueError):
            workflow.export(self.task, self.digest, self.dest)
        workflow.review(self.task, self.digest, "business", "userA", "approve")
        with self.assertRaises(ValueError):
            workflow.review(self.task, self.digest, "compliance", "UserA", "approve")
        with self.assertRaises(ValueError):
            workflow.export(self.task, self.digest, self.dest)
        workflow.review(self.task, self.digest, "compliance", "userB", "approve")
        self.assertEqual(self.build()["state"], "REVIEWED")
        reviewers = {entry["by"] for entry in workflow.verify(self.task)["review_log"]}
        self.assertEqual(reviewers, {"usera", "userb"})
        workflow.export(self.task, self.digest, self.dest)
        self.assertEqual(
            {p.name for p in self.dest.iterdir()},
            {"orders.csv", "vehicles.csv", "faults.csv", "manifest.json"},
        )
        for name, digest in json.loads((self.dest / "manifest.json").read_bytes())["files"].items():
            self.assertEqual(sha((self.dest / name).read_bytes()), digest)
        with self.assertRaises(ValueError):
            workflow.export(self.task, self.digest, self.dest)

    def test_rejection_survives_rerun(self):
        self.build()
        workflow.review(self.task, self.digest, "business", "userA", "reject")
        self.assertEqual(self.build()["state"], "REJECTED")
        with self.assertRaises(ValueError):
            self.approve()

    def test_unexpected_file_or_tampered_output_blocks_export(self):
        self.build()
        self.approve()
        extra = self.candidate / "extra.txt"
        extra.write_text("extra")
        with self.assertRaises(ValueError):
            workflow.export(self.task, self.digest, self.dest)
        extra.unlink()
        (self.candidate / "orders.csv").write_text("changed")
        with self.assertRaises(ValueError):
            workflow.export(self.task, self.digest, self.dest)
        self.assertFalse(self.dest.exists())

    def test_bad_join_stops_before_opening_database(self):
        self.update_table("faults", lambda r: r[0].update(vehicle_id="CAR-00002"))
        with self.assertRaisesRegex(ValueError, "不同车辆"):
            self.build()
        self.assertFalse(self.work.exists())

    def test_failed_masking_rolls_back(self):
        self.update_table("orders", lambda r: r[-1].update(备注="上门地址：示例路5号车机重启"))
        with self.assertRaisesRegex(ValueError, "待复核|人工复核"):
            self.build()
        with sqlite3.connect(self.task / "state.sqlite3") as db:
            self.assertEqual(db.execute("select count(*) from aliases").fetchone()[0], 0)
        self.assertFalse(list(self.task.glob("*/candidate")))

    def test_unmatched_faults_and_duplicates(self):
        self.update_table("faults", lambda r: r[0].update(order_id="missing"))
        with self.assertRaisesRegex(ValueError, "不存在"):
            self.build()
        self.update_table("orders", lambda r: r[1].update(工单号=r[0]["工单号"]))
        with self.assertRaisesRegex(ValueError, "重复"):
            self.build()

    def test_unknown_column_does_not_log_header_or_values(self):
        def insert(records):
            for row in records:
                row["隐藏联系人"] = "未获准提供"

        self.update_table("orders", insert)
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            code = main(["run", str(self.job), "--work-dir", str(self.work)])
        self.assertEqual(code, 2)
        self.assertIn("待复核", err.getvalue())
        self.assertNotIn("隐藏联系人", err.getvalue())
        self.assertNotIn("未获准提供", out.getvalue() + err.getvalue())
        self.assertFalse(self.task.exists())

    def test_unscoped_identity_and_formula_held(self):
        for text in ("车主张同学反馈重启", "联系人李同学待确认", "=1+1", "  ＋SUM(1,2)"):
            with self.subTest(note=text):
                self.update_table("orders", lambda r, note=text: r[0].update(备注=note))
                with self.assertRaises(ValueError):
                    self.build()

    def test_cross_row_short_key_residue(self):
        self.update_table("vehicles", lambda r: r[1].update(vehicle_id="V002"))

        def change(records):
            for row in records[3:6]:
                row.update(vehicle_id="V002")

        self.update_table("faults", change)
        self.update_table("orders", lambda r: r[0].update(备注="请核对车辆编号V002。"))
        with self.assertRaisesRegex(ValueError, "原始编号"):
            self.build()

    def test_bad_input_and_missing_authorization(self):
        self.update_job(processing_authorized=False)
        with self.assertRaises(ValueError):
            self.build()
        self.update_job(processing_authorized=True, job_id="../escape")
        with self.assertRaises(ValueError):
            self.build()
        self.job.write_text('{"job_id": "demo-01", "job_id": "hidden"}')
        with self.assertRaises(ValueError):
            read_job(self.job)

    def test_opa_unavailable_cannot_fall_back_to_manual(self):
        self.update_job(rule_facts={"scene": "domestic_pi", "item": "personal_info"})
        with self.assertRaisesRegex(ValueError, "OPA"):
            workflow.run(self.job, self.work, opa=str(self.root / "no-opa"))
        self.assertFalse(self.task.exists())

    def test_policy_routing_and_version_check(self):
        self.update_job(rule_facts={"scene": "domestic_pi", "item": "personal_info"})
        for state in ("unknown", "hit", "clear_for_tested_rules"):
            with patch(
                "vdc.workflow.evaluate", return_value={"state": state, "hits": [], "missing": []}
            ):
                actual = self.build()["state"]
                self.assertEqual(actual, "REVIEW" if state == "clear_for_tested_rules" else "HOLD")
                if actual == "HOLD":
                    with self.assertRaises(ValueError):
                        self.approve()
        with patch("vdc.policy._POLICY", self.source / "policy.rego"):
            (self.source / "policy.rego").write_text("modified")
            with self.assertRaisesRegex(ValueError, "规则文件"):
                workflow.verify(self.task)

    @unittest.skipUnless(shutil.which("opa"), "needs OPA")
    def test_real_policy_workflow(self):
        self.update_job(
            rule_facts={"scene": "domestic_pi", "item": "personal_info", "domestic_people": 100001}
        )
        result = self.build()
        self.assertEqual(result["state"], "HOLD")
        self.assertEqual(result["rule_check"]["hits"], ["PI"])
        self.update_job(
            rule_facts={"scene": "domestic_pi", "item": "personal_info", "domestic_people": 100000}
        )
        self.assertEqual(self.build()["state"], "REVIEW")

    def test_cli_demo(self):
        root = self.root / "demo"
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["demo", str(root)]), 0)
        self.assertEqual(json.loads(out.getvalue())["state"], "REVIEW")
        with redirect_stderr(io.StringIO()):
            self.assertEqual(main(["demo", str(root)]), 2)
