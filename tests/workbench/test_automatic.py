"""Real tasks: classification, independent checks, targeted evidence and replay."""

import io
import os
import shutil
import unittest
from fractions import Fraction
from importlib.util import find_spec
from pathlib import Path

from vdc.files import parse_json
from vdc.rule_history import replay
from vdc.workbench.intake import Upload
from vdc.workbench.samples import example

from .test_board import BoardCase, service
from .test_intake import sheet


@unittest.skipUnless(shutil.which("opa"), "Local OPA required")
class AutoGradingTests(BoardCase):
    def test_default_generic_upload_and_no_opa_classification(self):
        config = {"authorized": True, "business": "biz", "compliance": "legal"}
        file = sheet()[0]
        item = self.new(config, [Upload("file", "x.csv", file.stream)])
        self.assertTrue(item["rules"])
        self.assertEqual(item["kind"], "service")
        self.assertEqual(self.run_job()["state"], "HOLD")
        self.board.worker.opa = "nonexistent-test-opa"
        other = self.new(config, sheet())
        self.assertFalse(other["rules"])
        self.assertTrue(other["plan"]["classification"]["metrics"]["personal_signals"])
        self.assertEqual(self.run_job()["state"], "BUSINESS")

    def test_added_personal_signal_survives_narrowing_and_reopens_missing_count(self):
        items = sheet(
            "order_id,vin,version,note\nW01,ZZZ90000000000001,1.0,冷启动时重启\n".encode()
        )
        self.new(service(rules=True), items)
        self.run_job()
        self.action("correct", "owner01", row=1, start=0, end=3, label="address")
        self.wait()
        held = self.run_job()
        self.assertIn("domestic_people", [q["key"] for q in held["questions"]])
        self.action("supplement", facts={"domestic_people": 100001})
        self.wait()
        self.assertEqual(self.run_job()["summary"]["rules"]["source"]["hits"], ["PI"])
        self.action("correct", "owner01", row=1, start=3, end=4, label="owner_name")
        self.wait()
        self.assertEqual(self.run_job()["summary"]["rules"]["source"]["hits"], ["PI"])
        self.action("narrow", "owner01", omit=["note"])
        self.assertEqual(self.wait()["state"], "SCOPE")
        self.assertEqual(self.run_job()["summary"]["rules"]["source"]["hits"], ["PI"])

    @unittest.skipUnless(
        os.getenv("VDC_MODEL_DIR") and find_spec("av") and find_spec("cv2"), "CPU models required"
    )
    def test_duplicates_low_boxes_and_manual_coordinates_do_not_forge_facts(self):
        from PIL import Image

        out = io.BytesIO()
        Image.new("RGB", (480, 320), "grey").save(out, format="PNG")
        config = service(kind="image", scene="perception", rules=True)
        files = [Upload("media", "x.png", io.BytesIO(out.getvalue())) for _ in range(2)]
        self.new(config, files)
        held = self.run_job()
        self.assertNotIn("batch_offer", held)
        self.assertIn("重复", str(held["plan"]["classification"]["notes"]))
        edit = {"kind": "face", "first_frame": 0, "last_frame": 0, "box": [20, 20, 39, 36]}
        self.action("correct", asset="A001", edits=[edit])
        self.wait()
        value = self.run_job()
        row = value["grading"]["source"]["observations"][0]
        self.assertEqual((row["value"], row["method"]), (16, "人工补框"))
        self.assertNotIn("face_short_px", self.snapshot()["facts"])
        with self.assertRaisesRegex(ValueError, "实测"):
            self.action("supplement", facts={"source.face_short_px": 0}, pixels_confirmed=True)
        self.action("correct", asset="A002", edits=[{**edit, "box": [10, 10, 43, 42]}])
        self.wait()
        hit = self.run_job()
        self.assertIn("R5", hit["summary"]["rules"]["source"]["hits"])
        self.assertIn("人工补框", str(hit["grading"]["source"]["sources"]))
        self.assertNotIn("R5", hit["summary"]["rules"]["candidate"]["hits"])

    def test_shared_questions_keep_a_relevance_group_for_each_unresolved_stage(self):
        self.new(service(rules=True))
        questions = {q["key"]: q for q in self.run_job()["questions"]}
        groups = questions["outbound_ytd_people"]["unless"]
        self.assertEqual(
            [[i["key"] for i in g] for g in groups],
            [["source.linked_person"], ["candidate.linked_person"]],
        )
        self.assertFalse(groups[0][0]["match"])
        self.assertEqual(
            questions["source.linked_person"]["unless"][0][0],
            {"key": "outbound_ytd_people", "min": 1000000, "match": False},
        )
        self.assertEqual(questions["domestic_people"]["unless"], [[], []])

    def snapshot(self, channel="source"):
        card = self.board.cards[self.key]
        return parse_json(
            (card.engine / self.item["revision"] / f"facts.{channel}.json").read_bytes()
        )

    def test_verified_sheets_drive_two_checks_not_four_manual_scopes(self):
        plan = self.new(service(rules=True))
        self.assertEqual(plan["state"], "SCOPE")
        scope = plan["plan"]["grading_scope"]
        self.assertEqual(scope["item"], "原始 VIN")
        self.assertIn("个人信息", scope["additional"][0]["scene"])
        profile = plan["plan"]["classification"]
        self.assertEqual(profile["metrics"]["linked_orders"], 3)
        self.assertIn("note.phone", {x["key"] for x in profile["categories"]})
        held = self.run_job()
        self.assertEqual(held["state"], "HOLD")
        self.assertCountEqual(
            [q["key"] for q in held["questions"]],
            [
                "source.linked_person",
                "candidate.linked_person",
                "outbound_ytd_people",
                "domestic_people",
            ],
        )
        self.assertNotIn("batch_offer", held)
        with self.assertRaises(ValueError):
            self.action("supplement", facts={}, use_batch=True)
        self.assertEqual(self.snapshot()["facts"], {"scene": "vehicle", "item": "raw_vin"})
        self.assertEqual(
            self.snapshot()["additional"], [{"scene": "domestic_pi", "item": "personal_info"}]
        )
        self.assertTrue(self.snapshot("candidate")["facts"]["recoverable"])
        for token in ("ZZZ900", "19900000001", "示例市", "WO-000", "uploads.csv"):
            self.assertNotIn(token, str(held))
        self.action("supplement", facts={"domestic_people": 100001, "outbound_ytd_people": 999999})
        self.wait()
        result = self.run_job()
        self.assertEqual(result["questions"], [])
        self.assertEqual(result["state"], "HOLD")
        self.assertEqual(result["summary"]["rules"]["source"]["hits"], ["PI"])
        self.assertEqual(result["grading"]["source"]["additional"][0]["rows"][0]["state"], "hit")
        self.assertEqual(replay(self.board.cards[self.key].engine)["state"], "MATCH")

    def test_missing_vin_shape_stays_unresolved_even_if_header_says_vin(self):
        items = sheet(b"order_id,vin,version\nW01,INTERNAL-004,1.0\n")
        with self.assertRaisesRegex(ValueError, "车辆识别代号格式异常"):
            self.new(service(rules=True), items)

    def test_no_contacts_no_pi_count_and_no_false_assumption_about_linkage(self):
        items = sheet(b"order_id,vin,version,phone\nW01,ZZZ90000000000001,1.0,\n")
        self.new(service(rules=True), items)
        held = self.run_job()
        self.assertCountEqual(
            [q["key"] for q in held["questions"]],
            ["source.linked_person", "candidate.linked_person", "outbound_ytd_people"],
        )
        for wrong in (
            {"domestic_people": 1},
            {"scene_item_review": "vehicle"},
            {"recoverable": False},
        ):
            with self.assertRaises(ValueError):
                self.action("supplement", facts=wrong)
        self.action("supplement", facts={"outbound_ytd_people": 0})
        self.wait()
        self.assertEqual(self.run_job()["state"], "BUSINESS")

    def test_note_only_stays_in_source_even_when_omitted_from_copy(self):
        items = sheet(
            "order_id,vin,version,note\nW01,ZZZ90000000000001,1.0,邮箱 user@example.org\n".encode()
        )
        plan = self.new(service(rules=True, omit=["note"]), items)["plan"]
        self.assertIn("note.email", {x["key"] for x in plan["classification"]["categories"]})
        result = self.run_job()
        self.assertIn("domestic_people", [q["key"] for q in result["questions"]])
        self.assertNotIn("user@example", str(result))

    def test_bind_dedup_confirmation_to_originals_and_report_scope(self):
        items = sheet(
            b"order_id,vin,version,id_card\n"
            b"W01,ZZZ90000000000001,1.0,990000199001010017\n"
            b"W02,ZZZ90000000000001,1.0,990000199001010017\n"
        )
        self.new(service(rules=True), items)
        detail = self.run_job()
        self.assertEqual(detail["batch_offer"]["fields"], ["domestic_people"])
        self.assertNotIn("domestic_people", self.snapshot()["additional"][0])
        for incorrect in (
            {"facts": {"domestic_people": 2}, "use_batch": True},
            {"facts": {}, "use_batch": 1},
        ):
            with self.assertRaises(ValueError):
                self.action("supplement", **incorrect)
        self.action(
            "supplement",
            facts={"source.linked_person": False, "candidate.linked_person": False},
            use_batch=True,
        )
        self.wait()
        result = self.run_job()
        self.assertEqual(result["state"], "BUSINESS")
        self.assertNotIn("batch_offer", result)
        self.assertEqual(self.snapshot()["additional"][0]["domestic_people"], 1)
        self.assertNotIn("outbound_ytd_people", self.snapshot()["facts"])
        for role in ("biz", "legal"):
            self.preview()
            self.finish_tables(role)
            self.approve(role)
        self.action("archive")
        report = self.action("report")["markdown"]
        self.assertIn("自动分类", report)
        self.assertIn("确认统计范围", report)
        self.assertIn("试行规定", report)
        self.assertNotIn("990000", report)

    @unittest.skipUnless(
        os.getenv("VDC_MODEL_DIR")
        and os.getenv("VDC_FIXTURES")
        and find_spec("av")
        and find_spec("cv2"),
        "Local CPU models and fixtures required",
    )
    def test_images_and_video_measurements_independent_and_conditional(self):
        for kind, scene in (("image", "product_test"), ("video", "perception")):
            with self.subTest(kind=kind):
                ext, body = example(kind, Path(os.environ["VDC_FIXTURES"]))
                files = [Upload("media", "private." + ext, io.BytesIO(body))]
                plan = self.new(service(kind=kind, scene=scene, rules=True), files)["plan"]
                profile = plan["classification"]
                self.assertEqual(profile["kind"], kind)
                held = self.run_job()
                self.assertEqual(held["state"], "HOLD")
                self.assertEqual(
                    self.snapshot()["facts"]["item"],
                    "test_picture" if kind == "image" else "camera_video",
                )
                self.assertTrue(self.snapshot()["observed"])
                self.assertIn("observations", held["grading"]["source"])
                self.assertNotEqual(
                    held["grading"]["source"]["observations"],
                    held["grading"]["candidate"]["observations"],
                )
                keys = {x["key"] for x in held["questions"]}
                self.assertLessEqual(
                    {"source_images", "source_real_hours", "domestic_vehicles"}, keys
                )
                for key in ("face_short_px", "plate_short_px"):
                    if key in self.snapshot()["facts"]:
                        self.assertNotIn("source." + key, keys)
                    if key not in self.snapshot("candidate")["observed"]:
                        self.assertIn("candidate." + key, keys)
                self.assertNotIn("private", str(held))
                self.assertCountEqual(
                    held["batch_offer"]["fields"], ["source_images", "source_real_hours"]
                )
                self.action("supplement", facts={"traffic": False}, use_batch=True)
                self.wait()
                updated = self.run_job()
                for channel in ("source", "candidate"):
                    measured = self.snapshot(channel)["facts"]
                    self.assertEqual(measured["source_images"], int(kind == "image"))
                    self.assertAlmostEqual(
                        measured["source_real_hours"],
                        float(Fraction(profile["metrics"]["seconds"]) / 3600),
                    )
                    self.assertNotIn("domestic_vehicles", measured)
                    self.assertIn("确认统计范围", str(updated["grading"][channel]["sources"]))
                remaining = {x["key"] for x in updated["questions"]}
                self.assertFalse(
                    remaining
                    & {
                        "source_images",
                        "source_real_hours",
                        "days",
                        "prefecture_economy",
                        "traffic",
                    }
                )
                self.assertNotIn("batch_offer", updated)
                self.assertEqual(replay(self.board.cards[self.key].engine)["state"], "MATCH")
                with self.assertRaises(ValueError):
                    self.action("supplement", facts={"source_images": 9999})
