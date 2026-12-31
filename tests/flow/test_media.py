"""The four-stage flow scans and edits real encodings with no review database."""

import io
import os
import unittest
from fractions import Fraction
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from vdc.flow import media
from vdc.flow.errors import FlowError

MEDIA = all(find_spec(name) for name in ("cv2", "numpy", "PIL", "av"))
if MEDIA:
    import av
    import numpy as np
    from PIL import Image, PngImagePlugin

    from vdc.media.video import open_video


def hit(kind, *box, **extra):
    return {"kind": kind, "box": list(box), "origin": "model", "score": 0.85, **extra}


def options(rows, action="mask", **kwargs):
    return [{**rows[0], "action": "clear", **kwargs}, *({**r, "action": action} for r in rows[1:])]


def video(path):
    with av.open(str(path), "w") as out:
        out.metadata["title"] = "PRIVATE_TITLE"
        screen = out.add_stream("mpeg4", rate=25)
        screen.width, screen.height, screen.pix_fmt = 192, 112, "yuv420p"
        sound = out.add_stream("aac", rate=48000)
        sound.layout = "mono"
        chunk = av.AudioFrame.from_ndarray(
            np.zeros((1, 4800), dtype=np.float32), format="fltp", layout="mono"
        )
        chunk.sample_rate = 48000
        chunk.pts = 0
        out.mux(sound.encode(chunk))
        out.mux(sound.encode())
        for i in range(3):
            frame = av.VideoFrame.from_ndarray(
                np.full((112, 192, 3), 80 + i * 60, dtype=np.uint8), format="rgb24"
            )
            frame.pts, frame.time_base = i, Fraction(1, 25)
            out.mux(screen.encode(frame))
        out.mux(screen.encode())


class BoxValidationTests(unittest.TestCase):
    def test_coordinate_contract_without_optional_packages(self):
        facts = {"width": 320, "height": 240, "frames": 2}
        region = {"box": [0, 0, 320, 240], "kind": "other", "first_frame": 0, "last_frame": 1}
        media.validate_boxes([region], facts)
        for invalid in (
            None,
            {},
            True,
            [{"text": 1}],
            [None],
            [region] * 101,
            [{**region, "box": [0, 0, 320.0, 240]}],
            [{**region, "kind": ["other"]}],
            [{**region, "first_frame": True}],
            [{**region, "last_frame": 2}],
        ):
            with self.assertRaises(FlowError):
                media.validate_boxes(invalid, facts)


@unittest.skipUnless(MEDIA, "requires media extras")
class FlowMediaTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "private.png"
        self.out = self.root / "masked.png"
        info = PngImagePlugin.PngInfo()
        info.add_text("camera", "PRIVATE_ID")
        Image.new("RGB", (192, 112), "white").save(self.path, pnginfo=info)
        self.model = Mock()
        self.model.detect.return_value = []
        self.detector = patch("vdc.media.pipeline.detector", return_value=self.model)
        self.detector.start()
        self.addCleanup(self.detector.stop)

    def test_relabel_and_expand_use_original_target_and_strip_metadata(self):
        self.model.detect.side_effect = [
            [hit("face", 30, 30, 50, 50), hit("plate", 96, 70, 154, 98)],
            [],
            [],
        ]
        events = []
        state, rows = media.scan(self.path, self.root, events.append)
        self.assertEqual(events, [1])
        self.assertEqual([r["label"] for r in rows], ["media", "face", "plate"])
        self.assertEqual(rows[0]["facts"]["plate_short_px"], 28)
        self.assertNotIn("PRIVATE", str(rows))
        preview, boxes = media.preview(state)
        self.assertNotIn(b"PRIVATE", preview)
        self.assertEqual(boxes[0], {"kind": "face", "box": [30, 30, 50, 50]})
        choices = options(rows)
        media.apply(state, choices, self.out)
        with Image.open(self.out) as out:
            self.assertFalse(out.info)
            self.assertEqual(out.getpixel((45, 45)), (0, 0, 0))
            self.assertEqual(out.getpixel((24, 45)), (255, 255, 255))
        self.assertNotIn(b"PRIVATE", self.out.read_bytes())
        choices[1].update(label="plate", action="expand")
        choices[2].update(label="face")
        second = self.root / "second.png"
        media.apply(state, choices, second)
        with Image.open(second) as out:
            self.assertEqual(out.getpixel((24, 45)), (0, 0, 0))
            self.assertEqual(out.getpixel((112, 80)), (0, 0, 0))
            self.assertEqual(out.getpixel((15, 5)), (255, 255, 255))
        self.assertEqual(self.model.detect.call_count, 3)
        self.assertIn(b"PRIVATE", self.path.read_bytes())

    def test_expand_plate_edge_does_not_require_raw_proposal_metadata(self):
        edge = hit("plate", 0, 40, 45, 62, **{"pass": "edge_focus", "band": [0, 35, 60, 64]})
        self.model.detect.side_effect = [[edge], []]
        state, rows = media.scan(self.path, self.root)
        media.apply(state, options(rows, "expand"), self.out)
        with Image.open(self.out) as out:
            self.assertEqual(out.getpixel((73, 53)), (0, 0, 0))

    def test_jpeg_rotation_and_manual_box_are_in_display_coordinates(self):
        path = self.root / "a.jpg"
        exif = Image.Exif()
        exif[274], exif[270] = 6, "PRIVATE_ID"
        Image.new("RGB", (96, 64), "white").save(path, exif=exif)
        state, rows = media.scan(path, self.root)
        facts = rows[0]["facts"]
        self.assertEqual((facts["width"], facts["height"]), (64, 96))
        self.assertIn("未检出", rows[0]["reason"])
        correction = {"box": [8, 72, 50, 95], "kind": "text", "first_frame": 0, "last_frame": 0}
        media.apply(state, options(rows, boxes=[correction]), self.out)
        with Image.open(io.BytesIO(media.result_preview(self.out))) as out:
            self.assertEqual(out.size, (64, 96))
            self.assertEqual(out.getpixel((10, 75)), (0, 0, 0))
            self.assertEqual(out.getpixel((10, 30)), (255, 255, 255))
        with Image.open(self.out) as out:
            self.assertFalse(out.getexif())

    def test_video_seek_gap_bridge_manual_interval_audio_and_metadata(self):
        path = self.root / "clip.mp4"
        video(path)
        box = hit("face", 40, 45, 60, 67)
        self.model.detect.side_effect = [[box], [], [box], [], [], []]
        events = []
        state, rows = media.scan(path, self.root, events.append)
        self.assertEqual(events, [1, 2, 3])
        self.assertEqual(rows[1]["count"], 2)
        self.assertEqual(rows[0]["facts"]["duration"], "3/25")
        self.assertTrue(rows[0]["facts"]["audio"])
        for i in (2, 0, 1):
            preview, boxes = media.preview(state, i)
            self.assertEqual(len(boxes), int(i != 1))
            with Image.open(io.BytesIO(preview)) as frame:
                self.assertAlmostEqual(frame.getpixel((50, 55))[0], 80 + i * 60, delta=6)
        events.clear()
        out = self.root / "redacted.mp4"
        add = {"box": [124, 42, 154, 60], "kind": "text", "first_frame": 1, "last_frame": 2}
        media.apply(state, options(rows, boxes=[add]), out, events.append)
        self.assertEqual(events, list(range(1, 7)))
        self.assertNotIn(b"PRIVATE", out.read_bytes())
        with open_video(out, output=True) as (info, frames):
            self.assertEqual(info.streams, 1)
            self.assertEqual(info.fps, Fraction(25))
            for i, pixels in enumerate(frames):
                self.assertLessEqual(pixels[45:67, 40:60].max(), 32)
                self.assertEqual(pixels[42:60, 124:154].max() <= 32, i > 0)
                with Image.open(io.BytesIO(media.result_preview(out, i))) as thumb:
                    self.assertAlmostEqual(thumb.getpixel((8, 8))[0], 80 + i * 60, delta=6)
        for invalid in (-1, True, 3):
            with self.assertRaises(FlowError):
                media.preview(state, invalid)
            with self.assertRaises(FlowError):
                media.result_preview(out, invalid)

    def test_residual_never_publishes_and_allows_correction(self):
        self.model.detect.side_effect = [[], [hit("plate", 10, 10, 60, 28)], []]
        state, rows = media.scan(self.path, self.root)
        with self.assertRaisesRegex(FlowError, "补框"):
            media.apply(state, options(rows), self.out)
        self.assertEqual(list(self.root.iterdir()), [self.path])
        fix = {"box": [10, 10, 60, 28], "kind": "plate", "first_frame": 0, "last_frame": 0}
        media.apply(state, options(rows, boxes=[fix]), self.out)
        self.assertTrue(self.out.is_file())

    def test_invalid_policy_boxes_and_overwrites_are_rejected(self):
        self.model.detect.side_effect = [[hit("face", 1, 10, 25, 32)]]
        state, rows = media.scan(self.path, self.root)
        baseline = options(rows)
        box = {"box": [10, 12, 73, 49], "kind": "text", "first_frame": 0, "last_frame": 0}
        invalid = [
            [],
            baseline[:1],
            options(rows, "keep"),
            options(rows, "clear"),
            [{**baseline[0], "action": "keep"}, baseline[1]],
            [baseline[0], {**baseline[1], "original": "plate"}],
            [baseline[0], {**baseline[1], "boxes": [box]}],
        ]
        for bad in (
            {"kind": "invalid"},
            {"kind": []},
            {"box": [1.25, 0, 5, 6]},
            {"box": [1, 0, 5, 6, 7]},
            {"first_frame": -1},
            {"first_frame": 0.0},
            {"last_frame": None},
            {"box": "nope"},
            {"first_frame": True},
            {"last_frame": 1},
            {"box": [0, 0, 0, 1]},
            {"box": [0, 5, 195, 88]},
            {"box": [False, 1, 2, 3]},
            {"source_sha256": "bogus"},
        ):
            invalid.append(options(rows, boxes=[{**box, **bad}]))
        invalid.append(options(rows, boxes=[box] * 101))
        for choices in invalid:
            with self.subTest(choices=len(choices)), self.assertRaises(FlowError):
                media.apply(state, choices, self.out)
        self.assertFalse(self.out.exists())
        for target in (self.path, self.root / "out.jpg"):
            with self.assertRaises(FlowError):
                media.apply(state, baseline, target)
        self.assertEqual(self.model.detect.call_count, 1)

    def test_changed_source_blocked_and_interrupted_render_never_visible(self):
        state, rows = media.scan(self.path, self.root)

        def stop(_):
            raise InterruptedError("PRIVATE_FOLDER")

        with self.assertRaises(FlowError) as exc:
            media.apply(state, options(rows), self.out, stop)
        self.assertNotIn("PRIVATE", str(exc.exception))
        self.assertFalse(self.out.exists())
        self.path.write_bytes(b"new content")
        with self.assertRaises(FlowError):
            media.preview(state)
        with self.assertRaises(FlowError):
            media.apply(state, options(rows), self.out)
        self.assertFalse(self.out.exists())

    def test_no_unsafe_error_details_or_unsupported_extensions(self):
        with patch("vdc.media.pipeline.detector", side_effect=ValueError("PRIVATE_MODEL")):
            with self.assertRaisesRegex(FlowError, "模型") as exc:
                media.scan(self.path, self.root)
            self.assertNotIn("PRIVATE", str(exc.exception))
        for ext in ("png", "mp4", "mov", "txt"):
            path = self.root / f"PRIVATE_FILE.{ext}"
            path.write_bytes(b"PRIVATE_BYTES")
            with self.assertRaises(FlowError) as exc:
                media.scan(path, self.root)
            self.assertNotIn("PRIVATE", str(exc.exception))


@unittest.skipUnless(
    MEDIA and os.getenv("VDC_MODEL_DIR") and os.getenv("VDC_FIXTURES"),
    "requires CPU weights and synthetic fixtures",
)
class FlowMediaIntegration(unittest.TestCase):
    def test_actual_cpu_image_and_video_rechecked(self):
        from vdc.workbench.samples import example

        fixtures, models = Path(os.environ["VDC_FIXTURES"]), Path(os.environ["VDC_MODEL_DIR"])
        for kind in ("image", "video"):
            with self.subTest(kind=kind), TemporaryDirectory() as tmp:
                ext, data = example(kind, fixtures)
                path = Path(tmp) / ("a." + ext)
                path.write_bytes(data)
                state, rows = media.scan(path, models)
                self.assertEqual({r["label"] for r in rows}, {"media", "plate", "face"})
                output = Path(tmp) / ("result." + ext)
                media.apply(state, options(rows), output)
                for i in {0, rows[0]["facts"]["frames"] - 1}:
                    _, boxes = media.preview(state, i)
                    self.assertEqual({b["kind"] for b in boxes}, {"face", "plate"})
                    with Image.open(io.BytesIO(media.result_preview(output, i))) as frame:
                        for b in boxes:
                            self.assertLessEqual(np.asarray(frame.crop(b["box"])).max(), 32)
                self.assertEqual(path.read_bytes(), data)
