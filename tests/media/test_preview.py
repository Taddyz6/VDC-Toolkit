"""Offline, digest-bound human corrections. No real media or model downloads."""

import base64
import hashlib
import io
import json
import re
import stat
import unittest
from contextlib import redirect_stdout
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from vdc import workflow
from vdc.cli import main
from vdc.files import as_json, read_job

from .test_workflow import job

MEDIA = all(find_spec(dep) for dep in ("av", "numpy", "cv2", "PIL"))


@unittest.skipUnless(MEDIA, "preview requires media extra")
class OfflineReviewTests(unittest.TestCase):
    def setUp(self):
        from PIL import Image

        from vdc.review import preview, revise

        self.preview, self.revise = preview, revise
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.manifest = self.root / "job.json"
        self.source = self.root / "a.png"
        self.work = self.root / "work"
        self.task = self.work / "J01"
        self.private = "PRIVATE_FIELD_NOT_FOR_PREVIEW"
        self.manifest.write_bytes(as_json(job() | {"authorization_ref": self.private}))
        Image.new("RGB", (100, 80), "white").save(self.source)
        self.detector = Mock(
            settings={"opencv": "mock", "face_score": 0.65, "plate_score": 0.5, "detail": False}
        )
        self.detector.detect.return_value = []
        ctx = patch("vdc.media.pipeline.detector", return_value=self.detector)
        ctx.start()
        self.addCleanup(ctx.stop)
        self.state = workflow.run(self.manifest, self.work)
        self.target = self.root / "next.json"
        self.changes = self.root / "changes.json"
        self.edit = {"first_frame": 0, "last_frame": 0, "kind": "text", "box": [10, 12, 20, 40]}

    def page(self, **kwargs):
        result = self.preview(self.task, **kwargs)
        page = Path(result["page"])
        self.assertEqual(page.stat().st_mode & 0o077, 0)
        self.assertEqual(page.parent, self.task / "previews")
        html = page.read_text(encoding="utf-8")
        self.assertNotIn(self.private, html)
        self.assertNotIn("a.png", html)
        self.assertNotIn(str(self.root), html)
        self.assertNotIn("https://", html)
        self.assertIn("default-src 'none'", html)
        self.assertEqual(html.count('class="vdc-sky"'), 1)
        self.assertEqual(html.count('class="vdc-brand"'), 1)
        self.assertNotIn("__VDC_", html)
        self.assertNotIn('<link rel="stylesheet"', html)
        script = re.search(r"<script>(.*?)</script>", html, re.DOTALL).group(1)
        digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
        self.assertIn(f"script-src 'sha256-{digest}'", html)
        self.assertNotIn("unsafe-eval", html)
        match = re.search(r'<template id="payload">(.*?)</template>', html, re.DOTALL)
        return json.loads(match.group(1))

    def test_unconfirmed_plate_is_a_review_overlay_not_a_mask(self):
        from vdc.media.detect import Detections

        self.detector.settings.update(detail=True, plate_edge={"version": 1})
        hits = Detections()
        box = [9, 12, 100, 51]
        hits.edge_windows = 1
        hits.plate_edges = [
            {"kind": "plate", "pass": "detail", "box": box, "score": 0.51, "origin": "model"}
        ]
        self.detector.detect.return_value = hits
        workflow.run(self.manifest, self.work, detail=True)
        frame = self.page()["frames"][0]
        self.assertIn("plate_edge_review", frame["reasons"])
        self.assertEqual(frame["plateEdges"], [box])
        self.assertFalse(frame["remaining"])
        self.assertFalse(frame["masks"])

    def test_face_edge_support_visible_in_report_and_preview_without_new_plate(self):
        self.detector.settings.update(detail=True, face_focus={"version": 2})
        self.detector.detect.side_effect = [
            [
                {
                    "kind": "face",
                    "pass": "detail",
                    "box": [18, 20, 33, 40],
                    "score": 0.79,
                    "origin": "model",
                }
            ],
            [],
        ]
        state = workflow.run(self.manifest, self.work, detail=True)
        self.assertEqual(state["counts"]["plate_extensions"], 0)
        self.assertEqual(state["counts"]["face_extensions"], 1)
        frame = self.page()["frames"][0]
        (mask,) = frame["masks"]
        self.assertEqual(mask["face_margin"], "narrow")
        self.assertEqual(mask["base_mask"], [14, 16, 37, 44])
        self.assertEqual(mask["box"], [13, 16, 38, 44])
        report = (self.task / state["digest"] / "report.md").read_text()
        self.assertIn("1 个人脸框因偏窄", report)
        self.assertEqual(workflow.verify(self.task)["digest"], state["digest"])

    def test_only_candidate_by_default_original_is_explicit_and_separate(self):
        data = self.page()
        self.assertEqual(data["revision"]["digest"], self.state["digest"])
        self.assertEqual(data["frames"][0]["reasons"], ["no_mask"])
        self.assertTrue(data["frames"][0]["candidate"])
        self.assertNotIn("source", data["frames"][0])
        self.assertFalse(data["frames"][0]["drops"])
        with_source = self.page(include_original=True)
        self.assertTrue(with_source["frames"][0]["source"])
        self.assertEqual(len(list((self.task / "previews").glob("*.html"))), 2)
        self.assertEqual(self.page(), data)
        self.assertEqual(workflow.verify(self.task)["digest"], self.state["digest"])
        for params in (
            {"start": 1},
            {"frames": 301},
            {"frames": 0},
            {"start": -1},
            {"asset_id": "Z"},
        ):
            with self.subTest(params=params), self.assertRaises(ValueError):
                self.preview(self.task, **params)

    def test_cli_round_trip_no_overwrite_or_implicit_approval_and_reject_stale(self):
        from PIL import Image

        original = self.manifest.read_bytes()
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(["preview", str(self.task), "--asset-id", "A"]), 0)
        self.assertTrue(Path(json.loads(output.getvalue())["page"]).is_file())
        rev = self.page()["revision"]
        self.changes.write_bytes(as_json(rev | {"corrections": [self.edit]}))
        for path in (self.manifest, self.root / "bad.csv", self.work / "new.json"):
            with self.assertRaises(ValueError):
                self.revise(self.task, [self.changes], path)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(
                main(["revise", str(self.task), str(self.changes), "--to", str(self.target)]), 0
            )
        self.assertEqual(self.manifest.read_bytes(), original)
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o600)
        self.assertEqual(
            read_job(self.target)[0]["corrections"],
            [self.edit | {"asset_id": "A", "source_sha256": rev["source_sha256"]}],
        )
        self.assertEqual(workflow.verify(self.task)["digest"], self.state["digest"])
        revised = workflow.run(self.target, self.work)
        self.assertEqual(self.detector.detect.call_count, 3)
        self.assertNotEqual(revised["digest"], self.state["digest"])
        self.assertEqual(revised["counts"]["manual"], 1)
        self.assertEqual(revised["reviews"], {})
        with Image.open(self.task / revised["digest"] / "candidate" / "A.png") as image:
            self.assertEqual(image.getpixel((15, 20)), (0, 0, 0))
        with self.assertRaises(ValueError):
            self.revise(self.task, [self.changes], self.root / "again.json")

    def test_untrusted_edits_are_all_or_nothing(self):
        base = self.page()["revision"] | {"corrections": [self.edit]}
        for change in (
            {"source_sha256": "b" * 64},
            {"digest": "b" * 64},
            {"asset_id": "B"},
            {"job_id": "other"},
            {"approval": True},
            {"format": "unknown"},
            {"corrections": []},
            {"corrections": {}},
            {"corrections": [self.edit, {}]},
            {"corrections": [self.edit | {"last_frame": 1}]},
            {"corrections": [self.edit | {"box": [1, 0, 101, 80]}]},
            {"corrections": [self.edit | {"kind": "erase"}]},
            {"corrections": [self.edit | {"asset_id": "A"}]},
            {"corrections": [self.edit | {"first_frame": False}]},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.changes.write_bytes(as_json(base | change))
                self.revise(self.task, [self.changes], self.target)
            self.assertFalse(self.target.exists())

    def test_reject_links_and_tampering(self):
        (self.task / "previews").symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.preview(self.task)
        self.assertFalse(list(self.root.glob("*.html")))
        (self.task / self.state["digest"] / "candidate" / "A.png").write_bytes(b"damaged")
        with self.assertRaises(ValueError):
            self.preview(self.task, include_original=True)

    def test_clip_page_uses_absolute_frame_numbers_and_assisted_edits_must_be_rerun(self):
        from fractions import Fraction

        import numpy as np

        from vdc.media.video import VideoInfo, write_video

        self.task = self.work / "video"
        job_file = self.root / "video-task.json"
        job_file.write_bytes(as_json(job("video") | {"job_id": "video"}))
        write_video(
            self.root / "a.mp4",
            VideoInfo(96, 64, Fraction(25), 1),
            (np.full((64, 96, 3), 140, np.uint8) for _ in range(4)),
        )
        first = {"kind": "face", "box": [20, 20, 30, 30], "score": 0.9, "origin": "model"}
        after = first | {"box": [22, 22, 32, 32]}
        self.detector.detect.side_effect = [[first], [], [after], [after]] + [[]] * 8
        status = workflow.run(job_file, self.work, bridge=1)
        self.assertEqual(status["state"], "HOLD")
        self.assertEqual(status["counts"]["assisted"], 1)
        data = self.page(start=1, frames=2, include_original=True)
        self.assertEqual([f["index"] for f in data["frames"]], [1, 2])
        self.assertEqual(data["total"], 4)
        gap = data["frames"][0]
        self.assertIn("assisted_gap", gap["reasons"])
        self.assertIn("count_drop", gap["reasons"])
        self.assertEqual(gap["drops"][0]["now"], 0)
        self.assertNotEqual(gap["candidate"], gap["source"])
        (hint,) = gap["hints"]
        self.assertEqual(hint["anchors"], [0, 2])
        change = {"first_frame": 1, "last_frame": 1, "box": hint["box"], "kind": hint["kind"]}
        self.changes.write_bytes(as_json(data["revision"] | {"corrections": [change]}))
        draft = self.revise(self.task, [self.changes], self.target)
        self.assertEqual(draft["run_options"]["bridge"], 1)
        self.assertEqual(workflow.verify(self.task)["state"], "HOLD")
        revised = workflow.run(self.target, self.work, **draft["run_options"])
        self.assertEqual(revised["counts"]["assisted"], 0)
        self.assertEqual(revised["counts"]["manual"], 1)
        self.assertEqual(revised["state"], "REVIEW")
        self.assertNotEqual(revised["digest"], status["digest"])
        self.assertEqual(revised["reviews"], {})
        self.assertEqual(self.page(start=1, frames=1)["frames"][0]["masks"][0]["origin"], "manual")

    def test_nonvideo_bridge_parameters_are_rejected(self):
        for value in (1, 7, -1, True, 0.5):
            with self.subTest(value=value), self.assertRaises(ValueError):
                workflow.run(self.manifest, self.work, bridge=value)

    def test_reject_too_large_page_before_publishing(self):
        with patch("vdc.review.pages._LIMIT", 100), self.assertRaisesRegex(ValueError, "预览超过"):
            self.preview(self.task)
        self.assertFalse((self.task / "previews").exists())

    def test_label_comparison_exposes_uncovered_region_but_never_copies_ids_or_edits(self):
        truth = self.root / "truth.jsonl"
        base = self.page()
        row = {
            "asset_id": "A",
            "frame": 0,
            "source_sha256": base["revision"]["source_sha256"],
            "objects": [{"kind": "plate", "box": [9, 8, 80, 20], "track_id": self.private}],
        }
        truth.write_text(json.dumps(row) + "\n")
        result = self.page(truth=truth)
        self.assertEqual(result["revision"], base["revision"])
        self.assertEqual(
            result["frames"][0]["uncovered"], [{"kind": "plate", "box": [9, 8, 80, 20]}]
        )
        self.assertEqual(result["frames"][0]["masks"], [])
        self.assertEqual(result["frames"][0]["hints"], [])
        self.assertEqual(result["frames"][0]["candidate"], base["frames"][0]["candidate"])
        self.assertEqual(workflow.verify(self.task)["digest"], self.state["digest"])
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["preview", str(self.task), "--truth", str(truth)]), 0)
        self.assertEqual(json.loads(out.getvalue())["uncovered_frames"], [0])
        truth.write_text(json.dumps(row | {"source_sha256": "a" * 64}) + "\n")
        with self.assertRaises(ValueError):
            self.preview(self.task, truth=truth)

    def test_multiple_assets_require_a_choice_and_merge_without_duplication(self):
        second = self.root / "b.png"
        second.write_bytes(self.source.read_bytes())
        payload = job() | {"authorization_ref": self.private}
        payload["inputs"].append({"asset_id": "B", "path": "b.png", "type": "image"})
        self.manifest.write_bytes(as_json(payload))
        workflow.run(self.manifest, self.work)
        with self.assertRaises(ValueError):
            self.preview(self.task)
        files = []
        for key in ("A", "B"):
            rev = self.page(asset_id=key)["revision"]
            output = self.root / f"{key}.json"
            output.write_bytes(as_json(rev | {"corrections": [self.edit]}))
            files.append(output)
        result = self.revise(self.task, files + files, self.target)
        self.assertEqual(result["added"], 2)
        self.assertEqual(
            [e["asset_id"] for e in read_job(self.target)[0]["corrections"]], ["A", "B"]
        )
