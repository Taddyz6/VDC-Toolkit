"""CLI-to-file regression tests with optional, external real CPU fixtures."""

import io
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from fractions import Fraction
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import Mock, patch

from vdc import workflow
from vdc.cli import main
from vdc.files import as_json, file_digest, read_job
from vdc.media.models import CATALOG, prepare

MEDIA = all(find_spec(dep) for dep in ("av", "numpy", "cv2", "PIL"))
if MEDIA:
    import cv2
    import numpy as np
    from PIL import Image

    from vdc.media.detect import Detector, _plate_boxes, _tiles
    from vdc.media.video import VideoInfo, open_video, write_video


def job(kind="image"):
    image = kind == "image"
    return {
        "purpose": "lane_change_review",
        "processing_authorized": True,
        "job_id": "J01",
        "authorization_ref": "test-only",
        "recipient": "local",
        "source_batch": "B01",
        "jurisdictions": ["CN"],
        "scene": "product_test",
        "assessment_mode": "internal_review",
        "item": "test_picture" if image else "test_video",
        "retain": ["front_image"] if image else ["front_video", "relative_time"],
        "inputs": [{"asset_id": "A", "path": "a.png" if image else "a.mp4", "type": kind}],
    }


class ContractTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "a.png"
        self.source.write_bytes(b"placeholder")
        self.manifest = self.root / "job.json"
        self.work = self.root / "work"
        self.task = self.work / "J01"
        self.manifest.write_bytes(as_json(job()))

    def test_scope_and_paths(self):
        (self.root / "second.png").symlink_to(self.source)
        for rel in ("../a.png", "/a.png", "file://a.png", "https://a.png", "second.png", "a.mp4"):
            case = job()
            case["inputs"][0]["path"] = rel
            self.manifest.write_bytes(as_json(case))
            with self.assertRaises(ValueError):
                read_job(self.manifest)
        for updates in (
            {"processing_authorized": False},
            {"retain": ["front_image", "gps"]},
            {"inputs": job()["inputs"] * 2},
            {"item": "test_video"},
            {"inputs": []},
        ):
            self.manifest.write_bytes(as_json(job() | updates))
            with self.assertRaises(ValueError):
                read_job(self.manifest)
        self.assertFalse(self.work.exists())

    def test_models_cannot_download_implicitly_or_replace_wrong_bytes(self):
        with patch("urllib.request.urlopen") as network:
            with self.assertRaises(ValueError):
                prepare(self.root)
            path = self.root / CATALOG["face"].name
            path.write_bytes(b"x" * CATALOG["face"].size)
            with self.assertRaises(ValueError):
                prepare(self.root, fetch=True)
            network.assert_not_called()


@unittest.skipUnless(MEDIA, "requires the media extra")
class ReviewTests(unittest.TestCase):
    setUp = ContractTests.setUp

    def model(self, responses):
        Image.new("RGB", (100, 80), "white").save(self.source)
        model = Mock(
            settings={"opencv": "mock", "face_score": 0.65, "plate_score": 0.5, "detail": False}
        )
        model.detect.side_effect = responses
        ctx = patch("vdc.media.pipeline.detector", return_value=model)
        ctx.start()
        self.addCleanup(ctx.stop)
        return model

    def test_plate_comparison_reports_gains_and_regressions_even_at_equal_totals(self):
        from .compare_plates import compare

        boxes = [[5, 10, 30, 18], [62, 50, 89, 59]]
        labels = [{"kind": "plate", "box": box, "track_id": str(i)} for i, box in enumerate(boxes)]
        versions = []
        for n, box in enumerate(boxes):
            hit = {"kind": "plate", "box": box, "origin": "model", "score": 0.85}
            model = self.model([[hit], []])
            model.settings.update(sha256={"plate": "a" * 64, "face": "b" * 64}, target="cpu")
            root = self.work / str(n)
            result = workflow.run(self.manifest, root)
            versions.append(root / "J01" / result["digest"])
        truth = self.root / "labels.jsonl"
        sample = {
            "asset_id": "A",
            "frame": 0,
            "objects": labels,
            "source_sha256": file_digest(self.source),
        }
        truth.write_text(json.dumps(sample) + "\n")
        comparison = compare(*versions, truth)
        self.assertEqual(comparison["before"]["fully_masked"], 1)
        self.assertEqual(comparison["after"]["fully_masked"], 1)
        self.assertEqual(comparison["recovered"], 1)
        self.assertEqual(comparison["regressed"], 1)
        self.assertEqual(comparison["still_missing"], 0)
        self.assertGreater(comparison["removed_mask_pixels"], 0)
        self.assertGreater(comparison["added_mask_pixels"], 0)
        self.assertEqual(comparison["removed_target_pixels"], 25 * 8)
        self.assertEqual(comparison["added_target_pixels"], 27 * 9)
        self.assertEqual(comparison["after"]["same_kind_masked"], 1)
        self.assertEqual(comparison["after"]["uncovered_target_pixels"], 25 * 8)
        candidate = versions[0] / "candidate/A.png"
        Image.new("RGB", (100, 80), "black").save(candidate)
        with self.assertRaises(ValueError):
            compare(*versions, truth)

    def test_face_comparison_separates_incidental_plate_coverage(self):
        from .compare_media import compare

        box = [30, 35, 46, 54]
        versions = []
        for kind in ("plate", "face"):
            hit = {"kind": kind, "box": box, "origin": "model", "score": 0.85}
            model = self.model([[hit], []])
            model.settings.update(sha256={"plate": "a" * 64, "face": "b" * 64}, target="cpu")
            root = self.work / kind
            result = workflow.run(self.manifest, root)
            versions.append(root / "J01" / result["digest"])
        truth = self.root / "labels.jsonl"
        sample = {
            "asset_id": "A",
            "frame": 0,
            "objects": [{"kind": "face", "box": box, "track_id": "test"}],
            "source_sha256": file_digest(self.source),
        }
        truth.write_text(json.dumps(sample) + "\n")
        comparison = compare(*versions, truth, kind="face")
        self.assertEqual(comparison["before"]["fully_masked"], 1)
        self.assertEqual(comparison["before"]["same_kind_masked"], 0)
        self.assertEqual(comparison["after"]["same_kind_masked"], 1)
        self.assertEqual(comparison["after"]["uncovered_target_pixels"], 0)
        self.assertEqual(comparison["recovered"], 0)
        self.assertEqual(comparison["same_kind_recovered"], 1)
        self.assertEqual(comparison["same_kind_regressed"], 0)
        self.assertEqual(comparison["removed_mask_pixels"], 0)
        self.assertEqual(comparison["added_mask_pixels"], comparison["after"]["mask_pixels"])
        self.assertEqual(comparison["added_target_pixels"], 16 * 19)
        self.assertEqual(comparison["removed_target_pixels"], 0)
        plate = compare(*versions, truth, kind="plate")
        self.assertEqual(plate["added_mask_pixels"], 0)
        self.assertGreater(plate["removed_mask_pixels"], 0)
        self.assertEqual(plate["removed_target_pixels"], 0)
        self.assertEqual(plate["before"]["frames_without_target"], 1)
        self.assertEqual(plate["before"]["masked_frames_without_target"], 1)
        self.assertEqual(plate["after"]["masked_frames_without_target"], 0)
        self.assertEqual(plate["new_false_mask_frames"], 0)
        self.assertEqual(plate["cleared_false_mask_frames"], 1)
        self.assertEqual(
            compare(*reversed(versions), truth, kind="plate")["new_false_mask_frames"], 1
        )
        with self.assertRaises(ValueError):
            compare(*versions, truth, kind="other")

    def test_plate_comparison_rejects_incompatible_thresholds_and_manual_repairs(self):
        from .compare_plates import compare

        folders = []
        for n, score in enumerate((0.5, 0.3, 0.5)):
            model = self.model([[], []])
            model.settings.update(
                sha256={"plate": "a" * 64, "face": "b" * 64}, target="cpu", plate_score=score
            )
            if n == 2:
                correction = {
                    "asset_id": "A",
                    "source_sha256": file_digest(self.source),
                    "first_frame": 0,
                    "last_frame": 0,
                    "kind": "plate",
                    "box": [5, 10, 30, 18],
                }
                self.manifest.write_bytes(as_json(job() | {"corrections": [correction]}))
            root = self.work / str(n)
            result = workflow.run(self.manifest, root)
            folders.append(root / "J01" / result["digest"])
        truth = self.root / "labels.jsonl"
        sample = {
            "asset_id": "A",
            "frame": 0,
            "objects": [],
            "source_sha256": file_digest(self.source),
        }
        truth.write_text(json.dumps(sample) + "\n")
        with self.assertRaisesRegex(ValueError, "参数"):
            compare(folders[0], folders[1], truth)
        with self.assertRaisesRegex(ValueError, "人工"):
            compare(folders[0], folders[2], truth)

    def test_malformed_model_and_oversized_geometry(self):
        with self.assertRaises(ValueError):
            list(_plate_boxes([np.zeros(5)] * 3, 640, 480, 0.5))
        model = Detector.__new__(Detector)
        model.settings = {"detail": False, "plate_score": 0.50}
        raw = [
            ("plate", (-300, 0, 500, 190, 0.91)),
            ("plate", (-6, -8, 214, 93, 0.84)),
            ("plate", (-5, 10, 30, 21, 0.9)),
            ("plate", (90, 10, 152, 21, 0.85)),
        ]
        with patch.object(model, "_window", return_value=raw):
            output = model.detect(np.zeros((100, 200, 3), np.uint8))
        self.assertEqual(output.oversized, 2)
        self.assertEqual([d["box"] for d in output], [[0, 10, 30, 21], [90, 10, 152, 21]])
        tiles = list(_tiles(1920, 1080))
        self.assertEqual(len(tiles), len(set(tiles)))
        self.assertIn((1120, 480, 1920, 1080), tiles)

    def test_auxiliary_pass_distinguishes_diagonal_edges_without_altering_original(self):
        from vdc.media.detect import _enhance, _supplements

        flat = np.full((48, 48, 3), 90, dtype=np.uint8)
        self.assertTrue(all(np.array_equal(flat, variant) for variant in _enhance(flat)))
        edge = flat.copy()
        cv2.line(edge, (0, 0), (47, 47), (155, 155, 155), 1)
        raw = edge.copy()
        first = _enhance(edge)
        mirrored = _enhance(cv2.flip(edge, 1))
        self.assertTrue(np.array_equal(raw, edge))
        for left, right in zip(first, mirrored, strict=True):
            self.assertTrue(np.array_equal(left, cv2.flip(right, 1)))
            self.assertGreater(left.min(), 0)
        self.assertEqual(list(_supplements(640, 384)), [(0, 0, 640, 384)])
        self.assertGreater(len(list(_supplements(1280, 720))), 1)

    def test_border_spanning_predictions_require_review_even_with_correct_winding(self):
        from vdc.media.detect import _PRIORS

        n = len(_PRIORS)
        loc = np.zeros((n, 14), np.float32)
        conf = np.zeros((n, 2), np.float32)
        quality = np.ones((n, 1), np.float32)
        # The first prior has centre (4,4) and unit coordinate scale.
        points = np.array([[-12, 80], [336, 80], [336, 130], [-12, 130]], np.float32)
        conf[0, 1] = 1
        for shape, expected in [
            (points, "oversized"),
            (points[::-1], "oversized"),
            (points[::-1] + [20, 0], "plate"),
            (np.array([[0, 80], [320, 80], [320, 130], [0, 130]]), "plate"),
            (np.array([[10, -8], [50, -8], [50, 245], [10, 245]]), "oversized"),
        ]:
            loc[0, [4, 5, 6, 7, 10, 11, 12, 13]] = (shape - 4).flatten()
            loc[0, 8:10] = 9999
            ((kind, box),) = _plate_boxes([loc, conf, quality], 320, 240, 0.5)
            self.assertEqual(kind, expected)
            self.assertEqual(list(box[:4]), [*shape.min(axis=0), *shape.max(axis=0)])
            self.assertEqual(box[4], 1.0)
        conf[2, 1] = 1
        loc[0, [4, 5, 6, 7, 10, 11, 12, 13]] = (points[::-1] - 4).flatten()
        self.assertEqual(next(_plate_boxes([loc, conf, quality], 320, 240, 0.5))[0], "oversized")

    def test_reviewed_media_is_internal_and_no_raw_filename_is_published(self):
        self.model([[], []])
        result = workflow.run(self.manifest, self.work)
        digest = result["digest"]
        self.assertTrue(result["review_only"])
        self.assertEqual(result["state"], "REVIEW")
        self.assertEqual(result["counts"]["no_hits"], 1)
        folder = self.task / digest
        self.assertEqual([p.name for p in (folder / "candidate").iterdir()], ["A.png"])
        self.assertIn("路牌", (folder / "report.md").read_text())
        self.assertIn(
            "media-scope.json", json.loads((folder / "manifest.json").read_bytes())["artifacts"]
        )
        for role in workflow.ROLES:
            workflow.review(self.task, digest, role, role, "approve")
        self.assertEqual(workflow.verify(self.task)["state"], "REVIEWED")
        with self.assertRaisesRegex(ValueError, "内部复核"):
            workflow.export(self.task, digest, self.root / "release")
        self.assertFalse((self.root / "release").exists())
        self.source.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            workflow.verify(self.task)

    def test_corrections_reuse_only_verified_scan(self):
        model = self.model([[], [], [], [], []])
        result = workflow.run(self.manifest, self.work)
        workflow.review(self.task, result["digest"], "business", "staff", "approve")
        edit = {
            "source_sha256": file_digest(self.source),
            "asset_id": "A",
            "kind": "text",
            "box": [15, 15, 30, 40],
            "first_frame": 0,
            "last_frame": 0,
        }
        self.manifest.write_bytes(as_json(job() | {"corrections": [edit]}))
        revised = workflow.run(self.manifest, self.work)
        self.assertNotEqual(revised["digest"], result["digest"])
        self.assertEqual(model.detect.call_count, 3)
        self.assertEqual(revised["reviews"], {})
        folder = self.task / revised["digest"]
        self.assertEqual(revised["counts"]["manual"], 1)
        with Image.open(folder / "candidate/A.png") as image:
            self.assertEqual(image.getpixel((21, 22)), (0, 0, 0))
        (folder / "findings.jsonl").write_text("corrupt")
        with self.assertRaises(ValueError):
            workflow.verify(self.task)
        repaired = workflow.run(self.manifest, self.work)
        self.assertEqual(repaired["digest"], revised["digest"])
        self.assertEqual(model.detect.call_count, 5)
        self.assertTrue(list(self.task.glob(".quarantine-*")))

    def test_residuals_and_unknown_region_hold(self):
        self.model(
            [[], [{"kind": "face", "box": [5, 5, 10, 10], "origin": "model", "score": 0.78}]]
        )
        self.manifest.write_bytes(as_json(job() | {"jurisdictions": ["JP"]}))
        result = workflow.run(self.manifest, self.work)
        self.assertEqual(result["state"], "HOLD")
        self.assertEqual(len(result["holds"]), 2)
        self.assertIsNone(result["candidate_check"])
        with self.assertRaises(ValueError):
            workflow.review(self.task, result["digest"], "business", "staff", "approve")

    def test_failed_batch_not_published(self):
        self.model([[], ValueError("decode failed")])
        second = self.root / "other.png"
        shutil.copyfile(self.source, second)
        batch = job()
        batch["inputs"].append({"asset_id": "B", "type": "image", "path": second.name})
        self.manifest.write_bytes(as_json(batch))
        with self.assertRaises(ValueError):
            workflow.run(self.manifest, self.work)
        self.assertFalse(list(self.task.glob("*/candidate")))
        with sqlite3.connect(self.task / "state.sqlite3") as db:
            self.assertEqual(db.execute("SELECT state FROM attempts").fetchone()[0], "failed")
            self.assertEqual(db.execute("SELECT count(*) FROM current").fetchone()[0], 0)

    @unittest.skipUnless(shutil.which("opa"), "requires OPA")
    def test_manual_box_changes_source_rule_even_if_scan_reused(self):
        model = self.model([[], [], []])
        case = job() | {
            "assessment_mode": "outbound_simulation",
            "rule_facts": {"face_short_px": 0},
        }
        self.manifest.write_bytes(as_json(case))
        result = workflow.run(self.manifest, self.work)
        self.assertNotIn("R5", result["rule_check"]["hits"])
        case["corrections"] = [
            {
                "asset_id": "A",
                "box": [10, 10, 64, 64],
                "kind": "face",
                "source_sha256": file_digest(self.source),
                "first_frame": 0,
                "last_frame": 0,
            }
        ]
        self.manifest.write_bytes(as_json(case))
        result = workflow.run(self.manifest, self.work)
        self.assertEqual(model.detect.call_count, 3)
        self.assertIn("R5", result["rule_check"]["hits"])
        self.assertIn("face_short_px", result["candidate_check"]["missing"])

    @unittest.skipUnless(shutil.which("opa"), "requires OPA")
    def test_actual_policy_uses_unexpanded_size_and_preserves_batch(self):
        model = self.model([])
        for size in (15, 16):
            model.detect.side_effect = [
                [
                    {
                        "kind": "plate",
                        "box": [20, 20, 70, 20 + size],
                        "origin": "model",
                        "score": 0.9,
                    }
                ],
                [],
            ]
            self.manifest.write_bytes(
                as_json(
                    job()
                    | {
                        "job_id": "test" + str(size),
                        "assessment_mode": "outbound_simulation",
                        "rule_facts": {"source_images": 10000000},
                    }
                )
            )
            result = workflow.run(self.manifest, self.work)
            self.assertEqual("R6" in result["rule_check"]["hits"], size == 16)
            self.assertIn("R9", result["candidate_check"]["hits"])
            self.assertIn("plate_short_px", result["candidate_check"]["missing"])
            self.assertEqual(result["state"], "HOLD")


@unittest.skipUnless(
    MEDIA and os.getenv("VDC_MODEL_DIR") and os.getenv("VDC_FIXTURES"),
    "needs local model and fixture directories",
)
class RealInferenceTests(unittest.TestCase):
    setUp = ContractTests.setUp

    def test_offline_models_image_and_moving_video(self):
        fixtures = Path(os.environ["VDC_FIXTURES"])
        test = np.full((480, 640, 3), 147, np.uint8)
        with (
            Image.open(fixtures / "astro.png") as photo,
            Image.open(fixtures / "cplate.png") as sign,
        ):
            test[:360, :360] = cv2.resize(np.array(photo.convert("RGB"))[:, :, ::-1], (360, 360))
            test[377:417, 350:539] = cv2.resize(
                np.array(sign.convert("RGB"))[:, :, ::-1], (189, 40)
            )
        Image.fromarray(test[:, :, ::-1]).save(self.source)
        write_video(
            self.root / "a.mp4",
            VideoInfo(640, 480, Fraction(10), 1),
            (np.roll(test, i * 2, axis=1) for i in range(12)),
        )
        for kind, n in (("image", 1), ("video", 12)):
            self.manifest.write_bytes(as_json(job(kind) | {"job_id": kind}))
            with (
                patch("urllib.request.urlopen", side_effect=AssertionError),
                patch("socket.socket.connect", side_effect=AssertionError),
                redirect_stdout(io.StringIO()) as out,
            ):
                result = main(
                    [
                        "run",
                        str(self.manifest),
                        "--work-dir",
                        str(self.work),
                        "--models",
                        os.environ["VDC_MODEL_DIR"],
                    ]
                )
            self.assertEqual(result, 0)
            status = json.loads(out.getvalue())
            folder = self.work / kind / status["digest"]
            self.assertEqual(status["counts"]["face"], n)
            self.assertEqual(status["counts"]["plate"], n)
            self.assertEqual(status["state"], "REVIEW")
            if n == 1:
                with Image.open(folder / "candidate/A.png") as image:
                    frames = [np.asarray(image)]
            else:
                with open_video(folder / "candidate/A.mp4", output=True) as (info, decoded):
                    self.assertEqual(info.fps, 10)
                    frames = list(decoded)
            self.assertEqual(len(frames), n)
            for i, frame in enumerate(frames):
                x = i * 2
                self.assertLessEqual(frame[48:118, 128 + x : 187 + x].max(), 32)
                self.assertLessEqual(frame[377:417, 350 + x : 539 + x].max(), 32)
                self.assertGreater(frame[450, 220].min(), 100)
