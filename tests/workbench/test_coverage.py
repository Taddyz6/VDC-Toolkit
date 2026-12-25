import itertools
import random
import unittest

from vdc.workbench.coverage import check_location, progress, record
from vdc.workbench.records import Conflict


def task(frames, kind="video"):
    return {
        "kind": kind,
        "revision": "a" * 64,
        "state": "BUSINESS",
        "generation": 1,
        "handlers": {"business": "biz", "compliance": "legal"},
        "plan": {"assets": [{"id": f"A{i:03}", "frames": n} for i, n in enumerate(frames, 1)]},
    }


def window(start, stop, total):
    return {
        "revision": "a" * 64,
        "total": total,
        "start": start,
        "frames": [{"index": i} for i in range(start, stop)],
    }


class PreviewWindowTests(unittest.TestCase):
    def test_random_seek_overlap_matches_exact_integer_set(self):
        rng = random.Random(216)
        for total in (1, 23, 24, 25, 121, 719):
            meta = task([total])
            loaded = set()
            for start in [rng.randrange(total) for _ in range(70)] + list(range(0, total, 24)):
                stop = min(total, start + 24)
                payload = window(start, stop, total)
                meta["read_windows"], c = record(meta, "biz", "A001", payload)
                loaded.update(range(start, stop))
                self.assertEqual(c["loaded"], len(loaded))
                self.assertEqual(c["complete"], len(loaded) == total)
                missing = set(range(total)) - loaded
                if missing:
                    self.assertEqual(c["next"], {"asset": "A001", "start": min(missing)})
                else:
                    self.assertIsNone(c["next"])
            self.assertEqual(meta["read_windows"]["ranges"], {"A001": [[0, total]]})

    def test_twenty_four_prefetched_frames_cannot_clear_a_longer_video(self):
        meta = task([49])
        meta["read_windows"], first = record(meta, "biz", "A001", window(0, 24, 49))
        self.assertEqual(first["next"], {"asset": "A001", "start": 24})
        meta["read_windows"], last = record(meta, "biz", "A001", window(48, 49, 49))
        self.assertEqual(last["loaded"], 25)
        check_location(meta, "biz", {"asset": "A001", "index": 48})
        with self.assertRaises(ValueError):
            check_location(meta, "biz", {"asset": "A001", "index": 47})
        with self.assertRaises(ValueError):
            check_location(meta, "biz", {"asset": "A002", "index": 0})
        for rev in ({"generation": 2}, {"revision": "b" * 64}):
            self.assertEqual(progress(meta | rev, "biz")["loaded"], 0)
        self.assertEqual(progress(meta | {"state": "COMPLIANCE"}, "legal")["loaded"], 0)
        with self.assertRaises(Conflict):
            progress(meta, "legal")

    def test_all_images_required_regardless_of_order(self):
        for order in itertools.permutations(["A001", "A002", "A003"]):
            meta = task([1, 1, 1], kind="image")
            for n, key in enumerate(order, 1):
                meta["read_windows"], c = record(meta, "biz", key, window(0, 1, 1))
                self.assertEqual((c["unit"], c["loaded"], c["complete"]), ("images", n, n == 3))
                self.assertEqual(progress(meta, "biz"), c)
            self.assertIsNone(c["next"])

    def test_missing_or_out_of_order_frames_do_not_earn_credit(self):
        meta = task([49])
        for broken in (
            window(24, 24, 49),
            window(40, 51, 49),
            window(0, 1, 1),
            window(2, 4, 49) | {"start": 1},
            window(0, 3, 49) | {"revision": "b" * 64},
        ):
            with self.assertRaises(Conflict):
                record(meta, "biz", "A001", broken)
        self.assertEqual(progress(meta, "biz")["loaded"], 0)
