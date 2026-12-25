"""A partial plate can be detected without being completely covered."""

import io
import json
import os
import tempfile
import unittest
from collections import Counter
from fractions import Fraction
from importlib.util import find_spec
from itertools import islice
from pathlib import Path
from unittest.mock import Mock, patch

from vdc.files import file_digest
from vdc.media.geometry import covered

MEDIA = all(find_spec(dep) for dep in ("av", "numpy", "cv2", "PIL"))
if MEDIA:
    import numpy as np
    from PIL import Image

    from vdc.media import pipeline
    from vdc.media.demo import FIXTURES
    from vdc.media.detect import Detector
    from vdc.media.fixtures import SUITES
    from vdc.media.video import VideoInfo, open_video, write_video


def mask(frame, hits):
    h, w = frame.shape[:2]
    asset = {
        "asset_id": "A",
        "frames": 1,
        "type": "image",
        "width": w,
        "height": h,
        "output": "A.png",
    }
    findings = io.StringIO(json.dumps({"frame": 0, "asset_id": "A", "detections": hits}))
    actions = io.StringIO()
    (pixels,) = pipeline._mask([frame.copy()], asset, [], findings, actions, Counter(), 0)
    return pixels, json.loads(actions.getvalue())["masks"]


def plate(box):
    return {"kind": "plate", "box": box, "origin": "model", "score": 0.76}


@unittest.skipUnless(MEDIA, "requires the media extra")
class PlateMaskTests(unittest.TestCase):
    def test_jpeg_control_keeps_truth_geometry_for_both_image_sets(self):
        from . import plate_stills

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / "cplate.png"
            Image.new("RGB", (300, 64), (50, 68, 131)).save(image)
            with patch.dict(FIXTURES, {image.name: file_digest(image)}):
                for mode in (False, True):
                    base = root / f"base-{mode}"
                    output = root / f"compressed-{mode}"
                    name = "challenges" if mode else "samples"
                    sample = getattr(plate_stills, name)
                    with patch.object(
                        plate_stills, name, lambda im, gen=sample: islice(gen(im), 2)
                    ):
                        plate_stills.generate(base, root, challenge=mode)
                        plate_stills.generate(output, root, challenge=mode, jpeg_quality=55)
                    first = (base / "truth.jsonl").read_text().splitlines()
                    second = (output / "truth.jsonl").read_text().splitlines()
                    self.assertEqual(len(first), 2)
                    for a, b in zip(first, second, strict=True):
                        old, new = json.loads(a), json.loads(b)
                        self.assertEqual(old["asset_id"], new["asset_id"])
                        self.assertEqual(old["objects"], new["objects"])
                        path = output / (new["asset_id"] + ".jpg")
                        self.assertEqual(file_digest(path), new["source_sha256"])
                        self.assertNotEqual(old["source_sha256"], new["source_sha256"])
                with self.assertRaises(ValueError):
                    plate_stills.generate(root / "bad", root, jpeg_quality=0)

    def test_additional_controls_include_tilt_low_color_and_lookalikes(self):
        from .plate_stills import challenges

        seen = Counter()
        for _, frame, labels in challenges(np.full((90, 360, 3), 171, np.uint8)):
            seen.update([labels[0]["track_id"] if labels else "empty"])
            if labels:
                x, y, r, b = labels[0]["box"]
                self.assertTrue(0 <= x < r <= frame.shape[1] and 0 <= y < b <= frame.shape[0])
        self.assertEqual(seen, {"tilt": 8, "mono": 8, "middle": 8, "empty": 8})

    def test_still_controls_cover_mixed_codecs_and_unmarked_backgrounds(self):
        from .plate_stills import samples

        records = list(samples(np.full((90, 360, 3), 171, np.uint8)))
        self.assertEqual(len(records), 40)
        self.assertEqual(Counter(ext for ext, _, _ in records), {".png": 20, ".jpg": 20})
        self.assertEqual(sum(not labels for _, _, labels in records), 8)
        for _, frame, labels in records:
            self.assertEqual(frame.shape, (456, 760, 3))
            for item in labels:
                x, y, r, b = item["box"]
                self.assertTrue(0 <= x < r <= 760 and 0 <= y < b <= 456)

    def test_plate_control_clip_has_two_distinct_tracks_and_empty_backgrounds(self):
        from vdc.cli import parser

        self.assertIn("plates", SUITES)
        args = parser().parse_args(["media-demo", "out", "--fixtures", "dir", "--suite", "plates"])
        _, w, h, _, generate = SUITES[args.suite]
        labels = []
        for i, frame in enumerate(generate(None, np.zeros((100, 360, 3), np.uint8), labels)):
            self.assertEqual(frame.shape, (h, w, 3))
            self.assertEqual(len(labels[i]), len({o["track_id"] for o in labels[i]}))
            for target in labels[i]:
                self.assertEqual(target["kind"], "plate")
                x, y, r, b = target["box"]
                self.assertTrue(0 <= x < r <= w and 0 <= y < b <= h)
        self.assertEqual(Counter(map(len, labels)), {0: 16, 1: 32, 2: 16})

    def test_partial_plate_preserves_model_box_and_covers_visible_edge(self):
        for color in ((173, 20, 26), (30, 142, 26), (12, 156, 172)):
            for side in ("left", "right"):
                with self.subTest(color=color, side=side):
                    frame = np.full((96, 192, 3), 124, np.uint8)
                    frame[34:50, 75:119] = color
                    frame[47:50, 45:119] = color
                    if side == "right":
                        frame = frame[:, ::-1, :]
                    box = [75, 34, 119, 50] if side == "left" else [73, 34, 117, 50]
                    expected = [45, 34, 119, 50] if side == "left" else [73, 34, 147, 50]
                    pixels, masks = mask(frame, [plate(box)])
                    self.assertEqual(masks[0]["target"], box)
                    self.assertTrue(covered(expected, masks))
                    self.assertFalse(pixels[34:50, expected[0] : expected[2]].any())
                    self.assertTrue(pixels[45, 12].any())
                    self.assertTrue(pixels[45, 172].any())

    def test_uniform_background_and_separated_neighbor_do_not_widen_masks(self):
        frame = np.full((90, 220, 3), (210, 38, 30), np.uint8)
        hit = plate([85, 27, 131, 43])
        for uniform in (True, False):
            if not uniform:
                frame[:, 65:85] = 128
                frame[:, 131:151] = 128
            _, masks = mask(frame, [hit])
            self.assertEqual(masks[0]["box"], [75, 23, 141, 47])

    def test_unconnected_color_at_the_other_end_of_a_column_is_ignored(self):
        frame = np.full((90, 220, 3), 85, np.uint8)
        frame[27:35, 85:131] = (210, 38, 30)
        frame[39:43, 50:85] = (210, 38, 30)
        _, masks = mask(frame, [plate([85, 27, 131, 43])])
        self.assertEqual(masks[0]["box"], [75, 23, 141, 47])

    def test_side_support_is_computed_before_any_other_mask_is_written(self):
        frame = np.full((90, 220, 3), 85, np.uint8)
        frame[27:43, 50:131] = (210, 38, 30)
        other = {"kind": "face", "box": [71, 14, 87, 51], "origin": "model"}
        hit = plate([85, 27, 131, 43])
        a, masks = mask(frame, [other, hit])
        b, swapped = mask(frame, [hit, other])
        self.assertEqual(masks[1], swapped[0])
        self.assertEqual(masks[1]["base_mask"], [75, 23, 141, 47])
        self.assertTrue(np.array_equal(a, b))

    def test_manual_region_and_achromatic_boxes_keep_the_base_mask(self):
        hit = plate([85, 27, 131, 43])
        frame = np.full((90, 220, 3), 85, np.uint8)
        for value, origin in ((230, "model"), ((25, 162, 200), "manual")):
            frame[27:43, 50:131] = value
            hit["origin"] = origin
            _, masks = mask(frame, [hit])
            self.assertNotIn("side_support", masks[0])

    def test_confirmed_side_keeps_evidence_one_row_beyond_model_box(self):
        frame = np.full((90, 220, 3), 85, np.uint8)
        frame[25:43, 85:131] = (210, 38, 30)
        frame[41:43, 49:131] = (210, 38, 30)
        hit = {**plate([85, 25, 131, 42]), "pass": "side", "panel": [49, 25, 131, 43]}
        _, masks = mask(frame, [hit])
        self.assertEqual(masks[0]["target"], hit["box"])
        self.assertTrue(covered(hit["panel"], masks))
        self.assertEqual(masks[0]["pass"], "side")
        self.assertEqual(masks[0]["base_mask"], [75, 21, 141, 46])


@unittest.skipUnless(MEDIA, "requires the media extra")
class FocusTests(unittest.TestCase):
    def setUp(self):
        self.model = Detector.__new__(Detector)
        self.model.settings = {"detail": False, "plate_score": 0.75}
        self.frame = np.zeros((384, 640, 3), np.uint8)

    def detect(self, proposals, options):
        with (
            patch.object(self.model, "_window", return_value=proposals),
            patch.object(self.model, "_plates", return_value=options) as scan,
        ):
            result = self.model.detect(self.frame)
        self.assertEqual(result.focus_windows, scan.call_count)
        return result

    def test_standard_mode_revisits_directional_blur_only_for_plates(self):
        model = self.model
        model.face = Mock()
        model.face.detect.return_value = (1, None)
        self.frame[27:-27, 200:255] = 188
        with patch.object(
            model, "_plates", side_effect=[[], [("plate", (40, 50, 121, 70, 0.81))]]
        ) as calls:
            result = model.detect(self.frame)
        self.assertEqual(calls.call_count, 2)
        self.assertEqual(model.face.detect.call_count, 1)
        self.assertEqual(result[0]["pass"], "directional")

    def test_dark_retry_requires_local_failure_and_agreement_with_a_valid_seed(self):
        hint = [("proposal", (7, 210, 80, 226, 0.38))]
        self.frame[:] = 36
        self.frame[30:100] = 68
        raw = self.frame.copy()
        results = [
            ("plate", (7, 210, 80, 226, 0.66)),  # still below the configured score
            ("plate", (14, 210, 82, 226, 0.79)),
            ("plate", (304, 153, 385, 178, 0.97)),  # unrelated
        ]
        with (
            patch.object(self.model, "_window", return_value=hint),
            patch.object(self.model, "_plates", side_effect=[[], results]) as scan,
        ):
            found = self.model.detect(self.frame)
        self.assertEqual(scan.call_count, 2)
        view, threshold = scan.call_args.args
        self.assertEqual((view.shape, view.min(), view.max()), (self.frame.shape, 0, 255))
        self.assertEqual(threshold, 0.75)
        self.assertTrue(np.array_equal(raw, self.frame))
        self.assertEqual(found.focus_windows, 2)
        self.assertEqual([d["pass"] for d in found], ["lowlight"])
        self.assertEqual(found[0]["proposal_score"], 0.38)
        self.assertEqual(found[0]["box"], [14, 210, 82, 226])
        self.assertEqual(self.detect([], []), [])
        self.assertEqual(self.detect(hint, [("plate", (9, 112, 81, 128, 0.85))]).focus_windows, 1)

    def test_dark_retry_skips_flat_bright_and_already_enhanced_views(self):
        hint = [("proposal", (7, 210, 80, 226, 0.38))]
        for high, detail in ((40, False), (205, False), (68, True)):
            self.frame[:] = 36
            self.frame[30:100] = high
            self.model.settings["detail"] = detail
            self.assertEqual(self.detect(hint, []).focus_windows, 1)

    def test_no_duplicate_plate_inference_for_unchanged_auxiliary_view(self):
        self.model.settings["detail"] = True
        self.model.face = Mock()
        self.model.face.detect.return_value = (1, None)
        with patch.object(self.model, "_plates", return_value=[]) as calls:
            self.assertEqual(self.model.detect(self.frame), [])
        self.assertEqual(self.model.face.detect.call_count, 2)
        self.assertEqual(calls.call_count, 1)

    def test_no_directional_pass_after_an_existing_plate_hit(self):
        model = self.model
        model.face = Mock()
        model.face.detect.return_value = (1, None)
        self.frame[27:-27, 200:255] = 188
        with patch.object(
            model, "_plates", return_value=[("plate", (40, 50, 121, 70, 0.88))]
        ) as calls:
            result = model.detect(self.frame)
        self.assertEqual(calls.call_count, 1)
        self.assertEqual(result[0]["pass"], "full")

    def test_two_weak_plates_share_one_crop_and_remain_distinct(self):
        a, b = (20, 50, 60, 65), (74, 52, 112, 66)
        result = self.detect(
            [("proposal", (*a, 0.3)), ("proposal", (*b, 0.24))],
            [
                ("plate", (*b, 0.79)),
                ("plate", (*a, 0.85)),
                ("plate", (*b, 0.8)),
                ("plate", (190, 55, 245, 68, 0.94)),
            ],
        )
        self.assertEqual(result.focus_windows, 1)
        self.assertEqual([row["box"] for row in result], [list(a), list(b)])
        self.assertEqual([row["score"] for row in result], [0.85, 0.8])
        self.assertTrue(all(row["pass"] == "focus" for row in result))

    def test_sub_stride_edge_hint_still_needs_in_bounds_confirmation(self):
        self.model.face = Mock()
        self.model.face.detect.return_value = (1, None)

        def proposals(crop, threshold):
            if crop.shape == self.frame.shape:
                # Only the first hint is both small in the network input and
                # mostly inside the frame. None qualifies as a detection.
                hints = [(-3, 34, 42, 44), (497, 27, 580, 60), (610, 290, 669, 300)]
                return [("plate", (*box, 0.05)) for box in hints if threshold <= 0.05]
            self.assertEqual(threshold, 0.75)
            return [("plate", (9, 33, 53, 45, 0.92))]

        with patch.object(self.model, "_plates", side_effect=proposals):
            result = self.model.detect(self.frame)
        self.assertEqual(result.focus_windows, 1)
        self.assertEqual([r["box"] for r in result], [[9, 33, 53, 45]])
        self.assertEqual(result[0]["pass"], "focus")
        self.assertEqual(result[0]["proposal_score"], 0.05)

    def test_weak_or_off_target_crop_hit_is_not_an_observation(self):
        a = (20, 50, 60, 65)
        result = self.detect(
            [("proposal", (*a, 0.3))],
            [
                ("plate", (*a, 0.71)),
                ("plate", (190, 55, 245, 68, 0.94)),
                ("oversized", (-100, 0, 460, 60, 0.9)),
                ("plate", (-1, 50, 60, 65, 0.91)),
            ],
        )
        self.assertEqual(result, [])
        self.assertEqual(result.oversized, 1)

    def test_distant_plate_does_not_prevent_focus_and_coordinates_are_absolute(self):
        result = self.detect(
            [("plate", (15, 30, 75, 45, 0.84)), ("proposal", (551, 320, 605, 334, 0.23))],
            [("plate", (231, 176, 285, 190, 0.84))],
        )
        self.assertEqual([row["pass"] for row in result], ["full", "focus"])
        self.assertEqual(result[1]["box"], [551, 320, 605, 334])
        self.assertEqual(result[1]["window"], [320, 144, 640, 384])

    def test_crops_are_bounded_and_a_strong_duplicate_never_triggers_one(self):
        from vdc.media.plates import MAX_CROPS

        a = (20, 50, 60, 65)
        result = self.detect([("plate", (*a, 0.85)), ("proposal", (*a, 0.42))], [])
        self.assertEqual(result.focus_windows, 0)
        props = [
            ("proposal", (x, y, x + 36, y + 11, 0.33))
            for x in range(0, 600, 53)
            for y in range(0, 360, 69)
        ]
        self.assertEqual(self.detect(props, []).focus_windows, MAX_CROPS)


@unittest.skipUnless(MEDIA, "requires the media extra")
class OcclusionTests(unittest.TestCase):
    def setUp(self):
        self.model = Detector.__new__(Detector)
        self.model.settings = {"detail": False, "plate_score": 0.75}
        self.frame = np.full((360, 640, 3), 108, np.uint8)

    def panel(self, x, y=120, hue=(166, 20, 15), text=True):
        self.frame[y : y + 20, x : x + 34] = hue
        if text:
            for n in (5, 15, 25):
                self.frame[y + 4 : y + 16, x + n : x + n + 4] = 226
            # Non-periodic cross strokes distinguish text from a grille.
            self.frame[y + 8 : y + 12, x + 4 : x + 19] = 226

    def detect(self, predicted, full=()):
        original = self.frame.copy()
        with (
            patch.object(self.model, "_window", return_value=full),
            patch.object(self.model, "_plates", return_value=predicted) as scan,
        ):
            found = self.model.detect(self.frame)
        self.assertTrue(np.array_equal(original, self.frame))
        return found, scan

    def test_interrupted_plate_requires_both_sides_and_maps_to_original_pixels(self):
        self.panel(210)
        self.panel(266)
        from vdc.media.occlusion import views

        (view,) = views(self.frame, [])
        left, top, right, bottom = view.window
        self.assertEqual(view.gap, [244, 266])
        self.assertEqual(view.image(self.frame).shape, (bottom - top, right - left - 22, 3))
        good = (210 - left, 120 - top, 300 - left - 22, 140 - top)
        one_side = (210 - left, 120 - top, 243 - left, 140 - top)
        self.assertEqual(self.detect([("plate", (*one_side, 0.98))])[0], [])
        self.assertEqual(self.detect([("plate", (*good, 0.70))])[0], [])
        hits, calls = self.detect([("plate", (*good, 0.92))])
        self.assertEqual(calls.call_count, 1)
        self.assertEqual(hits[0]["box"], [210, 120, 300, 140])
        self.assertEqual(hits[0]["pass"], "split")
        self.assertEqual(hits[0]["gap_columns"], [244, 266])
        pixels, masks = mask(self.frame, hits)
        self.assertFalse(pixels[120:140, 210:300].any())
        self.assertEqual(masks[0]["pass"], "split")

    def test_unrelated_panels_cannot_be_used_as_a_single_plate(self):
        self.panel(210)
        for kwargs in ({"y": 131}, {"hue": (20, 150, 20)}, {"text": False}):
            self.frame[:, 260:] = 108
            self.panel(266, **kwargs)
            self.assertEqual(self.detect([])[1].call_count, 0)
        self.panel(266)
        existing = [("plate", (210, 120, 244, 140, 0.94))]
        self.assertEqual(self.detect([], existing)[1].call_count, 0)
        self.panel(322)
        self.assertEqual(self.detect([])[1].call_count, 0)

    def test_plate_like_color_is_not_enough_to_create_a_detection(self):
        self.panel(210)
        self.panel(266)
        for response in ([], [("plate", (8, 12, 58, 32, 0.98))]):
            found, calls = self.detect(response)
            self.assertEqual(calls.call_count, 1)
            self.assertEqual(found, [])

    def test_local_passes_share_one_frame_budget(self):
        from vdc.media.occlusion import MAX_VIEWS
        from vdc.media.plates import MAX_CROPS

        for y in (21, 143, 252):
            self.panel(210, y)
            self.panel(266, y)
        weak = [("proposal", (x, 39, x + 47, 50, 0.25)) for x in (5, 186, 312, 527)]
        found, calls = self.detect([], weak)
        self.assertEqual(found.panel_windows, MAX_VIEWS)
        self.assertEqual(found.panel_windows + found.focus_windows, MAX_CROPS)
        self.assertEqual(calls.call_count, MAX_CROPS)

    def test_high_contrast_mono_panel_only_prompts_the_model(self):
        self.frame[140:160, 205:300] = 44
        self.frame[145:156, 212:290:5] = 205
        self.frame[148:152, 232:268] = 218
        found, tried = self.detect([])
        self.assertEqual(tried.call_count, 1)
        self.assertEqual(found, [])
        from vdc.media.occlusion import views

        (view,) = views(self.frame, [])
        x, y, _, _ = view.window
        confirmed, _ = self.detect([("plate", (205 - x, 140 - y, 300 - x, 160 - y, 0.91))])
        self.assertEqual(confirmed[0]["pass"], "contrast")
        self.assertEqual(confirmed[0]["box"], [205, 140, 300, 160])

    def test_regular_bars_flag_auxiliary_votes_but_keep_existing_detections(self):
        from vdc.media.occlusion import views

        for start in (210, 266):
            self.panel(start, text=False)
            for offset in range(2, 33, 6):
                self.frame[123:137, start + offset : start + offset + 2] = 234
        (view,) = views(self.frame, [])
        x, y, _, _ = view.window
        found, _ = self.detect([("plate", (210 - x, 120 - y, 278 - x, 140 - y, 0.96))])
        self.assertEqual(found, [])
        self.assertEqual(found.patterns, [[210, 120, 300, 140]])
        existing = [("plate", (210, 120, 300, 140, 0.92))]
        found, _ = self.detect([], existing)
        self.assertEqual(found[0]["pass"], "full")
        self.assertEqual(found.patterns, [])

    def test_repeating_bars_in_a_weak_candidate_crop_are_sent_to_review(self):
        self.frame[52:70, 42:125] = (144, 65, 13)
        self.frame[54:68, 44:123:5] = 232
        found, _ = self.detect(
            [("plate", (42, 52, 125, 70, 0.96))], [("proposal", (42, 52, 125, 70, 0.18))]
        )
        self.assertEqual(found, [])
        self.assertEqual(found.patterns, [[42, 52, 125, 70]])

    def test_resized_search_restores_native_coordinates_for_large_images(self):
        from vdc.media.occlusion import views

        self.panel(210)
        self.panel(266)
        large = np.repeat(np.repeat(self.frame, 4, axis=0), 4, axis=1)
        (view,) = views(large, [])
        self.assertEqual(view.panel, [840, 480, 1200, 560])
        self.assertEqual(view.gap, [976, 1064])
        x, y, _, _ = view.window
        self.assertEqual(view.restore([840 - x, 480 - y, 1112 - x, 560 - y]), view.panel)


@unittest.skipUnless(
    MEDIA and os.getenv("VDC_MODEL_DIR") and os.getenv("VDC_FIXTURES"),
    "needs local model and fixture directories",
)
class PlateVideoTests(unittest.TestCase):
    def test_encoded_occlusion_and_small_initial_plate(self):
        fixtures = Path(os.environ["VDC_FIXTURES"])
        images = []
        for filename, expected in FIXTURES.items():
            self.assertEqual(file_digest(fixtures / filename), expected)
            with Image.open(fixtures / filename) as image:
                images.append(np.asarray(image.convert("RGB"))[:, :, ::-1].copy())
        for suite, start, stop in (
            ("stress", 16, 32),
            ("variation", 0, 12),
            ("plates", 0, 2),
            ("baseline", 40, 44),
        ):
            with self.subTest(suite=suite), tempfile.TemporaryDirectory() as tmp:
                detail = suite in ("stress", "variation")
                detector = Detector(Path(os.environ["VDC_MODEL_DIR"]), detail=detail)
                folder = Path(tmp)
                src, dest = folder / "source.mp4", folder / "result.mp4"
                _, w, h, fps, generate = SUITES[suite]
                info = VideoInfo(w, h, Fraction(fps), 1)
                truth = []
                samples = generate(images[0][25:225, 125:325], images[1], truth)
                write_video(src, info, islice(samples, stop))
                with open_video(src) as (_, frames):
                    pixels = list(frames)[start:]
                actions, findings = io.StringIO(), io.StringIO()
                for i, frame in enumerate(pixels):
                    hits = detector.detect(frame)
                    self.assertTrue(all(d["score"] >= 0.5 for d in hits if d["kind"] == "plate"))
                    findings.write(
                        json.dumps({"frame": i, "asset_id": "A", "detections": hits}) + "\n"
                    )
                findings.seek(0)
                asset = {
                    "asset_id": "A",
                    "frames": len(pixels),
                    "type": "video",
                    "output": "A.mp4",
                    "width": w,
                    "height": h,
                }
                # Any miss here must be visible even if temporal interpolation
                # could hide it in an end-to-end video comparison.
                masked = pipeline._mask(pixels, asset, [], findings, actions, Counter(), 0)
                write_video(dest, info, masked)
                actions.seek(0)
                missed = []
                with open_video(dest, output=True) as (_, decoded):
                    for i, (frame, row, labels) in enumerate(
                        zip(decoded, actions, truth[start:stop], strict=True), start
                    ):
                        masks = [m for m in json.loads(row)["masks"] if m["kind"] == "plate"]
                        if suite == "plates":
                            self.assertEqual([m.get("pass") for m in masks], ["focus"])
                        if suite == "baseline":
                            self.assertEqual([m.get("pass") for m in masks], ["split"])
                        for obj in labels:
                            if obj["kind"] != "plate":
                                continue
                            x, y, r, b = obj["box"]
                            if not covered(obj["box"], masks) or frame[y:b, x:r].max() > 32:
                                missed.append(i)
                self.assertEqual(missed, [])
