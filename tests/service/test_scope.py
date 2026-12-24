"""Independent field approvals and per-task projection of synthetic service data."""

import csv
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta
from itertools import product
from pathlib import Path
from unittest.mock import patch

from vdc import workflow
from vdc.cli import main
from vdc.files import as_json, csv_bytes
from vdc.service.demo import generate
from vdc.service.preflight import inspect_job


def read(path):
    return json.loads(path.read_bytes())


def table(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


class ServiceCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "input"
        self.work = self.root / "work"
        self.job = self.source / "job.json"
        self.scope = self.source / "scope.json"
        self.task = self.work / "demo-01"
        self.dest = self.root / "release"
        generate(self.source)

    def update(self, path, **updates):
        path.write_bytes(as_json(read(path) | updates))

    def build(self):
        result = workflow.run(self.job, self.work)
        self.digest = result["digest"]
        self.folder = self.task / self.digest
        self.candidate = self.folder / "candidate"
        return result

    def approve(self):
        for role, by in [("business", "B"), ("compliance", "C")]:
            workflow.review(self.task, self.digest, role, by, "approve")

    def narrow(self, *, requested=True):
        scope = read(self.scope)
        orders = scope["tables"]["orders"]
        del orders["fields"]["note"]
        orders["source_actions"]["note"] = "remove"
        self.update(self.scope, revision=scope["revision"] + 1, tables=scope["tables"])
        if requested:
            request = read(self.job)["request"]
            request["outputs"]["orders"].remove("note")
            self.update(self.job, request=request)


class FieldScopeTests(ServiceCase):
    def test_scope_is_independent_and_inspect_does_not_write(self):
        self.narrow(requested=False)
        result = inspect_job(self.job)
        self.assertEqual(result["state"], "NEEDS_REVIEW")
        self.assertIn("orders.note", str(result["issues"]))
        self.assertFalse(self.work.exists())
        with self.assertRaisesRegex(ValueError, "范围"):
            self.build()
        self.assertFalse(self.work.exists())

    def test_activity_and_approval_checks_are_separate(self):
        start = self.scope.read_bytes()
        for changes, expected in (
            ({"status": "pending"}, "pending"),
            ({"status": "rejected"}, "rejected"),
            ({"status": "revoked"}, "revoked"),
            ({"verified": False}, "unverified"),
            ({"activity_version": "v-next"}, "activity_version"),
            ({"scope_id": "unknown"}, "scope_id"),
            ({"job_id": "different"}, "job_id"),
            ({"recipient": "other-private-team"}, "recipient"),
            ({"purpose": "unrelated"}, "purpose"),
            ({"authorization_ref": "OTHER"}, "authorization_ref"),
        ):
            with self.subTest(changes=changes):
                self.scope.write_bytes(start)
                self.update(self.scope, **changes)
                result = inspect_job(self.job)
                self.assertIn(expected, str(result["scope"]))
                self.assertNotIn("other-private-team", str(result))
                with self.assertRaises(ValueError):
                    self.build()
                self.assertFalse(self.work.exists())

    def test_period_is_start_inclusive_end_exclusive(self):
        start = datetime(2031, 3, 1, tzinfo=UTC)
        self.update(
            self.scope, valid_from="2031-03-01T00:00:00Z", valid_until="2031-03-02T00:00:00Z"
        )
        with patch("vdc.service.scope.now_utc") as clock:
            for delta, expected in (
                (-1, "not_yet_valid"),
                (0, "active"),
                (86399, "active"),
                (86400, "expired"),
            ):
                clock.return_value = start + timedelta(seconds=delta)
                self.assertEqual(inspect_job(self.job)["scope"]["status"], expected)

    def test_invalid_limits_and_unsafe_authorizations(self):
        original = self.scope.read_bytes()
        for edits in (
            {"max_rows": True},
            {"max_rows": 5},
            {"max_rows": 0},
            {"fields": {"phone": "contact"}},
            {"fields": {"note": ""}},
            {"source_actions": {"phone": "retain"}},
            {"source_actions": {"new": "map"}},
        ):
            with self.subTest(edits=edits):
                self.scope.write_bytes(original)
                tables = read(self.scope)["tables"]
                tables["orders"].update(edits)
                self.update(self.scope, tables=tables)
                with self.assertRaises(ValueError):
                    self.build()
                self.assertFalse(self.work.exists())

    def test_dates_must_be_valid_utc_seconds(self):
        for invalid in (
            "2031-02-29T00:00:00Z",
            "2031-03-01T00:00:00+08:00",
            "2031-03-01T00:00:00.00Z",
            "2031-03-01",
            True,
        ):
            with self.subTest(invalid=invalid):
                self.update(self.scope, valid_until=invalid)
                with self.assertRaisesRegex(ValueError, "UTC"):
                    self.build()
                self.assertFalse(self.work.exists())

    def test_all_eight_optional_field_combinations(self):
        optional = (
            ("vehicles", "model", "model"),
            ("orders", "note", "note"),
            ("faults", "fault_alias", "fault_id"),
        )
        original_job = self.job.read_bytes()
        original_scope = self.scope.read_bytes()
        for revision, keep in enumerate(product((False, True), repeat=3), 1):
            with self.subTest(keep=keep):
                request = json.loads(original_job)["request"]
                tables = json.loads(original_scope)["tables"]
                for include, (name, target, source) in zip(keep, optional, strict=True):
                    if not include:
                        request["outputs"][name].remove(target)
                        del tables[name]["fields"][target]
                        tables[name]["source_actions"][source] = "remove"
                self.update(self.job, request=request)
                self.update(self.scope, revision=revision, tables=tables)
                self.assertEqual(self.build()["state"], "REVIEW")
                check = workflow.reconcile(self.task)
                self.assertEqual(check["state"], "MATCH")
                self.assertEqual(check["cells"], 90)
                for name, fields in request["outputs"].items():
                    self.assertEqual(list(table(self.candidate / f"{name}.csv")[0]), fields)
                self.assertEqual(
                    [r["elapsed_seconds"] for r in table(self.candidate / "faults.csv")],
                    ["0", "3600", "3612"] * 3,
                )

    def test_request_cannot_enable_raw_or_disable_essential_columns(self):
        original = self.job.read_bytes()
        for field in ("phone", "note", "version", "vin"):
            self.job.write_bytes(original)
            request = read(self.job)["request"]
            orders = request["outputs"]["orders"]
            if field == "version":
                orders.remove(field)
            else:
                orders.append(field)
            self.update(self.job, request=request)
            with self.assertRaises(ValueError):
                self.build()
        self.assertFalse(self.work.exists())

    def test_request_requires_independent_document(self):
        self.scope.unlink()
        self.assertEqual(inspect_job(self.job)["scope"]["status"], "missing")
        with self.assertRaisesRegex(ValueError, "范围"):
            self.build()
        self.assertFalse(self.work.exists())

    def test_minimal_cli_has_no_note_or_event_alias(self):
        path = self.root / "minimal"
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["demo", str(path), "--minimal"]), 0)
        status = json.loads(out.getvalue())
        self.assertEqual(status["state"], "REVIEW")
        folder = path / "work" / "demo-01" / status["digest"]
        for name, expected in (
            ("vehicles", ["vehicle_alias"]),
            ("orders", ["order_alias", "vehicle_alias", "version"]),
            ("faults", ["order_alias", "vehicle_alias", "fault_code", "elapsed_seconds"]),
        ):
            values = table(folder / "candidate" / f"{name}.csv")
            self.assertEqual(list(values[0]), expected)
        actions = [json.loads(s) for s in (folder / "actions.jsonl").read_text().splitlines()]
        self.assertEqual(len(actions), 90)
        for item in actions:
            if item["field"] in ("note", "fault_id", "model"):
                self.assertEqual((item["action"], item["spans"]), ("remove", []))
        with sqlite3.connect(folder.parent / "state.sqlite3") as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM aliases WHERE kind='fault_id'").fetchone()[0], 0
            )

    def test_unrequested_notes_are_removed_before_text_processing(self):
        self.narrow()
        path = self.source / "orders.csv"
        data = table(path)
        data[0]["备注"] = "车主李同学反馈重启"
        path.write_bytes(csv_bytes(list(data[0]), data))
        pre = inspect_job(self.job, notes=True)
        self.assertEqual(pre["state"], "READY")
        self.assertNotIn("notes", pre)
        self.assertEqual(pre["columns"]["orders"][-1]["action"], "remove")
        self.build()
        self.assertNotIn("note", table(self.candidate / "orders.csv")[0])
        self.assertEqual(read(self.folder / "manifest.json")["stats"]["replacements"], {})
        self.assertNotIn("李同学", (self.folder / "report.md").read_text())
        self.update(self.job, corrections=[{"row": 1}])
        with self.assertRaises(ValueError):
            self.build()

    def test_legacy_inputs_are_internal_only(self):
        self.scope.unlink()
        job = read(self.job)
        del job["request"]
        self.job.write_bytes(as_json(job))
        status = self.build()
        self.assertTrue(status["review_only"])
        self.approve()
        with self.assertRaisesRegex(ValueError, "范围"):
            workflow.export(self.task, self.digest, self.dest)
        self.assertFalse(self.dest.exists())
