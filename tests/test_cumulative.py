"""Synthetic sets only. No identifier is an input to a rule or report."""

import unittest
from datetime import date
from fractions import Fraction

from vdc.grading.cumulative import Batch, summarize

DAY = date(2026, 3, 9)


def service(links, *, covered=True, outbound=None):
    return Batch(
        "service",
        vehicles=frozenset(a for a, _ in links),
        people=frozenset(b for _, b in links),
        links=frozenset(links),
        covered=covered,
        outbound=outbound,
    )


class CumulativeTests(unittest.TestCase):
    def test_union_against_all_earlier_batches_and_new_relations(self):
        a = service([("A", "p"), ("B", "q")], outbound="2025-12-31")
        b = service([("C", "r")], outbound="2026-01-01")
        c = service([("A", "p"), ("B", "r"), ("B", "s")], outbound="2026-03-09")
        summary = summarize([a, b], c, DAY)
        rows = summary["rows"]
        self.assertEqual(rows["vehicles"]["total"], 3)
        self.assertEqual(rows["vehicles"]["overlap"], 2)
        self.assertEqual(rows["domestic_people"]["total"], 4)
        self.assertEqual(rows["domestic_people"]["added"], 1)
        self.assertEqual(rows["outbound_ytd_people"]["total"], 3)
        self.assertEqual(rows["outbound_ytd_people"]["before"], 1)
        self.assertEqual(rows["outbound_ytd_people"]["options"], {"total": 3})
        self.assertEqual(summary["links"]["repeated"], 1)
        self.assertEqual(summary["links"]["multi_people"], 1)
        self.assertEqual(summary["links"]["multi_vehicles"], 1)
        self.assertEqual(summary["links"]["shared"], 2)
        self.assertNotIn("linked_person", rows)
        self.assertNotIn("domestic_vehicles", rows)
        self.assertNotIn("'p'", str(summary))

    def test_incomplete_is_not_zero_and_dates_are_not_upload_times(self):
        item = service([("A", "a")], outbound="2026-02-01")
        for value in (None, "2026-03-10", "invalid"):
            with self.subTest(value=value):
                other = service([("B", "b")], outbound=value)
                rows = summarize([other], item, DAY)["rows"]
                self.assertEqual(rows["domestic_people"]["options"], {"total": 2})
                self.assertFalse(rows["outbound_ytd_people"]["options"])
        other = service([("B", "b")], covered=False, outbound="internal")
        rows = summarize([other], item, DAY)["rows"]
        self.assertFalse(rows["domestic_people"]["options"])
        self.assertEqual(rows["outbound_ytd_people"]["options"], {"total": 1})
        self.assertEqual(
            summarize([], other, DAY)["rows"]["outbound_ytd_people"]["options"], {"total": 0}
        )
        self.assertFalse(summarize([], service([]), DAY)["rows"]["domestic_people"]["options"])

    def test_no_row_sum_no_shared_vehicle_inference_and_no_yearly_reset_for_subjects(self):
        old = service([("A", "a")], outbound="2025-12-31")
        new = Batch("service", vehicles={"A", "B"}, covered=False)
        summary = summarize([old], new, DAY)
        self.assertEqual(summary["links"]["shared"], 1)
        self.assertEqual(summary["links"]["seen_with_id"], 1)
        self.assertEqual(summary["rows"]["domestic_people"]["total"], 1)
        self.assertFalse(summary["rows"]["domestic_people"]["options"])
        self.assertFalse(summary["rows"]["outbound_ytd_people"]["options"])

    def test_media_keeps_gross_totals_and_content_overlap_separate(self):
        a = Batch("image", images=("first", "second"), fleet={"C01", "C02"})
        b = Batch("video", video=("v", Fraction(1001, 25)), fleet={"C02"})
        c = Batch("image", images=("first", "third", "third"), fleet={"C01", "C03"})
        totals = summarize([a, b], c, DAY)["rows"]
        self.assertEqual(totals["source_images"]["total"], 5)
        self.assertEqual(totals["source_images"]["overlap"], 2)
        self.assertEqual(totals["source_images"]["options"], {"total": 5, "unique": 3})
        self.assertEqual(totals["domestic_vehicles"]["options"], {"total": 3})
        self.assertEqual(totals["domestic_vehicles"]["added"], 1)
        self.assertAlmostEqual(totals["source_real_hours"]["options"]["total"], 1001 / 25 / 3600)
        self.assertNotIn("outbound_ytd_people", totals)
        self.assertNotIn("domestic_people", totals)
        self.assertNotIn("C02", str(totals))
        d = Batch("video", video=("v", Fraction(1001, 25)))
        totals = summarize([a, b, c], d, DAY)["rows"]
        self.assertFalse(totals["domestic_vehicles"]["options"])
        self.assertEqual(totals["source_real_hours"]["total"], 80.08)
        self.assertEqual(totals["source_real_hours"]["unique"], 40.04)
        self.assertEqual(totals["source_images"]["added"], 0)
        self.assertEqual(totals["source_images"]["unique"], 3)

    def test_fractional_duration_sums_before_rounding_and_cross_year_vehicles_remain(self):
        times = [Fraction(1, 3), Fraction(2, 3), Fraction(7_199_999)]
        items = [Batch("video", video=(str(i), t), fleet={"V1"}) for i, t in enumerate(times)]
        rows = summarize(items[:-1], items[-1], DAY)["rows"]
        self.assertEqual(rows["source_real_hours"]["options"], {"total": 2000})
        self.assertEqual(rows["source_images"]["options"], {"total": 0})
        self.assertEqual(rows["domestic_vehicles"]["total"], 1)
        self.assertEqual(rows["source_real_hours"]["unique"], 7_200_000)

    def test_duplicate_capture_conflict_does_not_silently_drop_or_average_times(self):
        with self.assertRaisesRegex(ValueError, "时长记录"):
            summarize(
                [Batch("video", video=("v", Fraction(3)))],
                Batch("video", video=("v", Fraction(4))),
                DAY,
            )
        with self.assertRaisesRegex(ValueError, "统计口径"):
            summarize([service([])], Batch("image"), DAY)

    def test_repeated_content_is_not_deduplicated_by_duration_or_filename(self):
        a = Batch("video", video=("A", Fraction(1, 6)), fleet=frozenset())
        b = Batch("video", video=("B", Fraction(1, 6)), fleet=frozenset())
        data = summarize([a], b, DAY)["rows"]
        self.assertAlmostEqual(data["source_real_hours"]["total"], 1 / 3)
        self.assertEqual(data["source_real_hours"]["overlap"], 0)
        self.assertNotIn("unique", data["source_real_hours"]["options"])
        self.assertEqual(data["domestic_vehicles"]["options"], {"total": 0})

    def test_freeze_rejects_changed_aggregates_tasks_scopes_and_originals(self):
        from copy import deepcopy

        from vdc.grading import confirmed

        view = summarize([service([("A", "a")])], service([("B", "b")]), DAY)
        view.update(token="0" * 64, cohort="1" * 64)
        job = {"job_id": "sample", "auto_grade": {}, "population": {"group": 1}}
        sources = {"orders.csv": "1" * 64, "job.json": "2" * 64}
        confirmed.confirm(job, sources, view, {"domestic_people": "total"})
        self.assertEqual(
            confirmed.values(job, {**sources, "job.json": "3" * 64}), {"domestic_people": 2}
        )
        for update in [{"job_id": "another"}, {"population": {"group": 2}}, {"inputs": []}]:
            with self.assertRaises(ValueError):
                confirmed.values({**job, **update}, sources)
        bad = deepcopy(job)
        bad["auto_grade"]["history"]["domestic_people"]["value"] = 0
        with self.assertRaises(ValueError):
            confirmed.values(bad, sources)
        with self.assertRaises(ValueError):
            confirmed.values(job, {**sources, "orders.csv": "4" * 64})

    def test_fleet_and_subject_thresholds_compare_real_unions_using_separate_rules(self):
        import shutil

        from vdc.policy import evaluate

        if not shutil.which("opa"):
            self.skipTest("requires local OPA")
        # Boundary checks using anonymous integer positions, no real identifiers.
        previous = frozenset(range(99_999))
        edge = frozenset((1, 99_999))
        service_rows = summarize(
            [Batch("service", people=previous, covered=True)],
            Batch("service", people=edge, covered=True),
            DAY,
        )["rows"]
        count = service_rows["domestic_people"]["options"]["total"]
        self.assertEqual(count, 100000)
        facts = {"scene": "domestic_pi", "item": "personal_info"}
        self.assertNotIn("PI", evaluate({**facts, "domestic_people": count})["hits"])
        plus = summarize(
            [Batch("service", people=previous, covered=True)],
            Batch("service", people=edge | {100000}, covered=True),
            DAY,
        )["rows"]
        self.assertIn(
            "PI", evaluate({**facts, "domestic_people": plus["domestic_people"]["total"]})["hits"]
        )
        before = Batch("video", video=("X", Fraction(7_199_999)), fleet=previous)
        current = Batch("video", video=("Y", Fraction(1)), fleet=edge)
        media = summarize([before], current, DAY)["rows"]
        results = evaluate(
            {
                "scene": "product_test",
                "item": "test_video",
                **{k: v["options"]["total"] for k, v in media.items()},
            }
        )
        self.assertCountEqual(results["hits"], ["R7", "R8"])
        self.assertIn("超过", service_rows["domestic_people"]["reference"])
        self.assertIn("≥", media["domestic_vehicles"]["reference"])
