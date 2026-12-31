"""Four-stage labels, evidence prompts, mixed-batch boundaries and offline OPA."""

import json
import shutil
import unittest

from vdc.flow import grading, selection
from vdc.flow.errors import FlowError

OPA = shutil.which("opa")
VIDEO = {
    "label": "media",
    "kind": "video",
    "facts": {"seconds": 3.5, "frames": 102, "face_short_px": 38, "plate_short_px": 19},
}
PRODUCT = {"scene": "product_test", "outbound": True}


def screen(rows, facts=None, opa=OPA):
    return grading.evaluate(
        [{"label": r} if isinstance(r, str) else r for r in rows], facts or {}, opa
    )


def questions(result):
    return {q["key"]: q for q in result["questions"]}


class LabelTests(unittest.TestCase):
    def test_all_categories_have_tags_and_no_raw_values(self):
        labels = list(selection.LABELS)
        result = screen(
            [{"label": k, "name": "sensitive sample", "reason": "sensitive sample"} for k in labels]
        )
        self.assertEqual(len(result["tags"]), len(labels))
        for t in result["tags"]:
            self.assertIn(t["grade"], grading.GRADES)
            self.assertTrue(t["attribute"] and t["category"] and t["basis"])
        self.assertNotIn("sensitive sample", json.dumps(result))
        self.assertEqual(result["scene"], "service")
        self.assertNotIn("linked_person", questions(result))
        self.assertNotIn("domestic_vehicles", questions(result))

    def test_local_metadata_and_identifiers(self):
        self.assertEqual(screen(["version"])["classification"], grading.GENERAL)
        result = screen(["vin", "order_id", "plate"])
        self.assertEqual(result["hits"], [])
        self.assertEqual(result["missing"], [])
        self.assertEqual(result["classification"], grading.ADVICE)
        self.assertEqual(set(questions(result)), {"scene", "outbound"})
        self.assertEqual(screen(["unknown"])["classification"], grading.PENDING)

    def test_external_and_geographic_criteria_are_independent_of_export(self):
        for code, row, facts in [
            ("AREA", "longitude", {"area": True}),
            ("EXT", VIDEO, {"external": True}),
        ]:
            result = screen([row, "model"], facts)
            self.assertEqual(result["hits"], [code])
            self.assertEqual(result["classification"], grading.IMPORTANT)
            self.assertEqual([t["grade"] for t in result["tags"]], ["important", "normal"])
            self.assertNotIn("face_short_px", questions(result))

    def test_scan_is_only_a_hint_and_user_changes_cannot_create_measurements(self):
        row = {"label": "id_card", "metrics": {"subject_count": 200000}}
        report = screen([row])
        self.assertIn("200,000", questions(report)["domestic_people"]["help"])
        self.assertEqual(report["missing"], ["domestic_people"])
        self.assertFalse(report["hits"])
        row["original"] = "unknown"
        self.assertNotIn("200,000", questions(screen([row]))["domestic_people"]["help"])
        changed = screen([{"label": "plain", "original": "phone", "restricted": True}])
        self.assertEqual(changed["tags"][0]["grade"], "personal")

    def test_expired_facts_are_dropped_but_unknown_or_malformed_facts_rejected(self):
        report = screen(
            ["model"],
            {
                "scene": "service",
                "external": True,
                "source_images": 42,
                "linked_person": True,
                "outbound": True,
            },
        )
        self.assertEqual(report["facts"], {"scene": "service"})
        self.assertFalse(report["missing"])
        for wrong in (
            {"invalid": None},
            {"item": "raw_vin"},
            {"external": 1},
            {"scene": []},
            {"scene": "bad"},
            {"outbound": "yes"},
            {"domestic_people": True},
            {"face_short_px": 1.5},
            {"source_real_hours": float("nan")},
            {"source_images": -1},
        ):
            with self.subTest(wrong=wrong), self.assertRaises(FlowError):
                screen(["phone"], wrong)

    def test_no_opa_does_not_clear_a_check(self):
        report = screen(["phone"], {"domestic_people": 100001}, "/missing/flow/opa")
        self.assertTrue(report["engine_unavailable"])
        self.assertIn("分级规则核对未完成", report["summary"])
        self.assertEqual(report["classification"], grading.PENDING)

    def test_unknown_scene_does_not_assume_real_world_road_collection(self):
        result = screen([VIDEO], {"outbound": True})
        self.assertEqual(result["scene"], "local")
        self.assertIn("scene", result["missing"])
        self.assertNotIn("face_short_px", questions(result))

    def test_external_confirmation_is_consistent(self):
        with self.assertRaises(FlowError):
            screen([VIDEO], {**PRODUCT, "external": False, "plate_short_px": 1})


@unittest.skipUnless(OPA, "Requires local OPA")
class RuleTests(unittest.TestCase):
    def test_strict_domestic_threshold_applies_to_people_not_vins(self):
        for count, expected in [(100000, grading.CLEAR), (100001, grading.IMPORTANT)]:
            result = screen(["owner_name", "phone", "vin", "model"], {"domestic_people": count})
            self.assertEqual(result["classification"], expected)
            self.assertEqual(result["missing"], [])
            self.assertEqual(
                [r["classification"] for r in result["tags"]],
                [expected, expected, grading.ADVICE, grading.GENERAL],
            )

    def test_vin_needs_both_annual_identifiable_people_and_linkability(self):
        facts = {"scene": "vehicle", "outbound": True, "linked_person": False}
        self.assertNotIn("outbound_ytd_people", questions(screen(["vin"], facts)))
        facts.update(linked_person=True, outbound_ytd_people=1000000)
        hit = screen(["vin"], facts)
        self.assertEqual(hit["hits"], ["VIN"])
        self.assertIn("domestic_people", hit["missing"])
        self.assertNotIn("VIN", screen(["vin"], {**facts, "outbound_ytd_people": 999999})["hits"])

    def test_original_target_measurement_must_be_verified(self):
        result = screen([VIDEO], PRODUCT)
        self.assertNotIn("R5", result["hits"])
        self.assertIn("38", questions(result)["face_short_px"]["help"])
        self.assertIsNone(questions(result)["face_short_px"]["value"])
        self.assertIn("3.500", questions(result)["source_real_hours"]["help"])
        self.assertNotIn("source_images", result["facts"])
        for scene, pages in [("product_test", "5—6"), ("road", "12—14")]:
            hit = screen(
                [VIDEO],
                {
                    **PRODUCT,
                    "scene": scene,
                    "face_short_px": 32,
                    "plate_short_px": 16,
                    "traffic": False,
                },
            )
            self.assertTrue({"EXT", "R5", "R6"}.issubset(hit["hits"]))
            self.assertIn(pages, hit["tags"][0]["basis"])
            self.assertNotIn("days", questions(hit))
            self.assertNotIn("prefecture_economy", questions(hit))
            self.assertIn("geo_inferred", hit["missing"])

    def test_small_target_can_still_trigger_domestic_rule(self):
        result = screen([VIDEO], {**PRODUCT, "face_short_px": 31, "plate_short_px": 15})
        self.assertEqual(result["hits"], ["EXT"])
        self.assertTrue(questions(result)["external"]["value"])

    def test_road_coordinates_do_not_inherit_stale_pixel_evidence(self):
        result = screen(
            ["latitude"],
            {"scene": "road", "outbound": True, "geo_inferred": True, "face_short_px": 300},
        )
        self.assertEqual(result["hits"], ["R2"])
        self.assertIn("注 9", result["summary"])
        self.assertNotIn("face_short_px", questions(result))
        self.assertNotIn("face_short_px", result["facts"])

    def test_pixels_are_not_evidence_for_other_files_in_the_batch(self):
        report = screen(
            [VIDEO, "longitude", "plate"], {"scene": "road", "outbound": True, "face_short_px": 32}
        )
        self.assertEqual(report["tags"][0]["classification"], grading.IMPORTANT)
        for t in report["tags"][1:]:
            self.assertNotEqual(t["classification"], grading.IMPORTANT)
            self.assertNotIn("R5", t["basis"])

    def test_manual_face_is_a_hint_not_verified_dimensions(self):
        report = screen([{**VIDEO, "boxes": [{"kind": "face", "box": [0, 0, 100, 100]}]}], PRODUCT)
        self.assertFalse(report["hits"])
        self.assertIn("domestic_people", report["missing"])
        self.assertIn("face_short_px", report["missing"])
        self.assertIn("38", questions(report)["face_short_px"]["help"])


class SourceEvidenceTests(unittest.TestCase):
    def test_relabel_keeps_sensitive_area_and_only_exposes_relevant_evidence(self):
        raw = [
            {"kind": "csv", "label": "latitude", "restricted": True},
            {"kind": "csv", "label": "model", "restricted": False},
        ]
        before, _ = selection.decide(raw, {"0": {}, "1": {}}, {"area": True}, OPA)
        after, rows = selection.decide(
            raw, {"0": {"label": "plain"}, "1": {}}, before["facts"], OPA
        )
        self.assertEqual(after["hits"], ["AREA"])
        self.assertEqual(after["facts"], {"area": True})
        self.assertTrue(questions(after)["area"]["value"])
        self.assertEqual(rows[0]["label"], "plain")
        self.assertEqual(rows[0]["classification"], grading.IMPORTANT)
        self.assertEqual(rows[0]["floor"], "important")
        self.assertNotIn("keep", rows[0]["actions"])
        self.assertIn("重要敏感区域", rows[0]["basis"])
        self.assertEqual(rows[1]["classification"], grading.GENERAL)
        self.assertNotIn("重要敏感区域", rows[1]["basis"])

    def test_missing_and_negative_answers_survive_relabelling(self):
        changed = {"label": "plain", "original": "longitude"}
        pending = screen([changed])
        self.assertIn("area", pending["missing"])
        self.assertEqual(pending["tags"][0]["classification"], grading.PENDING)
        answered = screen([changed], {"area": False})
        self.assertEqual(answered["facts"], {"area": False})
        self.assertEqual(answered["tags"][0]["classification"], grading.CLEAR)

    def test_unknown_can_be_classified_without_inventing_old_evidence(self):
        resolved = screen(
            [{"label": "model", "original": "unknown"}], {"area": True, "domestic_people": 110000}
        )
        self.assertEqual(resolved["classification"], grading.GENERAL)
        self.assertFalse(resolved["facts"])
        self.assertFalse(resolved["hits"])
        updated = screen([{"label": "latitude", "original": "unknown"}], {"area": True})
        self.assertEqual(updated["hits"], ["AREA"])

    @unittest.skipUnless(OPA, "Requires local OPA")
    def test_id_card_remains_in_scope_after_changes_even_when_other_pi_is_absent(self):
        row = {
            "kind": "csv",
            "label": "plain",
            "original": "id_card",
            "metrics": {"subject_count": 200},
        }
        report = screen([row, "vehicle_id"], {"domestic_people": 110000})
        self.assertEqual(report["hits"], ["PI"])
        self.assertIn("200", questions(report)["domestic_people"]["help"])
        self.assertEqual(report["facts"], {"domestic_people": 110000})
        self.assertEqual(report["tags"][0]["grade"], "important")
        self.assertIn("PI", report["tags"][0]["basis"])
        self.assertNotIn("PI", report["tags"][1]["basis"])

    @unittest.skipUnless(OPA, "Requires local OPA")
    def test_change_can_add_but_not_erase_rule_families(self):
        row = {"label": "latitude", "original": "vin", "metrics": {"vin_count": 2}}
        facts = {
            "scene": "vehicle",
            "outbound": True,
            "linked_person": True,
            "outbound_ytd_people": 1000000,
            "domestic_people": 110000,
            "area": True,
        }
        report = screen([row, "model"], facts)
        self.assertEqual(set(report["hits"]), {"VIN", "PI", "AREA"})
        self.assertEqual(report["facts"], facts)
        self.assertIn("2 个不同 VIN", questions(report)["outbound_ytd_people"]["help"])
        first = report["tags"][0]["basis"]
        for text in ["重要敏感区域", "VIN", "PI"]:
            self.assertIn(text, first)
            self.assertNotIn(text, report["tags"][1]["basis"])

    @unittest.skipUnless(OPA, "Requires local OPA")
    def test_edits_to_boxes_and_face_label_do_not_remove_detected_face_from_scope(self):
        facts = {"domestic_people": 110000}
        face = {"kind": "video", "original": "face", "label": "plate"}
        for boxes in [[], [{"kind": "other", "box": [0, 0, 10, 10]}]]:
            result = screen(
                [{**VIDEO, "boxes": boxes}, face, {"kind": "video", "label": "plate"}], facts
            )
            self.assertEqual(result["hits"], ["PI"])
            self.assertEqual(result["tags"][1]["grade"], "important")
            self.assertNotIn("PI", result["tags"][2]["basis"])
