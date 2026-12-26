"""Only the intersection of a task assignment and an alert grant permits case detail."""

import unittest
from datetime import date
from importlib.util import find_spec
from unittest.mock import patch

from vdc.files import as_json, parse_json, sha
from vdc.workbench.access import Denied, Hidden
from vdc.workbench.records import Conflict

from .test_history import MEDIA
from .test_scale_reviews import CaseTest, routing


class TaskCase(CaseTest):
    def approve(self, task, who):
        view = self.read_copy(task, who)
        return self.act(view, who, "review", decision="approve", checks=view["checks"])

    def compliance(self, task):
        self.approve(task, task["handlers"]["business"])
        return self.board.detail(task["id"], task["handlers"]["compliance"])

    def archive(self, task):
        return self.act(self.board.detail(task["id"], task["actor"]), task["actor"], "archive")

    def internal(self, task, user="jia", **args):
        return self.act(task, user, "report", **args)["markdown"]

    def item(self, task, user="audit1"):
        return self.board.detail(task["id"], user)["scale_review"]

    def finish(self, task):
        self.compliance(task)
        self.approve(task, task["handlers"]["compliance"])
        return self.archive(task)


class ParticipationTests(TaskCase):
    def test_only_contributing_version_links_not_every_warning_in_the_gate(self):
        self.start(routing(review_before_approval=True, limits={"outbound_ytd_people": 2}))
        with patch("vdc.workbench.history.today", return_value=date(2026, 7, 1)):
            self.send("yi", population={"outbound": "2026-02-01"})
            target = self.send(population={"outbound": "internal"})
            case = self.open_case(metric="outbound_ytd_people")
            t = self.compliance(target)
            self.assertEqual(t["scale_gate"], {"required": True, "pending": 1})
            self.assertEqual(t["scale_review"]["items"], [])
            with self.assertRaisesRegex(Conflict, "预警"):
                self.approve(target, "audit1")
            self.resolve(case)
            self.approve(target, "audit1")
            closed = self.archive(target)
            self.assertEqual(self.item(closed)["approval"]["outcome"], "none")
            self.assertNotIn(case["id"], str(self.item(closed)))

    def test_shared_batch_links_current_case_without_leaking_material_or_members(self):
        one, two = self.cross()
        case = self.open_case()
        self.act(case, "audit1", "opinion", comment="只有预警经办人可查的说明")
        self.compliance(one)
        self.compliance(two)
        for current, other in ((one, two), (two, one)):
            data = self.item(current)
            self.assertEqual([r["id"] for r in data["items"]], [case["id"]])
            row = data["items"][0]
            self.assertIn("内部管理线 3 人", row["basis"])
            self.assertIn("累计 3 人", row["basis"])
            self.assertEqual(row["metric"], "domestic_people")
            self.assertEqual(row["current"]["state"], "SCALE_REVIEW")
            for hidden in (
                other["id"],
                "只有预警经办人可查的说明",
                "ZZZ900",
                "990000",
                "材料说明",
                "source",
                "fingerprint",
                "contact",
            ):
                self.assertNotIn(hidden, str(data))
            for user in (current["actor"], current["handlers"]["business"]):
                restricted = self.board.detail(current["id"], user)
                self.assertNotIn("scale_review", restricted)
                self.assertNotIn("wrn-", str(restricted))
        self.start(routing())
        self.assertEqual(self.item(one)["items"][0]["id"], case["id"])
        with self.assertRaises(Hidden):
            self.item(one, "audit2")
        self.assertNotIn(one["id"], str(self.board.detail(case["id"], "audit1")))

    def test_preexisting_expired_cases_do_not_follow_later_task_and_retrigger_does_not_erase_history(
        self,
    ):
        task, other = self.cross()
        original = self.open_case()
        self.compliance(task)
        self.act(other, "biz2", "review", decision="reject", reason="scope")
        self.assertEqual(self.item(task)["items"][0]["current"]["state"], "SCALE_ENDED")
        third = self.send("ding", ((3, 3),), population={"outbound": "internal"})
        self.compliance(third)
        new = self.open_case()
        self.assertNotEqual(new["id"], original["id"])
        self.assertEqual({x["id"] for x in self.item(task)["items"]}, {original["id"], new["id"]})
        self.assertEqual([x["id"] for x in self.item(third)["items"]], [new["id"]])
        self.assertNotIn("scale_review", self.board.detail(other["id"], "yi"))

    def test_participation_covers_only_real_people_and_verified_vehicle_keys(self):
        self.start(routing(limits={"vehicles": 1, "domestic_people": 1}))
        from .test_intake import sheet

        self.send("yi", population={"outbound": "internal"})
        data = b"order_id,vin,model,version\nWO-A,ZZZ90000000000008,Test-A,1.0\n"
        task = self.send(files=sheet(data), population={"outbound": "internal"})
        view = self.compliance(task)
        self.assertEqual(view["scale_gate"]["pending"], 2)
        self.assertEqual([r["metric"] for r in view["scale_review"]["items"]], ["vehicles"])


class CheckpointTests(TaskCase):
    def setUp(self):
        super().setUp()
        self.cfg = routing(evidence_contact="jia")
        self.start(self.cfg)
        self.task, self.other = self.cross()
        self.compliance(self.task)
        self.case = self.open_case()

    def test_pending_at_approval_resolved_at_archive_then_reopened(self):
        approved = self.approve(self.task, "audit1")
        summary = approved["scale_review"]
        self.assertEqual(summary["approval"], {"required": False, "outcome": "pending"})
        self.assertNotIn("archive", summary)
        self.assertNotIn("scale_proofs", approved)
        self.assertEqual(summary["items"][0]["approval"]["state"], "SCALE_REVIEW")
        done = self.resolve(self.case)
        self.assertEqual(self.item(approved)["items"][0]["current"]["decision"], "verified")
        archived = self.archive(approved)
        self.assertEqual(
            archived["scale_review"],
            {
                "approval": {"required": False, "outcome": "pending"},
                "archive": {"required": False, "outcome": "handled"},
            },
        )
        for who in ("jia", "biz1"):
            self.assertEqual(self.item(archived, who), archived["scale_review"])
            self.assertNotIn(self.case["id"], str(self.board.detail(archived["id"], who)))
        row = self.item(archived)["items"][0]
        self.assertEqual(row["archive"]["decision"], "verified")
        self.assertEqual(row["archive"]["seq"], done["seq"])
        self.assertNotIn("decision", row["approval"])
        self.start(routing(evidence_contact="jia", limits={"domestic_people": 2}))
        fresh = self.item(archived)["items"][0]
        self.assertEqual(fresh["current"]["state"], "SCALE_REVIEW")
        self.assertNotIn("decision", fresh["current"])
        self.assertEqual(fresh["archive"], row["archive"])
        self.assertEqual(fresh["approval"], row["approval"])
        self.assertEqual(self.item(archived, "jia"), archived["scale_review"])

    def test_resolved_case_with_supplement_and_single_receipt_never_exposes_private_text(self):
        req = self.act(self.case, "audit1", "request", comment="请按内部口径填写甲")
        contact = self.board.detail(req["id"], "jia")
        self.act(contact, "jia", "material", file={"type": "md", "text": "仅供经办人查看的附件乙"})
        done = self.act(
            self.open_case(),
            "audit1",
            "resolve",
            checked=True,
            decision="dismissed",
            comment="独立核查丙",
        )
        receipt = self.act(done, "audit1", "report")["receipt"]
        self.approve(self.task, "audit1")
        archived = self.archive(self.task)
        data = self.item(archived)
        self.assertEqual(data["items"][0]["approval"]["report"]["id"], receipt["id"])
        self.assertEqual(data["items"][0]["archive"]["report"]["sha256"], receipt["sha256"])
        self.assertEqual(data["items"][0]["archive"]["decision"], "dismissed")
        self.assertNotIn("scale_proofs", archived)
        for secret in ("内部口径填写甲", "附件乙", "独立核查丙", "ZZZ900", self.other["id"]):
            self.assertNotIn(secret, str(data))
        for who in ("jia", "biz1"):
            detail = self.board.detail(archived["id"], who)
            for key in (receipt["id"], receipt["sha256"], req["id"], "dismissed", "scope_name"):
                self.assertNotIn(key, str(detail))
        card = (self.root / archived["id"] / "card.json").read_text()
        for key in (receipt["id"], req["id"], "独立核查丙", "附件乙"):
            self.assertNotIn(key, card)

    def test_owner_only_or_assigned_reviewer_only_is_not_enough(self):
        self.start(
            routing(alert_reviewer="audit2", evidence_contact="jia", review_before_approval=True)
        )
        ticket = self.open_case("audit2")
        self.resolve(ticket, "audit2")
        self.assertNotIn("scale_review", self.board.detail(self.task["id"], "audit1"))
        result = self.approve(self.task, "audit1")
        self.assertEqual(
            result["scale_review"], {"approval": {"required": True, "outcome": "handled"}}
        )
        archived = self.archive(result)
        self.assertEqual(self.item(archived, "audit1"), archived["scale_review"])
        with self.assertRaises(Hidden):
            self.item(archived, "audit2")
        self.start(self.cfg)
        restored = self.item(archived)
        self.assertNotIn("items", restored)
        self.assertEqual(restored["approval"]["outcome"], "restricted")
        self.assertNotIn(ticket["id"], str(restored))

    def test_automatic_end_is_not_a_manual_decision_after_restart(self):
        self.act(self.other, "biz2", "review", decision="reject", reason="data")
        self.approve(self.task, "audit1")
        closed = self.archive(self.task)
        self.start(self.cfg)
        self.assertEqual(self.item(closed, "jia")["approval"]["outcome"], "ended")
        event = self.item(closed)["items"][0]["approval"]
        self.assertIn("自动结束", event["text"])
        self.assertNotIn("decision", event)

    def test_no_new_warning_retroactively_attached_to_archived_record(self):
        self.approve(self.task, "audit1")
        task = self.archive(self.task)
        self.send("ding", ((4, 4),))
        vehicle = self.open_case(metric="vehicles")
        self.assertNotIn(vehicle["id"], str(self.item(task)))
        self.assertEqual(len(self.item(task)["items"]), 1)
        with self.assertRaises(Hidden):
            self.item(task, "audit3")

    def test_updates_only_for_selected_assigned_compliance_account(self):
        t = self.board.detail(self.task["id"], "audit1")
        self.resolve(self.case)
        for who in ("jia", "biz1", "audit2"):
            self.assertNotIn("scale_review", self.board.updates(who, t["id"], t["seq"]))
        update = self.board.updates("audit1", t["id"], t["seq"])
        self.assertIsNone(update["current"])
        self.assertEqual(update["scale_review"]["items"][0]["current"]["decision"], "verified")
        self.assertEqual(update["scale_gate"]["pending"], 0)


class InternalReportTests(TaskCase):
    def setUp(self):
        super().setUp()
        self.cfg = routing(evidence_contact="jia", review_before_approval=True)
        self.start(self.cfg)
        self.task, self.other = self.cross()
        self.compliance(self.task)
        d = self.open_case()
        d = self.act(d, "audit1", "request", comment="私人补件请求甲")
        self.act(
            self.board.detail(d["id"], "jia"),
            "jia",
            "material",
            comment="本机回应乙",
            file={"type": "md", "text": "隐去补件内容丙"},
        )
        self.case = self.resolve(self.open_case(), message="仅经办人可核对的复核意见丁")
        self.single = self.act(self.case, "audit1", "report")["receipt"]
        results = self.board.scale_audit("audit1", {})
        self.bulk = self.board.audit_report(
            "audit1", {"filters": results["filters"], "snapshot": results["snapshot"]}
        )["receipt"]
        self.approve(self.task, "audit1")
        self.closed = self.archive(self.task)

    def restricted(self):
        return self.internal(self.closed, "audit1", include_scale=True)

    def test_safe_default_for_three_assignees_and_explicit_role_checked_appendix(self):
        common = self.internal(self.closed)
        for who in ("audit1", "biz1"):
            self.assertEqual(self.internal(self.closed, who), common)
        self.assertIn("## 关联预警复核", common)
        self.assertIn("合规通过时", common)
        self.assertIn("归档时", common)
        self.assertIn("已完成规模预警前置核验", common)
        self.assertIn("关联预警已处理", common)
        self.assertNotIn("已核实并处置", common)
        for sensitive in ("wrn-", "sra-", "内部管理线", self.single["sha256"]):
            self.assertNotIn(sensitive, common)
        for user in ("jia", "biz1"):
            with self.assertRaises(Denied):
                self.internal(self.closed, user, include_scale=True)
        for user in ("audit2", "yi"):
            with self.assertRaises(Hidden):
                self.internal(self.closed, user, include_scale=True)
        for bogus in ("true", 1, 0, None, [], {"id": self.case["id"]}):
            with self.subTest(bogus=bogus), self.assertRaises((Conflict, Denied)):
                self.internal(self.closed, "audit1", include_scale=bogus)
        for fields in (
            {"case": self.case["id"]},
            {"include_scale": True, "scope": "joint"},
            {"viewer": "audit1"},
            {"scale_review": {}},
        ):
            with self.assertRaises((Denied, Conflict)):
                self.internal(self.closed, "audit1", **fields)
        payload = self.act(self.closed, "audit1", "report", include_scale=True)
        restricted = payload["markdown"]
        self.assertIn("scale", payload["filename"])
        for phrase in (
            "受限",
            "触发依据",
            "已核实并处置",
            self.case["id"],
            "累计 3 人",
            "内部管理线 3 人",
            self.single["id"],
            self.single["sha256"],
        ):
            self.assertIn(phrase, restricted)
        for doc in (common, restricted):
            for hidden in (
                "私人补件请求甲",
                "本机回应乙",
                "隐去补件内容丙",
                "复核意见丁",
                self.other["id"],
                "ZZZ900",
                "990000",
                "audit1",
                "biz1",
                "jia",
                self.bulk["id"],
                self.bulk["sha256"],
            ):
                self.assertNotIn(hidden, doc)
        events = [
            e
            for e in self.board.detail(self.closed["id"], "jia")["events"]
            if e["event"] == "report"
        ]
        self.assertEqual(len(events), 4)
        self.assertNotIn("wrn-", str(events))
        self.assertNotIn("sra-", str(events))
        self.assertEqual(self.board.detail(self.case["id"], "audit1")["reports"]["count"], 2)

    def test_download_is_pinned_across_new_exports_rearm_and_disposition(self):
        before = self.restricted()
        common = self.internal(self.closed)
        again = self.act(self.case, "audit1", "report")["receipt"]
        self.assertNotIn(again["id"], self.restricted())
        self.start(routing(evidence_contact="jia", limits={"domestic_people": 2}))
        self.act(
            self.open_case(),
            "audit1",
            "resolve",
            decision="dismissed",
            checked=True,
            comment="已完成后续核实",
        )
        self.assertEqual(self.item(self.closed)["items"][0]["current"]["decision"], "dismissed")
        self.assertEqual(before, self.restricted())
        self.assertEqual(common, self.internal(self.closed))
        self.assertNotIn("核实后排除", before)

    def test_reassignment_revokes_the_appendix_and_does_not_lose_the_task(self):
        self.start(routing(evidence_contact="yi", review_before_approval=True))
        for actor in ("jia", "audit1", "biz1"):
            with self.assertRaises(Denied):
                self.internal(self.closed, actor, include_scale=True)
            shared = self.internal(self.closed, actor)
            self.assertIn("授权已变更", shared)
            self.assertNotIn("wrn-", shared)
            self.assertNotIn("关联预警已处理", shared)
        self.start(self.cfg)
        self.assertIn(self.case["id"], self.restricted())

    def test_tampered_historic_opinion_refuses_export_without_marking_task_approved_or_invalid(
        self,
    ):
        db = self.board.reviews.db
        case = parse_json(
            db.execute("SELECT body FROM scale_cases WHERE id=?", (self.case["id"],)).fetchone()[0]
        )
        case["events"][-1]["comment"] = "错误改写"
        with db:
            db.execute("UPDATE scale_cases SET body=? WHERE id=?", (as_json(case), self.case["id"]))
        for who in ("audit1", "jia"):
            with self.assertRaisesRegex(Conflict, "预警"):
                self.internal(self.closed, who)
        self.assertEqual(self.board.cards[self.task["id"]].meta["state"], "ARCHIVED")
        detail = self.board.detail(self.task["id"], "audit1")
        self.assertEqual(detail["scale_review"], {"unavailable": True})
        self.assertNotIn("report", detail["allowed"])
        self.assertFalse(any(e["event"] == "report" for e in detail["events"]))

    def test_pre_upgrade_decision_is_never_inferred_from_current_alerts(self):
        card = self.board.cards[self.task["id"]]
        old = {k: v for k, v in card.meta.items() if k != "scale_proofs"}
        old["events"] = [
            {k: v for k, v in e.items() if k != "scale_recorded"} for e in old["events"]
        ]
        card._save(old)
        db = self.board.reviews.db
        with db:
            db.execute("DELETE FROM scale_checkpoints")
            db.execute("DELETE FROM scale_participation")
        self.start(self.cfg)
        shared = self.internal(self.closed)
        self.assertIn("历史版本未留存", shared)
        self.assertIn("已完成规模预警前置核验", shared)
        self.assertNotIn("无关联预警", shared)
        self.assertNotIn("items", self.item(self.closed))
        with self.assertRaises(Denied):
            self.restricted()

    def test_lost_frozen_report_or_checkpoint_prevents_incorrect_reconstruction(self):
        db = self.board.reviews.db
        with db:
            db.execute("DELETE FROM scale_exports WHERE report_id=?", (self.single["id"],))
        with self.assertRaises(Conflict):
            self.restricted()
        with db:
            db.execute("DELETE FROM scale_checkpoints WHERE phase='archive'")
        with self.assertRaises(Conflict):
            self.internal(self.closed)

    def test_purge_unlinks_all_versions_without_erasing_the_review(self):
        case = self.case["id"]
        self.act(self.closed, "jia", "purge", confirm=self.closed["id"])
        self.assertEqual(
            self.board.reviews.db.execute("SELECT count(*) FROM scale_checkpoints").fetchone()[0], 0
        )
        self.assertEqual(
            self.board.reviews.db.execute("SELECT count(*) FROM scale_participation").fetchone()[0],
            1,
        )
        self.assertEqual(self.board.detail(case, "audit1")["reports"]["count"], 2)
        with self.assertRaises(Hidden):
            self.restricted()


@unittest.skipUnless(find_spec("werkzeug"), "optional workbench dependency")
class TaskReportHttpTests(TaskCase):
    def setUp(self):
        super().setUp()
        from werkzeug.test import Client

        from vdc.workbench.server import Web

        self.start(routing(evidence_contact="jia", review_before_approval=True))
        task, self.other = self.cross()
        self.case = self.resolve(self.open_case(), message="授权内的秘密核查记事")
        self.closed = self.finish(task)
        self.base = "/api/tasks/" + task["id"]
        self.key = {k: self.closed[k] for k in ("revision", "seq")}
        self.web = Web(self.board, self.root)
        self.client = Client(self.web)

    def call(self, who, path=None, **kw):
        headers = {"X-VDC-Token": self.web.secret}
        if who:
            headers["X-VDC-Session"] = self.web.logins.enter({"code": self.web.logins.codes[who]})
        return self.client.open(
            path or self.base,
            headers=headers,
            base_url="http://127.0.0.1:8765",
            environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            **kw,
        )

    def test_minimum_projection_and_no_client_override(self):
        for who, code in (("jia", 403), ("biz1", 403), ("audit2", 404), ("yi", 404), (None, 401)):
            with self.subTest(who=who):
                r = self.call(
                    who,
                    self.base + "/report",
                    method="POST",
                    json={**self.key, "include_scale": True},
                )
                self.assertEqual(r.status_code, code)
                self.assertNotIn("wrn-", r.text)
                for url in (self.base, "/api/tasks?current=" + self.closed["id"]):
                    response = self.call(who, url)
                    self.assertNotIn(self.case["id"], response.text)
                    self.assertNotIn("scale_proofs", response.text)
                    self.assertNotIn("授权内的秘密核查记事", response.text)
        for query, status, fields in (
            ("?include_scale=true", 400, self.key),
            ("", 409, dict(self.key, seq=self.closed["seq"] - 1)),
            ("", 403, dict(self.key, include_scale=True, case_id=self.case["id"])),
            ("", 200, dict(self.key, include_scale=True)),
        ):
            resp = self.call("audit1", self.base + "/report" + query, method="POST", json=fields)
            self.assertEqual(resp.status_code, status, resp.text[:120])
            self.assertIn("no-store", resp.headers["Cache-Control"])
            self.assertEqual(self.case["id"] in resp.text, status == 200)
            self.assertNotIn("授权内的秘密核查记事", resp.text)
            self.assertNotIn(self.other["id"], resp.text)


@unittest.skipUnless(MEDIA, "local models and media fixtures required")
class TaskMediaTests(TaskCase):
    def test_shared_fleet_but_different_image_video_and_scene_contributions(self):
        import io
        import os
        from pathlib import Path

        from vdc.workbench.intake import Upload
        from vdc.workbench.samples import example

        from .test_history import fleet

        self.start(
            routing(
                limits={"source_images": 1, "source_real_hours": 0.0001, "domestic_vehicles": 2}
            )
        )

        def capture(kind, who, cars, scene="perception"):
            ext, b = example(kind, Path(os.environ["VDC_FIXTURES"]))
            files = [Upload("media", "clip." + ext, io.BytesIO(b)), fleet(*cars)]
            return self.send(who, kind=kind, scene=scene, files=files)

        def advance(task, role):
            who = task["handlers"][role]
            view = self.board.detail(task["id"], who)
            self.act(view, who, "preview", asset="A001")
            return self.act(view, who, "review", decision="approve", checks=view["checks"])

        img = capture("image", "jia", (1, 2))
        vid = capture("video", "yi", (2, 3))
        test = capture("image", "jia", (4,), "product_test")
        for task in (img, vid, test):
            self.assertEqual(task["state"], "BUSINESS")
            advance(task, "business")
        a = self.item(img)["items"]
        b = self.item(vid)["items"]
        c = self.item(test)["items"]
        self.assertEqual({r["metric"] for r in a}, {"source_images", "domestic_vehicles"})
        self.assertEqual({r["metric"] for r in b}, {"source_real_hours", "domestic_vehicles"})
        self.assertEqual({r["metric"] for r in c}, {"source_images"})
        self.assertTrue({r["id"] for r in a}.isdisjoint(r["id"] for r in c))
        self.assertEqual(len({r["id"] for r in a} & {r["id"] for r in b}), 1)
        for task in (img, vid, test):
            advance(task, "compliance")
            closed = self.archive(task)
            doc = self.internal(closed, "audit1", include_scale=True)
            self.assertIn("仍有未办结的关联预警", doc)
            self.assertEqual("境内采集车" in doc, task is not test)
            self.assertEqual("视频时长" in doc, task is vid)
            self.assertNotIn("ZZZ900", doc)
            self.assertNotIn("sensitive.csv", doc)


class BoundaryTests(TaskCase):
    def test_only_selected_year_contributes_and_older_episode_remains_identifiable(self):
        self.start(routing(limits={"outbound_ytd_people": 1}))
        with patch("vdc.workbench.history.today", return_value=date(2024, 12, 31)):
            first = self.send(population={"outbound": "2024-12-31"})
            initial = self.compliance(first)["scale_review"]["items"][0]["id"]
        with patch("vdc.workbench.history.today", return_value=date(2025, 1, 1)):
            second = self.send("yi", population={"outbound": "2025-01-01"})
            self.compliance(second)
            a = self.item(first)["items"]
            b = self.item(second)["items"]
            self.assertEqual([row["id"] for row in a], [initial])
            self.assertIn("年度", a[0]["current"]["text"])
            self.assertEqual(len(b), 1)
            self.assertNotEqual(b[0]["id"], initial)

    def test_late_contributor_cannot_claim_a_prior_disposition_as_its_own(self):
        self.start(routing(limits={"domestic_people": 1}))
        old = self.send(population={"outbound": "internal"})
        self.resolve(self.open_case())
        newer = self.send("yi", population={"outbound": "internal"})
        a = self.finish(old)
        b = self.finish(newer)
        earlier = self.internal(a, "audit1", include_scale=True)
        later = self.internal(b, "audit1", include_scale=True)
        self.assertNotIn("记录关联前", earlier)
        self.assertIn("记录关联前", later)
        self.assertNotIn("记录关联前", self.internal(b, "yi"))
        self.assertIn("记录关联前", self.item(b)["items"][0]["archive"]["text"])

    def test_changed_trigger_and_altered_receipt_cannot_be_accepted_as_valid_sources(self):
        task, _ = self.cross()
        self.compliance(task)
        case = self.resolve(self.open_case())
        report = self.act(case, "audit1", "report")["receipt"]
        db = self.board.reviews.db
        with db:
            db.execute(
                "UPDATE scale_exports SET report_id=? WHERE report_id=?",
                ("[not-a-number](https://example.invalid/)", report["id"]),
            )
        with self.assertRaises(Conflict):
            self.approve(task, "audit1")
        with db:
            db.execute("DELETE FROM scale_exports")
            blob = parse_json(
                db.execute("SELECT body FROM scale_cases WHERE id=?", (case["id"],)).fetchone()[0]
            )
            blob["trigger"]["row"]["value"] = 999
            db.execute("UPDATE scale_cases SET body=? WHERE id=?", (as_json(blob), case["id"]))
        with self.assertRaises(Conflict):
            self.approve(task, "audit1")
        self.assertEqual(self.board.cards[task["id"]].meta["state"], "COMPLIANCE")
        self.assertEqual(db.execute("SELECT count(*) FROM scale_checkpoints").fetchone()[0], 0)

    def test_capture_rollback_on_failed_decision_and_export_content_does_not_depend_on_races(self):
        from concurrent.futures import ThreadPoolExecutor

        task, _ = self.cross()
        self.compliance(task)
        self.resolve(self.open_case())
        with (
            patch("vdc.workbench.board.workflow.review", side_effect=Conflict("未提交")),
            self.assertRaisesRegex(Conflict, "未提交"),
        ):
            self.approve(task, "audit1")
        self.assertFalse(
            self.board.reviews.db.execute("SELECT 1 FROM scale_checkpoints").fetchone()
        )
        self.approve(task, "audit1")
        archived = self.archive(task)

        def read(i):
            if i % 2 == 0:
                doc = self.internal(archived, "audit1", include_scale=True)
            else:
                doc = self.internal(archived, "biz1")
            self.assertEqual("wrn-" in doc, i % 2 == 0)
            return sha(doc.encode())

        with ThreadPoolExecutor(max_workers=6) as pool:
            values = list(pool.map(read, range(12)))
        self.assertEqual(len(set(values)), 2)

    def test_after_approval_live_update_is_limited_to_the_assigned_alert_reviewer(self):
        t, _ = self.cross()
        self.compliance(t)
        approved = self.approve(t, "audit1")
        self.resolve(self.open_case())
        for account in ("jia", "biz1", "audit2"):
            u = self.board.updates(account, t["id"], approved["seq"])
            self.assertNotIn("scale_review", u)
        live = self.board.updates("audit1", t["id"], approved["seq"])
        self.assertEqual(live["scale_review"]["items"][0]["current"]["decision"], "verified")
        self.assertNotIn("scale_gate", live)
        archived = self.archive(approved)
        self.start(routing(limits={"domestic_people": 2}))
        update = self.board.updates("audit1", t["id"], archived["seq"])
        self.assertEqual(update["scale_review"]["items"][0]["current"]["state"], "SCALE_REVIEW")
        self.assertEqual(update["scale_review"]["archive"]["outcome"], "handled")

    def test_sensitive_numeric_directory_aliases_are_not_written_to_reports(self):
        cfg = routing(limits={"domestic_people": 1})
        ent = cfg["enterprise"]
        ent["id"] = "enterprise13900000001"
        dept = "team13900000002"
        scope = "review13900000003"
        ent["departments"][dept] = ent["departments"].pop("svc")
        grant = ent["scopes"][scope] = ent["scopes"].pop("joint")
        grant["departments"] = [dept, "lab"]
        self.start(cfg)
        task = self.send(scope=scope, compliance="audit1")
        self.resolve(self.open_case())
        archived = self.finish(task)
        for doc in (self.internal(archived), self.internal(archived, "audit1", include_scale=True)):
            self.assertNotIn("1390000000", doc)
            self.assertIn("代号已隐藏", doc)

    def test_single_report_is_version_specific_even_after_many_new_receipts(self):
        t, _ = self.cross()
        case = self.open_case()
        outdated = self.act(case, "audit1", "report")["receipt"]
        self.compliance(t)
        done = self.resolve(case)
        approved = self.approve(t, "audit1")
        self.assertNotIn("report", approved["scale_review"]["items"][0]["approval"])
        genuine = self.act(done, "audit1", "report")["receipt"]
        closed = self.archive(approved)
        for _ in range(11):
            self.act(done, "audit1", "report")
        reports = self.board.detail(done["id"], "audit1")["reports"]
        self.assertNotIn(genuine["id"], str(reports))
        doc = self.internal(closed, "audit1", include_scale=True)
        self.assertIn(genuine["sha256"], doc)
        self.assertNotIn(outdated["id"], doc)
        self.assertEqual(self.item(closed)["items"][0]["archive"]["report"]["id"], genuine["id"])

    def test_missing_membership_refuses_export_instead_of_omitting_a_record(self):
        task, _ = self.cross()
        case = self.resolve(self.open_case())
        closed = self.finish(task)
        db = self.board.reviews.db
        with db:
            db.execute("DELETE FROM scale_participation WHERE case_id=?", (case["id"],))
        for who in ("jia", "biz1", "audit1"):
            with self.assertRaisesRegex(Conflict, "预警"):
                self.internal(closed, who)

    def test_linked_records_are_verified_individually_without_retaining_attachment_bodies(self):
        from vdc.workbench import task_scale

        self.start(routing(limits={"vehicles": 1, "domestic_people": 1}))
        task = self.send()
        meta = self.board.cards[task["id"]].meta
        store = self.board.reviews
        touched = []

        def read(row):
            touched.append(row["id"])
            return store._linked_case(row)

        binding = next(key for key, scope in store.bindings.items() if scope == "joint")
        cases = task_scale.related(store.db, meta, binding, read)
        self.assertEqual(touched, [])
        first = next(cases)
        self.assertEqual(touched, [first["id"]])
        self.assertEqual(len(list(cases)), 1)
