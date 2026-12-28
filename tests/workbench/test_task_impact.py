"""Separate follow-up of historically approved task versions in reopened scale reviews."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from vdc.files import parse_json
from vdc.workbench.access import Denied, Hidden
from vdc.workbench.records import Conflict

from .test_history import MEDIA
from .test_scale_comparison import ReportCase
from .test_scale_reviews import routing


class ImpactCase(ReportCase):
    def setUp(self):
        super().setUp()
        self.cfg = routing(
            limits={"domestic_people": 2}, review_before_approval=True, evidence_contact="yi"
        )
        self.start(self.cfg)

    def view(self, task, user="audit1"):
        return self.board.detail(task["id"], user)

    def todo(self, task, who):
        return [t for t in self.board.tasks(who) if t["id"] == task["id"] and t["mine"]]

    def handle(self, task, who, op, **kwargs):
        return self.act(task, who, "impact", token=task["impact"]["token"], op=op, **kwargs)

    def conclude(self, task, who="audit1", **extra):
        params = {"decision": "maintain", "checked": True, "comment": "本次核对后沿用原范围"}
        return self.handle(task, who, "resolve", **(params | extra))

    def first(self, reviewer="audit1", *, archive=True):
        a = self.compliance(self.send(compliance=reviewer))
        self.resolve(self.open_case())
        approved = self.approve(a, reviewer)
        return self.archive(approved) if archive else approved

    def increase(self, n=3):
        return self.send("yi", ((n, n),))

    def late(self):
        a = self.finish(self.send(pairs=((1, 1),)))
        self.increase(2)
        self.resolve(self.open_case())
        self.increase(3)
        return a


class AssessmentTests(ImpactCase):
    def test_approved_and_archived_are_reviewed_on_their_original_versions(self):
        a, b = self.verified_pair()
        self.resolve(self.open_case())
        one = self.approve(a, "audit1")
        self.approve(b, "audit1")
        two = self.archive(b)
        before = self.internal(two, "audit1", include_scale=True)
        self.assertFalse(self.todo(one, "audit1"))
        self.assertFalse(self.todo(two, "audit1"))
        self.increase(4)
        case = self.open_case()
        for old, state in ((one, "REVIEWED"), (two, "ARCHIVED")):
            view = self.view(old)
            work = view["impact"]
            self.assertEqual(view["state"], state)
            self.assertEqual(work["state"], "review")
            self.assertEqual(work["allowed"], ["request", "resolve"])
            cause = work["items"][0]
            self.assertEqual((cause["case"], cause["point"]), (case["id"], 3))
            self.assertEqual((cause["stage"], cause["reason"]), (state, "covered"))
            self.assertEqual((cause["previous"], cause["amount"]), (3, 4))
            self.assertEqual(len(self.todo(old, "audit1")), 1)
            self.assertNotIn("impact", self.view(old, old["actor"]))
            self.assertNotIn("impact", self.view(old, old["handlers"]["business"]))
            self.assertNotIn("impact", self.view(old)["events"][-1])
        # The original archive action and the new review have independent records.
        newer = self.archive(one)
        self.assertEqual(self.view(newer)["impact"]["items"][0]["stage"], "REVIEWED")
        self.resolve(case)
        self.assertEqual(len(self.todo(two, "audit1")), 1)
        current = self.view(two)
        self.conclude(current)
        self.assertEqual(self.view(two)["impact"]["state"], "done")
        self.assertFalse(self.todo(two, "audit1"))
        self.assertEqual(self.view(two)["events"], current["events"])
        self.assertEqual(self.internal(two, "audit1", include_scale=True), before)

    def test_pre_alert_archive_gets_a_task_only_material_request_without_retroactive_link(self):
        old = self.late()
        case = self.open_case()
        current = self.view(old)
        self.assertNotIn("items", current["scale_review"])
        self.assertEqual(current["impact"]["state"], "material")
        self.assertEqual(current["impact"]["items"][0]["reason"], "unlinked")
        invite = self.view(old, "jia")
        self.assertEqual(invite["impact"]["allowed"], ["material"])
        self.assertEqual(len(self.todo(old, "jia")), 1)
        self.assertFalse(self.todo(old, "audit1"))
        for item in (case["id"], "domestic_people", "previous", "recheck", "items", "audit2"):
            self.assertNotIn(item, str(invite["impact"]))
        sent = self.handle(invite, "jia", "material", comment="已核对本任务使用目的和授权有效期")
        self.assertNotIn("impact", sent)
        self.assertFalse(self.todo(old, "jia"))
        self.assertEqual(len(self.todo(old, "audit1")), 1)
        ready = self.view(old)
        self.assertEqual(ready["impact"]["state"], "ready")
        self.assertIn("授权有效期", str(ready["impact"]["events"]))
        self.conclude(ready)
        self.assertFalse(self.todo(old, "audit1"))
        self.assertNotIn(case["id"], self.internal(old, "audit1"))

    def test_duplicate_does_not_issue_work_and_pending_approval_is_not_historical(self):
        a = self.first()
        self.send("yi", ((2, 2),))
        self.assertNotIn("impact", self.view(a))
        new = self.compliance(self.increase())
        self.assertNotIn("impact", self.view(new))
        self.resolve(self.open_case())
        self.approve(new, "audit1")
        b = self.archive(new)
        self.start(self.cfg)
        self.assertNotIn("impact", self.view(b))
        self.assertEqual(len(self.todo(a, "audit1")), 1)
        self.assertEqual(len(self.view(a)["impact"]["items"]), 1)

    def test_dual_metric_reopening_groups_by_task_and_does_not_duplicate_on_restart(self):
        self.cfg = routing(limits={"vehicles": 2, "domestic_people": 2})
        self.start(self.cfg)
        a = self.send()
        for metric in ("vehicles", "domestic_people"):
            self.resolve(self.open_case(metric=metric))
        old = self.finish(a)
        self.increase()
        for _ in range(2):
            self.start(self.cfg)
            current = self.view(old)
            self.assertEqual(len(self.todo(old, "audit1")), 1)
            self.assertEqual(
                {i["metric"] for i in current["impact"]["items"]}, {"vehicles", "domestic_people"}
            )
            self.assertEqual(len(current["impact"]["items"]), 2)
        self.conclude(current)
        self.assertFalse(self.todo(old, "audit1"))
        for metric in ("vehicles", "domestic_people"):
            self.resolve(self.open_case(metric=metric))
        self.increase(4)
        fresh = self.view(old)
        self.assertEqual(len(self.todo(old, "audit1")), 1)
        self.assertEqual(len(fresh["impact"]["items"]), 4)
        self.assertEqual(
            [i["state"] for i in fresh["impact"]["items"]], ["done", "done", "review", "review"]
        )
        self.assertEqual(sum(e["kind"] == "resolve" for e in fresh["impact"]["events"]), 1)


class WorkflowTests(ImpactCase):
    def test_supplements_and_decisions_do_not_modify_the_task_or_release_alert(self):
        target = self.first()
        self.increase()
        case = self.open_case()
        card = self.board.cards[target["id"]]
        old = card.path.read_bytes()
        view = self.view(target)
        self.assertIn("impact", self.board.updates("audit1", target["id"], target["seq"]))
        waiting = self.handle(view, "audit1", "request", topic="purpose")
        self.assertEqual(waiting["impact"]["topic"], "purpose")
        self.assertFalse(self.todo(target, "audit1"))
        self.assertEqual(len(self.todo(target, "jia")), 1)
        update = self.board.updates("jia", target["id"], target["seq"])
        self.assertIsNone(update["current"])
        self.assertEqual(update["impact"]["topic"], "purpose")
        self.assertNotIn("impact", self.board.updates("biz1", target["id"], target["seq"]))
        with self.assertRaises(Conflict):
            self.conclude(view)
        self.start(self.cfg)
        invite = self.view(target, "jia")
        for forbidden in ("wrn-", "内部管理线", "domestic_people", "规模预警", "授权内核对"):
            self.assertNotIn(forbidden, str(invite["impact"]))
        with self.assertRaises(ValueError):
            self.handle(invite, "jia", "material", comment="联系电话 13800138000")
        with self.assertRaises(Denied):
            self.handle(invite, "jia", "resolve", decision="maintain", checked=True, comment="确认")
        self.handle(invite, "jia", "material", comment="授权内核对说明")
        with self.assertRaises(Denied):
            self.handle(invite, "jia", "material", comment="重复提交")
        ready = self.view(target)
        with self.assertRaises(ValueError):
            self.conclude(ready, checked=False)
        self.conclude(
            ready,
            decision="followup",
            comment="已登记后续核查",
            requirement="请核对该任务的留存情况",
        )
        self.assertEqual(card.path.read_bytes(), old)
        self.assertEqual(self.open_case(), case)
        self.assertEqual(self.view(target)["impact"]["state"], "done")
        self.assertNotIn("impact", self.view(target, "biz1"))
        request = self.view(target, "jia")["impact"]
        self.assertEqual(request["remediation"]["state"], "requested")
        self.assertNotIn("已登记后续核查", str(request))
        self.assertFalse(self.todo(target, "audit1"))

    def test_hidden_task_goes_only_to_its_assignee_and_never_to_the_alert_owner(self):
        task = self.first("audit2")
        self.increase()
        case = self.open_case()
        self.assertTrue(self.todo(task, "audit2"))
        self.assertFalse(self.todo(task, "audit1"))
        limited = self.view(task, "audit2")
        self.assertNotIn("items", limited["impact"])
        self.assertNotIn("conditions", str(limited["impact"]))
        for s in ("wrn-", "domestic_people", "recheck", "internal", "previous", case["id"]):
            self.assertNotIn(s, str(limited["impact"]))
        with self.assertRaises(Hidden):
            self.board.detail(case["id"], "audit2")
        for who in ("audit1", "audit3", "biz2", "yi", "ding"):
            with self.assertRaises(Hidden):
                self.view(task, who)
            with self.assertRaises(Hidden):
                self.handle(limited, who, "request", topic="purpose")
        with self.assertRaises(Denied):
            self.handle(limited, "biz1", "request", topic="authority")
        self.conclude(limited, "audit2")
        self.assertFalse(self.todo(task, "audit2"))
        self.assertEqual(self.preview(case)["impacts"], [])
        self.assertNotIn("已登记后续核查", self.single(case)["markdown"])

    def test_request_keeps_one_card_and_a_new_reopening_invalidates_a_stale_form(self):
        a = self.first()
        self.increase()
        self.handle(self.view(a), "audit1", "request", topic="basis")
        invitation = self.view(a, "jia")
        self.resolve(self.open_case())
        self.increase(4)
        self.assertEqual(len(self.todo(a, "jia")), 1)
        with self.assertRaises(Conflict):
            self.handle(invitation, "jia", "material", comment="不是最新范围")
        latest = self.view(a, "jia")
        self.assertEqual(latest["impact"]["topic"], "basis")
        self.handle(latest, "jia", "material", comment="更新后的授权口径")
        after = self.view(a)
        self.assertEqual(len(after["impact"]["items"]), 2)
        self.assertEqual([e["kind"] for e in after["impact"]["events"]], ["request", "material"])
        self.conclude(after)
        self.assertFalse(self.todo(a, "audit1"))

    def test_concurrent_resolutions_do_not_complete_twice(self):
        a = self.first()
        self.increase()
        pending = self.view(a)

        def try_once(_):
            try:
                self.conclude(pending)
                return True
            except Conflict:
                return False

        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(pool.map(try_once, range(8))), 1)
        self.assertEqual(len(self.view(a)["impact"]["events"]), 1)
        self.start(self.cfg)
        self.assertFalse(self.todo(a, "audit1"))
        self.assertEqual(self.view(a)["impact"]["state"], "done")

    def test_linked_scope_change_and_purge_never_transfer_material_or_old_access(self):
        old = self.first()
        self.increase()
        self.handle(self.view(old), "audit1", "request", topic="authority")
        self.handle(self.view(old, "jia"), "jia", "material", comment="变更前内部佐证")
        previous = self.view(old)
        self.start(
            routing(limits={"domestic_people": 2}, alert_reviewer="audit2", evidence_contact="yi")
        )
        self.assertFalse(self.todo(old, "audit1"))
        self.assertNotIn("impact", self.view(old))
        with self.assertRaises(Denied):
            self.conclude(previous)
        self.assertNotIn("变更前内部佐证", str(self.board.tasks("audit2")))
        self.start(self.cfg)
        self.assertEqual(self.view(old)["impact"], previous["impact"])
        self.act(self.view(old, "jia"), "jia", "purge", confirm=old["id"])
        self.assertEqual(
            self.board.reviews.db.execute("SELECT count(*) FROM scale_impacts").fetchone()[0], 0
        )
        self.assertFalse(self.todo(old, "audit1"))
        with self.assertRaises(Hidden):
            self.conclude(previous)


class EvidenceTests(ImpactCase):
    def test_reopen_saves_task_journal_and_source_manifest_atomically(self):
        old = self.first()
        db = self.board.reviews.db

        def counts():
            return [
                db.execute("SELECT count(*) FROM " + k).fetchone()[0]
                for k in (
                    "scale_source_sets",
                    "scale_participation",
                    "scale_checkpoints",
                    "scale_impacts",
                )
            ]

        before = counts()
        with patch("vdc.workbench.task_impact._save", side_effect=Conflict("中断")):
            self.increase()
            self.assertEqual(before, counts())
            self.assertEqual(
                parse_json(db.execute("SELECT body FROM scale_cases").fetchone()[0])["state"],
                "SCALE_CLOSED",
            )
            with self.assertRaises(Conflict):
                self.board.tasks("audit1")
        self.assertEqual(len(self.todo(old, "audit1")), 1)
        self.assertEqual(counts()[-1], 1)
        self.assertEqual(len(self.view(old)["impact"]["items"]), 1)

    def test_upgrade_recovers_only_open_rechecks_from_frozen_membership(self):
        old = self.first()
        self.increase()
        pending = self.view(old)
        db = self.board.reviews.db
        with db:
            db.execute("DELETE FROM scale_impacts")
        self.start(self.cfg)
        self.assertEqual(self.view(old)["impact"], pending["impact"])
        self.conclude(self.view(old))
        self.start(self.cfg)
        self.assertEqual(self.view(old)["impact"]["state"], "done")
        self.assertFalse(self.todo(old, "audit1"))

    def test_pending_original_alert_when_approved_needs_material_even_if_archived_after_resolution(
        self,
    ):
        self.start(routing(limits={"domestic_people": 2}))
        task = self.compliance(self.send())
        self.approve(task, "audit1")
        self.resolve(self.open_case())
        old = self.archive(task)
        self.increase()
        self.assertEqual(self.view(old)["impact"]["items"][0]["reason"], "pending")
        self.assertEqual(self.view(old, "jia")["impact"]["topic"], "authority")

    def test_impact_comparison_and_both_exports_use_only_visible_aliases_and_no_comment_text(self):
        a, b = self.verified_pair()
        self.resolve(self.open_case())
        self.approve(a, "audit1")
        old = self.archive(a)
        self.approve(b, "audit1")
        saved = self.internal(old, "audit1", include_scale=True)
        another = self.increase(4)
        case = self.open_case()
        pv = self.preview(case)
        self.assertEqual(len(pv["impacts"]), 2)
        self.assertEqual({r["stage"] for r in pv["impacts"]}, {"REVIEWED", "ARCHIVED"})
        self.assertEqual(
            {r["ref"] for r in pv["impacts"]},
            {r["ref"] for r in self.sources(case, point=3)["items"]},
        )
        self.conclude(self.view(old), comment="专项意见仅限任务内可见")
        for output in (self.single(case), self.bulk(state="SCALE_REVIEW")):
            text = output["markdown"]
            for word in (
                "历史任务影响",
                "原审批已有对应处置依据",
                "维持原审批",
                "待复核",
                "已归档",
                "已审批",
            ):
                self.assertIn(word, text)
            self.assertNotIn("专项意见仅限任务内可见", text)
            self.assert_private(text, a, b, another)
            for row in pv["impacts"]:
                self.assertIn(row["ref"], text)
        self.assert_private(pv, a, b, another)
        self.assertEqual(self.internal(old, "audit1", include_scale=True), saved)


class TimingTests(ImpactCase):
    def test_same_identifiers_approved_after_previous_resolution_need_their_own_evidence(self):
        one = self.first(archive=False)
        repeated = self.finish(self.send("yi"))
        self.assertNotIn("impact", self.view(repeated))
        self.increase()
        self.assertEqual(self.view(one)["impact"]["state"], "review")
        late = self.view(repeated)["impact"]
        self.assertEqual(late["state"], "material")
        self.assertEqual(late["items"][0]["reason"], "late")
        self.assertIn("未纳入", late["items"][0]["explanation"])

    def test_automatic_supplement_uses_pinned_reason_and_no_case_fields_when_approval_was_pending(
        self,
    ):
        self.start(routing(limits={"domestic_people": 2}))
        a = self.finish(self.send())
        prior = self.resolve(self.open_case())
        self.increase()
        invite = self.view(a, "jia")
        self.assertEqual(set(invite["impact"]), {"state", "token", "topic", "allowed"})
        self.assertEqual(invite["impact"]["topic"], "authority")
        self.assertNotIn(prior["id"], str(invite))
        self.assertNotIn("impact", self.view(a, "biz1"))
        self.assertNotIn("topic", str(self.todo(a, "jia")))


class ImpactHttpCase(ImpactCase):
    def setUp(self):
        super().setUp()
        from werkzeug.test import Client

        from vdc.workbench.server import Web

        self.task = self.first()
        self.increase()
        self.viewed = self.view(self.task)
        self.base = "/api/tasks/" + self.task["id"]
        self.payload = {
            "seq": self.viewed["seq"],
            "revision": self.viewed["revision"],
            "token": self.viewed["impact"]["token"],
            "op": "request",
            "topic": "purpose",
        }
        self.web = Web(self.board, self.root)
        self.client = Client(self.web)

    def call(self, who, path=None, method="POST", data=None):
        headers = {"X-VDC-Token": self.web.secret}
        if who:
            headers["X-VDC-Session"] = self.web.logins.enter({"code": self.web.logins.codes[who]})
        return self.client.open(
            path or self.base + "/impact",
            headers=headers,
            base_url="http://127.0.0.1:8765",
            environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            method=method,
            json=data,
        )


class ImpactHttpTests(ImpactHttpCase):
    def test_request_is_bound_to_the_assignee_and_cannot_be_forwarded(self):
        for account, status in (
            (None, 401),
            ("jia", 403),
            ("biz1", 403),
            ("yi", 404),
            ("audit2", 404),
            ("audit3", 404),
        ):
            response = self.call(account, data=self.payload)
            self.assertEqual(response.status_code, status)
            self.assertNotIn("wrn-", response.text)
        self.assertEqual(
            self.call("audit1", self.base + "/impact?scope=x", data=self.payload).status_code, 400
        )
        self.assertEqual(self.call("audit1", method="GET").status_code, 405)
        for k, v in (
            ("user", "yi"),
            ("actor", "biz1"),
            ("scope", "other"),
            ("comment", "不应透传"),
            ("topic", []),
        ):
            self.assertEqual(self.call("audit1", data=self.payload | {k: v}).status_code, 400)
        self.assertEqual(self.call("audit1", data=self.payload).status_code, 200)
        self.assertEqual(self.call("audit1", data=self.payload).status_code, 409)
        notice = self.call("jia", self.base, "GET").get_json()["impact"]
        self.assertEqual(notice["topic"], "purpose")
        self.assertNotIn("impact", self.call("biz1", self.base, "GET").get_json())
        self.assertNotIn("wrn-", str(notice))
        answer = {
            "seq": self.viewed["seq"],
            "revision": self.viewed["revision"],
            "op": "material",
            "token": notice["token"],
            "comment": "仅本任务复现用途",
        }
        self.assertEqual(self.call("yi", data=answer).status_code, 404)
        self.assertEqual(self.call("jia", data=answer).status_code, 200)
        self.assertNotIn("仅本任务复现用途", self.call("biz1", self.base, "GET").text)
        self.assertIn(
            "仅本任务复现用途",
            self.call("audit1", self.base, "GET").get_json()["impact"]["events"][-1]["comment"],
        )


class ResilienceTests(ImpactCase):
    def test_damaged_followup_isolated_from_original_archive_and_other_tasks(self):
        a, b = self.verified_pair()
        self.resolve(self.open_case())
        self.approve(a, "audit1")
        self.approve(b, "audit1")
        old = self.archive(a)
        saved = self.internal(old, "audit1", include_scale=True)
        self.increase(4)
        pending = self.view(old)
        db = self.board.reviews.db
        with db:
            db.execute(
                "UPDATE scale_impacts SET body=? WHERE token=?", (b"{}", pending["impact"]["token"])
            )
        self.start(self.cfg)
        self.assertEqual(self.view(old)["impact"], {"unavailable": True})
        self.assertNotIn("impact", self.view(old, "jia"))
        self.assertEqual(self.internal(old, "audit1", include_scale=True), saved)
        with self.assertRaises(Conflict):
            self.conclude(pending)
        self.conclude(self.view(b))
        self.assertFalse(self.todo(b, "audit1"))
        with self.assertRaises(Conflict):
            self.single(self.open_case())

    def test_a_corrupt_reopening_manifest_blocks_both_sides_and_does_not_rewrite_archive(self):
        old = self.first()
        saved = self.internal(old, "audit1", include_scale=True)
        self.increase()
        self.handle(self.view(old), "audit1", "request", topic="basis")
        invite = self.view(old, "jia")
        db = self.board.reviews.db
        case = parse_json(db.execute("SELECT body FROM scale_cases").fetchone()[0])
        digest = case["source_sets"]["3"]
        with db:
            db.execute("UPDATE scale_source_sets SET body=? WHERE digest=?", (b"{}", digest))
        self.start(self.cfg)
        for who in ("audit1", "jia"):
            self.assertEqual(self.view(old, who)["impact"], {"unavailable": True})
        with self.assertRaises(Conflict):
            self.handle(invite, "jia", "material", comment="授权有效")
        self.assertEqual(self.internal(old, "audit1", include_scale=True), saved)
        self.assertNotIn("impact", self.view(old, "biz1"))

    def test_an_unverified_other_batch_cannot_cause_an_unrelated_material_request(self):
        old = self.first()
        extra = self.send("yi", ((3, 3),))
        self.resolve(self.open_case())
        impacted = self.view(old)
        self.conclude(impacted)
        path = self.board.source(extra["id"]) / "orders.csv"
        original = path.read_bytes()
        try:
            path.write_bytes(original.replace(b"1.0", b"3.5"))
            self.send("ding", ((4, 4), (5, 5)))
            new = self.open_case()
            self.assertTrue(new["current"]["row"]["uncertain"])
            assessment = self.view(old)["impact"]
            self.assertEqual(assessment["items"][-1]["reason"], "covered")
            self.assertTrue(assessment["items"][-1]["incomplete"])
            self.assertFalse(assessment["items"][-1]["previous_incomplete"])
            self.assertEqual(assessment["state"], "review")
            self.assertFalse(self.todo(old, "jia"))
        finally:
            path.write_bytes(original)

    def test_drop_and_resubmission_preserve_the_original_review_rounds(self):
        from .test_enterprise import request
        from .test_history import orders

        left, right = self.verified_pair()
        self.resolve(self.open_case())
        self.approve(right, "audit1")
        old = self.archive(right)
        self.act(left, "audit1", "review", decision="reject", reason="scope")
        a = self.view(old)
        self.assertEqual(a["impact"]["items"][0]["cause"], "decrease")
        self.conclude(a, decision="followup", requirement="请重新核对本版本的统计口径")
        case = self.resolve(self.open_case())
        changed = self.board.submit(
            request("jia"), orders((2, 2), (4, 4)), user="jia", parent=left["id"]
        )
        self.run_task(self.wait(changed))
        current = self.view(old)
        self.assertEqual([e["cause"] for e in current["impact"]["items"]], ["decrease", "increase"])
        first, latest = current["impact"]["items"]
        self.assertEqual(first["outcome"], "另行整改")
        self.assertEqual(first["resolved"], current["impact"]["events"][0]["at"])
        self.assertNotIn("resolved", latest)
        self.assertEqual(len(self.todo(old, "audit1")), 1)
        rows = self.preview(self.fresh(case))["impacts"]
        self.assertEqual([r["outcome"] for r in rows], ["另行整改", "待复核"])
        self.assertEqual(len({r["ref"] for r in rows}), 1)
        self.conclude(current)
        self.assertFalse(self.todo(old, "audit1"))
        self.assertEqual(
            [r["outcome"] for r in self.preview(self.fresh(case))["impacts"]],
            ["另行整改", "维持原审批"],
        )

    def test_ready_supplement_carries_forward_while_waiting_for_one_review(self):
        old = self.late()
        self.handle(self.view(old, "jia"), "jia", "material", comment="本版本的授权说明")
        previous = self.view(old)
        self.resolve(self.open_case())
        self.increase(4)
        ready = self.view(old)
        self.assertEqual(ready["impact"]["state"], "ready")
        self.assertFalse(self.todo(old, "jia"))
        self.assertEqual(len(self.todo(old, "audit1")), 1)
        with self.assertRaises(Conflict):
            self.conclude(previous)
        self.conclude(ready)
        self.assertFalse(self.todo(old, "audit1"))


@unittest.skipUnless(MEDIA, "local models and media fixtures required")
class MediaImpactTests(ImpactCase):
    def test_media_rechecks_keep_image_video_and_scene_boundaries(self):
        import io
        import os
        from pathlib import Path

        from vdc.workbench.intake import Upload
        from vdc.workbench.samples import example

        from .test_history import fleet

        self.start(routing(limits={"source_images": 1, "source_real_hours": 0.0001}))

        def media(kind, who="jia", scene="perception"):
            ext, raw = example(kind, Path(os.environ["VDC_FIXTURES"]))
            files = [Upload("media", "road." + ext, io.BytesIO(raw)), fleet(1)]
            return self.send(who, kind=kind, scene=scene, files=files)

        def approved(task, metric):
            self.resolve(self.open_case(metric=metric))
            for role in ("business", "compliance"):
                who = task["handlers"][role]
                view = self.view(task, who)
                self.act(view, who, "preview", asset="A001")
                self.act(view, who, "review", decision="approve", checks=view["checks"])
            return self.archive(task)

        image = approved(media("image"), "source_images")
        video = approved(media("video"), "source_real_hours")
        separate = approved(media("image", scene="product_test"), "source_images")
        media("image", "yi")
        self.assertEqual(self.view(image)["impact"]["items"][0]["metric"], "source_images")
        self.assertNotIn("impact", self.view(video))
        self.assertNotIn("impact", self.view(separate))
        media("video", "yi")
        self.assertEqual(self.view(video)["impact"]["items"][0]["metric"], "source_real_hours")
        for old in (image, video):
            current = self.view(old)
            self.assertEqual(len(self.todo(old, "audit1")), 1)
            self.assertEqual(len(current["impact"]["items"]), 1)
            self.assertNotIn("road.", str(current["impact"]))
            before = self.internal(current, "audit1", include_scale=True)
            self.conclude(current, decision="followup", requirement="请回查遮盖范围并补充说明")
            self.assertEqual(self.todo(old, "jia")[0]["step"], "提交整改材料")
            self.handle(self.view(old, "jia"), "jia", "submit", comment="已核对本次遮盖范围")
            self.handle(self.view(old), "audit1", "accept", checked=True, comment="本次核查通过")
            result = self.view(old)["impact"]["items"][0]["remediation"]
            self.assertEqual((result["state"], result["submissions"]), ("accepted", 1))
            self.assertEqual(before, self.internal(old, "audit1", include_scale=True))
            for actor in ("jia", "audit1"):
                view = self.view(old, actor)
                report = self.act(
                    view,
                    actor,
                    "report",
                    include_remediation=True,
                    remediation_token=view["impact"]["token"],
                )
                saved = report["markdown"]
                self.assertTrue(saved.startswith(self.internal(old, actor)))
                self.assertIn("## 历次整改跟进", saved)
                self.assertIn("验收通过", saved)
                for word in (
                    "受限预警附录",
                    "road.",
                    "请回查遮盖范围",
                    "已核对本次遮盖范围",
                    "本次核查通过",
                    "wrn-",
                ):
                    self.assertNotIn(word, saved)
        self.assertNotIn("impact", self.view(separate))
        self.assertNotIn("impact", self.view(separate, "jia"))


class ImpactSummaryTests(ImpactCase):
    def test_inbox_queries_only_status_fields_for_visible_assigned_versions_in_one_scope(self):
        from vdc.workbench.task_scale import identity

        first = self.first()
        second = self.finish(self.send("yi"))
        restricted = self.finish(self.send("ding", compliance="audit2"))
        self.increase()
        observed = []
        db = self.board.reviews.db
        db.set_trace_callback(observed.append)
        try:
            rows = self.board.tasks("audit1")
        finally:
            db.set_trace_callback(None)
        self.assertTrue(any(r["id"] == first["id"] and r["mine"] for r in rows))
        self.assertFalse(any(r["id"] == restricted["id"] for r in rows))
        selects = [q for q in observed if "FROM scale_impacts" in q]
        self.assertEqual(len(selects), 1)
        self.assertNotRegex(selects[0], r"\*|body|token")
        for record in (first, second):
            self.assertIn(identity(self.board.cards[record["id"]].meta)[1], selects[0])
        self.assertNotIn(identity(self.board.cards[restricted["id"]].meta)[1], selects[0])
        self.assertNotIn("topic", str(rows))

    def test_visible_counts_use_latest_frozen_stage_per_version_and_retain_earlier_decisions(self):
        a = self.first(archive=False)
        second = self.finish(self.send("yi"))
        self.finish(self.send("ding", compliance="audit2"))
        self.increase()
        old = self.open_case()
        current = self.preview(old)
        counts = current["impact_counts"]
        self.assertEqual(
            counts,
            {
                "total": 2,
                "approved": 1,
                "archived": 1,
                "review": 1,
                "ready": 0,
                "material": 1,
                "done": 0,
            },
        )
        self.handle(self.view(second, "yi"), "yi", "material", comment="本笔授权范围已确认")
        self.conclude(self.view(a))
        self.assertEqual(
            self.preview(old)["impact_counts"],
            counts | {"done": 1, "review": 0, "material": 0, "ready": 1},
        )
        self.resolve(old)
        self.archive(a)
        self.increase(4)
        case = self.open_case()
        queries = []
        db = self.board.reviews.db
        db.set_trace_callback(queries.append)
        try:
            current = self.preview(case)
        finally:
            db.set_trace_callback(None)
        self.assertEqual(len(current["impacts"]), 4)
        # Two visible versions, each projected once despite two re-openings.
        self.assertEqual(sum("FROM scale_impacts" in query for query in queries), 2)
        self.assertEqual(
            current["impact_counts"],
            counts | {"approved": 0, "archived": 2, "material": 0, "ready": 1},
        )
        self.assertEqual(len(self.todo(a, "audit1")), 1)
        self.assertEqual(len(self.todo(second, "audit1")), 1)
        for report in (self.single(case), self.bulk(state="SCALE_REVIEW")):
            self.assertIn("已审批 0 个，已归档 2 个", report["markdown"])
            self.assertIn("补件待复核 1 个", report["markdown"])
            self.assertNotIn("本笔授权范围已确认", report["markdown"])


class IntegrityAndScopeTests(ImpactCase):
    def test_unreadable_journal_cannot_suppress_a_later_warning_for_other_tasks(self):
        a, b = self.verified_pair()
        self.resolve(self.open_case())
        self.approve(a, "audit1")
        self.approve(b, "audit1")
        self.increase(4)
        self.conclude(self.view(a))
        self.conclude(self.view(b))
        self.resolve(self.open_case())
        token = self.view(a)["impact"]["token"]
        db = self.board.reviews.db
        with db:
            db.execute("UPDATE scale_impacts SET body=? WHERE token=?", ("损坏", token))
        self.increase(5)
        case = self.open_case()
        self.assertEqual(case["rechecks"], 2)
        self.assertEqual(self.view(a)["impact"], {"unavailable": True})
        self.assertEqual(len(self.todo(b, "audit1")), 1)
        self.assertEqual(len(self.view(b)["impact"]["items"]), 2)
        with self.assertRaises(Conflict):
            self.single(case)
        self.assertEqual(
            db.execute("SELECT body FROM scale_impacts WHERE token=?", (token,)).fetchone()[0],
            "损坏",
        )

    def test_an_unverifiable_approval_cannot_continue_to_solicit_a_supplement(self):
        old = self.first()
        self.increase()
        self.handle(self.view(old), "audit1", "request", topic="purpose")
        invite = self.view(old, "jia")
        db = self.board.reviews.db
        with db:
            db.execute("UPDATE scale_checkpoints SET body=? WHERE phase='approval'", (b"{}",))
        for account in ("jia", "audit1"):
            self.assertEqual(self.view(old, account)["impact"], {"unavailable": True})
            self.assertEqual(
                self.board.updates(account, old["id"], old["seq"])["impact"], {"unavailable": True}
            )
        with self.assertRaises(Conflict):
            self.handle(invite, "jia", "material", comment="仅核实业务用途")
        with self.assertRaises(Conflict):
            self.single(self.open_case())

    def test_annual_ended_and_fresh_warning_have_distinct_periods_and_do_not_redeliver(self):
        from datetime import date

        self.start(routing(limits={"outbound_ytd_people": 2}))
        metric = "outbound_ytd_people"
        with patch("vdc.workbench.history.today", return_value=date(2025, 12, 31)):
            p = {"outbound": "2025-12-17"}
            task = self.send(population=p)
            self.resolve(self.open_case(metric=metric))
            old = self.finish(task)
            self.send("yi", ((3, 3),), population=p)
            current = self.view(old)
            self.assertEqual(current["impact"]["items"][0]["reason"], "covered")
            self.conclude(current)
            saved = self.view(old)["impact"]
        with patch("vdc.workbench.history.today", return_value=date(2026, 1, 2)):
            q = {"outbound": "2026-01-01"}
            self.send("yi", ((4, 4), (5, 5)), population=q)
            latest = self.resolve(self.open_case(metric=metric))
            self.send("ding", ((6, 6),), population=q)
            self.assertEqual(self.view(old)["impact"], saved)
            self.assertFalse(self.todo(old, "audit1"))
            self.assertEqual(self.preview(self.fresh(latest))["impacts"], [])


class BasisTests(ImpactCase):
    def test_only_reached_conditions_are_pinned_and_new_line_is_identified(self):
        from vdc.grading.cumulative import size_test

        def limits(name):
            return ("PI", 3) if name == "domestic_people" else size_test(name)

        with patch("vdc.grading.alerts.size_test", side_effect=limits):
            old = self.first()
            self.increase()
            basis = self.view(old)["impact"]["items"][0]
            self.assertEqual(basis["cause"], "line")
            self.assertFalse(basis["incomplete"])
            self.assertEqual(
                basis["conditions"],
                [
                    {"label": "PI 规模条件", "limit": 3, "new": True},
                    {"label": "内部管理线", "limit": 2, "new": False},
                ],
            )
            self.resolve(self.open_case())
            self.increase(4)
            entries = self.view(old)["impact"]["items"]
            self.assertEqual(entries[0], basis)
            self.assertFalse(any(c["new"] for c in entries[1]["conditions"]))
            self.assertEqual(len(self.todo(old, "audit1")), 1)
            self.handle(self.view(old), "audit1", "request", topic="purpose")
            for field in ("PI", "内部管理线", "conditions", "previous", "incomplete"):
                self.assertNotIn(field, str(self.view(old, "jia")["impact"]))

    def test_changed_internal_limit_reopens_without_a_count_change_and_keeps_old_threshold(self):
        old = self.first()
        for n in (1, 2):
            self.start(
                routing(
                    limits={"domestic_people": n},
                    review_before_approval=True,
                    evidence_contact="yi",
                )
            )
            work = self.view(old)["impact"]
            last = work["items"][-1]
            self.assertEqual(last["previous"], last["amount"])
            self.assertEqual(last["conditions"], [{"label": "内部管理线", "limit": n, "new": True}])
            self.assertEqual(work["items"][0]["conditions"][0]["limit"], 1)
            self.assertEqual(len(self.todo(old, "audit1")), 1)
            self.resolve(self.open_case())
