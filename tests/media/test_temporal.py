"""Geometric interpolation is a provisional review aid, not a detection."""

import unittest

from vdc.media.temporal import sequence


def mark(x, y=10, w=24, h=18, kind="face"):
    return {"kind": kind, "box": [x, y, x + w, y + h], "score": 0.8, "origin": "model"}


class TemporalTests(unittest.TestCase):
    def proposals(self, frames, limit=4):
        return [hints for prev, cur, nxt, hints in sequence(iter(frames), limit)]

    def test_interpolates_up_to_limit_with_direction_and_anchor_evidence(self):
        frames = [[mark(2)], [mark(10)], [], [], [], [], [mark(50)], [mark(58)]]
        guesses = self.proposals(frames)
        for index in (2, 3, 4, 5):
            (hit,) = guesses[index]
            self.assertEqual(hit["kind"], "face")
            self.assertEqual(hit["box"], mark(2 + 8 * index)["box"])
            self.assertEqual(hit["anchors"], [1, 6])
        for limit in (0, 1, 2, 3):
            self.assertFalse(any(self.proposals(frames, limit)))

    def test_no_open_ended_extrapolation_or_invented_track(self):
        self.assertFalse(any(self.proposals([[], [], [], [], []])))
        self.assertFalse(any(self.proposals([[mark(1)], [], [], [mark(12)]])))
        self.assertFalse(any(self.proposals([[], [mark(1)], [mark(3)], [], []])))
        self.assertFalse(any(self.proposals([[mark(1)], [], [mark(5, kind="plate")]])))
        self.assertFalse(any(self.proposals([[mark(1)], [], [mark(2, w=60, h=70)]])))
        self.assertFalse(any(self.proposals([[mark(1)], [mark(2)], [], [], [mark(300)]])))

    def test_no_ambiguous_assignment(self):
        self.assertFalse(any(self.proposals([[mark(1)], [], [mark(2), mark(10)]])))
        self.assertFalse(any(self.proposals([[mark(1), mark(9)], [], [mark(3)]])))
        self.assertFalse(any(self.proposals([[mark(1)], [mark(5)], [mark(9)]])))

    def test_single_missing_frame_and_independent_tracks(self):
        left = [mark(1), mark(120, kind="plate")]
        right = [mark(6), mark(121, kind="plate")]
        rows = list(sequence(iter([left, [], right]), 1))
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0][:3], ([], left, []))
        self.assertEqual(rows[1][:3], (left, [], right))
        self.assertEqual(rows[2][:3], ([], right, []))
        self.assertEqual([r["box"] for r in rows[1][3]], [[3, 10, 28, 28], [120, 10, 145, 28]])

    def test_plate_ending_at_cut_cannot_borrow_new_tracks_anchor(self):
        # The last two observations already agree with each other. A disjoint
        # track disappearing at a scene change is not evidence of a gap.
        frames = [
            [mark(10, y=40, w=100, h=30, kind="plate")],
            [mark(40, y=40, w=100, h=30, kind="plate")],
            [mark(170, y=65, w=70, h=20, kind="plate")],
            [mark(155, y=64, w=70, h=20, kind="plate")],
        ]
        self.assertTrue(any(self.proposals(frames[:2] + [[]] + frames[3:])))
        self.assertFalse(any(self.proposals(frames)))

    def test_split_view_is_local_only_and_cannot_extend_a_track(self):
        a = mark(10, kind="plate")
        b = mark(18, kind="plate")
        self.assertTrue(any(self.proposals([[a], [], [b]])))
        self.assertFalse(any(self.proposals([[{**a, "pass": "split"}], [], [b]])))
        self.assertFalse(any(self.proposals([[a], [], [{**b, "pass": "split"}]])))

    def test_partial_local_face_must_not_replace_or_seed_an_interpolation(self):
        left, right = mark(10), mark(22)
        partial = {**mark(16, w=15), "pass": "face_focus"}
        expected = self.proposals([[left], [], [right]])
        self.assertTrue(expected[1])
        self.assertEqual(self.proposals([[left], [partial], [right]]), expected)
        self.assertFalse(any(self.proposals([[partial], [], [right]])))
        self.assertFalse(any(self.proposals([[left], [], [partial]])))
        # The local detection itself is still visible for masking.
        self.assertEqual(list(sequence([[left], [partial], [right]], 1))[1][1], [partial])

    def test_memory_bounded_stream(self):
        consumed = []

        def frames():
            for i in range(10000):
                consumed.append(i)
                yield []

        seq = sequence(frames(), 4)
        next(seq)
        self.assertLessEqual(len(consumed), 7)
        self.assertEqual(sum(1 for _ in seq), 9999)
        self.assertEqual(len(consumed), 10000)
        for bad in (-1, 7, True, 1.5):
            with self.assertRaises(ValueError):
                list(sequence(iter([]), bad))
