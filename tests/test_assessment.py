"""Two-pass rule input and follow-up checks on synthetic aggregate facts."""

import shutil
import unittest

from vdc.assessment import facts_for, follow_up
from vdc.policy import evaluate


def road_job(**facts):
    job = {
        "purpose": "lane_change_review",
        "assessment_mode": "outbound_simulation",
        "jurisdictions": ["CN"],
        "scene": "product_test",
        "item": "test_video",
    }
    if facts:
        job["rule_facts"] = facts
    return job


class AssessmentTests(unittest.TestCase):
    def test_batch_evidence_never_attests_to_linkability_of_the_processed_copy(self):
        job = {
            "rule_facts": {"scene": "vehicle", "item": "raw_vin", "outbound_ytd_people": 1000000},
            "rule_evidence": {
                "linked_person": {
                    "complete": True,
                    "batches": [{"associated": True, "result": False}],
                }
            },
        }
        self.assertIs(facts_for(job, candidate=False)["linked_person"], False)
        candidate = facts_for(job, candidate=True)
        self.assertEqual(candidate["outbound_ytd_people"], 1000000)
        self.assertNotIn("linked_person", candidate)
        self.assertTrue(candidate["recoverable"])
        road = road_job(area=True, plate_short_px=44)
        road["rule_evidence"] = {
            "source_images": {"complete": True, "traced": True, "batches": [{"value": 2000}]}
        }
        processed = facts_for(road, candidate=True)
        self.assertNotIn("area", processed)
        self.assertNotIn("plate_short_px", processed)
        self.assertEqual(processed["source_images"], 2000)

    def test_opt_in_and_jurisdiction_boundary(self):
        for candidate in (False, True):
            self.assertIsNone(facts_for({}, candidate=candidate))
            local = road_job() | {"assessment_mode": "internal_review"}
            self.assertIsNone(facts_for(local, candidate=candidate, observed={"face_short_px": 40}))
            for regions in (["DE"], ["CN", "JP"], []):
                foreign = road_job(face_short_px=42) | {"jurisdictions": regions}
                self.assertIsNone(facts_for(foreign, candidate=candidate))
            self.assertEqual(
                facts_for(road_job(), candidate=candidate),
                {"scene": "product_test", "item": "test_video"},
            )

    def test_service_original_unmodified_candidate_vin_is_recoverable(self):
        original = {
            "scene": "vehicle",
            "item": "raw_vin",
            "outbound_ytd_people": 1000000,
            "linked_person": True,
            "recoverable": False,
        }
        job = {"purpose": "restart_reproduction", "rule_facts": original.copy()}
        self.assertEqual(
            facts_for(job, candidate=True),
            original | {"item": "pseudonym_vin", "recoverable": True},
        )
        self.assertEqual(facts_for(job, candidate=False), original)
        self.assertEqual(job["rule_facts"], original)
        pi = {"scene": "domestic_pi", "item": "personal_info", "domestic_people": 100001}
        self.assertEqual(facts_for({"rule_facts": pi}, candidate=True), pi)

    def test_media_facts_cannot_override_the_declared_scope(self):
        for inconsistent in ({"item": "test_picture"}, {"scene": "perception"}):
            for candidate in (False, True):
                with self.subTest(scope=inconsistent), self.assertRaises(ValueError):
                    facts_for(road_job(**inconsistent), candidate=candidate)
        scope = {"scene": "perception", "item": "camera_picture"}
        self.assertEqual(facts_for(road_job(**scope) | scope, candidate=False), scope)

    def test_no_detection_and_small_boxes_do_not_certify_absence(self):
        scope = {"scene": "product_test", "item": "test_video"}
        for observed in (None, {}, {"face_short_px": 31, "plate_short_px": 15}):
            self.assertEqual(facts_for(road_job(), candidate=False, observed=observed), scope)
        observed = {"face_short_px": 32, "plate_short_px": 16}
        self.assertEqual(
            facts_for(road_job(), candidate=False, observed=observed), scope | observed
        )
        self.assertEqual(
            facts_for(road_job(face_short_px=0), candidate=False, observed={"face_short_px": 15}),
            scope | {"face_short_px": 15},
        )
        unknown = facts_for(
            road_job(face_short_px=None), candidate=False, observed={"face_short_px": 31}
        )
        self.assertIsNone(unknown.get("face_short_px"))

    def test_candidates_need_separate_pixel_evidence_and_keep_source_scale(self):
        scale = {
            "days": 30,
            "source_images": 10000000,
            "source_real_hours": 2000.5,
            "domestic_vehicles": 100000,
            "area": True,
        }
        manual = {"face_short_px": 48, "plate_short_px": 0}
        job = road_job(**scale, **manual)
        base = scale | {"scene": "product_test", "item": "test_video"}
        observed = {"face_short_px": 36, "plate_short_px": 16}
        self.assertEqual(
            facts_for(job, candidate=False, observed=observed),
            base | {"face_short_px": 48, "plate_short_px": 16},
        )
        self.assertEqual(facts_for(job, candidate=True), base)
        self.assertEqual(
            facts_for(job, candidate=True, observed={"face_short_px": 30, "plate_short_px": 19}),
            base | {"plate_short_px": 19},
        )
        self.assertEqual(job["rule_facts"], scale | manual)
        self.assertEqual(facts_for(job, candidate=False), base | manual)

    def test_bad_inputs_fail_before_converting_or_dropping_facts(self):
        for bad in (
            {"face_short_px": False},
            {"plate_short_px": -2},
            {"days": 5.0},
            {"law": "false"},
            {"other": "hidden"},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                facts_for(road_job(**bad), candidate=True)
        for bad in (
            [],
            {"domestic_vehicles": 10},
            {"source_real_hours": 1},
            {"plate_short_px": 1.5},
            {"face_short_px": True},
            {"plate_short_px": -1},
            {"face_short_px": None},
        ):
            with self.subTest(observed=bad), self.assertRaises(ValueError):
                facts_for(road_job(), candidate=False, observed=bad)
        with self.assertRaises(ValueError):
            facts_for(
                {"rule_facts": {"scene": "vehicle", "item": "raw_vin", "recoverable": 0}},
                candidate=True,
            )

    def test_follow_up_lists_missing_even_when_another_rule_hit(self):
        self.assertEqual(follow_up(None), [])
        self.assertEqual(follow_up({"state": "clear_for_tested_rules", "missing": []}), [])
        missing = ["face_short_px", "source_real_hours", "geo_inferred"]
        prompts = follow_up({"state": "hit", "hits": ["R1"], "missing": missing})
        self.assertEqual([p["field"] for p in prompts], missing)
        for entry in prompts:
            self.assertEqual(set(entry), {"field", "owner", "question"})
            self.assertTrue(entry["owner"])
            self.assertIn("？", entry["question"])
        self.assertIn("原始", prompts[1]["question"])
        self.assertIn("汇聚", prompts[2]["question"])
        for missing in ([], ["scene_item_review"]):
            unknown = follow_up({"state": "unknown", "hits": [], "missing": missing})
            self.assertEqual(unknown[0]["field"], "scene_item_review")
            self.assertIn("场景", unknown[0]["question"])

    @unittest.skipUnless(shutil.which("opa"), "OPA 1.x 未在 PATH 中")
    def test_all_current_missing_facts_have_specific_questions(self):
        scopes = (
            {"scene": "product_test", "item": "test_video"},
            {"scene": "vehicle", "item": "pseudonym_vin"},
            {"scene": "domestic_pi", "item": "personal_info"},
        )
        generic = follow_up(evaluate({}))[0]["question"]
        for scope in scopes:
            decision = evaluate(scope)
            prompts = follow_up(decision)
            self.assertEqual([entry["field"] for entry in prompts], decision["missing"])
            self.assertTrue(prompts)
            for entry in prompts:
                self.assertNotEqual(entry["question"], generic)
                self.assertTrue(entry["owner"])

    @unittest.skipUnless(shutil.which("opa"), "OPA 1.x 未在 PATH 中")
    def test_two_pass_opa_preserves_source_hit_with_unknown_copy_pixels(self):
        job = road_job(
            area=False,
            area_inferred=False,
            geo_inferred=False,
            traffic=False,
            law=False,
            law_inferred=False,
            face_short_px=0,
            plate_short_px=0,
            domestic_vehicles=1,
            source_real_hours=2000,
            source_images=0,
        )
        original = evaluate(facts_for(job, candidate=False, observed={"face_short_px": 32}))
        self.assertEqual(original, {"state": "hit", "hits": ["R5", "R8"], "missing": []})
        copy = evaluate(facts_for(job, candidate=True))
        self.assertEqual(copy["hits"], ["R8"])
        self.assertEqual([q["field"] for q in follow_up(copy)], ["face_short_px", "plate_short_px"])
