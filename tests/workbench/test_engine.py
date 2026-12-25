import json
import os
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path

from vdc import workflow
from vdc.files import as_json, csv_bytes, csv_rows
from vdc.service.demo import generate
from vdc.service.preflight import inspect_job


class EngineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.inputs = self.root / "input"
        self.work = self.root / "work"
        self.task = self.work / "demo-01"
        generate(self.inputs)
        self.job = self.inputs / "job.json"
        self.raw = json.loads(self.job.read_bytes())

    def internal(self, *, orders_only=False, omit=()):
        self.raw.pop("request", None)
        (self.inputs / "scope.json").unlink(missing_ok=True)
        self.raw["internal"] = {"orders_only": orders_only, "omit": list(omit)}
        self.job.write_bytes(as_json(self.raw))

    def test_internal_projection_and_order_only_no_synthesized_events(self):
        self.internal(orders_only=True, omit=["note", "model", "fault_alias"])
        (self.inputs / "faults.csv").write_bytes(
            csv_bytes(["order_id", "fault_code", "elapsed_seconds"], [])
        )
        report = inspect_job(self.job)
        self.assertEqual(report["state"], "READY")
        self.assertIn(
            "remove", [c["action"] for c in report["columns"]["orders"] if c["label"] == "note"]
        )
        result = workflow.run(self.job, self.work)
        self.assertEqual(result["counts"], {"orders": 6, "vehicles": 3, "faults": 0})
        self.assertTrue(result["review_only"])
        candidate = self.task / result["digest"] / "candidate"
        fields, rows = csv_rows((candidate / "orders.csv").read_bytes(), "orders")
        self.assertNotIn("note", fields)
        self.assertEqual(rows[0][1], rows[1][1])
        result_check = workflow.reconcile(self.task)
        self.assertEqual(result_check["state"], "NEEDS_REVIEW")
        self.assertEqual(result_check["issues"], ["未提供独立批准范围，仅限内审"])
        for role in workflow.ROLES:
            workflow.review(self.task, result["digest"], role, role, "approve")
        with self.assertRaises(ValueError):
            workflow.export(
                self.task, result["digest"], self.root / "export", recipient="synthetic-test"
            )

    def test_no_accidental_fallback_for_empty_or_mixed_inputs(self):
        self.internal(orders_only=True)
        with self.assertRaises(ValueError):
            workflow.run(self.job, self.work)
        (self.inputs / "faults.csv").write_bytes(b"order_id,fault_code,elapsed_seconds\n")
        self.internal()
        with self.assertRaises(ValueError):
            workflow.run(self.job, self.work)
        for invalid in (
            {"omit": ["version"], "orders_only": True},
            {"omit": [], "orders_only": 1},
            {"omit": ["model", "model"], "orders_only": True},
            None,
        ):
            self.job.write_bytes(as_json(self.raw | {"internal": invalid}))
            with self.assertRaises(ValueError):
                workflow.run(self.job, self.work)

    def test_internal_cannot_coexist_with_formal_approval(self):
        self.raw["internal"] = {"omit": [], "orders_only": False}
        for step in range(2):
            self.job.write_bytes(as_json(self.raw))
            with self.assertRaises(ValueError):
                workflow.run(self.job, self.work)
            self.raw.pop("request", None)

    def test_progress_has_no_raw_fields_and_does_not_change_result(self):
        events = []
        first = workflow.run(self.job, self.work)
        second = workflow.run(self.job, self.work, progress=lambda s, n: events.append((s, n)))
        self.assertEqual(first, second)
        self.assertEqual([s for s, n in events], ["prepare", "transform", "reconcile", "verify"])
        self.assertTrue(all(type(n) is int for _, n in events))

    @unittest.skipUnless(os.getenv("VDC_MODEL_DIR") and find_spec("av"), "Local models required")
    def test_media_frame_callbacks_and_reuse(self):
        from PIL import Image

        from tests.media.test_workflow import job

        model = Path(os.environ["VDC_MODEL_DIR"])
        Image.new("RGB", (240, 120), "white").save(self.inputs / "a.png")
        Image.new("RGB", (240, 120), "black").save(self.inputs / "b.png")
        j = job()
        j["inputs"].append({"asset_id": "B", "type": "image", "path": "b.png"})
        self.job.write_bytes(as_json(j))
        events = []

        def run():
            return workflow.run(
                self.job, self.work, models=model, progress=lambda s, n: events.append((s, n))
            )

        first = run()
        for phase in ("scan", "mask", "readback"):
            self.assertEqual([n for s, n in events if s == phase], [1, 2])
        events.clear()
        self.assertEqual(run(), first)
        self.assertIn(("scan", 2), events)

    def test_cancellation_never_publishes_partial_candidate(self):
        def interrupt(step, n):
            if step == "verify":
                raise InterruptedError()

        with self.assertRaises(InterruptedError):
            workflow.run(self.job, self.work, progress=interrupt)
        self.assertFalse(list(self.task.glob("*/candidate")))
        with self.assertRaises(ValueError):
            workflow.verify(self.task)
        self.assertEqual(workflow.run(self.job, self.work)["state"], "REVIEW")
