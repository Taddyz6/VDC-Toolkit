"""Check browser frame positions against a complete sequential decode."""

import tempfile
import unittest
from fractions import Fraction
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch


@unittest.skipUnless(find_spec("av") and find_spec("cv2"), "Optional video dependencies required")
class WindowTests(unittest.TestCase):
    def setUp(self):
        import numpy as np

        from vdc.media.video import VideoInfo, open_video, write_video

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "frames.mp4"
        info = VideoInfo(240, 120, Fraction(30000, 1001), 1)
        images = (np.full((120, 240, 3), 2 * i, dtype=np.uint8) for i in range(102))
        write_video(self.path, info, images)
        self.shape = {"width": 240, "height": 120, "fps": str(info.fps), "frames": 102}
        self.data, self.pts, timing = [], {}, {}
        with open_video(self.path, timing=timing) as (_, frames):
            for i, f in enumerate(frames):
                self.data.append(f)
                self.pts[i] = (timing["pts"], timing["time_base"])

    def test_first_middle_last_and_fractional_rate(self):
        from vdc.workbench.video import exact_window

        for lo, hi in ((0, 24), (45, 69), (96, 102), (101, 102)):
            for source in (True, False):
                points = {i: self.pts[i] for i in range(lo, hi)} if source else None
                with (
                    self.subTest(lo=lo, source=source),
                    patch("vdc.workbench.video._sequential", side_effect=AssertionError),
                ):
                    decoded = list(exact_window(self.path, self.shape, lo, hi, points))
                    self.assertEqual(len(decoded), hi - lo)
                    for i, frame in enumerate(decoded, lo):
                        self.assertTrue((frame == self.data[i]).all())

    def test_no_seek_index_falls_back_without_relabeling(self):
        from vdc.workbench.video import exact_window

        with patch("vdc.workbench.video._indexed", return_value=iter(())):
            decoded = list(exact_window(self.path, self.shape, 20, 44, None))
            self.assertEqual(len(decoded), 24)
            self.assertTrue((decoded[0] == self.data[20]).all())
            self.assertTrue((decoded[-1] == self.data[43]).all())

    def test_reject_bad_shape_bounds_or_unmatched_pts(self):
        from vdc.workbench.video import exact_window

        for shape, lo, hi, points in (
            (self.shape, 100, 105, None),
            (self.shape, -1, 2, None),
            (self.shape, 0, 25, None),
            (self.shape | {"width": 222}, 7, 8, None),
            (self.shape, 7, 8, {}),
            (self.shape, 7, 8, {7: (self.pts[7][0] + 1, self.pts[7][1])}),
        ):
            with self.subTest(lo=lo, points=points), self.assertRaises(ValueError):
                list(exact_window(self.path, shape, lo, hi, points))
