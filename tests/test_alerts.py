"""Exact scale warnings are not decisions on the other conditions of a rule."""

import unittest
from datetime import date
from fractions import Fraction

from vdc.grading.alerts import indicators
from vdc.grading.cumulative import Batch, summarize


def measure(key, count, *, limits=None, near=80, **other):
    row = {"total": count, **other}
    return indicators({key: row}, limits or {}, near)[key]


class ScaleAlerts(unittest.TestCase):
    def test_boundary_and_watch_lines_use_integer_ceil_and_different_inequalities(self):
        for key, threshold in (
            ("domestic_people", 100001),
            ("outbound_ytd_people", 1000000),
            ("domestic_vehicles", 100000),
            ("source_images", 10000000),
        ):
            warn = (threshold * 80 + 99) // 100
            for actual, status in (
                (warn - 1, "below"),
                (warn, "near"),
                (threshold - 1, "near"),
                (threshold, "reached"),
            ):
                with self.subTest(key=key, actual=actual):
                    data = measure(key, actual)
                    self.assertEqual(data["rule"]["limit"], threshold)
                    self.assertEqual(data["rule"]["near"], warn)
                    self.assertEqual(data["level"], status)
                    self.assertEqual(data["rule"]["level"], status)
                    self.assertEqual(data["rule"]["remaining"], threshold - actual)
        self.assertIsNone(measure("vehicles", 200000)["rule"])
        self.assertEqual(measure("vehicles", 200000)["level"], "count")

    def test_internal_watch_cannot_relax_or_change_rule_condition(self):
        key = "domestic_people"
        early = measure(key, 3, limits={key: 3})
        self.assertEqual(early["internal"]["level"], "reached")
        self.assertEqual(early["rule"]["level"], "below")
        self.assertEqual(early["level"], "reached")
        high = measure(key, 100001, limits={key: 500000})
        self.assertEqual(high["internal"]["level"], "below")
        self.assertEqual(high["rule"]["level"], "reached")
        self.assertEqual(high["level"], "reached")
        self.assertEqual(measure("vehicles", 3, near=75, limits={"vehicles": 4})["level"], "near")

    def test_duration_comparisons_use_seconds_and_reveal_ambiguous_repeats(self):
        key = "source_real_hours"
        self.assertEqual(measure(key, 7199999.9999999)["level"], "near")
        self.assertEqual(measure(key, 7200000)["level"], "reached")
        self.assertEqual(measure(key, 5760000)["value"], 1600)
        self.assertEqual(measure(key, 5759999.999)["level"], "below")
        self.assertEqual(measure(key, 1.8, limits={key: 0.0005})["internal"]["level"], "reached")
        a = Batch("video", video=("v", Fraction(3600000)))
        rows = summarize([a], a, date(2026, 1, 1))["rows"]
        alert = indicators(rows, {}, 80)[key]
        self.assertEqual(alert["value"], 2000)
        self.assertEqual(alert["unique"], 1000)
        self.assertEqual(alert["level"], "reached")
        self.assertTrue(alert["uncertain"])
        self.assertIn("重", alert["reason"])
        self.assertNotIn("options", alert)

    def test_partial_counts_never_report_clear_or_manufacture_zero(self):
        key = "domestic_people"
        unknown = measure(key, 0, partial=True)
        self.assertEqual(unknown["level"], "review")
        self.assertIsNone(unknown["value"])
        self.assertIsNone(unknown["rule"]["remaining"])
        near = measure(key, 99999, partial=True)
        self.assertEqual(near["level"], "near")
        self.assertTrue(near["uncertain"])
        self.assertEqual(measure(key, 2, partial=True)["level"], "review")
        self.assertEqual(measure(key, 100001, partial=True)["level"], "reached")
        self.assertEqual(measure("outbound_ytd_people", 0)["value"], 0)
        self.assertEqual(measure("outbound_ytd_people", 0)["level"], "below")
