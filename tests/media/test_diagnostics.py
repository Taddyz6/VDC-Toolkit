import unittest

from vdc.media.diagnostics import ReviewIndex


def masks(*kinds):
    return [{"kind": k, "origin": "model"} for k in kinds]


class IssueIndexTests(unittest.TestCase):
    def test_other_visible_target_does_not_obscure_loss_of_a_second_plate(self):
        index = ReviewIndex()
        self.assertEqual(index.changes("A", 0, masks("plate", "face", "plate")), [])
        row = masks("face", "plate") + [
            {"kind": "plate", "origin": "gap"},
            {"kind": "plate", "origin": "manual"},
        ]
        for i in (1, 2, 3):
            (item,) = index.changes("A", i, row)
            self.assertEqual(item, {"kind": "plate", "before": 2, "now": 1, "start": 1})
        self.assertEqual(index.changes("A", 4, masks("face", "plate", "plate")), [])
        self.assertEqual(index.changes("B", 0, []), [])

    def test_does_not_assume_tracks_never_leave_the_picture(self):
        index = ReviewIndex()
        index.changes("A", 0, masks("face"))
        for i in range(1, 13):
            self.assertTrue(index.changes("A", i, []))
        self.assertFalse(index.changes("A", 13, []))

    def test_report_is_bounded_and_carries_range_counts(self):
        index = ReviewIndex()
        for i in range(120):
            index.add("A", i, ["gap" if i % 2 else "no_mask", "count_drop"])
        index.add("B", 3, ["possible_residual", "assisted_gap"])
        report = index.summary
        self.assertEqual(report["A"]["count_drop"], {"frames": 120, "ranges": [[0, 119]]})
        self.assertEqual(report["A"]["gap"]["frames"], 60)
        self.assertEqual(len(report["A"]["gap"]["ranges"]), 8)
        self.assertEqual(report["B"]["possible_residual"]["ranges"], [[3, 3]])
