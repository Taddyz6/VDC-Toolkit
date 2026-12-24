"""Revocation, expiry, changes and local release rechecks."""

import io
import json
import sqlite3
from contextlib import redirect_stdout
from datetime import datetime
from unittest.mock import patch

from vdc import workflow
from vdc.cli import main
from vdc.files import as_json, sha

from .test_scope import ServiceCase, read


class ApprovalHistoryTests(ServiceCase):
    def setUp(self):
        super().setUp()
        self.build()
        self.approve()

    def test_observed_revocation_survives_restore(self):
        old = self.scope.read_bytes()
        self.update(self.scope, status="revoked")
        with self.assertRaisesRegex(ValueError, "撤销"):
            workflow.export(self.task, self.digest, self.dest)
        self.assertFalse(self.dest.exists())
        self.assertEqual(read(self.task / "review.json")["state"], "HOLD")
        self.scope.write_bytes(old)
        with self.assertRaisesRegex(ValueError, "范围"):
            workflow.verify(self.task)
        with self.assertRaises(ValueError):
            self.build()
        with sqlite3.connect(self.task / "state.sqlite3") as db:
            self.assertEqual(db.execute("SELECT count(*) FROM reviews").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM review_history").fetchone()[0], 2)
        self.update(self.scope, revision=2)
        self.assertEqual(self.build()["reviews"], {})
        self.approve()
        self.assertEqual(workflow.export(self.task, self.digest, self.dest)["state"], "EXPORTED")

    def test_expiry_at_release(self):
        end = datetime.fromisoformat(read(self.scope)["valid_until"])
        with (
            patch("vdc.service.scope.now_utc", return_value=end),
            self.assertRaisesRegex(ValueError, "过期"),
        ):
            workflow.export(self.task, self.digest, self.dest)
        self.assertFalse(self.dest.exists())
        self.assertEqual(workflow.reconcile(self.task)["state"], "NEEDS_REVIEW")

    def test_time_of_final_publication_matters(self):
        original = workflow.publish

        def expire(directory, files, **options):
            self.update(self.scope, status="revoked")
            original(directory, files, **options)

        with patch.object(workflow, "publish", expire), self.assertRaises(ValueError):
            workflow.export(self.task, self.digest, self.dest)
        self.assertFalse(self.dest.exists())
        with sqlite3.connect(self.task / "state.sqlite3") as db:
            self.assertEqual(db.execute("SELECT count(*) FROM deliveries").fetchone()[0], 0)

    def test_invalid_or_missing_real_record_cannot_resurrect_reviews(self):
        old = self.scope.read_bytes()
        self.scope.write_bytes(b'{"status": "approved","status":"revoked"}')
        with self.assertRaises(ValueError):
            workflow.verify(self.task)
        self.scope.write_bytes(old)
        with self.assertRaises(ValueError):
            workflow.export(self.task, self.digest, self.dest)

    def test_new_scope_in_same_task_must_be_newer_and_newly_reviewed(self):
        old = self.scope.read_bytes()
        self.update(self.scope, source_ref="SECOND")
        with self.assertRaisesRegex(ValueError, "版本"):
            self.build()
        self.update(self.scope, revision=2)
        second = self.build()
        self.assertEqual(second["state"], "REVIEW")
        self.assertEqual(second["reviews"], {})
        self.scope.write_bytes(old)
        with self.assertRaises(ValueError):
            self.build()

    def test_approval_id_is_bound_to_task(self):
        request = read(self.job)["request"]
        request["scope_id"] = "another"
        self.update(self.job, request=request)
        self.update(self.scope, scope_id="another", revision=2)
        with self.assertRaisesRegex(ValueError, "新任务"):
            self.build()

    def test_minimized_replacement_is_a_fresh_version(self):
        old = self.digest
        self.narrow()
        fresh = self.build()
        self.assertNotEqual(old, fresh["digest"])
        self.assertEqual(fresh["reviews"], {})
        with self.assertRaises(ValueError):
            workflow.export(self.task, fresh["digest"], self.dest)
        with self.assertRaises(ValueError):
            workflow.review(self.task, old, "business", "X", "approve")
        self.assertEqual(workflow.reconcile(self.task)["state"], "MATCH")

    def test_release_recheck_and_recipient(self):
        result = workflow.export(self.task, self.digest, self.dest)
        self.assertEqual(
            {p.name for p in self.dest.iterdir()},
            {"vehicles.csv", "orders.csv", "faults.csv", "manifest.json"},
        )
        raw = (self.dest / "manifest.json").read_text()
        for value in ("demo-scope", "synthetic-test", "DEMO-ONLY", "SYNTHETIC-ONLY", "reviewer"):
            self.assertNotIn(value, raw)
        self.assertIn(result["receipt"], raw)
        self.assertEqual(workflow.verify(self.task)["deliveries"][0]["receipt"], result["receipt"])
        with redirect_stdout(io.StringIO()) as out:
            code = main(
                [
                    "reconcile",
                    str(self.task),
                    "--release",
                    str(self.dest),
                    "--recipient",
                    "synthetic-test",
                ]
            )
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out.getvalue())["mode"], "release")
        self.assertEqual(json.loads(out.getvalue())["state"], "MATCH")
        for dest in ("secret-other", None):
            result = workflow.reconcile(self.task, release=self.dest, recipient=dest)
            self.assertEqual(result["state"], "NEEDS_REVIEW")
            self.assertNotIn("secret-other", str(result))
        self.update(self.scope, status="revoked")
        result = workflow.reconcile(self.task, release=self.dest, recipient="synthetic-test")
        self.assertEqual(result["state"], "NEEDS_REVIEW")
        self.assertIn("撤销", str(result["issues"]))

    def test_self_consistent_substitution_does_not_count_as_delivery(self):
        workflow.export(self.task, self.digest, self.dest)
        changed = self.dest / "faults.csv"
        changed.write_bytes(changed.read_bytes().replace(b"3612", b"3600"))
        record = read(self.dest / "manifest.json")
        record["files"]["faults.csv"] = sha(changed.read_bytes())
        (self.dest / "manifest.json").write_bytes(as_json(record))
        result = workflow.reconcile(self.task, release=self.dest, recipient="synthetic-test")
        self.assertIn("faults.elapsed_seconds", str(result["issues"]))
        self.assertIn("导出记录", str(result["issues"]))
        self.assertEqual(result["state"], "NEEDS_REVIEW")

    def test_old_receipt_cannot_be_reactivated_by_rereviewing_same_bytes(self):
        workflow.export(self.task, self.digest, self.dest)
        old = self.digest
        raw = self.job.read_bytes()
        self.update(self.job, corrections=[])
        self.build()
        self.job.write_bytes(raw)
        self.build()
        self.assertEqual(old, self.digest)
        self.approve()
        result = workflow.reconcile(self.task, release=self.dest, recipient="synthetic-test")
        self.assertEqual(result["state"], "NEEDS_REVIEW")
        self.assertEqual(workflow.verify(self.task)["deliveries"], [])

    def test_scoped_task_cannot_be_downgraded(self):
        job = read(self.job)
        del job["request"]
        self.job.write_bytes(as_json(job))
        self.scope.unlink()
        with self.assertRaisesRegex(ValueError, "范围"):
            self.build()

    def test_wrong_recipient_on_export_prevents_publication(self):
        with (
            patch.object(workflow, "publish") as publish,
            self.assertRaisesRegex(ValueError, "接收方"),
        ):
            workflow.export(self.task, self.digest, self.dest, recipient="wrong")
        publish.assert_not_called()
        self.assertFalse(self.dest.exists())

    def test_restoring_an_observed_damaged_copy_does_not_restore_approval(self):
        target = self.candidate / "orders.csv"
        original = target.read_bytes()
        workflow.export(self.task, self.digest, self.dest)
        target.write_bytes(original + b"\r\n")
        with self.assertRaises(ValueError):
            workflow.verify(self.task)
        target.write_bytes(original)
        fresh = workflow.verify(self.task)
        self.assertEqual(fresh["state"], "REVIEW")
        self.assertEqual(fresh["reviews"], {})
        self.assertEqual(fresh["deliveries"], [])
        self.approve()
        self.assertEqual(workflow.verify(self.task)["state"], "REVIEWED")

    def test_explicit_diagnostic_surfaces_broken_evidence_and_retires_signoff(self):
        path = self.folder / "actions.jsonl"
        original = path.read_bytes()
        path.write_bytes(b"")
        status = workflow.reconcile(self.task)
        self.assertEqual(status["state"], "NEEDS_REVIEW")
        self.assertNotEqual(status["review_state"], "REVIEWED")
        path.write_bytes(original)
        self.assertEqual(workflow.verify(self.task)["reviews"], {})

    def test_bad_proposal_is_not_a_change_to_the_current_revision(self):
        proposal = self.root / "draft.json"
        proposal.write_bytes(as_json(read(self.scope) | {"recipient": "another"}))
        result = workflow.reconcile(self.task, scope=proposal)
        self.assertEqual(result["state"], "NEEDS_REVIEW")
        self.assertEqual(workflow.verify(self.task)["state"], "REVIEWED")
        proposal.write_text("{")
        with self.assertRaises(ValueError):
            workflow.reconcile(self.task, scope=proposal)
        self.assertEqual(workflow.verify(self.task)["state"], "REVIEWED")

    def test_unreadable_source_or_absent_candidate_observed_by_reconcile(self):
        original = self.job.read_bytes()
        self.job.write_text("{")
        with self.assertRaises(ValueError):
            workflow.reconcile(self.task)
        self.job.write_bytes(original)
        self.assertEqual(workflow.verify(self.task)["reviews"], {})
        self.approve()
        moved = self.candidate.rename(self.root / "temporarily-absent")
        with self.assertRaises(ValueError):
            workflow.reconcile(self.task)
        moved.rename(self.candidate)
        self.assertEqual(workflow.verify(self.task)["reviews"], {})

    def test_rejection_cannot_be_cleared_by_altering_and_restoring_files(self):
        self.narrow()
        self.build()
        workflow.review(self.task, self.digest, "business", "B", "reject")
        path = self.folder / "report.md"
        original = path.read_bytes()
        path.write_text("changed")
        with self.assertRaises(ValueError):
            workflow.verify(self.task)
        path.write_bytes(original)
        self.assertEqual(workflow.verify(self.task)["state"], "REJECTED")

    def test_repaired_or_revisited_rejected_version_stays_rejected(self):
        self.narrow()
        self.build()
        rejected = self.digest
        workflow.review(self.task, rejected, "compliance", "C", "reject")
        (self.folder / "report.md").write_text("damaged")
        self.assertEqual(self.build()["state"], "REJECTED")

        job = self.job.read_bytes()
        self.update(self.job, corrections=[])
        self.assertEqual(self.build()["state"], "REVIEW")
        self.job.write_bytes(job)
        self.assertEqual(self.build()["state"], "REJECTED")
        status = workflow.verify(self.task)
        self.assertEqual(status["digest"], rejected)
        self.assertEqual(status["reviews"], {"compliance": "reject"})
        self.assertEqual(len(status["review_log"]), 1)
        with self.assertRaises(ValueError):
            self.approve()
