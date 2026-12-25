import io
import os
import shutil
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
from pathlib import Path
from threading import Event
from unittest.mock import patch

from vdc.files import parse_json
from vdc.workbench.access import Roster
from vdc.workbench.board import Board, Conflict
from vdc.workbench.intake import Upload
from vdc.workbench.samples import example

from .test_intake import sheet


def service(**opts):
    return {"kind": "service", "authorized": True, "business": "biz", "compliance": "legal", **opts}


class BoardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.open()

    def open(self):
        roster = Roster(
            {"applicant": ["owner01", "other"], "business": ["biz"], "compliance": ["legal"]}
        )
        self.board = Board(
            self.root, roster=roster, models=Path(os.getenv("VDC_MODEL_DIR", ".tools/models"))
        )
        self.addCleanup(self.board.close)

    def new(self, config=None, files=None, **opts):
        self.key = self.board.submit(config or service(), files or sheet(), user="owner01", **opts)[
            "id"
        ]
        return self.wait()

    def wait(self):
        self.board.wait(self.key, timeout=45)
        self.item = self.board.detail(self.key, "owner01")
        return self.item

    def action(self, action, actor=None, **extra):
        base = {k: self.item[k] for k in ("seq", "revision")}
        if actor is None and action in {"scope", "review", "preview"}:
            actor = self.item.get("handler")
        data = self.board.action(self.key, action, {**base, **extra}, user=actor or "owner01")
        if action != "preview":
            self.item = data
        return data

    def run_job(self):
        self.action("scope", decision="approve", confirmed=True)
        return self.wait()

    def preview(self, **kwargs):
        return self.action("preview", table="orders", start=0, **kwargs)

    def approve(self, role):
        return self.action("review", role, decision="approve", checks=self.item["checks"])

    def test_scope_first_distinct_reviewers_actual_preview_archive_restart(self):
        plan = self.new()
        self.assertEqual(plan["state"], "SCOPE")
        self.assertIsNone(plan["revision"])
        with self.assertRaises(ValueError):
            self.action("scope", "owner01", decision="approve", confirmed=True)
        with self.assertRaises(ValueError):
            self.preview()
        result = self.run_job()
        self.assertEqual(result["state"], "BUSINESS")
        self.assertTrue(result["summary"]["review_only"])
        self.assertTrue(result["evidence"]["matched"])
        self.assertNotIn("ZZZ", str(result))
        self.assertNotIn("1990000", str(self.board.tasks("owner01")))
        with self.assertRaises(ValueError):
            self.approve("biz")
        rows = self.preview()
        self.assertNotIn("1990000", str(rows))
        self.assertNotIn("source", rows)
        self.assertEqual(rows["rows"][0][1], rows["rows"][1][1])
        with self.assertRaises(ValueError):
            self.preview(original=True)
        self.assertEqual(self.approve("biz")["state"], "COMPLIANCE")
        self.assertIn("19900000001", str(self.preview(original=True)["source"]))
        with self.assertRaises(ValueError):
            self.approve("biz")
        self.assertEqual(self.approve("legal")["state"], "REVIEWED")
        self.assertIn("original", [e["event"] for e in self.item["events"]])
        self.assertEqual(self.action("archive")["state"], "ARCHIVED")
        self.board.close()
        self.open()
        self.assertEqual(self.board.detail(self.key, "owner01")["state"], "ARCHIVED")
        with self.assertRaises(ValueError):
            self.preview(original=True)
        with self.assertRaises(ValueError):
            self.action("export")

    def test_reject_and_resubmit_link_preserves_old_record(self):
        original = self.new()
        self.action("scope", decision="reject", reason="scope")
        self.assertEqual(self.item["state"], "RETURNED")
        self.assertEqual(self.new(parent=original["id"])["parent"], original["id"])
        self.assertEqual(self.board.detail(original["id"], "owner01")["state"], "RETURNED")
        self.run_job()
        self.action("review", "biz", decision="reject", reason="residual")
        self.assertEqual(self.item["state"], "RETURNED")
        self.assertEqual(self.item["summary"]["state"], "REJECTED")

    def test_restrict_returned_request_keeps_source_aliases_and_old_decisions(self):
        plan = self.new()
        self.run_job()
        first = self.preview()
        self.approve("biz")
        self.action("review", "legal", decision="reject", reason="scope")
        with self.assertRaises(ValueError):
            self.action("narrow", "other", omit=["note"])
        for fields in (["version"], [], ["note", "note"], ["unknown"]):
            with self.assertRaises(ValueError):
                self.action("narrow", "owner01", omit=fields)
        self.action("narrow", "owner01", omit=["note"])
        change = self.wait()
        self.assertEqual(change["id"], plan["id"])
        self.assertIn("note", change["prior"]["outputs"]["orders"])
        self.assertNotIn("note", change["plan"]["outputs"]["orders"])
        self.assertEqual(change["state"], "SCOPE")
        with self.assertRaises(ValueError):
            self.action("narrow", "owner01", omit=["note"])
        result = self.run_job()
        self.assertEqual(result["state"], "BUSINESS")
        self.assertEqual(result["summary"]["reviews"]["business"], "pending")
        self.assertEqual(result["evidence"]["tables"]["orders"]["observed"]["note"], {"remove": 3})
        self.assertEqual(first["rows"][0][:3], self.preview()["rows"][0])
        self.assertIn("narrow", [e["event"] for e in result["events"]])

    def test_narrow_before_any_candidate_and_per_role_read_coverage(self):
        self.new()
        self.action("scope", decision="reject", reason="scope")
        self.action("narrow", "owner01", omit=["model"])
        self.wait()
        self.run_job()
        self.assertEqual(self.item["opened"], [])
        self.preview()
        self.action("preview", table="vehicles", start=0)
        self.assertEqual(self.board.detail(self.key, "biz")["opened"], ["orders", "vehicles"])
        self.approve("biz")
        self.assertEqual(self.item["opened"], [])
        self.preview()
        self.approve("legal")
        with self.assertRaises(ValueError):
            self.action("narrow", "owner01", omit=["note"])

    def test_stale_decision_and_content_changes_never_approve(self):
        first = self.new()
        raw = {
            "decision": "approve",
            "seq": first["seq"],
            "revision": None,
            "confirmed": True,
        }
        with ThreadPoolExecutor(2) as pool:
            results = [
                pool.submit(self.board.action, self.key, "scope", raw, user="biz") for _ in range(2)
            ]
        self.assertEqual(sum(isinstance(t.exception(), Conflict) for t in results), 1)
        self.wait()
        self.preview()
        self.approve("biz")
        task = self.board.engine(self.key)
        target = task / self.item["revision"] / "candidate" / "orders.csv"
        target.write_bytes(b"tampered")
        damaged = self.board.detail(self.key, "owner01")
        self.assertEqual(damaged["state"], "INVALID")
        self.assertNotIn("summary", damaged)
        with self.assertRaises(ValueError):
            self.preview()

    def test_changed_input_in_scope_cannot_run(self):
        self.new()
        (self.board.source(self.key) / "orders.csv").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.action("scope", decision="approve", confirmed=True)
        self.assertFalse(self.board.engine(self.key).exists())

    def test_receipt_rules_and_scope_record_bound_to_the_confirmed_version(self):
        from vdc.files import sha
        from vdc.workbench.samples import EXAMPLE

        plan = self.new()
        self.assertEqual(plan["plan"]["receipt"][0]["sha256"], sha(EXAMPLE))
        self.assertEqual(plan["plan"]["receipt"][0]["rows"], 3)
        self.assertNotIn("uploads.csv", str(plan))
        result = self.run_job()
        confirmation = next(e for e in result["events"] if e["event"] == "confirmed")
        self.assertEqual(confirmation["outputs"], result["plan"]["outputs"])
        self.assertEqual(confirmation["seal"], result["seal"])
        self.board.cards[self.key].meta["plan"]["receipt"][0]["rows"] = 0
        self.assertEqual(self.board.detail(self.key, "owner01")["state"], "INVALID")

    def test_changed_rule_package_blocks_execution_before_start(self):
        self.new(service(rules=True))
        with (
            patch("vdc.workbench.worker.rule_hash", return_value="0" * 64),
            self.assertRaises(ValueError),
        ):
            self.action("scope", decision="approve", confirmed=True)
        self.assertEqual(self.board.detail(self.key, "owner01")["state"], "INVALID")
        self.assertFalse(self.board.engine(self.key).exists())

    def test_single_writer_and_interrupted_card_recovery_are_conservative(self):
        from vdc.files import as_json

        with self.assertRaises(ValueError):
            Board(self.root)
        self.new()
        self.board.close()
        path = self.root / self.key / "card.json"
        state = parse_json(path.read_bytes())
        path.write_bytes(as_json({**state, "state": "RUNNING", "committing": True}))
        self.open()
        self.item = self.board.detail(self.key, "owner01")
        self.assertEqual(self.item["state"], "INTERRUPTED")
        self.action("retry")
        self.assertEqual(self.wait()["state"], "SCOPE")
        self.assertFalse(self.item["committing"])

    def test_cancel_queued_task_does_not_wait_for_unrelated_cpu_work(self):
        from vdc.workbench import board

        real = board.preflight
        entered, release = Event(), Event()

        def pause(path, progress):
            entered.set()
            release.wait(8)
            return real(path, progress)

        with patch.object(board, "preflight", pause):
            first = self.board.submit(service(), sheet(), user="owner01")
            try:
                self.assertTrue(entered.wait(5))
                self.item = self.board.submit(service(), sheet(), user="owner01")
                self.key = self.item["id"]
                self.assertEqual(self.action("cancel")["state"], "CANCELLED")
                self.assertFalse(self.board.engine(self.key).exists())
            finally:
                release.set()
                self.board.wait(first["id"], 10)

    def test_correct_note_binds_source_and_retires_old_review(self):
        self.new()
        self.run_job()
        self.preview()
        self.approve("biz")
        note = self.preview(original=True)["source"][2]
        self.assertIn("冷启动", note["note"])
        self.action("review", "legal", decision="reject", reason="residual")
        version = self.item["revision"]
        self.action("correct", "owner01", row=3, start=0, end=3, label="address")
        self.assertEqual(self.wait()["state"], "SCOPE")
        self.run_job()
        self.assertEqual(self.item["state"], "BUSINESS")
        self.assertNotEqual(self.item["revision"], version)
        self.assertNotIn("冷启动", str(self.preview()))

    def test_cancel_pending_then_retry_and_safe_removal(self):
        from vdc.workbench import board

        real = board.preflight
        entered, release = Event(), Event()

        def pause(path, progress):
            entered.set()
            release.wait(5)
            return real(path, progress)

        with patch.object(board, "preflight", pause):
            self.item = self.board.submit(service(), sheet(), user="owner01")
            self.key = self.item["id"]
            self.assertTrue(entered.wait(5))
            self.item = self.board.detail(self.key, "owner01")
            self.action("cancel")
            release.set()
            self.assertEqual(self.wait()["state"], "CANCELLED")
        self.action("retry")
        self.assertEqual(self.wait()["state"], "SCOPE")
        self.action("scope", decision="reject", reason="scope")
        with self.assertRaises(ValueError):
            self.action("purge", confirm="other")
        self.action("purge", confirm=self.key)
        self.assertEqual(self.board.tasks("owner01"), [])
        self.assertFalse(self.board.source(self.key).exists())

    @unittest.skipUnless(shutil.which("opa"), "OPA optional")
    def test_rule_hold_and_new_revision_no_measured_or_unknown_facts(self):
        self.new(service(rules=True))
        detail = self.run_job()
        self.assertEqual(detail["state"], "HOLD")
        self.assertIn("linked_person", [i["field"] for i in detail["questions"]])
        with self.assertRaises(ValueError):
            self.approve("biz")
        for facts in ({"linked_person": 1}, {"face_short_px": 0}, {"unverified": True}):
            with self.assertRaises(ValueError):
                self.action("supplement", facts=facts)
        self.action("supplement", facts={"linked_person": False})
        self.wait()
        result = self.run_job()
        self.assertNotEqual(result["revision"], detail["revision"])
        self.assertEqual(result["state"], "BUSINESS")

    @unittest.skipUnless(os.getenv("VDC_FIXTURES") and find_spec("av"), "Local fixtures required")
    def test_real_media_and_correction_both_modalities(self):
        for kind in ("image", "video"):
            ext, blob = example(kind, Path(os.environ["VDC_FIXTURES"]))
            files = [Upload("media", "original." + ext, io.BytesIO(blob))]
            self.new(service(kind=kind, scene="product_test"), files)
            self.run_job()
            self.assertEqual(self.item["state"], "BUSINESS")
            version = self.item["revision"]
            counts = self.item["summary"]["counts"]
            self.assertGreater(counts["face"], 0)
            self.assertGreater(counts["plate"], 0)
            pred = self.action("preview", asset="A001", start=0)["frames"][0]
            self.assertNotIn("source", pred)
            self.assertTrue(pred["candidate"])
            self.action("review", "biz", decision="reject", reason="residual")
            edit = {"kind": "other", "box": [4, 4, 20, 20], "first_frame": 0, "last_frame": 0}
            with self.assertRaises(ValueError):
                self.action("correct", asset="A001", edits=[{**edit, "last_frame": 90}])
            self.action("correct", asset="A001", edits=[edit])
            self.wait()
            self.run_job()
            self.assertNotEqual(self.item["revision"], version)
            self.assertGreater(self.item["summary"]["counts"]["manual"], 0)
            self.assertEqual(self.item["generation"], 2)
            job = self.board.source(self.key) / "job-2.json"
            self.assertEqual(len(parse_json(job.read_bytes())["corrections"]), 1)
