"""Synthetic examples from the different tables of the 2026 automotive guide."""

import shutil
import unittest

from vdc.policy import evaluate


@unittest.skipUnless(shutil.which("opa"), "OPA 1.x required")
class GuideTests(unittest.TestCase):
    def check(self, scene, item, **facts):
        return evaluate({"scene": scene, "item": item, **facts}, explain=True)

    def test_perception_and_analysis_dispatch_to_different_tables(self):
        values = {
            "traffic": True,
            "prefecture_economy": True,
            "days": 30,
            "face_short_px": 32,
            "source_images": 10000000,
            "domestic_vehicles": 100000,
        }
        road = self.check("perception", "camera_video", **values)
        self.assertEqual(road["hits"], ["R3", "R5", "R7", "R9"])
        flow = self.check("road_analysis", "vehicle_flow", **values)
        self.assertEqual(flow["hits"], ["A4"])
        self.assertFalse(
            {"face_short_px", "domestic_vehicles", "source_images"} & set(flow["missing"])
        )
        self.assertEqual(len(flow["basis"]["rows"]), 4)
        self.assertIn("第 14 页", flow["basis"]["reference"])
        self.assertNotEqual(flow["basis"]["reference"], road["basis"]["reference"])
        self.assertEqual(flow["state"], "hit")
        self.assertIn("geo_inferred", flow["missing"])
        self.assertTrue(flow["basis"]["questions"])

    def test_traffic_indicator_is_not_the_30_day_rule(self):
        base = {
            "area": False,
            "area_inferred": False,
            "law": False,
            "law_inferred": False,
            "days": 31,
            "traffic": True,
            "prefecture_economy": True,
            "geo_inferred": True,
        }

        def result(**facts):
            return self.check("road_analysis", "traffic_metrics", **base, **facts)

        self.assertEqual(result()["missing"], ["full_intersection", "over_one_month"])
        self.assertEqual(result(full_intersection=False)["state"], "clear_for_tested_rules")
        self.assertEqual(result(over_one_month=False)["state"], "clear_for_tested_rules")
        hit = result(full_intersection=True, over_one_month=True)
        self.assertEqual(hit["hits"], ["T3"])
        self.assertIn("第 15 页", hit["basis"]["reference"])
        self.assertIn("1 个月", str(hit["basis"]))

    def test_association_is_a_gate_on_all_five_fusion_conditions(self):
        def grade(**facts):
            return self.check("driving_automation", "driver_decisions", **facts)

        self.assertEqual(grade(external_fusion=False, area=True)["state"], "clear_for_tested_rules")
        self.assertEqual(grade(area=True, domestic_vehicles=100000)["state"], "unknown")
        self.assertEqual(grade(area=True, domestic_vehicles=100000)["hits"], [])
        self.assertIn("external_fusion", grade(area=True)["missing"])
        matched = grade(
            external_fusion=True,
            area=True,
            domestic_vehicles=100000,
            law_inferred=True,
            traffic=True,
            prefecture_economy=True,
            days=30,
        )
        self.assertEqual(matched["hits"], ["F1", "F3", "F4", "F5"])
        self.assertEqual(matched["missing"], ["geo_inferred"])
        self.assertIn("融合", str(matched["basis"]))
        clear = grade(
            area=False,
            area_inferred=False,
            law=False,
            law_inferred=False,
            geo_inferred=False,
            traffic=False,
            domestic_vehicles=99999,
        )
        self.assertEqual(clear["state"], "clear_for_tested_rules")

    def test_training_does_not_inherit_camera_pixel_limits(self):
        base = {
            "face_short_px": 95,
            "plate_short_px": 40,
            "source_images": 10000000,
            "source_real_hours": 2000,
            "national_project": True,
            "provincial_award": True,
            "area_inferred": True,
            "geo_inferred": True,
            "law_inferred": True,
            "traffic": True,
            "prefecture_economy": True,
            "days": 30,
            "domestic_vehicles": 100000,
        }
        for name in ("training_set", "image_features", "point_features"):
            with self.subTest(item=name):
                result = self.check("driving_automation", name, **base)
                self.assertEqual(result["hits"], [f"D{i}" for i in range(1, 10)])
                self.assertEqual(result["missing"], [])
                self.assertNotIn("face_short_px", str(result["basis"]))
        algo = self.check("driving_automation", "algorithm_weights", **base)
        self.assertEqual(algo["hits"], ["M1", "M2"])
        self.assertEqual(algo["missing"], ["strategic_impact"])

    def test_platform_paired_thresholds_and_control_scope(self):
        def network(**facts):
            return self.check("platform", "network_topology", **facts)

        self.assertEqual(network(served_vehicles=499999)["state"], "clear_for_tested_rules")
        self.assertEqual(
            network(served_vehicles=500000)["missing"], ["online_update", "update_safety_system"]
        )
        self.assertEqual(
            network(served_vehicles=500000, online_update=True, update_safety_system=True)["hits"],
            ["P2"],
        )
        self.assertEqual(network(served_vehicles=1000000, online_update=False)["hits"], ["P1"])
        self.assertEqual(network(served_vehicles=1000000)["hits"], ["P1"])
        self.assertIn("online_update", network(served_vehicles=1000000)["missing"])
        self.assertEqual(
            self.check("vehicle", "remote_command", operates_in_cn=True, remote_not_near=False)[
                "hits"
            ],
            [],
        )
        self.assertEqual(
            self.check("vehicle", "remote_command", operates_in_cn=True, remote_not_near=True)[
                "hits"
            ],
            ["V3"],
        )

    def test_other_tables_do_not_promote_a_single_signal_in_a_conjunction(self):
        for scene, item, facts, hits in (
            ("product_development", "design_bom", {"controlled_technology": True}, ["B2"]),
            ("manufacture", "process_bom", {"dual_use_item": True}, ["B3"]),
            (
                "software_update",
                "safety_battery_source",
                {"operates_in_cn": True, "remote_not_near": False},
                [],
            ),
            (
                "software_update",
                "safety_battery_source",
                {"operates_in_cn": True, "remote_not_near": True, "listed_function": True},
                ["U1"],
            ),
            ("vehicle", "private_key", {"affected_vehicles": 100000, "key_use": True}, ["V1"]),
            (
                "vehicle",
                "root_certificate",
                {"affected_vehicles": 100000, "root_use": True},
                ["V2"],
            ),
            ("platform", "charger_location", {"area_inferred": True, "area": False}, []),
            ("platform", "charging_status", {"domestic_vehicles": 100000}, ["P4"]),
            ("platform", "charging_record", {"outbound_ytd_people": 1000000}, ["P5"]),
            ("platform", "threat_record", {"severe_incident": True}, ["P7"]),
            ("other", "notified_data", {"notified": True}, ["N1"]),
        ):
            with self.subTest(scene=scene, item=item):
                self.assertEqual(self.check(scene, item, **facts)["hits"], hits)

    def test_single_decision_has_explicit_condition_level_evidence_and_responsibility(self):
        report = self.check(
            "product_test",
            "test_video",
            plate_short_px=20,
            area=False,
            traffic=False,
            source_real_hours=2002,
        )
        self.assertEqual(report["hits"], ["R6", "R8"])
        self.assertNotIn("days", report["missing"])
        doc = report["basis"]
        self.assertIn("产品测试", doc["scene"])
        self.assertIn("第 5", doc["reference"])
        self.assertTrue(doc["url"].startswith("https://www.cac.gov.cn/"))
        rows = {r["id"]: r for r in doc["rows"]}
        self.assertEqual(rows["R1"]["state"], "unknown")
        self.assertEqual(rows["R1"]["missing"], ["area_inferred"])
        self.assertEqual(rows["R3"]["state"], "clear_for_tested_rules")
        self.assertEqual(rows["R3"]["missing"], [])
        self.assertIn("16", rows["R6"]["criterion"])
        self.assertIn("20", rows["R6"]["observed"])
        self.assertIn("像素", rows["R6"]["observed"])
        self.assertEqual(rows["R8"]["state"], "hit")
        q = next(q for q in doc["questions"] if q["field"] == "geo_inferred")
        self.assertTrue(q["owner"] and q["question"] and q["proof"])
        self.assertEqual(q["rules"], ["R2"])
        unknown = self.check("not-a-confirmed-scene", "secret-value")
        self.assertEqual(unknown["missing"], ["scene_item_review"])
        self.assertNotIn("secret-value", str(unknown))
        self.assertFalse(unknown["basis"]["rows"])
