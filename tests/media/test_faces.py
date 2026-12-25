"""Tiny moving faces must be masked in the decoded copy, without motion guesses."""

import os
import unittest
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
from unittest.mock import Mock, patch

from vdc.media.geometry import covered

MEDIA = all(find_spec(dep) for dep in ("av", "numpy", "cv2", "PIL"))
if MEDIA:
    import numpy as np

    from vdc.media import pipeline
    from vdc.media.detect import Detector


def face_rows(*boxes):
    rows = [[x, y, w, h, *([0] * 10), score] for x, y, w, h, score in boxes]
    return 1, np.array(rows, dtype=np.float32) if rows else None


@unittest.skipUnless(MEDIA, "requires the media extra")
class FaceFocusTests(unittest.TestCase):
    def setUp(self):
        model = self.model = Detector.__new__(Detector)
        model.settings = {"detail": False, "face_score": 0.65, "plate_score": 0.5}
        model.face, model.face_detail, model.face_local = Mock(), Mock(), Mock()
        model.face.detect.return_value = face_rows((72, 40, 16, 16, 0.45))
        model.face_detail.detect.return_value = face_rows()
        model.face_local.detect.return_value = face_rows((48, 48, 32, 32, 0.82))
        model._plates = Mock(return_value=[])
        self.frame = np.full((128, 224, 3), 148, np.uint8)

    def test_local_hit_uses_restored_coordinates_and_unmodified_score(self):
        before = self.frame.copy()
        hits = self.model.detect(self.frame)
        self.assertEqual(hits.face_windows, 1)
        (hit,) = hits
        self.assertEqual(hit["box"], [72, 40, 88, 56])
        self.assertEqual(hit["window"], [48, 16, 112, 80])
        self.assertEqual(hit["pass"], "face_focus")
        self.assertEqual(hit["origin"], "model")
        self.assertEqual(hit["score"], 0.82)
        self.assertEqual(hit["proposal_score"], 0.45)
        self.assertEqual(self.model.face_local.detect.call_args.args[0].shape, (128, 128, 3))
        np.testing.assert_array_equal(before, self.frame)

    def test_reject_weak_off_target_and_clipped_local_detections(self):
        for rows in (
            face_rows(),
            face_rows((48, 48, 32, 32, 0.6499999)),
            face_rows((4, 4, 30, 30, 0.98)),
            face_rows((-2, 32, 98, 70, 0.97)),
        ):
            self.model.face_local.detect.return_value = rows
            hits = self.model.detect(self.frame)
            self.assertEqual(hits, [])
            self.assertEqual(hits.face_windows, 2)
        self.model.settings["face_score"] = 0.95
        self.model.face_local.detect.return_value = face_rows((48, 48, 32, 32, 0.91))
        self.assertEqual(self.model.detect(self.frame), [])

    def test_primary_result_wins_without_blocking_a_second_face(self):
        self.model.settings["detail"] = True
        self.model.face.detect.return_value = face_rows(
            (8, 9, 16, 16, 0.71), (72, 40, 16, 16, 0.21)
        )
        self.model.face_detail.detect.return_value = face_rows((13, 14, 25, 26, 0.64))
        hits = self.model.detect(self.frame)
        self.assertEqual(hits.face_windows, 1)
        self.assertEqual([h["pass"] for h in hits], ["full", "face_focus"])
        self.assertEqual(hits[0]["box"], [8, 9, 24, 25])
        self.assertEqual(hits[1]["box"], [72, 40, 88, 56])

    def test_no_seed_or_duplicate_confirmation_and_bounded_cost(self):
        self.model.face.detect.return_value = face_rows()
        self.assertEqual(self.model.detect(self.frame).face_windows, 0)
        self.model.face.detect.return_value = face_rows(
            *((x, 40, 16, 16, 0.44) for x in (24, 25, 80, 120, 180))
        )
        self.model.face_local.detect.return_value = face_rows()
        hits = self.model.detect(self.frame)
        self.assertEqual(hits, [])
        self.assertEqual(hits.face_windows, 3)
        self.assertEqual(self.model.face_local.detect.call_count, 3)

    def test_tile_hint_restores_native_coordinates_and_uses_separate_detectors(self):
        self.model.settings["detail"] = True
        self.model.face.detect.return_value = face_rows()
        self.model.face_detail.detect.return_value = face_rows((64, 64, 25.6, 25.6, 0.56))
        with patch("vdc.media.detect._supplements", return_value=[(32, 0, 192, 120)]):
            hits = self.model.detect(self.frame)
        self.assertEqual(hits[0]["box"], [72, 40, 88, 56])
        self.model.face.setInputSize.assert_called_once_with((224, 128))
        self.model.face_detail.setInputSize.assert_called_once_with((256, 192))

    def test_detail_keeps_full_hint_and_widens_context_if_it_is_broad(self):
        self.model.settings["detail"] = True
        self.model.face.detect.return_value = face_rows((62, 30, 36, 36, 0.03))
        self.model.face_local.detect.side_effect = [
            face_rows((50, 50, 28, 28, 0.64)),
            face_rows((50, 50, 28, 28, 0.72)),
        ]
        hits = self.model.detect(self.frame)
        self.assertEqual(hits.face_windows, 2)
        (hit,) = hits
        self.assertEqual(hit["window"], [40, 8, 120, 88])
        self.assertEqual(hit["box"], [71, 39, 89, 57])
        self.assertEqual(hit["score"], 0.72)

    def test_high_resolution_tile_keeps_native_small_face_context(self):
        self.model.settings["detail"] = True
        self.model.face.detect.return_value = face_rows()
        self.model.face_detail.detect.return_value = face_rows((64, 64, 25.6, 25.6, 0.56))
        with patch("vdc.media.detect._supplements", return_value=[(1744, 0, 1904, 120)]):
            hits = self.model.detect(np.full((192, 1920, 3), 148, np.uint8))
        self.assertEqual(hits[0]["box"], [1784, 40, 1800, 56])
        self.assertEqual(hits[0]["window"], [1760, 16, 1824, 80])

    def test_bad_local_output_aborts_the_frame(self):
        for invalid in (np.zeros((1, 14)), np.array([float("nan")] * 15), np.zeros((1, 15, 1))):
            self.model.face_local.detect.return_value = (1, invalid)
            with self.assertRaisesRegex(ValueError, "人脸模型"):
                self.model.detect(self.frame)

    def test_face_control_has_separate_motion_pairs_negatives_and_in_bounds_labels(self):
        from .face_samples import samples

        portrait = np.full((200, 200, 3), 80, np.uint8)
        distribution = Counter()
        for frame, objects in samples(portrait):
            self.assertEqual(frame.shape, (360, 640, 3))
            self.assertEqual(len({o["track_id"] for o in objects}), len(objects))
            distribution[len(objects)] += 1
            for item in objects:
                self.assertEqual(item["kind"], "face")
                x, y, r, b = item["box"]
                self.assertTrue(0 <= x < r <= frame.shape[1])
                self.assertTrue(0 <= y < b <= frame.shape[0])
        self.assertEqual(distribution, {0: 12, 1: 24, 2: 12})

    def test_partial_face_margin_does_not_change_model_geometry_or_other_masks(self):
        for target, expected in (
            ([301, 72, 315, 90], [301, 71, 323, 96]),
            ([133, 76, 157, 111], [126, 76, 158, 113]),
        ):
            asset = {"type": "video", "width": 640, "height": 384}
            normal = {"kind": "face", "origin": "model", "box": target}
            focused = {**normal, "pass": "face_focus"}
            original = pipeline._expand(normal, asset)
            self.assertFalse(covered(expected, [{"box": original}]))
            self.assertTrue(covered(expected, [{"box": pipeline._expand(focused, asset)}]))
            self.assertEqual(pipeline._expand({**normal, "kind": "plate"}, asset), original)
            self.assertEqual(pipeline._expand({**normal, "origin": "manual"}, asset), original)
        self.assertEqual(
            pipeline._expand({**focused, "box": [1, 3, 12, 18]}, {**asset, "type": "image"})[:2],
            [0, 0],
        )

    def test_concurrent_and_serial_output_match_and_inference_errors_propagate(self):
        self.model._plates.return_value = [("plate", (10, 24, 55, 36, 0.82))]
        serial = self.model.detect(self.frame)
        with ThreadPoolExecutor(max_workers=1) as worker:
            self.assertEqual(self.model.detect(self.frame, worker=worker), serial)
            self.model.face.detect.side_effect = ValueError("face error")
            with self.assertRaisesRegex(ValueError, "face error"):
                self.model.detect(self.frame, worker=worker)
            self.model.face.detect.side_effect = None
            self.model._plates.side_effect = ValueError("plate error")
            with self.assertRaisesRegex(ValueError, "plate error"):
                self.model.detect(self.frame, worker=worker)


@unittest.skipUnless(
    MEDIA and os.getenv("VDC_MODEL_DIR") and os.getenv("VDC_FIXTURES"),
    "needs local model and fixture directories",
)
class FaceVideoTests(unittest.TestCase):
    def test_occluded_faces_with_no_interpolation(self):
        from .clip_check import check_clip

        for suite, start, stop, detail in (
            ("baseline", 160, 164, False),
            ("stress", 6, 9, True),
        ):
            with self.subTest(suite=suite):
                check_clip(self, suite, start, stop, kind="face", detail=detail)

    def test_encoded_small_blurred_faces_with_no_interpolation(self):
        from .clip_check import check_clip

        for detail in (False, True):
            with self.subTest(detail=detail):
                check_clip(self, "baseline", 48, 60, kind="face", detail=detail)
