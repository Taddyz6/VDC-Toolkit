"""Check real files, not just the approval and producer's success flags."""

import io
import json
import sqlite3
from contextlib import redirect_stdout
from unittest.mock import patch

from vdc import workflow
from vdc.cli import main
from vdc.files import as_json, csv_bytes

from .test_scope import ServiceCase, read, table


class ReconcileTests(ServiceCase):
    def setUp(self):
        super().setUp()
        self.build()

    def rewrite(self, name, modify):
        path = self.candidate / f"{name}.csv"
        rows = table(path)
        modify(rows)
        path.write_bytes(csv_bytes(list(rows[0]), rows))

    def blocked(self, expected, *avoid):
        result = workflow.reconcile(self.task)
        self.assertEqual(result["state"], "NEEDS_REVIEW")
        issues = str(result["issues"])
        self.assertIn(expected, issues)
        for secret in (*avoid, "199.0000.0001", "ZZZ9000", "WO-000001"):
            self.assertNotIn(secret, str(result))
        with self.assertRaises(ValueError):
            workflow.review(self.task, self.digest, "business", "B", "approve")

    def test_normal_case_data_and_actions(self):
        check = read(self.folder / "scope-check.json")
        self.assertEqual(check["issues"], [])
        self.assertEqual(check["utility"]["orders_with_multiple_faults"], 3)
        self.assertEqual(check["utility"]["vehicles_with_multiple_orders"], 3)
        self.assertEqual(check["actions_checked"], 90)
        result = workflow.reconcile(self.task)
        self.assertEqual(result["state"], "MATCH")
        self.assertEqual(result["counts"], {"vehicles": 3, "orders": 6, "faults": 9})
        self.assertEqual(result["tables"], check["tables"])
        orders = check["tables"]["orders"]
        self.assertEqual(orders["actual"], ["order_alias", "vehicle_alias", "version", "note"])
        self.assertEqual(orders["observed"]["note"], {"redact": 6})
        self.assertEqual(orders["observed"]["phone"], {"remove": 6})
        self.assertEqual(orders["actual_rows"], 6)
        self.assertEqual(workflow.verify(self.task)["state"], "REVIEW")
        self.assertNotIn("synthetic-test", str(result))
        self.assertNotIn("DEMO-ONLY", str(result))

    def test_only_an_authorized_column_can_be_absent(self):
        self.rewrite("orders", lambda rows: [r.pop("note") for r in rows])
        self.blocked("orders.note")
        self.assertEqual(workflow.reconcile(self.task)["utility"]["known_residuals"], "incomplete")

    def test_substituted_alias_is_not_assumed_safe_for_residual_checks(self):
        vin = table(self.source / "vehicles.csv")[0]["VIN"]
        self.rewrite("vehicles", lambda rows: rows[0].update(vehicle_alias=vin))
        self.blocked("vehicles.vehicle_alias", vin)
        self.assertEqual(workflow.reconcile(self.task)["utility"]["known_residuals"], "incomplete")

    def test_excess_column_and_attachments_are_not_disclosed(self):
        self.rewrite("orders", lambda rows: [r.update(private_header="extra_secret") for r in rows])
        (self.candidate / "unapproved_private_data.txt").write_text("not for release")
        self.blocked("额外", "private_header", "extra_secret", "unapproved_private_data")

    def test_content_must_match_even_with_valid_logs(self):
        note = table(self.source / "orders.csv")[0]["备注"]
        self.rewrite("orders", lambda rows: rows[0].update(note=note))
        self.blocked("orders.note", "首次重启")

    def test_exact_event_sequence_including_twelve_seconds(self):
        self.rewrite("faults", lambda rows: rows[2].update(elapsed_seconds="3600"))
        self.blocked("faults.elapsed_seconds")

    def test_vehicle_swap_with_balanced_counts(self):
        def switch(rows):
            a, b = rows[1], rows[3]
            a["vehicle_alias"], b["vehicle_alias"] = b["vehicle_alias"], a["vehicle_alias"]

        self.rewrite("orders", switch)
        self.blocked("orders.vehicle_alias")

    def test_monitor_real_action_keys_not_just_counts(self):
        actions = self.folder / "actions.jsonl"
        raw = actions.read_text()
        keep = [
            row for row in raw.splitlines() if not ('"field":"note"' in row and '"row":1,' in row)
        ]
        self.assertEqual(len(keep), 89)
        actions.write_text("\n".join(keep + [keep[-1]]) + "\n")
        self.blocked("orders.note")
        issues = str(workflow.reconcile(self.task)["issues"])
        self.assertIn("缺少", issues)
        self.assertIn("重复", issues)

    def test_single_action_span_cannot_be_relabelled(self):
        path = self.folder / "actions.jsonl"
        path.write_text(path.read_text().replace('"origin":"auto"', '"origin":"manual"', 1))
        self.blocked("orders.note")

    def test_matching_counts_are_type_strict(self):
        path = self.folder / "actions.jsonl"
        path.write_text(path.read_text().replace('"phone":1', '"phone":true', 1))
        self.blocked("orders.note")

    def test_new_scope_is_preview_only(self):
        before = self.scope.read_bytes()
        self.narrow(requested=False)
        next_record = read(self.scope)
        next_record["recipient"] = "secret-team"
        next_record["tables"]["orders"]["max_rows"] = 5
        alternative = self.source / "draft.json"
        alternative.write_bytes(as_json(next_record))
        self.scope.write_bytes(before)
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["reconcile", str(self.task), "--scope", str(alternative)]), 3)
        result = json.loads(out.getvalue())
        self.assertEqual(result["mode"], "proposal")
        self.assertEqual(result["utility"]["projection"], "passed")
        self.assertEqual(result["tables"]["orders"]["actual_rows"], 6)
        self.assertIn("orders.note", str(result["issues"]))
        self.assertIn("recipient", str(result["issues"]))
        self.assertIn("5 行", str(result["issues"]))
        self.assertNotIn("secret-team", out.getvalue())
        self.assertEqual(workflow.reconcile(self.task)["state"], "MATCH")
        self.assertEqual(self.scope.read_bytes(), before)
        self.assertEqual(workflow.verify(self.task)["reviews"], {})

    def test_generated_but_unplanned_file_never_becomes_a_candidate(self):
        original = workflow.service_records

        def damaged(folder, *args):
            original(folder, *args)
            (folder / "candidate" / "unexpected.txt").write_text("private")

        self.update(self.job, job_id="another")
        self.update(self.scope, job_id="another")
        with patch.object(workflow, "service_records", damaged), self.assertRaises(ValueError):
            self.build()
        self.assertFalse(list((self.work / "another").glob("*/candidate")))

    def test_forged_success_at_generation_does_not_override_content(self):
        original = workflow.transform

        def broken(*args, **kwargs):
            outputs, stats = original(*args, **kwargs)
            outputs["faults.csv"] = outputs["faults.csv"].replace(b"3612", b"3600")
            return outputs, stats

        self.update(self.job, job_id="broken")
        self.update(self.scope, job_id="broken")
        with (
            patch.object(workflow, "transform", broken),
            self.assertRaisesRegex(ValueError, "elapsed_seconds"),
        ):
            self.build()
        self.assertFalse(list((self.work / "broken").glob("*/candidate")))

    def test_alias_lookup_is_read_only_and_must_still_agree(self):
        with sqlite3.connect(self.task / "state.sqlite3") as db:
            db.execute("DELETE FROM aliases WHERE kind='vin'")
        self.blocked("vehicle_alias")
        with sqlite3.connect(self.task / "state.sqlite3") as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM aliases WHERE kind='vin'").fetchone()[0], 0
            )
