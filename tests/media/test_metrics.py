"""Synthetic frame manifests only. No model or media dependencies."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from vdc.media.metrics import evaluate

_FACE = {"kind": "face", "box": [0, 0, 32, 32]}
_PLATE = {"kind": "plate", "box": [20, 42, 60, 54]}


class MetricsTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.truth = self.folder / "truth.jsonl"
        self.rows = {name: [] for name in ("coverage", "findings", "actions", "truth")}

    def frame(self, frame, *, objects=(), detections=(), masks=(), asset="A", fps=None):
        key = {"asset_id": asset, "frame": frame}
        source = {**key, "source_sha256": "a" * 64}
        self.rows["coverage"].append({**source, "width": 80, "height": 60})
        if fps is not None:
            self.rows["coverage"][-1]["fps"] = fps
        self.rows["truth"].append({**source, "objects": [{"track_id": "t", **o} for o in objects]})
        self.rows["findings"].append(
            {**key, "detections": [{"origin": "model", "score": 0.8, **o} for o in detections]}
        )
        self.rows["actions"].append({**key, "masks": [{"origin": "model", **o} for o in masks]})

    def result(self):
        for name, rows in self.rows.items():
            data = "".join(json.dumps(r) + "\n" for r in rows)
            (self.folder / f"{name}.jsonl").write_text(data, encoding="utf-8")
        return evaluate(self.folder, self.truth)

    def test_plate_pixel_footprint_uses_union_and_separates_other_classes(self):
        self.frame(
            0,
            objects=[_PLATE],
            masks=[
                {"kind": "plate", "box": [10, 42, 40, 54]},
                {"kind": "plate", "box": [20, 42, 50, 54]},
                {**_PLATE, "kind": "face"},
            ],
        )
        self.frame(1, objects=[_PLATE], masks=[_PLATE, _PLATE])
        self.frame(2, masks=[_PLATE])
        plate = self.result()["classes"]["plate"]
        self.assertEqual(plate["fully_masked"], 2)
        self.assertEqual(plate["same_kind_masked"], 1)
        self.assertEqual(plate["mask_pixels"], 3 * 40 * 12)
        self.assertEqual(plate["outside_target_pixels"], (10 + 40) * 12)
        self.assertEqual(plate["uncovered_target_pixels"], 10 * 12)
        self.assertAlmostEqual(plate["outside_target_rate"], 50 * 12 / (3 * 80 * 60))

    def test_model_recall_independent_of_manual_and_gap_masks(self):
        self.frame(
            0,
            objects=[_FACE, _PLATE],
            detections=[_FACE, _FACE],
            masks=[_FACE, {**_PLATE, "origin": "manual"}],
        )
        self.frame(1, objects=[_PLATE], masks=[{**_PLATE, "origin": "gap"}])
        self.frame(2, detections=[_PLATE])
        result = self.result()
        self.assertEqual((result["assets"], result["frames"]), (1, 3))
        face, plate = result["classes"]["face"], result["classes"]["plate"]
        self.assertEqual((face["matched"], face["unmatched_detections"]), (1, 1))
        self.assertEqual(face["recall"], 1)
        self.assertIsNone(face["small"]["recall"])
        self.assertEqual(plate["unmatched_detections"], 1)
        self.assertEqual(plate["recall"], 0)
        self.assertEqual(plate["small"]["targets"], 2)
        self.assertEqual(plate["small"]["complete_mask_rate"], 1)
        self.assertEqual(plate["longest_unmasked_run"], 0)
        self.assertEqual(
            (face["model_only_masked"], face["gap_gain"], face["manual_gain"]), (1, 0, 0)
        )
        self.assertEqual(
            (plate["model_only_masked"], plate["gap_gain"], plate["manual_gain"]), (0, 1, 1)
        )

    def test_unmatched_density_includes_blank_frames_and_duplicate_boxes(self):
        self.frame(0, objects=[_FACE], detections=[_FACE, _FACE])
        self.frame(1, detections=[_FACE, _PLATE])
        self.frame(2)
        result = self.result()
        face, plate = result["classes"]["face"], result["classes"]["plate"]
        self.assertAlmostEqual(face["unmatched_per_1000_frames"], 2000 / 3)
        self.assertAlmostEqual(plate["unmatched_per_1000_frames"], 1000 / 3)
        self.assertEqual(result["frames_with_fps"], 0)
        self.assertIsNone(face["longest_unmasked_seconds"])

    def test_accidental_coverage_and_blank_masks_are_not_model_hits(self):
        self.frame(0, objects=[_FACE], masks=[dict(_FACE, kind="plate")])
        self.frame(1, objects=[_FACE], detections=[_FACE], masks=[_FACE])
        self.frame(2, masks=[_PLATE])
        self.frame(3)
        self.frame(4, masks=[dict(_FACE, origin="manual", kind="text")])
        result = self.result()
        self.assertEqual(result["empty_frames"], 3)
        self.assertEqual(result["masked_empty_frames"], 1)
        face = result["classes"]["face"]
        self.assertEqual(face["covered_without_match"], 1)
        self.assertEqual(face["matched_and_masked"], 1)
        self.assertEqual(face["fully_masked"], 2)
        self.assertEqual(face["matched"], 1)

    def test_never_detected_tracks_use_any_model_match_per_asset_and_class(self):
        self.frame(0, objects=[_FACE, _PLATE], masks=[{**_PLATE, "origin": "manual"}])
        self.frame(1)
        self.frame(2, objects=[_FACE, _PLATE], detections=[_FACE])
        self.frame(3, objects=[_FACE], detections=[_FACE])
        self.frame(0, asset="B", objects=[_FACE])
        result = self.result()["classes"]
        self.assertEqual(result["face"]["tracks"], 2)
        self.assertEqual(result["face"]["never_detected_tracks"], 1)
        self.assertEqual(result["plate"]["tracks"], 1)
        self.assertEqual(result["plate"]["never_detected_tracks"], 1)

    def test_seconds_and_frames_are_independent_across_mixed_rates(self):
        for frame in range(3):
            self.frame(frame, objects=[_FACE, _PLATE], fps="30000/1001")
        for frame in range(2):
            self.frame(frame, asset="B", objects=[_FACE], fps="10")
        self.frame(0, asset="C", objects=[_FACE])
        result = self.result()
        self.assertEqual(result["frames_with_fps"], 5)
        face, plate = result["classes"]["face"], result["classes"]["plate"]
        self.assertEqual(face["longest_unmasked_run"], 3)
        self.assertAlmostEqual(face["longest_unmasked_seconds"], 0.2)
        self.assertAlmostEqual(plate["longest_unmasked_seconds"], 3 * 1001 / 30000)

    def test_timed_full_coverage_and_untimed_only_class(self):
        self.frame(0, objects=[_FACE], masks=[_FACE], fps="25")
        self.frame(0, asset="B", objects=[_PLATE])
        result = self.result()["classes"]
        self.assertEqual(result["face"]["longest_unmasked_seconds"], 0)
        self.assertIsNone(result["plate"]["longest_unmasked_seconds"])

    def test_invalid_or_inconsistent_frame_rates(self):
        self.frame(0, fps="25")
        self.frame(1)
        for invalid in ("0", "30/0", "-2", True, "NaN", "24", None):
            self.rows["coverage"][1]["fps"] = invalid
            with self.subTest(fps=invalid), self.assertRaises(ValueError):
                self.result()

    def test_actual_manual_masks_count_but_gap_hints_do_not(self):
        self.frame(0, objects=[_FACE])
        self.rows["actions"][0]["gap_hints"] = [_FACE]
        self.frame(1, objects=[_FACE], masks=[{**_FACE, "origin": "manual", "kind": "other"}])
        group = self.result()["classes"]["face"]
        self.assertEqual(group["complete_mask_rate"], 0.5)
        self.assertEqual(group["detections"], 0)

    def test_half_open_iou_threshold_and_no_truth(self):
        for frame, right in enumerate((16, 15)):
            pred = {**_FACE, "box": [0, 0, right, 32]}
            self.frame(frame, objects=[_FACE], detections=[pred, {**_FACE, "kind": "plate"}])
        result = self.result()["classes"]
        self.assertEqual(result["face"]["recall"], 0.5)
        self.assertEqual(result["face"]["unmatched_detections"], 1)
        self.assertIsNone(result["plate"]["recall"])
        self.assertIsNone(result["plate"]["complete_mask_rate"])
        self.assertEqual(result["plate"]["unmatched_detections"], 2)

    def test_union_and_one_pixel_gaps(self):
        for frame, (left, top) in enumerate(((15, 16), (17, 16), (16, 17))):
            self.frame(
                frame,
                objects=[_FACE],
                masks=[
                    {**_FACE, "box": [0, 0, 16, 44]},
                    {**_PLATE, "box": [left, 0, 36, 16]},
                    {**_FACE, "box": [left, top, 40, 32]},
                    {**_FACE, "box": [0, 0, 16, 44]},
                ],
            )
        group = self.result()["classes"]["face"]
        self.assertEqual(group["complete_mask_rate"], 1 / 3)
        self.assertEqual(group["longest_unmasked_run"], 2)

    def test_streak_resets_across_gaps_tracks_and_assets(self):
        for frame, track in enumerate(("a", "a", None, "a", "b", "b")):
            self.frame(frame, objects=[{**_FACE, "track_id": track}] if track else [])
        self.frame(0, asset="B", objects=[{**_FACE, "track_id": "b"}])
        result = self.result()
        self.assertEqual(result["assets"], 2)
        self.assertEqual(result["classes"]["face"]["longest_unmasked_run"], 2)

    def test_incomplete_or_misaligned_records(self):
        with self.assertRaises(ValueError):
            self.result()
        self.frame(0)
        self.frame(1)
        for name, rows in self.rows.items():
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.rows[name] = rows[:-1]
                self.result()
            self.rows[name] = rows
            with self.subTest(name=name), self.assertRaises(ValueError):
                rows.reverse()
                self.result()
            rows.reverse()
        self.frame(3)
        with self.assertRaises(ValueError):
            self.result()

    def test_bad_source_box_track_or_score(self):
        self.frame(0)
        self.frame(1)
        for name, update in (
            ("truth", {"source_sha256": "b" * 64}),
            ("truth", {"objects": [_FACE]}),
            ("truth", {"objects": [{**_FACE, "track_id": "dup"}] * 2}),
            ("truth", {"objects": [{**_FACE, "track_id": "t", "box": [0, 0, 81, 32]}]}),
            ("truth", {"objects": None}),
            ("coverage", {"width": 120}),
            ("actions", {"masks": [{**_FACE, "origin": "manual", "box": [False, 0, 32, 32]}]}),
            ("findings", {"detections": [{**_FACE, "origin": "manual", "score": 0.9}]}),
            ("findings", {"detections": [{**_FACE, "origin": "model", "score": float("nan")}]}),
        ):
            rows = self.rows[name]
            old = rows[1]
            with self.subTest(update=update), self.assertRaises(ValueError):
                rows[1] = {**old, **update}
                self.result()
            rows[1] = old
