"""Exercise real codecs and readback with scripted detector responses, no weights."""

import hashlib
import json
import unittest
from fractions import Fraction
from importlib.util import find_spec
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from zlib import crc32

HAS_MEDIA = all(find_spec(name) is not None for name in ("av", "cv2", "numpy", "PIL"))
if HAS_MEDIA:
    import av
    import numpy as np
    from PIL import Image, PngImagePlugin

    from vdc.media import pipeline


def _hit(kind, box):
    return {"kind": kind, "box": box, "origin": "model", "score": 0.9}


def _rows(folder, name):
    return [json.loads(line) for line in (folder / f"{name}.jsonl").read_bytes().splitlines()]


@unittest.skipUnless(HAS_MEDIA, "影像流程测试需安装 media 可选依赖")
class PipelineTests(unittest.TestCase):
    def test_tiny_manual_mask_does_not_clear_gap(self):
        known = _hit("face", [32, 32, 128, 128])
        tiny = {"kind": "face", "box": [112, 112, 144, 144], "origin": "manual"}
        self.assertEqual(len(list(pipeline._gaps([known], [tiny], [known]))), 1)

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / "review"
        (self.folder / "candidate").mkdir(parents=True)
        self.path = self.root / "source.png"
        Image.new("RGB", (96, 64), "white").save(self.path)
        self.model = Mock(settings={"fixture": True})

    def scan(self, *responses):
        kind = "video" if self.path.suffix == ".mp4" else "image"
        self.job = {"inputs": [{"asset_id": "A", "path": self.path.name, "type": kind}]}
        self.sources = {"A": self.path}
        self.hashes = {"A": hashlib.sha256(self.path.read_bytes()).hexdigest()}
        self.model.detect.side_effect = responses
        self.assets = pipeline.scan(self.folder, self.job, self.sources, self.hashes, self.model)
        self.assertEqual(_rows(self.folder, "inventory"), self.assets)
        return self.assets[0]

    def render(self):
        return pipeline.render(self.folder, self.job, self.sources, self.assets, self.model)

    def correction(self, **changes):
        return {
            "asset_id": "A",
            "source_sha256": self.hashes["A"],
            "first_frame": 0,
            "last_frame": 0,
            "kind": "face",
            "box": [20, 20, 32, 32],
            **changes,
        }

    def clip(self):
        self.path = self.root / "sample.mp4"
        with av.open(str(self.path), "w") as container:
            stream = container.add_stream("mpeg4", rate=25)
            stream.width, stream.height, stream.pix_fmt = 96, 64, "yuv420p"
            for index in range(3):
                frame = av.VideoFrame.from_ndarray(
                    np.full((64, 96, 3), 160, dtype=np.uint8), format="bgr24"
                )
                frame.pts, frame.time_base = index, Fraction(1, 25)
                container.mux(stream.encode(frame))
            container.mux(stream.encode())

    def test_orientation_and_masks_follow_display_pixels(self):
        self.path = self.root / "rotated.jpg"
        image = Image.new("RGB", (96, 64), "white")
        image.paste("red", (0, 0, 16, 16))
        exif = Image.Exif()
        exif[274], exif[270] = 6, "PRIVATE_DESCRIPTION"
        image.save(self.path, exif=exif)
        face = _hit("face", [48, 0, 64, 16])
        plate = _hit("plate", [0, 86, 20, 96])
        asset = self.scan([face, plate], [])
        self.assertEqual((asset["width"], asset["height"]), (64, 96))
        self.assertEqual(asset["observed"], {"face_short_px": 16, "plate_short_px": 10})
        source_pixels = self.model.detect.call_args.args[0]
        self.assertGreater(source_pixels[8, 56, 2], 220)
        self.assertLess(source_pixels[8, 56, 0], 25)
        summary, checks = self.render()
        self.assertEqual(summary["counts"]["masks"], 2)
        scope = json.loads((self.folder / "media-scope.json").read_bytes())
        self.assertTrue(scope["review_only"])
        self.assertTrue(scope["assets"]["A"]["input"]["exif_present"])
        self.assertFalse(scope["assets"]["A"]["output"]["exif_present"])
        self.assertEqual(scope["assets"]["A"]["output"]["metadata_entries"], 0)
        self.assertIn("scene_location", scope["manual_review"])
        self.assertNotIn("PRIVATE_DESCRIPTION", str(scope))
        target = self.folder / "candidate" / "A.png"
        self.assertEqual(
            checks["A"]["output_sha256"], hashlib.sha256(target.read_bytes()).hexdigest()
        )
        self.assertEqual(self.hashes["A"], hashlib.sha256(self.path.read_bytes()).hexdigest())
        with Image.open(target) as result:
            self.assertEqual(result.size, (64, 96))
            self.assertFalse(result.getexif())
            self.assertEqual(result.getpixel((56, 8)), (0, 0, 0))
            self.assertEqual(result.getpixel((0, 95)), (0, 0, 0))
            self.assertEqual(result.getpixel((32, 48)), (255, 255, 255))
        masks = _rows(self.folder, "actions")[0]["masks"]
        self.assertEqual([m["box"] for m in masks], [[44, 0, 64, 20], [0, 82, 24, 96]])

    def test_face_reinspection_counts_and_masks_are_independent_of_plates(self):
        from vdc.media.detect import Detections
        from vdc.report import _media

        hits = Detections([{**_hit("face", [22, 22, 47, 49]), "pass": "face_focus"}])
        hits.face_windows = 2
        self.model.settings = {
            "opencv": "test",
            "face_score": 0.65,
            "plate_score": 0.5,
            "detail": False,
            "face_focus": {"version": 1},
        }
        self.scan(hits, [])
        stats, _ = self.render()
        counts = stats["counts"]
        self.assertEqual(counts["face_focus_windows"], 2)
        self.assertEqual(counts["face_focus_hits"], 1)
        self.assertEqual(counts["plate_focus_hits"], 0)
        self.assertEqual(counts["assisted"], 0)
        self.assertEqual(_rows(self.folder, "actions")[0]["masks"][0]["pass"], "face_focus")
        self.assertEqual(_rows(self.folder, "coverage")[0]["face_focus_windows"], 2)
        self.assertEqual(_rows(self.folder, "rechecks")[0]["face_focus_windows"], 0)
        self.assertIn("人脸局部复检 2 个窗口，补充检出 1 个框", "\n".join(_media(stats, "test")))

    def test_plate_edge_review_is_counted_once_without_hiding_policy_evidence(self):
        from vdc.media.detect import Detections
        from vdc.report import _media

        box = [0, 9, 85, 55]
        hint = {**_hit("plate", box), "pass": "detail", "score": 0.52}
        hits = Detections()
        hits.edge_windows = 1
        hits.plate_edges = [hint]
        self.model.settings = {
            "opencv": "test",
            "detail": True,
            "plate_edge": {"version": 1},
            "face_score": 0.65,
            "plate_score": 0.5,
        }
        asset = self.scan(hits, hits)
        stats, checks = self.render()
        self.assertEqual(asset["observed"], {"plate_short_px": 46})
        self.assertEqual(checks["A"]["observed"], asset["observed"])
        for call in self.model.detect.call_args_list:
            self.assertTrue(call.kwargs["still"])
            self.assertFalse(call.kwargs.get("masked"))
        self.assertEqual(stats["counts"]["plate"], 0)
        self.assertEqual(stats["counts"]["plate_edge_windows"], 1)
        self.assertEqual(stats["counts"]["plate_edge_reviews"], 1)
        self.assertEqual(stats["counts"]["possible_residuals"], 0)
        self.assertEqual(_rows(self.folder, "actions")[0]["masks"], [])
        self.assertEqual(_rows(self.folder, "findings")[0]["detections"], [])
        for file in ("coverage", "rechecks"):
            self.assertEqual(_rows(self.folder, file)[0]["plate_edges"], [hint])
        (issue,) = _rows(self.folder, "issues")
        self.assertEqual(issue["plate_edges"], [box])
        self.assertIn("plate_edge_review", issue["reasons"])
        self.assertEqual(stats["review_index"]["A"]["plate_edge_review"]["frames"], 1)
        self.assertIn("车牌贴边大框待核对", "\n".join(_media(stats, "test")))

    def test_edge_check_cannot_downgrade_a_residual_after_masking(self):
        from vdc.media.detect import Detections

        src = Detections([_hit("face", [10, 10, 30, 30])])
        src.plate_edges = [_hit("plate", [0, 8, 78, 43])]
        self.scan(src, [_hit("plate", [0, 8, 78, 43])])
        stats, _ = self.render()
        self.assertTrue(self.model.detect.call_args.kwargs["still"])
        self.assertTrue(self.model.detect.call_args.kwargs["masked"])
        self.assertEqual(stats["counts"]["possible_residuals"], 1)
        (issue,) = _rows(self.folder, "issues")
        self.assertIn("possible_residual", issue["reasons"])
        self.assertIn("plate_edge_review", issue["reasons"])

    def test_edge_check_is_never_enabled_for_video_frames(self):
        self.clip()
        self.scan(*([[]] * 6))
        self.render()
        self.assertEqual([c.kwargs["still"] for c in self.model.detect.call_args_list], [False] * 6)

    def test_plate_edge_rescues_keep_band_margins_and_distinct_provenance(self):
        from vdc.media.detect import Detections
        from vdc.report import _media

        tight = {**_hit("plate", [27, 35, 58, 46]), "pass": "edge_focus", "band": [8, 35, 74, 47]}
        wide = {**_hit("plate", [0, 7, 83, 27]), "pass": "edge_scale"}
        hits = Detections([tight, wide])
        hits.edge_windows = 1
        hits.focus_windows = 2
        self.model.settings.update(opencv="test", detail=False, face_score=0.65, plate_score=0.5)
        self.scan(hits, [])
        stats, _ = self.render()
        self.assertEqual(stats["counts"]["plate_edge_focus_hits"], 1)
        self.assertEqual(stats["counts"]["plate_edge_scale_hits"], 1)
        masks = _rows(self.folder, "actions")[0]["masks"]
        self.assertEqual([m["pass"] for m in masks], ["edge_focus", "edge_scale"])
        self.assertEqual(masks[0]["target"], tight["box"])
        self.assertLessEqual(masks[0]["box"][0], 8)
        self.assertGreaterEqual(masks[0]["box"][2], 74)
        self.assertIn("小车牌局部确认 1 个", "\n".join(_media(stats, "digest")))

    def test_still_face_margin_is_not_reported_as_a_plate_extension(self):
        self.scan([{**_hit("face", [12, 9, 27, 29]), "pass": "detail"}], [])
        stats, _ = self.render()
        self.assertEqual(stats["counts"]["plate_extensions"], 0)
        self.assertEqual(stats["counts"]["face_extensions"], 1)
        (action,) = _rows(self.folder, "actions")
        (mask,) = action["masks"]
        self.assertEqual(mask["face_margin"], "narrow")
        self.assertEqual(mask["base_mask"], [8, 5, 31, 33])
        self.assertEqual(mask["box"], [7, 5, 32, 33])

    def test_plate_reinspection_provenance_survives_render_and_report(self):
        from vdc.media.detect import Detections
        from vdc.report import _media

        hits = Detections(
            [
                {**_hit("plate", [4, 7, 39, 19]), "pass": "focus"},
                {**_hit("plate", [51, 39, 85, 51]), "pass": "directional"},
                {**_hit("plate", [14, 63, 45, 75]), "pass": "lowlight"},
            ]
        )
        hits.focus_windows = 3
        self.model.settings = {
            "opencv": "test",
            "face_score": 0.65,
            "plate_score": 0.50,
            "detail": False,
            "plate_focus": {"version": 1},
        }
        self.scan(hits, [])
        stats, _ = self.render()
        self.assertEqual(stats["counts"]["plate_focus_windows"], 3)
        self.assertEqual(stats["counts"]["plate_focus_hits"], 1)
        self.assertEqual(stats["counts"]["plate_directional_hits"], 1)
        self.assertEqual(stats["counts"]["plate_lowlight_hits"], 1)
        self.assertEqual(stats["counts"]["plate_extensions"], 0)
        self.assertEqual(stats["counts"]["assisted"], 0)
        masks = _rows(self.folder, "actions")[0]["masks"]
        self.assertEqual([item["pass"] for item in masks], ["focus", "directional", "lowlight"])
        self.assertEqual(_rows(self.folder, "coverage")[0]["plate_focus_windows"], 3)
        self.assertEqual(_rows(self.folder, "rechecks")[0]["plate_focus_windows"], 0)
        report = "\n".join(_media(stats, "test-version"))
        self.assertIn("局部复检 3 个窗口", report)
        self.assertIn("方向增强检出 1 个框", report)
        self.assertIn("暗光复检检出 1 个框", report)

    def test_bar_pattern_is_visible_for_review_without_becoming_a_detection(self):
        from vdc.media.detect import Detections
        from vdc.report import _media

        self.model.settings.update(
            opencv="test", detail=True, plate_score=0.5, face_score=0.65, plate_focus={"version": 2}
        )
        hits = Detections()
        hits.patterns = [[12, 15, 82, 32]]
        asset = self.scan(hits, hits)
        stats, _ = self.render()
        self.assertEqual(asset["observed"], {})
        self.assertEqual(stats["counts"]["plate"], 0)
        self.assertEqual(stats["counts"]["masks"], 0)
        self.assertEqual(stats["counts"]["plate_pattern_frames"], 1)
        self.assertEqual(_rows(self.folder, "coverage")[0]["plate_patterns"], hits.patterns)
        issue = _rows(self.folder, "issues")[0]
        self.assertIn("repeated_pattern", issue["reasons"])
        self.assertEqual(issue["plate_patterns"], hits.patterns)
        self.assertEqual(issue["recheck_boxes"], [])
        # Integrity checks regenerate old reports byte for byte.
        self.assertIn(
            "原件有 1 帧的局部复检与重复条纹混淆。相关候选未自动遮盖，请对照原件检查，确认是车牌时补框。",
            _media(stats, "digest"),
        )

    def test_twin_grille_review_preserves_model_evidence_and_policy_dimensions(self):
        from vdc.media.detect import Detections
        from vdc.report import _media

        self.model.settings.update(
            opencv="test",
            detail=True,
            plate_score=0.5,
            face_score=0.65,
            plate_focus={"version": 2},
            plate_still_grilles="twin-v1",
        )
        hits = Detections()
        row = {**_hit("plate", [12, 15, 82, 32]), "pass": "full"}
        hits.patterns = [row["box"]]
        hits.pattern_hits = [row]
        asset = self.scan(hits, hits)
        stats, _ = self.render()
        self.assertEqual(asset["observed"], {"plate_short_px": 17})
        self.assertEqual(stats["counts"]["plate"], 0)
        self.assertEqual(stats["counts"]["masks"], 0)
        self.assertEqual(_rows(self.folder, "coverage")[0]["plate_pattern_hits"], [row])
        self.assertEqual(_rows(self.folder, "rechecks")[0]["plate_pattern_hits"], [row])
        self.assertEqual(_rows(self.folder, "issues")[0]["plate_patterns"], hits.patterns)
        self.assertIn("成对格栅待核对框 1 个", "\n".join(_media(stats, "digest")))

    def test_no_hit_still_flattens_hidden_pixels_and_removes_metadata(self):
        image = Image.new("RGBA", (96, 64), (200, 80, 10, 0))
        image.putpixel((1, 1), (70, 80, 90, 255))
        metadata = PngImagePlugin.PngInfo()
        metadata.add_text("Comment", "PRIVATE_DESCRIPTION")
        image.save(self.path, pnginfo=metadata)
        self.scan([], [])
        summary, _ = self.render()
        self.assertEqual(summary["counts"]["no_hits"], 1)
        self.assertEqual(summary["counts"]["masks"], 0)
        coverage = _rows(self.folder, "coverage")[0]
        self.assertEqual([coverage[k] for k in ("face", "plate")], ["no_hit", "no_hit"])
        self.assertEqual(_rows(self.folder, "findings")[0]["detections"], [])
        self.assertEqual(self.model.detect.call_count, 2)
        with Image.open(self.folder / "candidate" / "A.png") as result:
            self.assertEqual(result.mode, "RGB")
            self.assertEqual(result.getpixel((0, 0)), (255, 255, 255))
            self.assertEqual(result.getpixel((1, 1)), (70, 80, 90))
            self.assertFalse(result.info)

    def test_residuals_remain_separate_from_initial_detections(self):
        plate = _hit("plate", [15, 20, 35, 30])
        self.scan([], [plate])
        summary, checks = self.render()
        self.assertEqual(summary["counts"]["plate"], 0)
        self.assertEqual(summary["counts"]["possible_residuals"], 1)
        self.assertEqual(checks["A"]["observed"], {"plate_short_px": 10})
        self.assertEqual(_rows(self.folder, "rechecks")[0]["detections"], [plate])

    def test_single_frame_gap_then_manual_correction_reuses_only_scan_results(self):
        self.clip()
        first = _hit("face", [20, 20, 30, 30])
        last = _hit("face", [22, 22, 32, 32])
        self.scan([first], [], [last], [], [], [])
        summary, _ = self.render()
        self.assertEqual(summary["counts"]["gap_hints"], 1)
        self.assertEqual(summary["counts"]["masks"], 2)
        coverage = _rows(self.folder, "coverage")
        self.assertEqual([row["relative_seconds"] for row in coverage], ["0", "1/25", "2/25"])
        middle = _rows(self.folder, "actions")[1]
        self.assertEqual(middle["gap_hints"], [{"kind": "face", "box": [20, 20, 32, 32]}])
        self.assertEqual(middle["masks"], [])
        with av.open(str(self.folder / "candidate" / "A.mp4")) as video:
            frame = list(video.decode(video=0))[1].to_ndarray(format="bgr24")
            self.assertGreater(frame[25, 25].min(), 100)

        previous, self.folder = self.folder, self.root / "corrected"
        (self.folder / "candidate").mkdir(parents=True)
        self.job["corrections"] = [self.correction(first_frame=1, last_frame=1)]
        self.model.detect.reset_mock()
        self.model.detect.side_effect = [[], [], []]
        self.assets = pipeline.scan(
            self.folder, self.job, self.sources, self.hashes, self.model, previous=previous
        )
        self.model.detect.assert_not_called()
        self.assertEqual(_rows(self.folder, "findings"), _rows(previous, "findings"))
        summary, checks = self.render()
        self.assertEqual(self.model.detect.call_count, 3)
        self.assertEqual(checks["A"]["readback_frames"], 3)
        scope = json.loads((self.folder / "media-scope.json").read_bytes())
        self.assertEqual(scope["assets"]["A"]["output"]["channels"], {"video": 1})
        self.assertEqual(scope["assets"]["A"]["readback_frames"], 3)
        self.assertEqual(
            scope["manual_review"]["visible_text"]["status"], "not_automatically_checked"
        )
        self.assertEqual(summary["counts"]["manual"], 1)
        self.assertEqual(summary["counts"]["gap_hints"], 0)
        self.assertEqual(summary["counts"]["no_hits"], 1)
        actions = _rows(self.folder, "actions")
        self.assertEqual([a["masks"][0]["origin"] for a in actions], ["model", "manual", "model"])
        with av.open(str(self.folder / "candidate" / "A.mp4")) as video:
            for frame in video.decode(video=0):
                self.assertLessEqual(frame.to_ndarray(format="bgr24")[20:32, 20:32].max(), 32)

    def test_invalid_manual_corrections_fail_before_writing(self):
        self.scan([])
        for change in (
            {"source_sha256": "0" * 64},
            {"first_frame": -1},
            {"last_frame": 1},
            {"first_frame": True},
            {"box": [0, 0, 97, 64]},
            {"box": [0, -1, 96, 64]},
            {"box": [3, 1, 3, 4]},
            {"box": [0, 0, 1.5, 3]},
        ):
            self.job["corrections"] = [self.correction(**change)]
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "人工补框"):
                self.render()
        self.assertFalse((self.folder / "candidate" / "A.png").exists())

    def test_assisted_gap_is_painted_but_remains_flagged_for_review(self):
        self.clip()
        first = _hit("face", [20, 20, 30, 30])
        last = _hit("face", [22, 22, 32, 32])
        self.scan([first], [], [last], [], [], [])
        statistics, _ = pipeline.render(
            self.folder, self.job, self.sources, self.assets, self.model, bridge=1
        )
        self.assertEqual(statistics["counts"]["assisted"], 1)
        self.assertEqual(statistics["counts"]["face"], 2)
        self.assertEqual(statistics["counts"]["gap_hints"], 1)
        action = _rows(self.folder, "actions")[1]
        self.assertEqual(action["masks"][0]["origin"], "gap")
        self.assertEqual(action["masks"][0]["anchors"], [0, 2])
        self.assertEqual(action["masks"][0]["target"], [21, 21, 31, 31])
        self.assertIn("assisted_gap", _rows(self.folder, "issues")[0]["reasons"])
        with av.open(str(self.folder / "candidate/A.mp4")) as video:
            middle = list(video.decode(video=0))[1].to_ndarray(format="bgr24")
            self.assertLessEqual(middle[21:31, 21:31].max(), 32)
        self.job["corrections"] = [self.correction(first_frame=1, last_frame=1)]
        self.model.detect.side_effect = [[], [], []]
        previous, self.folder = self.folder, self.root / "amended"
        (self.folder / "candidate").mkdir(parents=True)
        self.assets = pipeline.scan(
            self.folder, self.job, self.sources, self.hashes, self.model, previous=previous
        )
        stats, _ = pipeline.render(
            self.folder, self.job, self.sources, self.assets, self.model, bridge=1
        )
        self.assertEqual(stats["counts"]["assisted"], 0)
        self.assertEqual(stats["counts"]["gap_hints"], 0)
        self.assertEqual(_rows(self.folder, "actions")[1]["masks"][0]["origin"], "manual")

    def test_narrow_local_hit_cannot_trim_a_previously_protected_margin(self):
        self.clip()
        anchor = _hit("face", [18, 18, 46, 46])
        local = {**_hit("face", [24, 24, 40, 40]), "pass": "face_focus"}
        self.scan([anchor], [local], [anchor], [], [], [])
        stats, _ = pipeline.render(
            self.folder, self.job, self.sources, self.assets, self.model, bridge=1
        )
        self.assertEqual(stats["counts"]["face"], 3)
        self.assertEqual(stats["counts"]["assisted"], 1)
        first, middle, _ = _rows(self.folder, "actions")
        main, saved = middle["masks"]
        self.assertEqual(main["pass"], "face_focus")
        self.assertEqual(main["box"], [16, 16, 48, 48])
        self.assertEqual(saved["box"], first["masks"][0]["box"])
        self.assertEqual(saved["origin"], "gap")
        self.assertEqual(saved["anchors"], [0, 2])

    def test_local_hit_covering_full_motion_margin_needs_no_duplicate_mask(self):
        self.clip()
        anchor = _hit("face", [24, 24, 40, 40])
        local = {**anchor, "pass": "face_focus"}
        self.scan([anchor], [local], [anchor], [], [], [])
        stats, _ = pipeline.render(
            self.folder, self.job, self.sources, self.assets, self.model, bridge=1
        )
        self.assertEqual(stats["counts"]["assisted"], 0)
        self.assertEqual(stats["counts"]["gap_hints"], 0)
        (middle,) = _rows(self.folder, "actions")[1]["masks"]
        self.assertEqual(middle["pass"], "face_focus")

    def test_one_unmasked_pixel_invalidates_readback(self):
        self.scan([_hit("plate", [20, 20, 30, 30])])
        save = Image.Image.save

        def damaged(image, *args, **kwargs):
            image.putpixel((20, 20), (1, 0, 0))
            return save(image, *args, **kwargs)

        with (
            patch.object(Image.Image, "save", damaged),
            self.assertRaisesRegex(ValueError, "遮盖区"),
        ):
            self.render()
        self.assertFalse((self.folder / "checks.json").exists())

    def test_readback_rejects_png_text_after_pixel_data(self):
        self.scan([], [])
        target = self.folder / "candidate" / "A.png"
        save = Image.Image.save

        def with_late_comment(image, *args, **kwargs):
            save(image, *args, **kwargs)
            # PNG allows text just before IEND. Pillow only exposes it after load().
            data = target.read_bytes()
            payload = b"tEXtComment\0PRIVATE_DESCRIPTION"
            chunk = pack(">I", len(payload) - 4) + payload + pack(">I", crc32(payload))
            target.write_bytes(data[:-12] + chunk + data[-12:])

        with (
            patch.object(Image.Image, "save", with_late_comment),
            self.assertRaisesRegex(ValueError, "附加信息"),
        ):
            self.render()
        self.assertFalse((self.folder / "checks.json").exists())

    def test_failure_is_never_recorded_as_empty_detection(self):
        with self.assertRaisesRegex(ValueError, "模拟推理失败"):
            self.scan(ValueError("模拟推理失败"))
        self.assertFalse(_rows(self.folder, "coverage"))
        self.assertFalse(_rows(self.folder, "findings"))

    def test_rejects_missing_misaligned_and_extra_findings(self):
        self.scan([])
        findings = self.folder / "findings.jsonl"
        original = findings.read_bytes()
        misaligned = json.dumps({"asset_id": "A", "frame": 1, "detections": []}).encode()
        for data in (b"", misaligned, original * 2):
            findings.write_bytes(data)
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.render()
        self.assertFalse((self.folder / "checks.json").exists())

    def test_rejects_mislabeled_or_animated_images(self):
        image = Image.new("RGB", (96, 64), "white")
        image.save(self.path, format="JPEG")
        with self.assertRaises(ValueError):
            self.scan([])
        image.save(self.path, save_all=True, append_images=[Image.new("RGB", image.size, "red")])
        with self.assertRaises(ValueError):
            self.scan([])
        self.model.detect.assert_not_called()
