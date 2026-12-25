"""Synthetic cross-batch scope, aggregation, association and CLI coverage."""

import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from vdc.cli import main
from vdc.grading import cases

ROAD = {"scene": "product_test", "item": "test_video"}


def batches(*values, complete=True, **extra):
    return {"complete": complete, "batches": list(values), **extra}


class EvidenceTests(unittest.TestCase):
    def test_invalid_rollup_identifies_group_and_metric_without_raw_input(self):
        bad = {
            "cases": [
                {},
                {**ROAD, "evidence": {"source_images": {"batches": [{"private": "secret.csv"}]}}},
            ]
        }
        with self.assertRaisesRegex(ValueError, "第 2 组.*原始图片累计量") as exc:
            cases.grade(bad, opa="unavailable")
        self.assertNotIn("secret", str(exc.exception))

    def test_cli_catalog_is_available_without_opa_and_has_complete_manual_metadata(self):
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["grade", "--catalog", "--opa", "missing-opa"]), 0)
        matrix = json.loads(out.getvalue())
        pairs = []
        referenced = set()
        for group in matrix["families"]:
            self.assertIn("www.cac.gov.cn/", group["url"])
            self.assertIn("《汽车数据", group["reference"])
            referenced.update(group["fields"])
            for item in group["items"]:
                pairs.append((group["scene"], item))
        self.assertEqual(len(pairs), len(set(pairs)))
        self.assertEqual(referenced, set(matrix["fields"]))
        self.assertFalse(set(matrix["derivations"]) - referenced)
        for entry in matrix["fields"].values():
            self.assertTrue(
                entry["question"] and entry["label"] and entry["owner"] and entry["proof"]
            )

    def derive(self, key, data):
        return cases.derive(key, data)

    def test_unions_use_intersection_with_all_previous_batches(self):
        count, evidence = self.derive(
            "domestic_vehicles",
            batches(
                {"value": 60000}, {"value": 60000, "overlap": 20000}, {"value": 100, "overlap": 100}
            ),
        )
        self.assertEqual(count, 100000)
        self.assertIn("20,100", evidence)
        for data in (
            batches({"value": 60000}, {"value": 60000}),
            batches({"value": 60000}, {"value": 60000, "overlap": None}),
            batches({"value": 100000}, complete=False),
            batches(),
        ):
            with self.subTest(data=data):
                self.assertIsNone(self.derive("domestic_vehicles", data)[0])
        for data in (
            batches({"value": 60000, "overlap": 2}),
            batches({"value": 3}, {"value": 7, "overlap": 4}),
            batches({"value": 8}, {"value": 2, "overlap": 3}),
            batches({"value": True}),
            batches({"value": 1.0}),
            batches({"value": -1}),
        ):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.derive("domestic_vehicles", data)

    def test_annual_linked_population_rejects_wrong_window(self):
        items = [
            {"value": 600000, "on": "2026-01-01"},
            {"value": 600000, "on": "2026-10-01", "overlap": 200000},
        ]
        valid = batches(*items, as_of="2026-12-01")
        self.assertEqual(self.derive("outbound_ytd_people", valid)[0], 1000000)
        for end in (None, "2026-09-30", "2027-12-01"):
            self.assertIsNone(self.derive("outbound_ytd_people", {**valid, "as_of": end})[0])
        with self.assertRaises(ValueError):
            self.derive("outbound_ytd_people", {**valid, "as_of": "2026-13-02"})

    def test_original_source_excludes_untraced_totals_and_mixed_units(self):
        parts = batches({"value": 1000.1}, {"value": 999.9}, traced=True)
        self.assertEqual(self.derive("source_real_hours", parts)[0], 2000)
        self.assertEqual(
            self.derive(
                "source_images", batches({"value": 9000000}, {"value": 1000000}, traced=True)
            )[0],
            10000000,
        )
        self.assertIsNone(
            self.derive("source_images", batches({"value": 10000000}, traced=False))[0]
        )
        self.assertIsNone(self.derive("source_real_hours", batches({"value": 2002}))[0])
        for invalid in (
            batches({"value": 1.1}, traced=True),
            batches({"value": 2, "overlap": 1}, traced=True),
            batches({"value": 9}, traced="yes"),
            batches({"value": 3, "unit": "hours"}),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.derive("source_images", invalid)

    def test_effective_day_union_is_not_the_outer_time_span(self):
        periods = batches(
            {"start": "2026-01-01", "end": "2026-01-15"},
            {"start": "2026-01-10", "end": "2026-01-25"},
            {"start": "2026-03-01", "end": "2026-03-05"},
        )
        self.assertEqual(self.derive("days", periods)[0], 30)
        self.assertIsNone(self.derive("days", batches({"start": None, "end": "2026-04-02"}))[0])
        with self.assertRaises(ValueError):
            self.derive("days", batches({"start": "2026-04-03", "end": "2026-04-02"}))
        for end, expected in (("2026-02-01", False), ("2026-02-02", True)):
            data = {"start": "2026-01-01", "end": end, "complete": True}
            self.assertIs(self.derive("over_one_month", data)[0], expected)
        self.assertIsNone(
            self.derive(
                "over_one_month", {"start": "2026-01-31", "end": "2026-02-28", "complete": True}
            )[0]
        )

    def test_a_join_or_combination_alone_does_not_prove_inference(self):
        for field in ("linked_person", "area_inferred", "geo_inferred", "law_inferred"):
            for data, expected in (
                (batches({"associated": True, "result": None}), None),
                (batches({"associated": False}), False),
                (batches({"associated": True, "result": False}, complete=False), None),
                (batches({"associated": True, "result": False}, {"associated": None}), None),
                (
                    batches(
                        {"associated": None}, {"associated": True, "result": True}, complete=False
                    ),
                    True,
                ),
            ):
                with self.subTest(field=field, data=data):
                    self.assertIs(self.derive(field, data)[0], expected)
            with self.assertRaises(ValueError):
                self.derive(field, batches({"associated": False, "result": True}))

    def test_fusion_requires_a_common_scope_across_all_counted_batches(self):
        yes = {"external": True, "fused": True}
        no = {"external": True, "fused": False}
        for rows, expected in (
            (batches(yes, yes), True),
            (batches(no, {"external": False}), False),
            (batches(yes, complete=False), None),
            (batches({"external": True}), None),
            (batches(yes, no), None),
            (batches({"external": None, "fused": None}), None),
        ):
            with self.subTest(rows=rows):
                self.assertIs(self.derive("external_fusion", rows)[0], expected)
        with self.assertRaises(ValueError):
            self.derive("external_fusion", batches({"external": False, "fused": True}))


@unittest.skipUnless(shutil.which("opa"), "OPA required")
class GradeCaseTests(unittest.TestCase):
    def test_mixed_fusion_does_not_transfer_the_count_of_an_unrelated_batch(self):
        scope = {
            "scene": "driving_automation",
            "item": "operation_set",
            "facts": {"domestic_vehicles": 100000},
            "evidence": {
                "external_fusion": batches({"external": True, "fused": True}, {"external": False})
            },
        }
        trial = cases.grade({"cases": [scope]})["results"][0]
        self.assertNotIn("F5", trial["hits"])
        self.assertIn("external_fusion", trial["missing"])
        self.assertIn("分组", trial["basis"]["calculations"][0]["explanation"])
        self.assertEqual(trial["basis"]["questions"][0]["field"], "external_fusion")
        scope["evidence"]["external_fusion"]["batches"].pop()
        confirmed = cases.grade({"cases": [scope]})["results"][0]
        self.assertIn("F5", confirmed["hits"])

    def test_cli_example_makes_unresolved_work_visible_alongside_a_hit(self):
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["grade", "--example"]), 0)
        result = json.loads(out.getvalue())
        self.assertEqual(result["hit_cases"], [1])
        self.assertEqual(result["pending_cases"], [1, 2])
        self.assertEqual(result["results"][0]["hits"], ["R6", "R7", "R8"])
        self.assertEqual(result["results"][1]["missing"], ["linked_person"])
        md = cases.export(result)
        self.assertIn("R6、R7、R8", md)
        self.assertIn("第 1、2 组", md)
        self.assertNotIn("待补证。待核实", md)

    def test_catalog_and_opa_have_identical_coverage_for_all_items(self):
        for family in cases.catalog()["families"]:
            for item in family["items"]:
                with self.subTest(scene=family["scene"], item=item):
                    result = cases.evaluate({"scene": family["scene"], "item": item}, explain=True)
                    self.assertEqual(result["state"], "unknown")
                    self.assertCountEqual(result["missing"], family["fields"])
                    for question in result["basis"]["questions"]:
                        self.assertTrue(question["rules"])

    def test_keep_independent_scenes_rule_reasons_and_hit_with_unresolved_conditions(self):
        doc = {
            "cases": [
                {
                    **ROAD,
                    "facts": {"area": False, "plate_short_px": 20},
                    "evidence": {
                        "area_inferred": batches({"associated": True}),
                        "domestic_vehicles": batches(
                            {"value": 60000}, {"value": 60000, "overlap": 20000}
                        ),
                        "source_real_hours": batches({"value": 2002}, traced=True),
                    },
                },
                {
                    "scene": "road_analysis",
                    "item": "traffic_metrics",
                    "facts": {"full_intersection": True},
                    "evidence": {
                        "over_one_month": {
                            "start": "2026-02-01",
                            "end": "2026-03-02",
                            "complete": True,
                        }
                    },
                },
                {
                    "scene": "vehicle",
                    "item": "pseudonym_vin",
                    "facts": {"recoverable": True, "outbound_ytd_people": 1000000},
                    "evidence": {"linked_person": batches({"associated": True})},
                },
                {"scene": "road_analysis", "item": "camera_picture", "facts": {}},
            ]
        }
        result = cases.grade(doc)
        self.assertEqual(result["state"], "hit")
        self.assertEqual(result["hit_cases"], [1, 2])
        self.assertEqual(result["pending_cases"], [1, 2, 3, 4])
        road, junction, vin, uncovered = result["results"]
        self.assertEqual(road["hits"], ["R6", "R7", "R8"])
        self.assertIn("20,000", str(road["basis"]["calculations"]))
        self.assertEqual(junction["hits"], ["T3"])
        self.assertEqual(vin["missing"], ["linked_person"])
        self.assertEqual(uncovered["missing"], ["scene_item_review"])
        self.assertNotIn("camera_picture", str(uncovered))
        self.assertEqual(len(result["rule_hash"]), 64)

    def test_refuse_duplicate_values_out_of_scope_data_and_undeclared_inputs(self):
        for invalid in (
            {"cases": []},
            {"cases": [{}] * 13},
            {
                "cases": [
                    {
                        **ROAD,
                        "evidence": {"domestic_vehicles": batches({"value": 3})},
                        "facts": {"domestic_vehicles": 0},
                    }
                ]
            },
            {"cases": [{**ROAD, "facts": {"linked_person": True}}]},
            {"cases": [{**ROAD, "facts": {"area": "no"}}]},
            {"cases": [{**ROAD, "credentials": "none"}]},
            {
                "cases": [
                    {
                        **ROAD,
                        "evidence": {"domestic_vehicles": batches({"value": 2, "raw": "private"})},
                    }
                ]
            },
            {"cases": [{**ROAD, "facts": {"domestic_vehicles": 2**54}}]},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError) as exc:
                cases.grade(invalid)
            self.assertNotIn("private", str(exc.exception))

    def test_legacy_grade_stays_compact_and_explain_has_chinese_grounds(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "facts.json"
            path.write_text(
                json.dumps({"scene": "vehicle", "item": "raw_vin", "linked_person": False})
            )

            def run(*extra):
                with redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(main(["grade", str(path), *extra]), 0)
                return json.loads(out.getvalue())

            self.assertEqual(run(), {"state": "clear_for_tested_rules", "hits": [], "missing": []})
            self.assertIn("车辆数据", run("--explain")["basis"]["scene"])
            path.write_text(json.dumps({"cases": [{**ROAD, "facts": {"face_short_px": 32}}]}))
            self.assertEqual(run()["hit_cases"], [1])
