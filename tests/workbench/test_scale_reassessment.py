"""Review material changes once, inside the original enterprise and accounting period."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from unittest.mock import patch

from vdc.files import parse_json
from vdc.workbench.access import Denied, Hidden
from vdc.workbench.records import Conflict

from .test_enterprise import request
from .test_history import OPA, orders
from .test_scale_comparison import ReportCase
from .test_scale_reviews import routing


def followups(case):
    return [e for e in case["events"] if "recheck" in e]


class ReassessmentTests(ReportCase):
    def setUp(self):
        super().setUp()
        self.cfg = routing(
            limits={"domestic_people": 2}, review_before_approval=True, evidence_contact="yi"
        )
        self.start(self.cfg)

    def test_growth_reopens_once_and_closes_against_latest_not_initial_amount(self):
        self.send()
        first = self.resolve(self.open_case())
        self.send("yi", ((2, 2), (3, 3)))
        self.assertEqual([x["id"] for x in self.cases() if x["mine"]], [first["id"]])
        case = self.open_case()
        self.assertFalse(case["handled"])
        self.assertEqual(case["events"][:-1], first["events"])
        event = case["events"][-1]
        self.assertEqual(event["event"], "reopened")
        self.assertEqual(event["recheck"], {"cause": "increase", "previous": 2})
        self.assertEqual(event["basis"]["row"]["value"], 3)
        self.assertEqual(case["rechecks"], 1)
        self.assertIn("再次复核", self.cases()[0]["step"])
        self.send("ding", ((4, 4),))
        with self.assertRaises(Conflict):
            self.resolve(case)
        changed = self.open_case()
        self.assertEqual(changed["events"], case["events"])
        self.assertEqual(changed["current"]["row"]["value"], 4)
        second = self.act(
            changed, "audit1", "resolve", checked=True, decision="dismissed", comment="复核后排除"
        )
        for _ in range(3):
            self.assertEqual(self.fresh(second), second)
        self.start(self.cfg)
        self.assertEqual(self.fresh(second), second)
        self.send("ding", ((4, 4), (5, 5)))
        now = self.open_case()
        self.assertEqual(now["id"], first["id"])
        self.assertEqual([e["recheck"]["previous"] for e in followups(now)], [2, 4])
        self.assertEqual(now["events"][:-1], second["events"])
        self.assertEqual(now["rechecks"], 2)
        self.assertEqual(len(self.cases()), 1)

    def test_repeated_identifiers_and_different_vehicle_measure_do_not_reopen(self):
        self.send()
        completed = self.resolve(self.open_case())
        same = self.send("yi", ((5, 1), (6, 2)))
        self.assertEqual(self.report()["rows"]["vehicles"]["value"], 4)
        after = self.fresh(completed)
        self.assertEqual(after["events"], completed["events"])
        self.assertEqual(after["state"], "SCALE_CLOSED")
        self.assertEqual(after["current"]["batches"], 2)
        self.act(same, "biz2", "review", decision="reject", reason="scope")
        self.assertEqual(self.fresh(completed)["events"], completed["events"])
        self.assertEqual(len(self.cases()), 1)

    def test_confirmed_drop_remaining_above_line_then_related_resubmission(self):
        left, right = self.verified_pair()
        done = self.resolve(self.open_case())
        self.act(left, "audit1", "review", decision="reject", reason="scope")
        drop = self.open_case()
        self.assertEqual(drop["id"], done["id"])
        self.assertEqual(drop["events"][-1]["recheck"], {"cause": "decrease", "previous": 3})
        self.assertEqual(drop["current"]["row"]["value"], 2)
        self.assertEqual(self.ids(self.sources(drop, point=3)), [right["id"]])
        self.assertEqual(self.ids(self.sources(drop, point=2)), [left["id"], right["id"]])
        reduced = self.resolve(drop)
        with self.assertRaises(Hidden):
            self.board.submit(request("yi"), orders((4, 4)), user="yi", parent=left["id"])
        replacement = self.board.submit(
            request("jia"), orders((2, 2), (4, 4)), user="jia", parent=left["id"]
        )
        draft = self.wait(replacement)
        self.assertEqual(self.fresh(reduced), reduced)
        fresh = self.run_task(draft)
        updated = self.open_case()
        self.assertEqual(updated["events"][-1]["recheck"], {"cause": "increase", "previous": 2})
        self.assertEqual(updated["current"]["row"]["value"], 3)
        self.assertEqual(updated["id"], done["id"])
        self.assertEqual(len(self.cases()), 1)
        self.compliance(fresh)
        self.assertEqual(
            set(self.ids(self.sources(self.fresh(updated)))), {right["id"], fresh["id"]}
        )
        self.assertNotIn(left["id"], str(self.sources(self.fresh(updated), point=1)))

    @unittest.skipUnless(OPA, "local OPA required for holding a processed draft")
    def test_transient_revision_does_not_trigger_a_false_drop_or_an_extra_review(self):
        self.send()
        b = self.send("yi", ((3, 3),), rules=True)
        self.assertEqual(b["state"], "HOLD")
        done = self.resolve(self.open_case())
        self.act(b, "yi", "narrow", omit=["model"])
        draft = self.wait(b)
        progress = self.fresh(done)
        self.assertEqual(progress["current"]["pending"], 1)
        self.assertEqual(progress["current"]["row"]["value"], 2)
        self.assertEqual(progress["state"], "SCALE_CLOSED")
        self.assertEqual(progress["events"], done["events"])
        self.start(self.cfg)
        self.assertEqual(self.fresh(done), progress)
        self.run_task(draft)
        now = self.fresh(done)
        self.assertEqual(now["state"], "SCALE_CLOSED")
        self.assertEqual(now["events"], done["events"])
        self.assertEqual(now["current"]["row"]["value"], 3)

    def test_recovery_from_missing_evidence_cannot_forge_a_decrease_or_end(self):
        self.send()
        b = self.send("yi", ((3, 3),))
        done = self.resolve(self.open_case())
        source = self.board.source(b["id"]) / "orders.csv"
        saved = source.read_bytes()
        source.write_bytes(saved.replace(b"1.0", b"2.0"))
        gap = self.fresh(done)
        self.assertTrue(gap["live"])
        self.assertEqual(gap["current"]["unverified"], 1)
        self.assertEqual(gap["events"], done["events"])
        source.write_bytes(saved)
        after = self.fresh(done)
        self.assertEqual(after["events"], done["events"])
        self.assertFalse(after["mine"])
        self.assertEqual(self.preview(after)["from_resolution"], 0)

    def test_restore_known_reached_amount_after_resolving_unmeasurable_snapshot(self):
        task = self.send()
        original = self.open_case()
        path = self.board.source(task["id"]) / "orders.csv"
        saved = path.read_bytes()
        path.write_bytes(saved.replace(b"1.0", b"2.0"))
        gap = self.fresh(original)
        self.assertIsNone(gap["current"]["row"]["value"])
        self.resolve(gap)
        path.write_bytes(saved)
        reopened = self.fresh(original)
        self.assertTrue(reopened["mine"])
        self.assertEqual(reopened["events"][-1]["recheck"], {"previous": None, "cause": "restored"})
        self.assertEqual(reopened["id"], original["id"])
        self.assertEqual(self.fresh(original), reopened)

    def test_verified_end_and_real_recross_do_not_reopen_the_old_case(self):
        a = self.send()
        closed = self.resolve(self.open_case())
        self.act(a, "biz1", "review", decision="reject", reason="scope")
        ended = self.fresh(closed)
        self.assertFalse(ended["live"])
        self.assertEqual(ended["state"], "SCALE_CLOSED")
        self.assertEqual(ended["events"][-1]["event"], "ended")
        self.assertEqual(followups(ended), [])
        self.send("yi")
        current = self.open_case()
        self.assertNotEqual(current["id"], closed["id"])
        self.assertEqual([e["event"] for e in current["events"]], ["triggered"])
        self.assertEqual(self.fresh(closed), ended)
        self.assertEqual(len(self.cases()), 2)

    def test_added_condition_has_priority_and_never_double_dispatches(self):
        from vdc.grading.cumulative import size_test

        def limits(name):
            return ("PI", 3) if name == "domestic_people" else size_test(name)

        with patch("vdc.grading.alerts.size_test", side_effect=limits):
            task = self.compliance(self.send())
            self.resolve(self.open_case())
            more = self.send("yi", ((3, 3),))
            case = self.open_case()
            event = case["events"][-1]
            self.assertEqual(event["event"], "escalated")
            self.assertEqual(event["lines"], ["rule"])
            self.assertEqual(event["recheck"], {"cause": "line", "previous": 2})
            self.assertEqual(len(case["events"]), 3)
            self.act(more, "biz2", "review", decision="reject", reason="scope")
            self.send("yi", ((4, 4),))
            active = self.open_case()
            self.assertEqual(len(followups(active)), 1)
            self.assertEqual(len(self.cases()), 1)
            self.assertEqual(sum(e["event"] == "escalated" for e in active["events"]), 2)
            linked = self.item(task)["items"][0]["current"]
            self.assertIn("再次复核", linked["text"])
            self.assertEqual(linked["at"], active["events"][-1]["at"])
            self.assertNotIn("decision", linked)

    def test_existing_live_legacy_difference_is_reconciled_once_on_startup(self):
        self.send()
        done = self.resolve(self.open_case())
        self.send("yi", ((3, 3),))
        db = self.board.reviews.db
        with db:
            data = parse_json(db.execute("SELECT body FROM scale_cases").fetchone()[0])
            data["state"] = "SCALE_CLOSED"
            data["events"] = done["events"]
            data["source_sets"] = {k: v for k, v in data["source_sets"].items() if int(k) <= 2}
            self.board.reviews._save(data, previous=data["seq"])
        self.start(self.cfg)
        migrated = self.fresh(done)
        self.assertEqual(migrated["id"], done["id"])
        self.assertEqual(migrated["events"][:-1], done["events"])
        self.assertEqual(migrated["state"], "SCALE_REVIEW")
        self.assertEqual(len(followups(migrated)), 1)
        self.start(self.cfg)
        self.assertEqual(self.fresh(migrated), migrated)

    def test_disposition_and_reopen_are_separate_points_in_both_reports_and_archived_task(self):
        first = self.send()
        old = self.resolve(self.open_case(), message="内部审批备注甲")
        original = self.single(old)
        saved = self.finish(first)
        sealed = self.internal(saved, "audit1", include_scale=True)
        other = self.compliance(self.send("yi", ((2, 2), (3, 3))))
        self.compliance(self.send("ding", ((4, 4),)))
        current = self.open_case()
        self.assertEqual(current["rechecks"], 1)
        changed = self.preview(current)
        self.assertEqual(
            [q["event"] for q in changed["points"]], ["triggered", "resolve", "reopened", "current"]
        )
        self.assertEqual([q["amount"] for q in changed["points"]], [2, 2, 3, 4])
        self.assertEqual([q["delta"] for q in changed["points"]], [None, 0, 1, 1])
        self.assertEqual(changed["from_resolution"], 2)
        point = changed["points"][2]
        self.assertEqual(
            self.ids(self.sources(current, point=point["point"])), [first["id"], other["id"]]
        )
        self.assertEqual(point["changes"][0]["impact"], 1)
        self.assertEqual(
            self.item(saved)["items"][0]["approval"]["report"],
            {"id": original["receipt"]["id"], "sha256": original["receipt"]["sha256"]},
        )
        self.assertEqual(self.internal(saved, "audit1", include_scale=True), sealed)
        active = self.item(other)["items"][0]["current"]
        self.assertEqual(active["state"], "SCALE_REVIEW")
        self.assertIn("再次复核", active["text"])
        self.assertNotIn("decision", active)
        self.assertIn("累计 3 人", active["basis"])
        for doc in (self.single(current), self.bulk(state="SCALE_REVIEW")):
            text = doc["markdown"]
            self.assertIn("第 1 次重开", text)
            self.assertIn("累计规模增加", text)
            self.assertIn("上次处置 2 人", text)
            self.assertIn("重开时 3 人", text)
            self.assertIn("再次复核 1 次", text)
            self.assertIn("已完成处置 1 次", text)
            self.assertIn("本轮未办结", text)
            self.assert_private(text, first, other)
        second = self.resolve(self.fresh(current))
        self.assertEqual(self.internal(saved, "audit1", include_scale=True), sealed)
        closed_report = self.single(second)["markdown"]
        self.assertIn("第 2 次处置", closed_report)
        self.assertIn("已完成处置 2 次", closed_report)
        self.assertNotIn("本轮未办结", closed_report)
        self.assertEqual(self.fresh(second)["reports"]["count"], 4)

    def test_no_duplicate_reopening_while_request_and_material_are_outstanding(self):
        self.send()
        old = self.resolve(self.open_case())
        self.send("yi", ((3, 3),))
        first = self.open_case()
        wait = self.act(first, "audit1", "request", comment="仅请提供已脱敏的本地说明")
        contact = self.board.detail(old["id"], "yi")
        self.send("ding", ((4, 4),))
        self.assertEqual(self.board.detail(old["id"], "yi"), contact)
        self.assertEqual(self.fresh(wait)["state"], "SCALE_MATERIAL")
        self.assertEqual(self.fresh(wait)["events"], wait["events"])
        self.assertEqual(len(self.cases("yi")), 1)
        for field in ("trigger", "rechecks", "current", "reports", "events", "metric"):
            self.assertNotIn(field, contact)
        with self.assertRaises((Hidden, Denied)):
            self.act(contact, "yi", "comparison")
        self.act(contact, "yi", "material", comment="已按本部门范围核对")
        ready = self.open_case()
        self.send("yi", ((5, 5),))
        now = self.open_case()
        self.assertEqual(now["state"], "SCALE_READY")
        self.assertEqual(now["id"], old["id"])
        self.assertEqual(now["events"], ready["events"])
        self.assertEqual(now["current"]["row"]["value"], 5)
        self.assertEqual(now["rechecks"], 1)
        with self.assertRaises(Conflict):
            self.resolve(ready)
        final = self.resolve(now)
        self.assertEqual(
            [e["event"] for e in final["events"]],
            ["triggered", "resolve", "reopened", "request", "material", "resolve"],
        )
        self.assertFalse(self.cases("yi"))
        self.assertEqual(len(self.cases()), 1)

    def test_hidden_contributor_reopens_scope_gate_but_does_not_grant_task_access(self):
        primary = self.compliance(self.send())
        old = self.resolve(self.open_case())
        stale = self.read_copy(primary, "audit1")
        old_list = self.board.scale_audit("audit1", {})
        hidden = self.compliance(self.send("yi", ((2, 2), (3, 3)), compliance="audit2"))
        updated = self.board.updates("audit1", primary["id"], stale["seq"])
        self.assertEqual(updated["scale_gate"], {"pending": 1, "required": True})
        with self.assertRaises(Conflict):
            self.act(stale, "audit1", "review", decision="approve", checks=stale["checks"])
        with self.assertRaises(Conflict):
            self.board.audit_report("audit1", {k: old_list[k] for k in ("snapshot", "filters")})
        with self.assertRaises(Hidden):
            self.board.detail(hidden["id"], "audit1")
        active = self.open_case()
        self.assertEqual(old["id"], active["id"])
        self.assertEqual(self.sources(active, point=3)["coverage"], "limited")
        self.assertEqual(self.ids(self.sources(active, point=3)), [primary["id"]])
        current = self.preview(active)["points"]
        self.assertEqual(current[-1]["totals"]["unique"], 2)
        self.assertEqual(current[-1]["amount"], 3)
        self.assertFalse(any(p["changes"] for p in current))
        report = self.single(active)["markdown"]
        self.assertIn("部分可核对", report)
        self.assert_private(report, hidden)
        self.assertNotIn("纳入统计", report)
        for who in ("audit2", "audit3", "audit4", "jia", "biz1", "biz2", "yi"):
            self.assertFalse(self.cases(who))
            with self.assertRaises(Hidden):
                self.board.detail(old["id"], who)
            for action in ("report", "comparison", "resolve"):
                with self.assertRaises(Hidden):
                    self.act(active, who, action)
        self.assertNotIn("scale_review", self.board.detail(hidden["id"], "audit2"))
        with self.assertRaises(Conflict):
            self.approve(hidden, "audit2")
        self.resolve(active)
        self.approve(hidden, "audit2")
        self.approve(primary, "audit1")
        self.assertEqual(len(self.cases()), 1)

    def test_pending_reassessment_cannot_leak_across_scene_grant_or_year(self):
        cfg = routing(limits={"outbound_ytd_people": 2, "domestic_people": 2})
        with patch("vdc.workbench.history.today", return_value=date(2025, 12, 31)):
            self.start(cfg)
            self.send(population={"outbound": "2025-12-17"})
            ytd = self.resolve(self.open_case(metric="outbound_ytd_people"))
            domestic = self.resolve(self.open_case())
            self.send(
                "yi", ((3, 3), (4, 4)), scope="separate", population={"outbound": "2025-12-27"}
            )
            self.assertEqual(self.fresh(domestic), domestic)
            self.send("yi", ((3, 3),), population={"outbound": "internal"})
            self.assertEqual(self.fresh(ytd)["events"], ytd["events"])
            self.assertEqual(len(followups(self.open_case())), 1)
            self.send("ding", ((4, 4),), population={"outbound": "2025-12-29"})
            both = self.open_case(metric="outbound_ytd_people")
            self.assertEqual(both["id"], ytd["id"])
            self.assertEqual(both["events"][-1]["recheck"]["previous"], 2)
        with patch("vdc.workbench.history.today", return_value=date(2026, 1, 1)):
            ended = self.fresh(ytd)
            self.assertEqual(ended["state"], "SCALE_ENDED")
            self.assertEqual(ended["events"][-1]["reason"], "period")
            self.assertEqual([d["id"] for d in self.cases() if d["mine"]], [domestic["id"]])
            self.send("yi", ((7, 7), (8, 8)), population={"outbound": "2026-01-01"})
            new = self.open_case(metric="outbound_ytd_people")
            self.assertNotEqual(new["id"], ytd["id"])
            self.assertEqual(self.fresh(ytd), ended)
            self.assertNotIn("未作人工处置", self.single(ended)["markdown"])
            self.assertIn("再次复核", self.single(ended)["markdown"])

    def test_restart_and_concurrent_reads_cannot_multiply_or_resolve_twice(self):
        self.send()
        self.resolve(self.open_case())
        self.send("yi", ((2, 2), (3, 3)))
        self.start(self.cfg)
        active = self.open_case()

        def simultaneous(_):
            self.board.alerts("audit1")
            return self.fresh(active)

        with ThreadPoolExecutor(max_workers=6) as pool:
            self.assertTrue(all(d == active for d in pool.map(simultaneous, range(24))))
        self.assertEqual(len(followups(active)), 1)

        def resolve_once(_):
            try:
                return self.resolve(active)
            except Conflict:
                return None

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(resolve_once, range(4)))
        self.assertEqual(sum(x is not None for x in results), 1)
        self.assertEqual(len(self.cases()), 1)
        done = self.fresh(active)
        self.assertEqual(sum(e["event"] == "resolve" for e in done["events"]), 2)
        self.assertEqual(done["rechecks"], 1)
        self.assertEqual(self.board.scale_audit("audit1", {"state": "SCALE_CLOSED"})["total"], 1)

    def test_old_report_wording_is_bound_to_archive_not_to_later_case_changes(self):
        first = self.compliance(self.send(pairs=((1, 1),)))
        other = self.send("yi", ((2, 2),))
        self.act(other, "biz2", "review", decision="reject", reason="scope")
        self.approve(first, "audit1")
        saved = self.archive(first)
        # Pre-upgrade archives did not declare a scale report format.
        meta = self.board.cards[saved["id"]].meta
        event = next(e for e in meta["events"] if e["event"] == "archived")
        old = dict(event)
        old.pop("scale_format", None)
        with patch.dict(event, old, clear=True):
            legacy = self.internal(saved)
            self.assertIn("关联预警已自动结束，未作人工处置", legacy)
        self.assertIn("关联预警本轮已自动结束", self.internal(saved))
        self.assertNotIn("未作人工处置", self.internal(saved))

    def test_frozen_task_with_automatically_ended_followup_does_not_deny_prior_review(self):
        self.start(routing(limits={"domestic_people": 2}))
        kept = self.compliance(self.send(pairs=((1, 1),)))
        more = self.compliance(self.send("yi", ((2, 2), (3, 3))))
        done = self.resolve(self.open_case())
        later = self.compliance(self.send("ding", ((4, 4),)))
        self.act(later, "audit1", "review", decision="reject", reason="scope")
        self.assertEqual(self.open_case()["id"], done["id"])
        self.act(more, "audit1", "review", decision="reject", reason="scope")
        self.assertEqual(self.fresh(done)["state"], "SCALE_ENDED")
        self.approve(kept, "audit1")
        saved = self.archive(kept)
        for report in (self.internal(saved), self.internal(saved, "audit1", include_scale=True)):
            self.assertIn("自动结束", report)
            self.assertNotIn("未作人工处置", report)
        self.assertNotIn(done["id"], self.internal(saved))
        self.assertEqual(self.item(saved)["items"][0]["archive"]["state"], "SCALE_ENDED")

    def test_deferred_during_source_gap_does_not_become_a_false_disposition(self):
        self.send()
        extra = self.send("yi", ((3, 3),))
        done = self.resolve(self.open_case())
        path = self.board.source(extra["id"]) / "orders.csv"
        raw = path.read_bytes()
        path.write_bytes(raw.replace(b"1.0", b"3.5"))
        partial = self.fresh(done)
        self.assertTrue(partial["deferred"])
        self.assertTrue(partial["live"])
        self.assertFalse(partial["mine"])
        self.assertIn("暂缓判断是否重开", self.single(partial)["markdown"])
        path.write_bytes(raw)
        restored = self.fresh(done)
        self.assertFalse(restored.get("deferred"))
        self.assertEqual(restored["events"], done["events"])
        self.assertNotIn("暂缓判断是否重开", self.single(restored)["markdown"])

    def test_interrupted_reopen_leaves_no_partial_event_or_approval_and_retries_once(self):
        original = self.compliance(self.send())
        done = self.resolve(self.open_case())
        db = self.board.reviews.db

        def ledger():
            return tuple(
                db.execute("SELECT count(*) FROM " + t).fetchone()[0]
                for t in (
                    "scale_cases",
                    "scale_source_sets",
                    "scale_exports",
                    "scale_checkpoints",
                    "scale_participation",
                )
            )

        initial = ledger()
        with patch.object(self.board.reviews, "_save", side_effect=Conflict("暂时不可写")):
            self.send("yi", ((3, 3),))
            self.assertEqual(ledger(), initial)
            row = db.execute("SELECT body FROM scale_cases").fetchone()
            self.assertEqual(parse_json(row[0])["events"], done["events"])
            with self.assertRaises(Conflict):
                self.approve(original, "audit1")
            self.assertEqual(ledger(), initial)
        again = self.open_case()
        self.assertEqual(again["id"], done["id"])
        self.assertEqual(len(followups(again)), 1)
        self.assertEqual(ledger(), (1, 2, 0, 0, 2))
        self.assertEqual(self.fresh(again), again)

    def test_new_line_or_quantity_change_cannot_transfer_across_reviewer_rebinding(self):
        first = self.compliance(self.send())
        closed = self.resolve(self.open_case(), message="上次办理意见甲")
        self.send("yi", ((3, 3),))
        case = self.open_case()
        self.assertEqual(case["id"], closed["id"])
        self.start(
            routing(limits={"domestic_people": 2}, evidence_contact="yi", alert_reviewer="audit2")
        )
        for user in ("audit1", "audit2", "yi", "audit3"):
            with self.assertRaises(Hidden):
                self.board.detail(case["id"], user)
        replacement = self.open_case("audit2")
        self.assertNotEqual(replacement["id"], case["id"])
        self.assertNotIn("rechecks", replacement)
        self.assertNotIn("上次办理意见甲", str(replacement))
        self.assertEqual(self.sources(replacement, "audit2")["items"], [])
        with self.assertRaises(Hidden):
            self.board.detail(first["id"], "audit2")
        with self.assertRaises(Denied):
            self.board.scale_audit("audit1", {})
        self.start(self.cfg)
        self.assertEqual(self.fresh(case), case)
        self.assertFalse(self.cases("audit2"))

    def test_in_place_rework_only_adds_a_verified_new_version_once(self):
        a, b = self.verified_pair()
        closed = self.resolve(self.open_case())
        old_ref = self.sources(closed, point=2)["items"][0]["ref"]
        self.act(a, "audit1", "review", decision="reject", reason="scope")
        lower = self.resolve(self.open_case())
        returned = self.board.detail(a["id"], "jia")
        self.act(returned, "jia", "narrow", omit=["model"])
        preflight = self.wait(a)
        self.assertEqual(preflight["state"], "SCOPE")
        self.assertEqual(self.fresh(lower)["events"], lower["events"])
        revised = self.run_task(preflight)
        self.assertEqual(revised["generation"], 2)
        raised = self.open_case()
        self.assertEqual(raised["id"], closed["id"])
        self.assertEqual(raised["current"]["row"]["value"], 3)
        self.assertEqual(
            [e["recheck"]["cause"] for e in followups(raised)], ["decrease", "increase"]
        )
        self.assertEqual(self.ids(self.sources(raised)), [b["id"]])
        self.compliance(revised)
        # Only A contributed at the trigger. Its superseded version is no
        # longer available. B first appeared at the initial resolution.
        trigger = self.sources(raised, point=1)
        self.assertEqual((trigger["coverage"], self.ids(trigger)), ("limited", []))
        self.assertEqual(self.ids(self.sources(raised, point=2)), [b["id"]])
        first, second = self.sources(raised, point=len(raised["events"]))["items"]
        self.assertEqual((first["id"], first["generation"]), (a["id"], 2))
        self.assertNotEqual(first["ref"], old_ref)
        self.assertEqual(second["id"], b["id"])
        self.assertEqual(self.fresh(raised), raised)
        report = self.single(raised)["markdown"]
        self.assertIn(first["ref"], report)
        self.assertNotIn(old_ref, report)
        self.assertIn("第 2 次重开", report)
        self.assertEqual(self.cases()[0]["id"], closed["id"])
        self.assertEqual(len(self.cases()), 1)

    def test_confirmed_minimum_growth_is_visible_even_with_a_gap(self):
        self.send()
        extra = self.send("yi", ((3, 3),))
        closed = self.resolve(self.open_case())
        path = self.board.source(extra["id"]) / "orders.csv"
        raw = path.read_bytes()
        path.write_bytes(raw.replace(b"1.0", b"3.5"))
        self.assertTrue(self.fresh(closed)["deferred"])
        self.send("ding", ((4, 4), (5, 5)))
        now = self.open_case()
        self.assertEqual(now["current"]["row"]["value"], 4)
        self.assertTrue(now["current"]["row"]["uncertain"])
        self.assertNotIn("deferred", now)
        self.assertEqual(now["events"][-1]["recheck"]["cause"], "increase")
        self.assertIn("仍需复核", self.single(now)["markdown"])
        path.write_bytes(raw)
        updated = self.fresh(now)
        self.assertEqual(updated["current"]["row"]["value"], 5)
        self.assertEqual(updated["events"], now["events"])
        self.assertEqual(len(self.cases()), 1)

    def test_supplement_ends_with_rearmed_line_and_no_contact_from_old_case(self):
        first = self.send()
        self.resolve(self.open_case())
        extra = self.send("yi", ((3, 3),))
        wait = self.act(self.open_case(), "audit1", "request", comment="请核对此轮统计口径")
        contact = self.board.detail(wait["id"], "yi")
        self.act(first, "biz1", "review", decision="reject", reason="scope")
        ended = self.fresh(wait)
        self.assertEqual(ended["state"], "SCALE_ENDED")
        self.assertFalse(ended["live"])
        self.assertFalse(self.cases("yi"))
        self.send("ding", ((4, 4),))
        renewed = self.open_case()
        self.assertNotEqual(renewed["id"], wait["id"])
        self.assertEqual(renewed["current"]["row"]["value"], 2)
        self.assertNotIn("请核对此轮统计口径", str(renewed))
        with self.assertRaises(Hidden):
            self.act(contact, "yi", "material", comment="迟到的补充材料")
        self.assertEqual(self.fresh(ended), ended)
        self.assertEqual(self.fresh(renewed), renewed)
        self.assertEqual(len([c for c in self.cases() if c["mine"]]), 1)
        self.assertEqual(self.compliance(extra)["scale_gate"]["pending"], 1)

    def test_legacy_line_reopening_is_counted_without_rewriting_archived_events(self):
        from vdc.grading.cumulative import size_test

        def limits(name):
            return ("PI", 3) if name == "domestic_people" else size_test(name)

        with patch("vdc.grading.alerts.size_test", side_effect=limits):
            self.send()
            self.resolve(self.open_case())
            self.send("yi", ((3, 3),))
            db = self.board.reviews.db

            def stored():
                return parse_json(db.execute("SELECT body FROM scale_cases").fetchone()[0])

            with db:
                legacy = stored()
                self.assertEqual(legacy["events"][-1]["event"], "escalated")
                del legacy["events"][-1]["recheck"]
                self.board.reviews._save(legacy, previous=legacy["seq"])
            self.start(self.cfg)
            db = self.board.reviews.db
            old = self.open_case()
            self.assertEqual(old["rechecks"], 1)
            self.assertEqual(followups(old)[0]["recheck"], {"cause": "line", "previous": 2})
            self.assertEqual(stored(), legacy)
            self.resolve(old)
            self.send("ding", ((4, 4),))
            new = self.open_case()
            self.assertEqual(new["rechecks"], 2)
            self.assertEqual(len(self.cases()), 1)
            self.assertEqual(self.cases()[0]["rechecks"], 2)
            self.assertEqual(stored()["events"][:3], legacy["events"])
            self.assertEqual(self.preview(new)["points"][2]["label"], "追加达线 1 · 第 1 次重开")
            text = self.single(new)["markdown"]
            self.assertIn("第 2 次重开", text)
            self.assertIn("再次复核 2 次，已完成处置 2 次", text)
            self.assertEqual(stored()["events"][:3], legacy["events"])
