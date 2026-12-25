"""Large, clipped detail boxes must not blank out backgrounds or hide valid plates."""

import os
import unittest
from collections import Counter
from importlib.util import find_spec
from itertools import islice
from pathlib import Path
from unittest.mock import Mock, patch

from vdc.files import file_digest
from vdc.media.geometry import covered, iou

MEDIA = all(find_spec(name) for name in ("av", "numpy", "cv2", "PIL"))
if MEDIA:
    import cv2
    import numpy as np

    from vdc.media.demo import FIXTURES
    from vdc.media.detect import Detector
    from vdc.media.pipeline import _image

    from . import edge_stills
    from .test_plates import mask


@unittest.skipUnless(MEDIA, "requires the media extra")
class EdgeConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.frame = np.full((360, 640, 3), 110, np.uint8)
        self.frame[:130] = 190
        self.model = Detector.__new__(Detector)
        self.model.settings = {"detail": True, "plate_score": 0.5, "face_score": 0.65}
        self.edge = ("plate", (-25, 60, 590, 268, 0.56))

    def run_views(self, details, *, full=(), retry=(), **options):
        self.model._window = Mock(side_effect=[full, details])
        self.model._plates = Mock(return_value=retry)
        return self.model.detect(self.frame, **options)

    def test_weak_one_sided_box_goes_to_review_without_mutating_inputs(self):
        frame = self.frame.copy()
        hits = self.run_views(
            [self.edge],
            retry=[
                ("plate", (98, 61, 119, 69, 0.96)),
                ("oversized", (-30, 65, 350, 165, 0.95)),
                ("plate", (79, 78, 227, 150, 0.499)),
            ],
        )
        self.assertEqual(hits, [])
        self.assertEqual(hits.edge_windows, 1)
        self.assertEqual(hits.plate_edges[0]["box"], [0, 60, 590, 268])
        self.assertEqual(hits.plate_edges[0]["score"], 0.56)
        self.model._plates.assert_called_once()
        view, threshold = self.model._plates.call_args.args
        self.assertEqual(threshold, 0.5)
        self.assertEqual(view.shape, (240, 320, 3))
        normalized = cv2.normalize(frame, None, 0, 255, cv2.NORM_MINMAX)
        np.testing.assert_array_equal(
            view[60:180, 80:240], cv2.resize(normalized, (160, 120), interpolation=cv2.INTER_AREA)
        )
        np.testing.assert_array_equal(frame, self.frame)

    def test_consistent_second_view_keeps_original_clipped_geometry(self):
        hits = self.run_views([self.edge], retry=[("plate", (78, 80, 227, 149, 0.81))])
        self.assertEqual(hits.edge_windows, 1)
        self.assertFalse(hits.plate_edges)
        self.assertEqual(hits[0]["box"], [0, 60, 590, 268])
        self.assertEqual(hits[0]["score"], 0.56)
        self.assertEqual(hits[0]["pass"], "detail")

    def test_no_veto_for_full_view_video_small_interior_or_strong_targets(self):
        for full, detail, options in (
            ([self.edge], [self.edge], {}),
            ([], [self.edge], {"still": False}),
            ([], [self.edge], {"masked": True}),
            ([], [("plate", (-3, 270, 38, 281, 0.51))], {}),
            ([], [("plate", (0.1, 60, 590, 268, 0.55))], {}),
            ([], [("plate", (-25, 60, 590, 268, 0.89))], {}),
        ):
            with self.subTest(full=full, detail=detail, options=options):
                hits = self.run_views(detail, full=full, **options)
                self.assertEqual(len(hits), 1)
                self.model._plates.assert_not_called()

    def test_horizontal_contrast_across_rows_protects_a_textured_closeup(self):
        for x in range(48, 550, 45):
            self.frame[72:245, x : x + 14] = 233
        hits = self.run_views([self.edge])
        self.assertEqual(len(hits), 1)
        self.model._plates.assert_not_called()

    def test_raw_wider_than_photo_and_far_over_one_border_requires_support(self):
        for detail in (False, True):
            self.model.settings.update(detail=detail)
            for left, end in ((-122, 632), (11, 731)):
                hit = ("plate", (left, 81, end, 265, 0.72))
                with self.subTest(detail=detail, left=left):
                    raw = [hit] if not detail else []
                    hits = self.run_views([hit], full=raw)
                    self.assertFalse(hits)
                    self.assertEqual(hits.plate_edges[0]["pass"], "detail" if detail else "full")
                    hits = self.run_views(
                        [hit], full=raw, retry=[("plate", (81, 84, 233, 147, 0.60))]
                    )
                    self.assertEqual(len(hits), 1)
                    self.assertFalse(hits.plate_edges)

    def test_raw_closeups_do_not_require_a_second_vote_on_slight_clipping(self):
        for left, right, score in ((-3, 639, 0.51), (-102, 580, 0.93), (4, 624, 0.54)):
            full = [("plate", (left, 81, right, 265, score))]
            hits = self.run_views([], full=full)
            self.assertEqual(len(hits), 1)
            self.assertFalse(hits.plate_edges)
            self.model._plates.assert_not_called()

    def test_a_valid_alternate_box_survives_priority_for_the_raw_view(self):
        raw = ("plate", (-122, 81, 632, 265, 0.72))
        detail = ("plate", (8, 80, 614, 251, 0.89))
        hits = self.run_views([detail], full=[raw])
        self.assertEqual([h["pass"] for h in hits], ["full"])
        self.assertFalse(hits.plate_edges)
        self.model._plates.assert_not_called()

    def test_a_weak_interior_hint_does_not_spend_the_edge_budget(self):
        self.model.settings.update(detail=False)
        hint = ("proposal", (8, 76, 619, 265, 0.30))
        hits = self.run_views([], full=[hint])
        self.assertEqual(hits.edge_windows, 0)
        self.assertEqual(hits, [])

    def test_high_contrast_patch_needs_a_strong_aligned_retry(self):
        self.frame[184:204, 122:204] = 37
        for x in (130, 142, 149, 170, 182, 198):
            self.frame[187:203, x : x + 3] = 234
        hint = ("proposal", (122, 184, 204, 204, 0.22))
        self.model._panel_views = Mock()
        for row in ([], [("plate", (31, 44, 113, 64, 0.52))], [("plate", (60, 5, 117, 22, 0.99))]):
            hits = self.run_views([], full=[hint], retry=row)
            self.assertFalse(hits)
            self.assertGreaterEqual(hits.focus_windows, 2)
            self.assertLessEqual(hits.focus_windows, 3)
        hits = self.run_views([], full=[hint], retry=[("plate", (31, 44, 113, 64, 0.82))])
        self.assertEqual(hits[0]["pass"], "contrast")
        self.assertEqual(hits[0]["score"], 0.82)
        self.assertEqual(hits[0]["box"], [122, 184, 204, 204])
        self.assertEqual(hits[0]["proposal_score"], 0.22)
        self.model.settings["plate_score"] = 0.90
        hits = self.run_views([], full=[hint], retry=[("plate", (31, 44, 113, 64, 0.82))])
        self.assertFalse(hits)

    def test_matching_bars_on_two_panels_require_review_in_stills_only(self):
        for x in (78, 171):
            self.frame[164:196, x : x + 64] = (164, 101, 37)
            for dx in range(4, 61, 8):
                self.frame[168:192, x + dx : x + dx + 3] = 160
        self.frame = cv2.GaussianBlur(self.frame, (5, 5), 1.25)
        row = ("plate", (77, 163, 146, 194, 0.61))
        face = ("face", (16, 120, 62, 170, 0.82))
        hits = self.run_views([], full=[row, face])
        self.assertEqual([d["kind"] for d in hits], ["face"])
        self.assertEqual(hits.patterns, [[77, 163, 146, 194]])
        self.assertEqual(hits.pattern_hits[0]["pass"], "full")
        self.assertEqual(hits.pattern_hits[0]["score"], 0.61)
        original = self.run_views([], full=[row], still=False)
        self.assertEqual(len(original), 1)
        self.assertFalse(original.patterns)
        self.frame[164:196, 171:235] = 110
        self.assertEqual(len(self.run_views([], full=[row])), 1)

    def test_a_plate_next_to_a_grille_is_not_a_pair_of_matching_grilles(self):
        for x in (78, 171):
            self.frame[164:196, x : x + 64] = (164, 101, 37)
            for dx in range(4, 61, 8):
                self.frame[168:192, x + dx : x + dx + 3] = 200
        row = ("plate", (77, 163, 146, 194, 0.94))
        self.assertEqual(len(self.run_views([], full=[row])), 1)
        self.frame[177:181, 101:118] = 222
        self.frame[164:196, 120:142] = 173
        hits = self.run_views([], full=[("plate", (77, 163, 146, 194, 0.65))])
        self.assertEqual(len(hits), 1)
        self.assertFalse(hits.patterns)

    def test_a_distant_band_cannot_explain_the_original_edge_region(self):
        self.frame[320:332, 130:183] = 60
        for x in range(132, 182, 5):
            self.frame[322:330, x : x + 3] = 97
        edge = ("plate", (-20, 7, 635, 168, 0.55))
        hits = self.run_views([edge], retry=[("plate", (43, 67, 101, 81, 0.91))])
        self.assertEqual(hits[0]["pass"], "detail")
        self.assertEqual(hits.edge_windows, 1)
        self.assertFalse(hits.plate_edges)
        self.assertEqual(hits.focus_windows, 0)

    def test_repeating_detail_must_not_veto_a_vote_when_local_checks_are_incomplete(self):
        band = [222, 182, 316, 189]
        for x in range(230, 310, 16):
            cv2.circle(self.frame, (x, 185), 3, (233, 233, 233), -1)
        with patch("vdc.media.plate_edges.fine_detail", return_value=band):
            hits = self.run_views([self.edge])
            self.assertEqual(hits, [])
            self.assertEqual(len(hits.plate_edges), 1)
            self.assertEqual(hits.focus_windows, 2)
            with patch.object(self.model, "_focus", side_effect=self.use_crop_budget):
                hits = self.run_views([self.edge])
                self.assertEqual(hits[0]["pass"], "detail")
                self.assertFalse(hits.plate_edges)
                self.assertEqual(hits.focus_windows, 3)
            # Weak geometry or an off-centre local model vote still counts as
            # uncertainty. Do not treat a marker row as proof of no plate.
            hits = self.run_views([self.edge], retry=[("plate", (84, 22, 125, 49, 0.82))])
            self.assertEqual(hits[0]["pass"], "detail")
            self.assertFalse(hits.plate_edges)

    @staticmethod
    def use_crop_budget(frame, weak, output):
        output.focus_windows = 2

    def test_one_retry_per_image_and_no_interference_with_other_detections(self):
        self.frame[280:] = 180
        top = ("plate", (-10, 10, 620, 145, 0.55))
        bottom = ("plate", (30, 210, 652, 346, 0.52))
        full = [("face", (7, 35, 43, 79, 0.8)), ("plate", (220, 167, 261, 177, 0.61))]
        hits = self.run_views([top, bottom], full=full)
        self.assertEqual([h["kind"] for h in hits], ["face", "plate"])
        self.assertEqual(len(hits.plate_edges), 2)
        self.model._plates.assert_called_once()

    def test_too_dark_to_judge_texture_keeps_the_original_vote(self):
        self.frame[:] = 9
        self.frame[:120] = 16
        self.assertEqual(len(self.run_views([self.edge])), 1)
        self.model._plates.assert_not_called()

    def test_a_partial_full_view_detection_can_need_the_other_half(self):
        partial = ("plate", (462, 92, 678, 240, 0.93))
        hits = self.run_views([self.edge], full=[partial])
        self.assertEqual([h["pass"] for h in hits], ["full", "detail"])
        self.model._plates.assert_not_called()

    def test_fine_texture_even_in_the_expanded_margin_is_protected(self):
        self.frame[189:199, 596:638] = 68
        for x in range(597, 634, 5):
            self.frame[190:198, x : x + 3] = 105
        hits = self.run_views([self.edge])
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["box"], [0, 60, 590, 268])
        self.assertFalse(hits.plate_edges)
        self.assertLessEqual(self.model._plates.call_count, 3)

    def test_fine_detail_never_accepts_a_remote_or_cut_off_plate(self):
        self.frame[189:199, 450:508] = 68
        for x in range(452, 504, 5):
            self.frame[190:198, x : x + 3] = 109
        hits = self.run_views(
            [self.edge],
            retry=[
                ("plate", (0, 1, 42, 11, 0.94)),
                ("plate", (-3, 48, 89, 61, 0.99)),
                ("plate", (43, 49, 104, 64, 0.43)),
            ],
        )
        self.assertEqual(hits[0]["box"], [0, 60, 590, 268])
        self.assertFalse(hits.plate_edges)
        self.assertEqual(hits.focus_windows, 2)
        self.assertEqual(hits.edge_windows, 1)

    def test_a_local_vote_must_not_replace_a_confirmed_closeup(self):
        self.frame[189:199, 450:508] = 68
        for x in range(452, 504, 5):
            self.frame[190:198, x : x + 3] = 109
        hits = self.run_views([self.edge], retry=[("plate", (78, 80, 227, 149, 0.81))])
        self.assertEqual(hits[0]["box"], [0, 60, 590, 268])
        self.assertEqual(hits.focus_windows, 0)
        self.assertEqual(hits.edge_windows, 1)
        self.model._plates.assert_called_once()

    def test_standard_weak_hint_needs_strong_matching_evidence(self):
        self.model.settings.update(detail=False)
        hint = ("proposal", (-50, 50, 536, 253, 0.33))
        for raw in (
            [],
            [("plate", (87, 75, 216, 152, 0.54))],
            [("plate", (111, 83, 130, 91, 0.98))],
        ):
            hits = self.run_views([], full=[hint], retry=raw)
            self.assertEqual(hits, [])
        hits = self.run_views([], full=[hint], retry=[("plate", (75, 75, 216, 152, 0.82))])
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["pass"], "edge_scale")
        self.assertEqual(hits[0]["box"], [0, 45, 544, 276])
        self.assertEqual(hits[0]["score"], 0.82)

    def test_ambiguous_texture_locations_cannot_displace_an_edge_hit(self):
        for start in (75, 470):
            for x in range(start, start + 48, 5):
                self.frame[204:218, x : x + 3] = 21
        hits = self.run_views([self.edge])
        self.assertEqual(hits[0]["box"], [0, 60, 590, 268])
        self.assertFalse(hits.plate_edges)
        self.assertEqual(hits.focus_windows, 0)

    def test_internal_tile_border_is_not_an_image_border(self):
        self.frame = np.full((512, 1016, 3), 52, np.uint8)
        self.frame[:130] = 160
        self.model._window = Mock(side_effect=[[], [self.edge], *([[]] * 16)])
        self.model._plates = Mock(return_value=[])
        hits = self.model.detect(self.frame)
        self.assertEqual(len(hits), 1)
        self.model._plates.assert_not_called()

    def test_large_still_uses_native_pixels_to_protect_small_text(self):
        self.frame = np.full((720, 1280, 3), 104, np.uint8)
        self.frame[:256] = 162
        self.model.settings["detail"] = False
        edge = ("plate", (-260, 98, 1178, 545, 0.57))
        blank = self.run_views([], full=[edge])
        self.assertEqual(blank, [])
        self.assertEqual(blank.plate_edges[0]["box"], [0, 98, 1178, 545])
        self.frame[292:302, 495:536] = 68
        for x in range(496, 533, 4):
            self.frame[292:302, x : x + 2] = 110
        hits = self.run_views([], full=[edge])
        self.assertEqual(len(hits), 1)
        self.assertFalse(hits.plate_edges)

    def test_high_resolution_strong_single_vote_needs_a_peer_before_grille_review(self):
        self.frame = np.full((720, 1280, 3), 110, np.uint8)
        self.model.settings["detail"] = False
        for x in (256, 388):
            self.frame[258:302, x : x + 88] = (164, 101, 37)
            for dx in range(4, 85, 8):
                self.frame[263:297, x + dx : x + dx + 3] = 238
        first = ("plate", (255, 257, 346, 304, 0.95))
        second = ("plate", (388, 258, 476, 302, 0.94))
        self.assertEqual(len(self.run_views([], full=[first])), 1)
        self.assertEqual(len(self.run_views([], full=[first, second], still=False)), 2)
        # A pair of uncorroborated high scores in the raw view is protected.
        self.assertEqual(len(self.run_views([], full=[first, second])), 2)

    def test_edge_controls_include_both_sides_and_mixed_targets(self):
        inputs = np.zeros((144, 680, 3), np.uint8), np.zeros((200, 200, 3), np.uint8)
        coverage = Counter()
        for suffix, frame, objects in edge_stills.samples(*inputs):
            h, w = frame.shape[:2]
            self.assertIn(suffix, (".jpg", ".png"))
            coverage[tuple(sorted(obj["kind"] for obj in objects))] += 1
            for obj in objects:
                x, y, r, b = obj["box"]
                self.assertTrue(0 <= x < r <= w and 0 <= y < b <= h)
                if len(objects) == 1 and obj["track_id"] == "close":
                    self.assertGreater(r - x, w * 0.9)
                    self.assertTrue((x == 0) ^ (r == w))
        self.assertEqual(coverage, {(): 24, ("plate",): 23, ("face", "plate"): 8})


@unittest.skipUnless(
    MEDIA and os.getenv("VDC_MODEL_DIR") and os.getenv("VDC_FIXTURES"),
    "needs local model and fixture directories",
)
class StillEdgeRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(os.environ["VDC_FIXTURES"])
        for name, digest in FIXTURES.items():
            if file_digest(root / name) != digest:
                raise AssertionError("fixture mismatch")
        cls.model = Detector(Path(os.environ["VDC_MODEL_DIR"]), detail=True)
        cls.plate = _image(root / "cplate.png", output=False)
        portrait = _image(root / "astro.png", output=False)[25:225, 125:325]
        cls.portrait = portrait
        cls.backgrounds = edge_stills.backgrounds(cls.plate, portrait)

    def test_enhancement_does_not_paint_an_empty_road_black(self):
        for name, image in self.backgrounds.items():
            with self.subTest(asset=name):
                hits = self.model.detect(image)
                output, masks = mask(image, hits)
                self.assertEqual(masks, [])
                np.testing.assert_array_equal(image, output)
                self.assertEqual(len(hits.plate_edges), 1)
                self.assertEqual(hits.edge_windows, 1)

    def test_background_variants_and_known_plates_against_the_same_patterns(self):
        standard = Detector(Path(os.environ["VDC_MODEL_DIR"]))
        for i, (_, frame, labels) in enumerate(edge_stills.variations(self.plate, self.portrait)):
            if i not in (67, 100, 171, 194, 256, 294, 322, 354, 390, 418, 434, 446):
                continue
            self.assertEqual(labels, [])
            for model in (standard, self.model):
                with self.subTest(i=i, detail=model.settings["detail"]):
                    self.assertEqual(model.detect(frame), [])
                    positive = frame.copy()
                    positive[74:98, 145:251] = cv2.resize(
                        self.plate, (106, 24), interpolation=cv2.INTER_AREA
                    )
                    _, masks = mask(positive, model.detect(positive))
                    self.assertTrue(
                        covered([145, 74, 251, 98], [m for m in masks if m["kind"] == "plate"])
                    )

    def test_large_plates_crossing_either_border_keep_every_visible_pixel_covered(self):
        for name, image in self.backgrounds.items():
            for i, (_, frame, objects) in enumerate(edge_stills.closeups(self.plate, image)):
                with self.subTest(asset=name, variant=i):
                    self.assert_plate_covered(frame, objects[0]["box"])

    def test_a_weak_big_box_can_be_the_only_protection_for_a_small_or_partial_plate(self):
        samples = edge_stills.hard_positives(self.plate, self.backgrounds)
        for i, (_, frame, objects) in enumerate(samples):
            with self.subTest(sample=i):
                self.assert_plate_covered(frame, objects[0]["box"])

    def test_compact_targets_do_not_require_masking_half_the_photo(self):
        for _, frame, objects in edge_stills.hard_positives(self.plate, self.backgrounds):
            if objects[0]["track_id"] != "tiny":
                continue
            box = objects[0]["box"]
            with self.subTest(box=box):
                hits = self.model.detect(frame)
                _, masks = mask(frame, hits)
                self.assertTrue(covered(box, masks))
                self.assertGreaterEqual(
                    max(iou(d["box"], box) for d in hits if d["kind"] == "plate"), 0.5
                )
                self.assertLess(
                    sum((r - x) * (b - y) for x, y, r, b in (m["box"] for m in masks)),
                    frame.shape[0] * frame.shape[1] / 20,
                )
                self.assertLessEqual(hits.focus_windows + hits.panel_windows, 3)

    def test_unresolved_grey_plate_in_a_dark_scene_gets_a_tighter_view(self):
        _, image, labels = next(islice(edge_stills.paired(self.plate, self.portrait), 77, 78))
        for model in (self.model, Detector(Path(os.environ["VDC_MODEL_DIR"]))):
            with self.subTest(detail=model.settings["detail"]):
                hits = model.detect(image)
                self.assertLessEqual(hits.panel_windows + hits.focus_windows, 3)
                self.assertEqual([h["pass"] for h in hits if h["kind"] == "plate"], ["contrast"])
                _, masks = mask(image, hits)
                for obj in labels:
                    self.assertTrue(
                        covered(obj["box"], [m for m in masks if m["kind"] == obj["kind"]])
                    )

    def test_scaled_backgrounds_and_visible_targets_at_hd_resolutions(self):
        standard = Detector(Path(os.environ["VDC_MODEL_DIR"]))
        for i, (_, frame, labels) in enumerate(edge_stills.resized(self.plate, self.portrait)):
            if i not in (4, 5, 8, 9, 10, 15, 18, 19, 20, 21, 22, 23, 24, 25, 29):
                continue
            with self.subTest(i=i):
                model = self.model if i in (4, 5, 20, 25, 29) else standard
                hits = model.detect(frame)
                if i in (4, 5):
                    self.assertEqual(hits.face_windows, 4)
                    self.assertTrue(hits[0]["context"])
                    self.assertTrue(standard.detect(frame)[0]["context"])
                pixels, masks = mask(frame, hits)
                if not labels:
                    self.assertFalse(masks)
                    self.assertTrue(hits.plate_edges or hits.patterns)
                for obj in labels:
                    x, y, r, b = obj["box"]
                    self.assertTrue(
                        covered(obj["box"], [m for m in masks if m["kind"] == obj["kind"]])
                    )
                    self.assertFalse(pixels[y:b, x:r].any())
                if i == 29:
                    self.assertEqual(len(masks), 2)
                    self.assertEqual(len(hits.pattern_hits), 2)
                self.assertLessEqual(hits.panel_windows + hits.focus_windows, 3)

    def test_standard_empty_and_hard_positive_controls(self):
        standard = Detector(Path(os.environ["VDC_MODEL_DIR"]))
        for image in self.backgrounds.values():
            self.assertEqual(standard.detect(image), [])
        for i, (_, frame, objects) in enumerate(
            edge_stills.hard_positives(self.plate, self.backgrounds)
        ):
            with self.subTest(i=i):
                hits = standard.detect(frame)
                _, masks = mask(frame, hits)
                self.assertTrue(
                    covered(objects[0]["box"], [m for m in masks if m["kind"] == "plate"])
                )
                self.assertLessEqual(hits.focus_windows + hits.panel_windows, 3)

    def assert_plate_covered(self, frame, box):
        x, y, r, b = box
        output, masks = mask(frame, self.model.detect(frame))
        self.assertTrue(covered(box, [m for m in masks if m["kind"] == "plate"]))
        self.assertFalse(output[y:b, x:r].any())
