import io
import os
import shutil
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
from pathlib import Path
from threading import Event
from unittest.mock import patch

from vdc.files import parse_json
from vdc.workbench.access import Roster
from vdc.workbench.board import Board, Conflict
from vdc.workbench.intake import Upload
from vdc.workbench.samples import example

from .test_intake import sheet


def service(**opts):
    # Exercise the internal-only path independently of local OPA availability.
    return {
        "kind": "service",
        "authorized": True,
        "business": "biz",
        "compliance": "legal",
        "rules": False,
        **opts,
    }


class BoardCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.open()

    def open(self):
        roster = Roster(
            {"applicant": ["owner01", "other"], "business": ["biz"], "compliance": ["legal"]}
        )
        self.board = Board(
            self.root, roster=roster, models=Path(os.getenv("VDC_MODEL_DIR", ".tools/models"))
        )
        self.addCleanup(self.board.close)

    def new(self, config=None, files=None, **opts):
        self.key = self.board.submit(config or service(), files or sheet(), user="owner01", **opts)[
            "id"
        ]
        return self.wait()

    def wait(self):
        self.board.wait(self.key, timeout=45)
        self.item = self.board.detail(self.key, "owner01")
        return self.item

    def action(self, action, actor=None, **extra):
        base = {k: self.item[k] for k in ("seq", "revision")}
        if actor is None and action in {"scope", "review", "preview"}:
            actor = self.item.get("handler")
        data = self.board.action(self.key, action, {**base, **extra}, user=actor or "owner01")
        if action != "preview":
            self.item = data
        return data

    def run_job(self):
        self.action("scope", decision="approve", confirmed=True)
        return self.wait()

    def preview(self, **kwargs):
        return self.action("preview", table="orders", start=0, **kwargs)

    def approve(self, role):
        return self.action("review", role, decision="approve", checks=self.item["checks"])

    def finish_tables(self, role):
        for table in ("vehicles", "faults"):
            self.action("preview", role, table=table)


class BoardTests(BoardCase):
    def test_declared_vin_requires_separate_verification_and_is_auditable(self):
        from vdc.workbench.intake import inspect_fields

        from .test_fields import AMBIGUOUS, CHECK

        proposed = inspect_fields(CHECK, sheet(AMBIGUOUS))["proposal"]
        plan = self.new(service(vin_definition=proposed), sheet(AMBIGUOUS))
        self.assertEqual(plan["state"], "SCOPE")
        self.assertEqual(
            plan["plan"]["receipt"][0]["vin_definition"], {"column": 2, "format_hits": 3}
        )
        for invalid in (
            {},
            {"verified_vin_column": True},
            {"verified_vin_column": 1},
            {"verified_vin_column": 2.0},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.action("scope", decision="approve", confirmed=True, **invalid)
        self.action("scope", decision="approve", confirmed=True, verified_vin_column=2)
        self.wait()
        for role in ("biz", "legal"):
            self.preview()
            self.finish_tables(role)
            self.approve(role)
        self.action("archive")
        report = self.action("report")["markdown"]
        self.assertIn("合并工单第 2 列", report)
        self.assertIn("车辆表 1（原表第 2 列）", report)
        self.assertIn("工单表 1（原表第 1 列）", report)
        self.assertIn("工单表 2（原表第 2 列）", report)
        self.assertIn("故障表 2（原表第 9 列）", report)
        self.assertIn("3 / 3", report)
        self.assertIn("业务复核人", report)
        self.assertNotIn("ZZZ9000", report)
        card = self.board.cards[self.key]
        event = next(e for e in card.meta["events"] if e["event"] == "confirmed")
        self.assertEqual(event.pop("verified_vin_column"), 2)
        self.assertEqual(self.board.detail(self.key, "owner01")["state"], "INVALID")

    def test_vin_verification_cannot_be_injected_without_a_matching_declaration(self):
        self.new()
        with self.assertRaises(ValueError):
            self.action("scope", decision="approve", confirmed=True, verified_vin_column=2)

    def test_changed_source_position_after_restart_cannot_be_carried_into_resubmission(self):
        self.new()
        self.board.close()
        self.open()
        card = self.board.cards[self.key]
        card.meta["receipt"][0]["positions"]["vin"] = 9
        with self.assertRaises(ValueError):
            self.action("narrow", "owner01", omit=["model"])
        with self.assertRaises(ValueError):
            self.action("scope", decision="approve", confirmed=True)
        self.assertEqual(self.board.detail(self.key, "owner01")["state"], "INVALID")

    def test_mismatched_source_receipt_blocks_ongoing_review(self):
        self.new()
        self.run_job()
        self.board.close()
        self.open()
        card = self.board.cards[self.key]
        card.meta["receipt"][0].pop("positions")
        self.assertEqual(self.board.detail(self.key, "owner01")["state"], "INVALID")

    def test_one_preview_cannot_clear_other_tables_or_another_accounts_receipt(self):
        self.new()
        self.run_job()
        self.preview()
        with self.assertRaises(Conflict):
            self.approve("biz")
        before = self.board.detail(self.key, "biz")["coverage"]
        self.assertEqual((before["loaded"], before["total"]), (3, 7))
        self.assertEqual(before["next"], {"table": "vehicles", "start": 0})
        self.assertNotIn("coverage", self.board.detail(self.key, "owner01"))
        self.finish_tables("biz")
        self.approve("biz")
        legal = self.board.detail(self.key, "legal")
        self.assertEqual(legal["coverage"]["loaded"], 0)
        self.assertTrue(legal["events"][-1]["coverage"]["complete"])
        self.preview(original=True)
        with self.assertRaises(Conflict):
            self.approve("legal")
        with self.assertRaises(ValueError):
            self.action(
                "review",
                "legal",
                decision="approve",
                checks=legal["checks"],
                coverage=legal["events"][-1]["coverage"],
            )
        self.finish_tables("legal")
        self.assertEqual(self.approve("legal")["state"], "REVIEWED")

    def test_overlapping_pages_tail_and_empty_faults_survive_restart(self):
        body = "vin,order_id,version\n" + "".join(
            f"ZZZ90000000000001,WO-{i:05d},2.1\n" for i in range(41)
        )
        self.new(files=sheet(body.encode()))
        self.run_job()
        self.action("preview", table="vehicles")
        self.action("preview", table="orders", start=20)
        self.action("preview", table="orders", start=21)
        self.action("preview", table="orders", start=21)
        with self.assertRaises(Conflict):
            self.approve("biz")
        self.board.close()
        self.open()
        user = self.board.detail(self.key, "biz")
        self.assertEqual((user["coverage"]["loaded"], user["coverage"]["total"]), (22, 42))
        self.assertEqual(user["coverage"]["next"], {"table": "orders", "start": 0})
        with self.assertRaises(ValueError):
            self.action("preview", table="orders", start=41)
        self.assertEqual(self.board.detail(self.key, "biz")["coverage"], user["coverage"])
        full = self.preview()["coverage"]
        self.assertTrue(full["complete"])
        self.assertIsNone(full["next"])
        self.assertEqual(self.approve("biz")["state"], "COMPLIANCE")

    def test_return_location_must_be_an_actual_loaded_row_and_stays_on_old_revision(self):
        self.new()
        self.run_job()
        self.preview()
        spot = {"table": "orders", "index": 1}
        old = self.item["revision"]
        for bad in (
            None,
            {},
            1,
            {"asset": "A001", "index": 0},
            {"table": "vehicles", "index": 1},
            {**spot, "extra": "text"},
            {**spot, "index": True},
            {**spot, "index": 3},
            {**spot, "index": -1},
            {**spot, "table": []},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.action("review", "biz", decision="reject", reason="data", location=bad)
        self.action("review", "biz", decision="reject", reason="scope", location=spot)
        event = self.item["events"][-1]
        self.assertEqual(event["location"], spot)
        self.assertFalse(event["coverage"]["complete"])
        self.assertEqual(event["revision"], old)
        self.action("narrow", "owner01", omit=["note"])
        self.wait()
        self.run_job()
        self.assertNotEqual(self.item["revision"], old)
        self.assertEqual(self.board.detail(self.key, "biz")["coverage"]["loaded"], 0)
        self.assertIn(event, self.item["events"])
        with self.assertRaises(Conflict):
            self.approve("biz")

    def test_scope_first_distinct_reviewers_actual_preview_archive_restart(self):
        plan = self.new()
        self.assertEqual(plan["state"], "SCOPE")
        self.assertIsNone(plan["revision"])
        with self.assertRaises(ValueError):
            self.action("scope", "owner01", decision="approve", confirmed=True)
        with self.assertRaises(ValueError):
            self.preview()
        result = self.run_job()
        self.assertEqual(result["state"], "BUSINESS")
        self.assertTrue(result["summary"]["review_only"])
        self.assertTrue(result["evidence"]["matched"])
        self.assertNotIn("ZZZ", str(result))
        self.assertNotIn("1990000", str(self.board.tasks("owner01")))
        with self.assertRaises(ValueError):
            self.approve("biz")
        rows = self.preview()
        self.assertNotIn("1990000", str(rows))
        self.assertNotIn("source", rows)
        self.assertEqual(rows["rows"][0][1], rows["rows"][1][1])
        with self.assertRaises(ValueError):
            self.preview(original=True)
        self.finish_tables("biz")
        self.assertEqual(self.approve("biz")["state"], "COMPLIANCE")
        self.assertIn("19900000001", str(self.preview(original=True)["source"]))
        with self.assertRaises(ValueError):
            self.approve("biz")
        self.finish_tables("legal")
        self.assertEqual(self.approve("legal")["state"], "REVIEWED")
        self.assertIn("original", [e["event"] for e in self.item["events"]])
        self.assertEqual(self.action("archive")["state"], "ARCHIVED")
        self.board.close()
        self.open()
        self.assertEqual(self.board.detail(self.key, "owner01")["state"], "ARCHIVED")
        with self.assertRaises(ValueError):
            self.preview(original=True)
        with self.assertRaises(ValueError):
            self.action("export")

    def test_legacy_opened_markers_cannot_skip_the_current_review(self):
        self.new()
        self.run_job()
        card = self.board.cards[self.key]
        card.meta.update(opened_by="biz", opened=["orders", "vehicles", "faults"])
        self.assertEqual(self.board.detail(self.key, "biz")["coverage"]["loaded"], 0)
        with self.assertRaises(Conflict):
            self.approve("biz")
        self.assertEqual(self.preview()["opened"], ["orders"])
        self.finish_tables("biz")
        self.assertEqual(self.approve("biz")["state"], "COMPLIANCE")

    def test_archives_without_historical_window_information_are_explicitly_labeled(self):
        from vdc.workbench.review import plan_seal

        self.new()
        self.run_job()
        for actor in ("biz", "legal"):
            self.preview()
            self.finish_tables(actor)
            self.approve(actor)
        self.action("archive")
        card = self.board.cards[self.key]
        legacy = card.meta
        legacy["plan"].pop("preview_policy")
        legacy["seal"] = plan_seal(legacy["stamp"], legacy["plan"])
        for e in legacy["events"]:
            if e["event"] == "decision":
                e.pop("coverage")
                e["opened"] = ["orders"]
            if e["event"] == "confirmed":
                e["seal"] = legacy["seal"]
        md = self.action("report")["markdown"]
        self.assertEqual(md.count("历史版本未记录逐段载入进度"), 2)
        self.assertNotIn("7 / 7 行", md)

    def test_reject_and_resubmit_link_preserves_old_record(self):
        original = self.new()
        self.action("scope", decision="reject", reason="scope")
        self.assertEqual(self.item["state"], "RETURNED")
        self.assertEqual(self.new(parent=original["id"])["parent"], original["id"])
        self.assertEqual(self.board.detail(original["id"], "owner01")["state"], "RETURNED")
        self.run_job()
        self.action("review", "biz", decision="reject", reason="residual")
        self.assertEqual(self.item["state"], "RETURNED")
        self.assertEqual(self.item["summary"]["state"], "REJECTED")

    def test_restrict_returned_request_keeps_source_aliases_and_old_decisions(self):
        plan = self.new()
        self.run_job()
        first = self.preview()
        self.finish_tables("biz")
        self.approve("biz")
        self.action("review", "legal", decision="reject", reason="scope")
        with self.assertRaises(ValueError):
            self.action("narrow", "other", omit=["note"])
        for fields in (["version"], [], ["note", "note"], ["unknown"]):
            with self.assertRaises(ValueError):
                self.action("narrow", "owner01", omit=fields)
        self.action("narrow", "owner01", omit=["note"])
        change = self.wait()
        self.assertEqual(change["id"], plan["id"])
        self.assertIn("note", change["prior"]["outputs"]["orders"])
        self.assertNotIn("note", change["plan"]["outputs"]["orders"])
        self.assertEqual(change["state"], "SCOPE")
        with self.assertRaises(ValueError):
            self.action("narrow", "owner01", omit=["note"])
        result = self.run_job()
        self.assertEqual(result["state"], "BUSINESS")
        self.assertEqual(result["summary"]["reviews"]["business"], "pending")
        self.assertEqual(result["evidence"]["tables"]["orders"]["observed"]["note"], {"remove": 3})
        self.assertEqual(first["rows"][0][:3], self.preview()["rows"][0])
        self.assertIn("narrow", [e["event"] for e in result["events"]])

    def test_narrow_before_any_candidate_and_per_role_read_coverage(self):
        self.new()
        self.action("scope", decision="reject", reason="scope")
        self.action("narrow", "owner01", omit=["model"])
        self.wait()
        self.run_job()
        self.assertEqual(self.item["opened"], [])
        self.preview()
        self.action("preview", table="vehicles", start=0)
        self.assertEqual(self.board.detail(self.key, "biz")["opened"], ["orders", "vehicles"])
        self.action("preview", table="faults")
        self.approve("biz")
        self.assertEqual(self.item["opened"], [])
        self.preview()
        self.finish_tables("legal")
        self.approve("legal")
        with self.assertRaises(ValueError):
            self.action("narrow", "owner01", omit=["note"])

    def test_stale_decision_and_content_changes_never_approve(self):
        first = self.new()
        raw = {
            "decision": "approve",
            "seq": first["seq"],
            "revision": None,
            "confirmed": True,
        }
        with ThreadPoolExecutor(2) as pool:
            results = [
                pool.submit(self.board.action, self.key, "scope", raw, user="biz") for _ in range(2)
            ]
        self.assertEqual(sum(isinstance(t.exception(), Conflict) for t in results), 1)
        self.wait()
        self.preview()
        self.finish_tables("biz")
        self.approve("biz")
        task = self.board.engine(self.key)
        target = task / self.item["revision"] / "candidate" / "orders.csv"
        target.write_bytes(b"tampered")
        damaged = self.board.detail(self.key, "owner01")
        self.assertEqual(damaged["state"], "INVALID")
        self.assertNotIn("summary", damaged)
        with self.assertRaises(ValueError):
            self.preview()

    def test_changed_input_in_scope_cannot_run(self):
        self.new()
        (self.board.source(self.key) / "orders.csv").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.action("scope", decision="approve", confirmed=True)
        self.assertFalse(self.board.engine(self.key).exists())

    def test_receipt_rules_and_scope_record_bound_to_the_confirmed_version(self):
        from vdc.files import sha
        from vdc.workbench.samples import EXAMPLE

        plan = self.new()
        self.assertEqual(plan["plan"]["receipt"][0]["sha256"], sha(EXAMPLE))
        self.assertEqual(plan["plan"]["receipt"][0]["rows"], 3)
        self.assertNotIn("uploads.csv", str(plan))
        result = self.run_job()
        confirmation = next(e for e in result["events"] if e["event"] == "confirmed")
        self.assertEqual(confirmation["outputs"], result["plan"]["outputs"])
        self.assertEqual(confirmation["seal"], result["seal"])
        self.board.cards[self.key].meta["plan"]["receipt"][0]["rows"] = 0
        self.assertEqual(self.board.detail(self.key, "owner01")["state"], "INVALID")

    def test_changed_rule_package_blocks_execution_before_start(self):
        self.new(service(rules=True))
        with (
            patch("vdc.workbench.worker.rule_hash", return_value="0" * 64),
            self.assertRaises(ValueError),
        ):
            self.action("scope", decision="approve", confirmed=True)
        self.assertEqual(self.board.detail(self.key, "owner01")["state"], "INVALID")
        self.assertFalse(self.board.engine(self.key).exists())

    def test_single_writer_and_interrupted_card_recovery_are_conservative(self):
        from vdc.files import as_json

        with self.assertRaises(ValueError):
            Board(self.root)
        self.new()
        self.board.close()
        path = self.root / self.key / "card.json"
        state = parse_json(path.read_bytes())
        path.write_bytes(as_json({**state, "state": "RUNNING", "committing": True}))
        self.open()
        self.item = self.board.detail(self.key, "owner01")
        self.assertEqual(self.item["state"], "INTERRUPTED")
        self.action("retry")
        self.assertEqual(self.wait()["state"], "SCOPE")
        self.assertFalse(self.item["committing"])

    def test_cancel_queued_task_does_not_wait_for_unrelated_cpu_work(self):
        from vdc.workbench import board

        real = board.preflight
        entered, release = Event(), Event()

        def pause(path, progress):
            entered.set()
            release.wait(8)
            return real(path, progress)

        with patch.object(board, "preflight", pause):
            first = self.board.submit(service(), sheet(), user="owner01")
            try:
                self.assertTrue(entered.wait(5))
                self.item = self.board.submit(service(), sheet(), user="owner01")
                self.key = self.item["id"]
                self.assertEqual(self.action("cancel")["state"], "CANCELLED")
                self.assertFalse(self.board.engine(self.key).exists())
            finally:
                release.set()
                self.board.wait(first["id"], 10)

    def test_correct_note_binds_source_and_retires_old_review(self):
        self.new()
        self.run_job()
        self.preview()
        self.finish_tables("biz")
        self.approve("biz")
        note = self.preview(original=True)["source"][2]
        self.assertIn("冷启动", note["note"])
        self.action("review", "legal", decision="reject", reason="residual")
        version = self.item["revision"]
        self.action("correct", "owner01", row=3, start=0, end=3, label="address")
        self.assertEqual(self.wait()["state"], "SCOPE")
        self.run_job()
        self.assertEqual(self.item["state"], "BUSINESS")
        self.assertNotEqual(self.item["revision"], version)
        self.assertNotIn("冷启动", str(self.preview()))

    def test_cancel_pending_then_retry_and_safe_removal(self):
        from vdc.workbench import board

        real = board.preflight
        entered, release = Event(), Event()

        def pause(path, progress):
            entered.set()
            release.wait(5)
            return real(path, progress)

        with patch.object(board, "preflight", pause):
            self.item = self.board.submit(service(), sheet(), user="owner01")
            self.key = self.item["id"]
            self.assertTrue(entered.wait(5))
            self.item = self.board.detail(self.key, "owner01")
            self.action("cancel")
            release.set()
            self.assertEqual(self.wait()["state"], "CANCELLED")
        self.action("retry")
        self.assertEqual(self.wait()["state"], "SCOPE")
        self.action("scope", decision="reject", reason="scope")
        with self.assertRaises(ValueError):
            self.action("purge", confirm="other")
        self.action("purge", confirm=self.key)
        self.assertEqual(self.board.tasks("owner01"), [])
        self.assertFalse(self.board.source(self.key).exists())

    @unittest.skipUnless(shutil.which("opa"), "OPA optional")
    def test_rule_hold_and_new_revision_no_measured_or_unknown_facts(self):
        self.new(service(rules=True, rule_scope="vehicle"))
        detail = self.run_job()
        self.assertEqual(detail["state"], "HOLD")
        self.assertIn("linked_person", [i["field"] for i in detail["questions"]])
        self.assertEqual(
            [q["key"] for q in detail["questions"] if q["field"] == "linked_person"],
            ["source.linked_person", "candidate.linked_person"],
        )
        self.assertEqual(detail["grading"]["source"]["item"], "原始 VIN")
        self.assertIn("去标识化", detail["grading"]["candidate"]["item"])
        self.assertIn("可还原", detail["grading"]["candidate"]["rows"][0]["observed"])
        with self.assertRaises(ValueError):
            self.approve("biz")
        for facts in (
            {"linked_person": 1},
            {"face_short_px": 0},
            {"unverified": True},
            {"linked_person": False},
            {"candidate.recoverable": False},
        ):
            with self.assertRaises(ValueError):
                self.action("supplement", facts=facts)
        self.action("supplement", facts={"source.linked_person": False})
        self.wait()
        partial = self.run_job()
        self.assertEqual(partial["state"], "HOLD")
        self.assertEqual(partial["summary"]["rules"]["source"]["state"], "clear_for_tested_rules")
        self.assertEqual(partial["summary"]["rules"]["candidate"]["state"], "unknown")
        with self.assertRaises(ValueError):
            self.action("supplement", facts={"source.linked_person": True})
        self.action("supplement", facts={"candidate.linked_person": False})
        self.wait()
        result = self.run_job()
        self.assertNotEqual(result["revision"], detail["revision"])
        self.assertEqual(result["state"], "BUSINESS")
        for role in ("biz", "legal"):
            self.preview()
            self.finish_tables(role)
            self.approve(role)
        self.action("archive")
        report = self.action("report")["markdown"]
        self.assertIn("《汽车数据出境安全指引（2026版）》", report)
        self.assertIn("去标识化 VIN", report)
        self.assertIn("1,000,000", report)
        self.assertNotIn("ZZZ900", report)

    @unittest.skipUnless(shutil.which("opa"), "OPA optional")
    def test_unconfirmed_service_does_not_presume_vehicle_scene(self):
        plan = self.new(service(rules=True, rule_scope="pending"))
        self.assertIn("待核实", plan["plan"]["grading_scope"]["scene"])
        value = self.run_job()
        self.assertEqual(value["state"], "HOLD")
        with self.assertRaises(Conflict):
            self.board.submit(service(), sheet(), parent=self.key, user="owner01")
        self.assertEqual([q["field"] for q in value["questions"]], ["scene_item_review"])
        self.assertEqual(value["questions"][0]["type"], "scope")
        for invalid in ("perception", "unknown", True, []):
            with self.assertRaises(ValueError):
                self.action("supplement", facts={"scene_item_review": invalid})
        self.action("supplement", facts={"scene_item_review": "domestic_pi"})
        self.wait()
        partial = self.run_job()
        self.assertEqual([q["field"] for q in partial["questions"]], ["domestic_people"])
        self.action("supplement", facts={"domestic_people": 100001})
        self.wait()
        hit = self.run_job()
        self.assertEqual(hit["state"], "HOLD")
        self.assertEqual(hit["summary"]["rules"]["source"]["hits"], ["PI"])
        self.assertIn("试行", hit["grading"]["source"]["reference"])
        self.assertEqual(hit["questions"], [])
        with self.assertRaises(ValueError):
            self.action("supplement", facts={"domestic_people": 0})

    @unittest.skipUnless(shutil.which("opa"), "OPA optional")
    def test_task_retains_aggregate_work_and_prior_hit_despite_candidate_clear(self):
        evidence = {
            "outbound_ytd_people": {
                "complete": True,
                "as_of": "2026-12-01",
                "batches": [
                    {"value": 600000, "on": "2026-01-01"},
                    {"value": 600000, "on": "2026-11-01", "overlap": 200000},
                ],
            }
        }
        self.new(service(rules=True, rule_scope="vehicle", rule_inputs={"evidence": evidence}))
        held = self.run_job()
        self.assertEqual(len(held["questions"]), 2)
        self.assertIn("200,000", str(held["grading"]["source"]["calculations"]))
        self.action(
            "supplement", facts={"source.linked_person": True, "candidate.linked_person": False}
        )
        self.wait()
        hit = self.run_job()
        self.assertEqual(hit["state"], "HOLD")
        self.assertEqual(hit["summary"]["rules"]["source"]["hits"], ["VIN"])
        self.assertEqual(hit["summary"]["rules"]["candidate"]["state"], "clear_for_tested_rules")
        with self.assertRaises(ValueError):
            self.approve("biz")
        self.action("narrow", "owner01", omit=["note"])
        self.wait()
        result = self.run_job()
        self.assertEqual(result["summary"]["rules"]["source"]["hits"], ["VIN"])
        self.assertEqual([q["key"] for q in result["questions"]], ["candidate.linked_person"])

    @unittest.skipUnless(
        shutil.which("opa") and os.getenv("VDC_MODEL_DIR") and find_spec("av") and find_spec("cv2"),
        "Local media components and OPA required",
    )
    def test_neither_pass_can_impute_zero_for_undetected_pixels(self):
        from PIL import Image

        out = io.BytesIO()
        Image.new("RGB", (480, 320), "grey").save(out, format="PNG")
        out.seek(0)
        facts = {
            "area": False,
            "area_inferred": False,
            "geo_inferred": False,
            "traffic": False,
            "law": False,
            "law_inferred": False,
            "domestic_vehicles": 1,
            "source_real_hours": 0,
            "source_images": 1,
        }
        self.new(
            service(kind="image", scene="product_test", rules=True, rule_inputs={"facts": facts}),
            [Upload("media", "opaque.png", out)],
        )
        held = self.run_job()
        self.assertEqual(held["state"], "HOLD")
        keys = [q["key"] for q in held["questions"] if q["pixel"]]
        self.assertCountEqual(
            keys,
            [
                stage + "." + k
                for stage in ("source", "candidate")
                for k in ("face_short_px", "plate_short_px")
            ],
        )
        self.assertIn("candidate.area_inferred", [q["key"] for q in held["questions"]])
        values = {q["key"]: 0 if q["pixel"] else False for q in held["questions"]}
        with self.assertRaises(ValueError):
            self.action("supplement", facts=values)
        self.action("supplement", facts=values, pixels_confirmed=True)
        self.wait()
        cleared = self.run_job()
        self.assertEqual(cleared["state"], "BUSINESS")
        self.assertEqual(cleared["questions"], [])
        self.assertIn("副本单独核实", str(cleared["grading"]["candidate"]["sources"]))
        self.assertNotIn("副本单独核实", str(cleared["grading"]["source"]["sources"]))

    @unittest.skipUnless(shutil.which("opa"), "OPA optional")
    def test_association_evidence_and_measurements_are_not_copied_to_candidate(self):
        evidence = {
            "linked_person": {"complete": True, "batches": [{"associated": True, "result": False}]}
        }
        self.new(service(rules=True, rule_scope="vehicle", rule_inputs={"evidence": evidence}))
        held = self.run_job()
        self.assertEqual(held["state"], "HOLD")
        self.assertEqual(held["grading"]["candidate"]["calculations"], [])
        self.assertTrue(held["grading"]["source"]["calculations"])
        self.action("supplement", facts={"candidate.linked_person": False})
        self.wait()
        result = self.run_job()
        self.assertEqual(result["state"], "BUSINESS")
        self.assertEqual(result["grading"]["candidate"]["calculations"], [])
        self.assertIn("副本单独核实", str(result["grading"]["candidate"]["sources"]))
        from vdc.grading.task import verify_copy

        card = self.board.cards[self.key]
        job = parse_json(card.job.read_bytes())
        with self.assertRaises(ValueError):
            verify_copy(job, {"orders.csv": "changed"})

    @unittest.skipUnless(
        os.getenv("VDC_MODEL_DIR") and find_spec("av") and find_spec("cv2"), "Media models required"
    )
    def test_video_middle_window_missing_then_review_tail_and_archive(self):
        from fractions import Fraction

        import numpy as np

        from vdc.media.video import VideoInfo, write_video

        path = self.root / "temporary.mp4"
        info = VideoInfo(240, 120, Fraction(25), 1)
        frames = (np.full((120, 240, 3), 3 * i, dtype=np.uint8) for i in range(49))
        write_video(path, info, frames)
        self.new(
            service(kind="video", scene="product_test"),
            [Upload("media", "private-name.mp4", io.BytesIO(path.read_bytes()))],
        )
        self.assertEqual(self.run_job()["state"], "BUSINESS")
        for user in ("biz", "legal"):
            for start in (48, 0, 0):
                window = self.action("preview", user, asset="A001", start=start)
            self.assertEqual(window["coverage"]["loaded"], 25)
            self.assertEqual(window["coverage"]["next"], {"asset": "A001", "start": 24})
            with self.assertRaises(Conflict):
                self.approve(user)
            middle = self.action("preview", user, asset="A001", start=24)
            self.assertTrue(middle["coverage"]["complete"])
            self.assertEqual(middle["frames"][-1]["index"], 47)
            self.approve(user)
        self.action("archive")
        report = self.action("report")["markdown"]
        self.assertEqual(report.count("49 / 49 帧"), 2)
        self.assertIn("| A001 | 49 | 49 | 1 | 1 |", report)
        self.assertNotIn("private-name", report)
        self.assertNotIn("base64", report)

    @unittest.skipUnless(os.getenv("VDC_FIXTURES") and find_spec("av"), "Local fixtures required")
    def test_real_media_and_correction_both_modalities(self):
        for kind in ("image", "video"):
            ext, blob = example(kind, Path(os.environ["VDC_FIXTURES"]))
            files = [Upload("media", "original." + ext, io.BytesIO(blob))]
            self.new(service(kind=kind, scene="product_test"), files)
            self.run_job()
            self.assertEqual(self.item["state"], "BUSINESS")
            version = self.item["revision"]
            counts = self.item["summary"]["counts"]
            self.assertGreater(counts["face"], 0)
            self.assertGreater(counts["plate"], 0)
            pred = self.action("preview", asset="A001", start=0)["frames"][0]
            self.assertNotIn("source", pred)
            self.assertTrue(pred["candidate"])
            self.action("review", "biz", decision="reject", reason="residual")
            edit = {"kind": "other", "box": [4, 4, 20, 20], "first_frame": 0, "last_frame": 0}
            with self.assertRaises(ValueError):
                self.action("correct", asset="A001", edits=[{**edit, "last_frame": 90}])
            self.action("correct", asset="A001", edits=[edit])
            self.wait()
            self.run_job()
            self.assertNotEqual(self.item["revision"], version)
            self.assertGreater(self.item["summary"]["counts"]["manual"], 0)
            self.assertEqual(self.item["generation"], 2)
            job = self.board.source(self.key) / "job-2.json"
            self.assertEqual(len(parse_json(job.read_bytes())["corrections"]), 1)
