"""Generated pixel and audio fixtures exercise actual PyAV muxing and decoding."""

import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

try:
    import av
    import numpy as np
except ImportError:
    av = None

if av:
    from vdc.media.video import VideoInfo, open_video, write_video


@unittest.skipUnless(av, "视频测试需安装 PyAV 和 NumPy")
class VideoTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.output = self.folder / "out.mp4"

    def fixture(
        self,
        suffix="mp4",
        *,
        audio=False,
        rotate=False,
        double=False,
        rate=Fraction(25),
        times=(0, 1, 2, 3, 4, 5, 6),
    ):
        path = self.folder / ("source." + suffix)
        with av.open(str(path), "w") as dest:
            dest.metadata["title"] = "PRIVATE_TEST_TITLE"
            streams = [dest.add_stream("mpeg4", rate=rate) for _ in range(2 if double else 1)]
            for stream in streams:
                stream.width, stream.height = 96, 64
                stream.pix_fmt = "yuv420p"
                stream.metadata["handler_name"] = "PRIVATE_TEST_CAMERA"
                if rotate:
                    stream.set_display_rotation(90)
            if audio:
                sound = dest.add_stream("aac", rate=48000)
                sound.layout = "mono"
                tone = np.sin(np.arange(4096) / 9).astype(np.float32)[None, :]
                audio_frame = av.AudioFrame.from_ndarray(tone, format="fltp", layout="mono")
                audio_frame.sample_rate = 48000
                audio_frame.pts = 0
                dest.mux(sound.encode(audio_frame))
                dest.mux(sound.encode())
            for t in times:
                frame = av.VideoFrame.from_ndarray(
                    np.full((64, 96, 3), 120 + 10 * t, dtype=np.uint8), format="bgr24"
                )
                frame.pts = t
                frame.time_base = 1 / rate
                for stream in streams:
                    dest.mux(stream.encode(frame))
            for stream in streams:
                dest.mux(stream.encode())
        return path

    @staticmethod
    def consume(path):
        with open_video(path) as (_, frames):
            return sum(1 for _ in frames)

    def test_audio_and_source_metadata_are_not_copied(self):
        path = self.fixture(audio=True)
        original = path.read_bytes()
        with av.open(str(path)) as source:
            self.assertEqual(source.metadata["title"], "PRIVATE_TEST_TITLE")
            self.assertTrue(any(np.any(f.to_ndarray()) for f in source.decode(audio=0)))

        def masked(frames):
            for frame in frames:
                frame[16:48, 16:48] = 0
                yield frame

        source_inventory, output_inventory = {}, {}
        with open_video(path, inventory=source_inventory) as (info, frames):
            self.assertEqual(info, VideoInfo(96, 64, Fraction(25), 2))
            self.assertEqual(write_video(self.output, info, masked(frames)), 7)
        with open_video(self.output, output=True, inventory=output_inventory) as (info, frames):
            self.assertEqual(info, VideoInfo(96, 64, Fraction(25), 1))
            covered = list(frames)
        self.assertEqual(source_inventory["channels"], {"video": 1, "audio": 1})
        self.assertEqual(output_inventory["channels"], {"video": 1})
        self.assertGreater(source_inventory["metadata_entries"], 0)
        self.assertNotIn("PRIVATE_TEST", str(source_inventory))
        self.assertEqual(len(covered), 7)
        for i, frame in enumerate(covered):
            self.assertTrue(frame.flags.c_contiguous)
            self.assertLessEqual(frame[20:44, 20:44].max(), 5)
            self.assertAlmostEqual(float(frame[:8, :8].mean()), 120 + 10 * i, delta=12)
        self.assertNotIn(b"PRIVATE_TEST", self.output.read_bytes())
        self.assertEqual(original, path.read_bytes())

    def test_fractional_fps_and_common_formats(self):
        rate = Fraction(30000, 1001)
        for fmt in ("mp4", "mov", "avi", "mkv"):
            with self.subTest(fmt=fmt):
                path = self.fixture(fmt, rate=rate)
                dest = self.folder / (fmt + "-out.mp4")
                with open_video(path) as (info, frames):
                    self.assertEqual(info.fps, rate)
                    self.assertEqual(write_video(dest, info, frames), 7)
                with open_video(dest) as (info, frames):
                    self.assertEqual(info.fps, rate)
                    self.assertEqual(sum(1 for _ in frames), 7)

    def test_rejects_changed_timestamps(self):
        with self.assertRaisesRegex(ValueError, "时间戳|帧率"):
            self.consume(self.fixture(times=(0, 1, 2, 4, 5, 6, 7)))

    def test_rejects_multiple_cameras_and_rotation(self):
        with self.assertRaisesRegex(ValueError, "单路"):
            self.consume(self.fixture(double=True))
        with self.assertRaisesRegex(ValueError, "旋转"):
            self.consume(self.fixture(rotate=True))

    def test_rejects_corrupt_or_truncated_files(self):
        path = self.fixture()
        for payload in (path.read_bytes()[:-200], b"not a video"):
            with self.subTest(size=len(payload)), self.assertRaises(ValueError) as err:
                path.write_bytes(payload)
                self.consume(path)
            self.assertNotIn(str(path), str(err.exception))

    def test_incomplete_output_not_retained(self):
        info = VideoInfo(96, 64, Fraction(25), 1)

        def interrupted():
            yield np.zeros((64, 96, 3), dtype=np.uint8)
            raise ValueError("停在第 2 帧")

        for frames in (
            [],
            interrupted(),
            [np.zeros((64, 96, 3), dtype=np.float32)],
            [np.zeros((64, 48, 3), dtype=np.uint8)],
        ):
            with self.assertRaises(ValueError):
                write_video(self.output, info, frames)
            self.assertFalse(self.output.exists())

    def test_existing_output_is_never_overwritten(self):
        self.output.write_bytes(b"existing")
        with self.assertRaises(ValueError):
            write_video(self.output, VideoInfo(96, 64, Fraction(25), 1), [])
        self.assertEqual(self.output.read_bytes(), b"existing")

    def test_rejects_incompatible_dimensions(self):
        with self.assertRaises(ValueError):
            VideoInfo(95, 63, Fraction(25), 1)
