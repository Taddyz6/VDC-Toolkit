"""Verify the workflow as different people, even within the same role."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from vdc.workbench.access import Denied, Hidden, Roster
from vdc.workbench.board import Board, Conflict

from .test_intake import sheet

MEMBERS = {
    "applicant": ["jia", "yi"],
    "business": ["biz1", "biz2"],
    "compliance": ["law1", "law2"],
}


def request(**updates):
    return {
        "kind": "service",
        "authorized": True,
        "business": "biz1",
        "compliance": "law1",
        "rules": False,
        **updates,
    }


class AccessTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.board = Board(Path(d.name), roster=Roster(MEMBERS))
        self.addCleanup(self.board.close)

    def new(self):
        self.key = self.board.submit(request(), sheet(), user="jia")["id"]
        self.board.wait(self.key, 10)

    def action(self, user, action, **extra):
        state = self.board.detail(self.key, "jia")
        return self.board.action(
            self.key,
            action,
            {"seq": state["seq"], "revision": state["revision"], **extra},
            user=user,
        )

    def todos(self, who):
        return [t["id"] for t in self.board.tasks(who) if t["mine"]]

    def scope(self):
        self.action("biz1", "scope", decision="approve", confirmed=True)
        self.board.wait(self.key, 10)

    def preview(self, who, original=False):
        result = self.action(who, "preview", table="orders", start=0, original=original)
        if "coverage" in result:
            for table in ("vehicles", "faults"):
                self.action(who, "preview", table=table)
        return result

    def approve(self, who):
        return self.action(
            who, "review", decision="approve", checks=self.board.detail(self.key, who)["checks"]
        )

    def test_three_inboxes_binding_and_two_distinct_review_receipts(self):
        self.new()
        self.assertEqual(self.todos("biz1"), [self.key])
        self.assertEqual(self.todos("jia"), [])
        self.assertEqual(self.board.tasks("law1"), [])
        self.scope()
        self.assertEqual(self.todos("biz1"), [self.key])
        self.assertFalse(self.board.tasks("biz1")[0]["handled"])
        self.assertNotIn("review", self.board.detail(self.key, "jia")["allowed"])
        self.preview("jia")
        with self.assertRaises(Conflict):
            self.approve("biz1")
        self.preview("biz1")
        self.assertEqual(self.approve("biz1")["state"], "COMPLIANCE")
        self.assertFalse(self.todos("biz1"))
        self.assertEqual(self.todos("law1"), [self.key])
        self.assertTrue(self.board.tasks("biz1")[0]["handled"])
        with self.assertRaises(Conflict):
            self.approve("law1")
        self.assertIn("source", self.preview("law1", True))
        self.approve("law1")
        self.assertEqual(self.todos("jia"), [self.key])
        self.assertFalse(self.todos("law1"))
        archived = self.action("jia", "archive")
        self.assertEqual(archived["state"], "ARCHIVED")
        self.assertFalse(self.todos("jia"))
        self.assertEqual(
            [e["actor"] for e in archived["events"] if e["event"] == "decision"], ["biz1", "law1"]
        )
        for who in ("jia", "biz1", "law1"):
            self.assertNotIn("preview", self.board.detail(self.key, who)["allowed"])

    def test_wrong_role_or_same_role_other_person_gets_no_task_access(self):
        self.new()
        for user in ("yi", "biz2", "law1", "law2"):
            self.assertFalse(self.board.tasks(user))
            with self.assertRaises(Hidden):
                self.board.detail(self.key, user)
            with self.assertRaises(Hidden):
                self.action(user, "scope", decision="approve", confirmed=True)
        with self.assertRaises(Denied):
            self.action("jia", "scope", decision="approve", confirmed=True)
        with self.assertRaises(Denied):
            self.action("biz1", "scope", decision="approve", confirmed=True, actor="jia")
        self.scope()
        with self.assertRaises(Denied):
            self.preview("biz1", True)
        for user, act in (
            ("jia", "review"),
            ("biz1", "correct"),
            ("biz1", "archive"),
            ("biz1", "purge"),
        ):
            with self.assertRaises(Denied):
                self.action(user, act)
        self.preview("biz1")
        self.approve("biz1")
        for user in ("law2", "biz2", "yi"):
            with self.assertRaises(Hidden):
                self.preview(user)
        with self.assertRaises(Denied):
            self.preview("biz1")
        with self.assertRaises(Denied):
            self.action("law1", "correct")

    def test_archived_report_uses_only_verified_internal_aggregates(self):
        self.new()
        self.scope()
        with self.assertRaises(Denied):
            self.action("jia", "report")
        self.preview("biz1")
        self.approve("biz1")
        self.preview("law1", True)
        private = "受限复核意见[链接](https://invalid.test)"
        self.action(
            "law1",
            "review",
            decision="reject",
            reason="scope",
            comment=private,
            location={"table": "orders", "index": 1},
        )
        self.action("jia", "narrow", omit=["note"])
        self.board.wait(self.key, 10)
        self.scope()
        for user in ("biz1", "law1"):
            self.preview(user)
            self.approve(user)
        with self.assertRaises(Denied):
            self.action("law1", "report")
        closed = self.action("jia", "archive")
        self.assertIn("report", closed["allowed"])
        with self.assertRaises(ValueError):
            self.action("jia", "report", original=True)
        for user in ("yi", "biz2", "law2"):
            with self.assertRaises(Hidden):
                self.action(user, "report")
        payload = self.action("jia", "report")
        self.assertEqual(set(payload), {"markdown", "filename"})
        self.assertEqual(payload["filename"], f"{self.key}-v2-review.md")
        doc = payload["markdown"]
        for text in (
            "# 车机重启复现",
            self.key,
            closed["revision"],
            closed["seal"],
            "内部归档",
            "工单表第 2 行",
            "7 / 7 行",
            "工单表 6（原表第 7 列）",
            "V1",
            "V2",
            "车辆代号",
            "删除整列",
            "未启用",
            "不授予对外提供权限",
            "业务复核",
            "合规复核",
            "复核人",
            "范围确认",
        ):
            self.assertIn(text, doc)
        for text in (
            private,
            "受限复核意见",
            "https:",
            "1990000",
            "ZZZ9",
            "WO-00",
            "交车点",
            "示例市",
            str(self.board.root),
            "V-",
            "W-",
            "law1",
            "biz1",
            "jia",
            "](scope-check.json)",
        ):
            self.assertNotIn(text, doc)
        for user in ("biz1", "law1"):
            self.assertEqual(self.action(user, "report"), payload)
        loaded = self.board.detail(self.key, "jia")
        self.assertEqual(
            [e["actor"] for e in loaded["events"] if e["event"] == "report"],
            ["jia", "biz1", "law1"],
        )
        self.assertEqual(loaded["seq"], closed["seq"])
        target = self.board.engine(self.key) / closed["revision"] / "candidate" / "orders.csv"
        target.write_bytes(b"changed after archive")
        with self.assertRaises(Conflict):
            self.board.action(
                self.key,
                "report",
                {"revision": closed["revision"], "seq": closed["seq"]},
                user="jia",
            )
        self.assertEqual(self.board.detail(self.key, "jia")["state"], "INVALID")

    def test_damaged_coverage_receipt_cannot_create_a_report(self):
        self.new()
        self.scope()
        for user in ("biz1", "law1"):
            self.preview(user)
            self.approve(user)
        self.action("jia", "archive")
        meta = self.board.cards[self.key].meta
        entry = next(e for e in meta["events"] if e["event"] == "decision")
        entry["coverage"]["loaded"] -= 1
        self.assertEqual(self.board.detail(self.key, "jia")["state"], "INVALID")
        with self.assertRaises(Denied):
            self.action("jia", "report")

    def test_return_note_goes_to_owner_and_only_owner_can_resubmit(self):
        self.new()
        self.scope()
        self.preview("biz1")
        self.approve("biz1")
        self.action(
            "law1", "review", decision="reject", reason="scope", comment="备注与复现无关，请移除。"
        )
        self.assertEqual(self.todos("jia"), [self.key])
        self.assertFalse(self.todos("law1"))
        item = self.board.detail(self.key, "jia")
        self.assertEqual(item["events"][-1]["comment"], "备注与复现无关，请移除。")
        self.assertNotIn("复现无关", str(self.board.tasks("jia")))
        self.assertNotIn("复现无关", str(item["summary"]))
        with self.assertRaises(Hidden):
            self.board.submit(request(), sheet(), user="yi", parent=self.key)
        self.action("jia", "narrow", omit=["note"])
        self.board.wait(self.key, 10)
        self.assertEqual(self.todos("biz1"), [self.key])
        self.assertEqual(self.todos("jia"), [])
        self.scope()
        self.assertFalse(self.todos("law1"))
        self.assertEqual(self.board.tasks("law1"), [])
        with self.assertRaises(Hidden):
            self.board.detail(self.key, "law1")
        self.assertEqual(
            self.board.detail(self.key, "jia")["summary"]["reviews"]["business"], "pending"
        )

    def test_out_of_band_review_never_counts_as_a_workbench_signoff(self):
        from vdc import workflow

        self.new()
        self.scope()
        detail = self.board.detail(self.key, "biz1")
        # A separate local CLI invocation has no web session or assignment context.
        workflow.review(
            self.board.engine(self.key), detail["revision"], "compliance", "law2", "approve"
        )
        with self.assertRaises(ValueError):
            self.board.action(
                self.key,
                "preview",
                {"seq": detail["seq"], "revision": detail["revision"], "table": "orders"},
                user="biz1",
            )
        self.assertEqual(self.board.detail(self.key, "jia")["state"], "INVALID")
        self.assertEqual(self.todos("jia"), [self.key])
        self.assertFalse(self.todos("law1"))

    def test_changed_assignment_does_not_transfer_access(self):
        self.new()
        self.scope()
        self.board.cards[self.key].meta["handlers"]["business"] = "biz2"
        self.assertEqual(self.board.tasks("biz2"), [])
        with self.assertRaises(Hidden):
            self.board.detail(self.key, "biz2")
        self.assertEqual(self.board.detail(self.key, "jia")["state"], "INVALID")

    def test_comment_safety_and_stale_receipt_on_restart(self):
        self.new()
        for bad in (123, "示例\n换行", "a" * 201, "19900000001"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.action("biz1", "scope", decision="reject", reason="data", comment=bad)
        self.scope()
        self.preview("biz1")
        self.approve("biz1")
        self.action("law1", "review", decision="reject", reason="scope", comment="请收窄范围")
        root = self.board.root
        self.board.close()
        self.board = Board(root, roster=Roster(MEMBERS))
        self.addCleanup(self.board.close)
        self.assertEqual(self.todos("jia"), [self.key])
        self.assertEqual(self.board.detail(self.key, "jia")["events"][-1]["comment"], "请收窄范围")
        self.action("jia", "narrow", omit=["note"])
        self.board.wait(self.key, 10)
        self.scope()
        with self.assertRaises(Conflict):
            self.approve("biz1")

    def test_related_replacement_closes_previous_todo_and_blocks_double_link(self):
        self.new()
        self.action("biz1", "scope", decision="reject", reason="data")
        new = self.board.submit(request(), sheet(), user="jia", parent=self.key)
        self.board.wait(new["id"], 10)
        self.assertEqual(self.todos("jia"), [])
        self.assertEqual(self.todos("biz1"), [new["id"]])
        self.assertEqual(self.board.detail(self.key, "jia")["superseded_by"], new["id"])
        with self.assertRaises(Conflict):
            self.board.submit(request(), sheet(), user="jia", parent=self.key)
        # A superseded record is historical, but its raw inputs must still be
        # removable by the owner. Cleaning it must not delete the replacement.
        self.assertEqual(self.board.detail(self.key, "jia")["allowed"], ["purge"])
        with self.assertRaises(Denied):
            self.action("biz1", "purge", confirm=self.key)
        self.action("jia", "purge", confirm=self.key)
        self.assertEqual(self.todos("biz1"), [new["id"]])
        self.assertFalse(self.board.detail(new["id"], "jia")["parent_available"])

    def test_unknown_or_mixed_assignments_never_reach_intake(self):
        with patch("vdc.workbench.board.create") as create:
            for user, updates in (
                ("biz1", {}),
                ("law1", {}),
                ("jia", {"actor": "yi"}),
                ("jia", {"role": "business"}),
                ("jia", {"business": "law1"}),
                ("jia", {"business": "jia"}),
                ("jia", {"compliance": "law3"}),
                ("jia", {"compliance": None}),
            ):
                with self.subTest(user=user, changes=updates), self.assertRaises(ValueError):
                    self.board.submit(request(**updates), sheet(), user=user)
            create.assert_not_called()
        with self.assertRaises(ValueError):
            Roster(MEMBERS | {"business": ["Jia"]})
        with self.assertRaises(ValueError):
            Roster(MEMBERS | {"compliance": []})

    def test_roster_change_does_not_reassign_existing_pending_task(self):
        self.new()
        self.assertEqual(self.board.missing_assignments(), 0)
        root = self.board.root
        self.board.close()
        self.board = Board(root, roster=Roster(MEMBERS | {"business": ["biz2"]}))
        self.addCleanup(self.board.close)
        self.assertEqual(self.board.missing_assignments(), 1)
        self.assertEqual(self.board.tasks("biz2"), [])
        self.assertEqual(self.board.detail(self.key, "jia")["handler"], "biz1")
        with self.assertRaises(Hidden):
            self.action("biz2", "scope", decision="approve", confirmed=True)
