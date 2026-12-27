"""The compliance queue is separate from access to any underlying source batch."""

import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from importlib.util import find_spec
from unittest.mock import patch

from vdc.workbench.access import Denied, Hidden, Roster
from vdc.workbench.records import Conflict

from .test_enterprise import EnterpriseCase, registry


def routing(**settings):
    cfg = registry()
    cfg["enterprise"]["scopes"]["joint"].update(settings)
    return cfg


class RoutingTests(unittest.TestCase):
    def test_only_named_accounts_are_invited_to_handle_or_supply_evidence(self):
        from vdc.workbench.login import Logins

        roster = Roster(routing(alert_reviewer="audit2", evidence_contact="jia"))
        invitations = Logins(roster)
        for role, members in roster.groups.items():
            for member in members:
                card = invitations._card(role, member, 8766)
                self.assertEqual("办理规模预警复核" in card, member in {"audit2", "audit3"})
                self.assertEqual("补充预警材料" in card, member == "jia")

    def test_default_owner_is_first_monitor_and_material_contact_is_explicit(self):
        rule = Roster(registry()).enterprise.grants["joint"]
        self.assertEqual(rule.alert_reviewer, "audit1")
        self.assertIsNone(rule.evidence_contact)
        self.assertFalse(rule.review_before_approval)
        cfg = routing(alert_reviewer="audit2", evidence_contact="jia", review_before_approval=True)
        grant = Roster(cfg).enterprise.grants["joint"]
        self.assertEqual((grant.alert_reviewer, grant.evidence_contact), ("audit2", "jia"))
        for key, values in {
            "alert_reviewer": ["biz1", "audit3", "ghost", None, [], 3],
            "evidence_contact": ["audit1", "bing", "ghost", None, {}, 3],
            "review_before_approval": ["yes", 1, None, []],
        }.items():
            for value in values:
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    Roster(routing(**{key: value}))


class CaseTest(EnterpriseCase):
    def cases(self, user="audit1"):
        return [x for x in self.board.tasks(user) if x["kind"] == "scale"]

    def open_case(self, user="audit1", metric="domestic_people"):
        item = next(i for i in self.cases(user) if i["metric"] == metric and i["mine"])
        return self.board.detail(item["id"], user)

    def cross(self):
        first = self.send(population={"outbound": "internal"})
        second = self.send("yi", ((2, 2), (3, 3)), population={"outbound": "internal"})
        return first, second

    def resolve(self, d, user="audit1", message="已核对台账，完成内部处置"):
        return self.act(d, user, "resolve", decision="verified", checked=True, comment=message)

    def read_copy(self, task, user):
        view = self.board.detail(task["id"], user)
        for table in ("vehicles", "orders", "faults"):
            self.act(view, user, "preview", table=table)
        return view


class TriggerTests(CaseTest):
    def test_processing_opens_one_owner_item_with_frozen_evidence_without_opening_dashboard(self):
        self.send(population={"outbound": "internal"})
        self.assertFalse(self.cases())
        pending = self.send(
            "yi", ((2, 2), (3, 3)), ready=False, population={"outbound": "internal"}
        )
        self.assertFalse(self.cases())
        source = self.run_task(pending)
        self.assertEqual(len(self.cases()), 1)
        item = self.cases()[0]
        self.assertTrue(item["mine"])
        self.assertEqual(item["state"], "SCALE_REVIEW")
        self.assertNotIn("events", item)
        self.assertNotIn("evidence", item)
        d = self.open_case()
        self.assertEqual(d["trigger"]["row"]["value"], 3)
        self.assertEqual(d["trigger"]["row"]["internal"]["limit"], 3)
        self.assertEqual(d["trigger"]["row"]["rule"]["level"], "below")
        self.assertEqual(d["trigger"]["departments"], 2)
        self.assertEqual(d["trigger"]["batches"], 2)
        self.assertEqual(d["trigger"]["lines"], ["internal"])
        self.assertEqual(d["scene"], "service")
        self.assertFalse(d["exercise"])
        for marker in (
            source["id"],
            "ZZZ900",
            "990000",
            "jia",
            "biz1",
            "receipt",
            "overlap",
            "cohort",
        ):
            self.assertNotIn(marker, json.dumps(d))
        for user in ("audit2", "audit3", "audit4", "biz1", "jia", "yi"):
            self.assertFalse(self.cases(user))
            with self.assertRaises(Hidden):
                self.board.detail(d["id"], user)
        self.assertFalse(self.board.tasks("audit1")[0]["handled"])
        with self.assertRaises(Hidden):
            self.board.detail(source["id"], "audit1")
        self.assertEqual(self.board.updates("audit2", d["id"])["current"], None)
        self.assertEqual(self.board.updates("audit1", d["id"])["current"], d)

    def test_repeat_reads_restart_and_higher_values_do_not_multiply_an_episode(self):
        self.cross()
        initial = self.open_case()
        for _ in range(4):
            self.board.alerts("audit1")
            self.assertEqual(self.open_case(), initial)
        self.start(registry())
        self.assertEqual(self.open_case(), initial)
        self.send("ding", ((4, 4),), population={"outbound": "internal"})
        self.assertEqual(len(self.cases()), 2)  # Vehicles also cross at four.
        new = self.open_case()
        self.assertEqual(new["id"], initial["id"])
        self.assertEqual(new["trigger"], initial["trigger"])
        self.assertEqual(new["current"]["row"]["value"], 4)
        self.assertGreater(new["seq"], initial["seq"])
        with self.assertRaises(Conflict):
            self.resolve(initial)
        done = self.resolve(new)
        self.assertFalse(done["mine"])
        self.assertTrue(done["handled"])
        self.send("jia", ((5, 5),))
        self.start(registry())
        self.assertEqual(len(self.cases()), 2)
        saved = self.board.detail(done["id"], "audit1")
        self.assertEqual(saved["state"], "SCALE_REVIEW")
        self.assertEqual(saved["events"][:-1], done["events"])
        self.assertEqual(saved["events"][-2]["comment"], "已核对台账，完成内部处置")
        self.assertEqual(saved["events"][-2]["basis"]["row"]["value"], 4)
        self.assertEqual(saved["events"][-1]["recheck"], {"cause": "increase", "previous": 4})
        self.assertEqual(saved["current"]["row"]["value"], 5)

    def test_verified_drop_and_recross_create_a_new_episode_even_between_refreshes(self):
        _, source = self.cross()
        old = self.open_case()
        self.act(source, "biz2", "review", decision="reject", reason="authority")
        self.send("ding", ((3, 3),))
        new = self.open_case()
        self.assertNotEqual(new["id"], old["id"])
        ended = self.board.detail(old["id"], "audit1")
        self.assertEqual(ended["state"], "SCALE_ENDED")
        self.assertEqual(ended["events"][-1]["event"], "ended")
        self.assertEqual(ended["trigger"], old["trigger"])
        self.assertEqual(len(self.cases()), 2)
        with self.assertRaises(Conflict):
            self.resolve(old)

    def test_invalid_evidence_does_not_close_the_case_as_a_verified_drop(self):
        first, _ = self.cross()
        d = self.open_case()
        f = self.board.source(first["id"]) / "orders.csv"
        contents = f.read_bytes()
        f.write_bytes(contents.replace(b"1.0", b"2.0"))
        with self.assertRaises(Conflict):
            self.resolve(d)
        latest = self.open_case()
        self.assertEqual(latest["id"], d["id"])
        self.assertTrue(latest["current"]["row"]["uncertain"])
        self.assertEqual(latest["state"], "SCALE_REVIEW")
        f.write_bytes(contents)
        self.assertEqual(self.open_case()["trigger"], d["trigger"])
        self.assertEqual(len(self.cases()), 1)

    def test_yearly_scale_rolls_over_without_resetting_domestic_people(self):
        with patch("vdc.workbench.history.today", return_value=date(2025, 12, 31)):
            self.send("jia", ((1, 1), (2, 2), (3, 3)), population={"outbound": "2025-12-27"})
            annual = self.open_case(metric="outbound_ytd_people")
            domestic = self.open_case()
        with patch("vdc.workbench.history.today", return_value=date(2026, 1, 1)):
            self.assertEqual([x["metric"] for x in self.cases() if x["mine"]], ["domestic_people"])
            self.assertEqual(self.board.detail(annual["id"], "audit1")["state"], "SCALE_ENDED")
            self.send("yi", ((1, 1), (2, 2), (3, 3)), population={"outbound": "2026-01-01"})
            self.assertNotEqual(self.open_case(metric="outbound_ytd_people")["id"], annual["id"])
            self.assertEqual(self.open_case()["id"], domestic["id"])


class HandlingTests(CaseTest):
    def setUp(self):
        super().setUp()
        self.cfg = routing(
            alert_reviewer="audit2", evidence_contact="jia", review_before_approval=True
        )
        self.start(self.cfg)
        self.pair = self.cross()

    def test_contact_receives_only_the_direct_request_and_no_aggregate(self):
        d = self.open_case("audit2")
        self.assertEqual(d["contact"], "jia")
        private = "内部复核，请交叉确认统计依据"
        updated = self.act(d, "audit2", "opinion", comment=private)
        self.assertEqual(updated["events"][-1]["actor"], "audit2")
        wait = self.act(updated, "audit2", "request", comment="请补充去重台账摘要")
        self.assertEqual(wait["state"], "SCALE_MATERIAL")
        self.assertFalse(wait["mine"])
        self.assertEqual(self.cases("jia")[0]["step"], "补充预警材料")
        contact = self.board.detail(d["id"], "jia")
        self.assertIn("请补充去重台账摘要", str(contact))
        for field in (
            "trigger",
            "evidence",
            "current",
            "near_percent",
            "internal",
            "events",
            "departments",
            "audit2",
            private,
            "domestic_people",
            "biz2",
            "ZZZ900",
        ):
            self.assertNotIn(field, str(contact))
            self.assertNotIn(field, str(self.cases("jia")))
        for u in ("yi", "ding", "biz1", "audit1", "audit3"):
            with self.assertRaises(Hidden):
                self.board.detail(d["id"], u)
            with self.assertRaises(Hidden):
                self.act(wait, u, "material", comment="未授权的提交")
        for blocked in (
            "resolve",
            "opinion",
            "withdraw",
            "request",
            "review",
            "preview",
            "report",
            "purge",
        ):
            with self.assertRaises(Denied):
                self.act(contact, "jia", blocked, comment="不能执行")
        with self.assertRaises(Conflict):
            self.resolve(wait, "audit2")
        packet = {"type": "txt", "text": "覆盖范围已核对。\n按有效标识进行去重。"}
        answer = self.act(contact, "jia", "material", comment="已补充核对说明", file=packet)
        self.assertEqual(answer, {"submitted": True})
        self.assertFalse(self.cases("jia"))
        with self.assertRaises(Hidden):
            self.board.detail(d["id"], "jia")
        returned = self.open_case("audit2")
        self.assertEqual(returned["state"], "SCALE_READY")
        self.assertFalse(returned["handled"])
        msg = returned["events"][-1]
        self.assertEqual(msg["actor"], "jia")
        self.assertEqual(msg["file"]["text"], packet["text"])
        self.assertEqual(len(msg["file"]["sha256"]), 64)
        self.start(self.cfg)
        self.assertEqual(self.open_case("audit2"), returned)
        done = self.resolve(returned, "audit2")
        self.assertEqual(done["events"][-1]["decision"], "verified")
        self.assertEqual(done["allowed"], [])
        self.assertEqual(done["state"], "SCALE_CLOSED")
        with self.assertRaises(Conflict):
            self.resolve(done, "audit2")

    def test_withdraw_resubmit_and_reviewer_supplement_preserve_opinions(self):
        d = self.open_case("audit2")
        first = self.act(d, "audit2", "request", comment="请按范围补充")
        a = self.board.detail(first["id"], "jia")
        withdrawn = self.act(first, "audit2", "withdraw", comment="原问题不明确，重新填写")
        self.assertFalse(self.cases("jia"))
        second = self.act(withdrawn, "audit2", "request", comment="请核对期间和统计主体")
        with self.assertRaises(Conflict):
            self.act(a, "jia", "material", comment="旧版本")
        contact = self.board.detail(second["id"], "jia")
        self.assertNotIn("原问题", str(contact))
        self.act(contact, "jia", "material", comment="已核对期间和范围")
        follow = self.act(
            self.open_case("audit2"),
            "audit2",
            "material",
            comment="已查阅汇总台账",
            file={"type": "csv", "text": "范围,是否核实\n售后,是"},
        )
        done = self.act(
            follow,
            "audit2",
            "resolve",
            decision="dismissed",
            checked=True,
            comment="已对照原始采集台账，确认是重复登记",
        )
        self.assertEqual(done["events"][-1]["decision"], "dismissed")
        self.assertEqual(
            [e["event"] for e in done["events"]],
            ["triggered", "request", "withdraw", "request", "material", "material", "resolve"],
        )
        self.assertEqual(self.report()["rows"]["domestic_people"]["level"], "reached")
        self.assertFalse(self.cases("audit2")[0]["mine"])

    def test_owner_notes_cannot_reveal_activity_or_overwrite_an_in_progress_response(self):
        d = self.open_case("audit2")
        wait = self.act(d, "audit2", "request", comment="请核对台账")
        contact = self.board.detail(d["id"], "jia")
        self.act(wait, "audit2", "opinion", comment="追加内部意见")
        self.assertEqual(contact, self.board.detail(d["id"], "jia"))
        self.assertIsNone(self.board.updates("jia", d["id"], contact["seq"])["current"])
        self.assertEqual(
            self.act(contact, "jia", "material", comment="本期台账已核对"), {"submitted": True}
        )

    def test_malformed_evidence_and_sensitive_values_never_enter_the_log(self):
        d = self.open_case("audit2")
        for op, args in (
            ("material", {"file": {"type": "pdf", "text": "untrusted"}}),
            ("material", {"file": {"type": "txt", "text": "\x00坏文件"}}),
            ("material", {"file": {"type": "txt", "text": "行" * 12000}}),
            ("material", {"file": {"type": "txt", "text": "   "}}),
            ("material", {"file": {"type": "txt", "text": "记录", "filename": "xx"}}),
            ("material", {"file": {"type": "txt", "text": "ZZZ90000000000001"}}),
            ("material", {"file": {"type": "md", "text": "测试\n19900001111"}}),
            ("material", {"file": {"type": "txt", "text": "990000199001010017"}}),
            ("material", {"file": {"type": "txt", "text": "<script>"}}),
            ("material", {"comment": " "}),
            ("opinion", {"comment": "长" * 601}),
            ("opinion", {"comment": "19900002222"}),
            ("request", {"comment": "材料范围", "contact": "yi"}),
            ("resolve", {"comment": "意见", "checked": 1, "decision": "verified"}),
            ("resolve", {"comment": "意见", "checked": True, "decision": "approve"}),
            ("resolve", {"comment": "", "checked": True, "decision": "verified"}),
            (
                "resolve",
                {"comment": "意见", "checked": True, "decision": "verified", "actor": "audit1"},
            ),
            (
                "resolve",
                {"comment": "意见", "checked": True, "decision": "verified", "scope": "separate"},
            ),
        ):
            with self.subTest(op=op, keys=args.keys()), self.assertRaises(ValueError):
                self.act(d, "audit2", op, **args)
        self.assertEqual(self.open_case("audit2"), d)
        with self.assertRaises(Conflict):
            self.board.action(
                d["id"],
                "opinion",
                {"seq": True, "revision": None, "comment": "意见"},
                user="audit2",
            )

    def test_change_of_grant_cannot_hand_over_previous_private_materials(self):
        old = self.act(self.open_case("audit2"), "audit2", "request", comment="原范围专用说明")
        self.assertTrue(self.cases("jia"))
        for change in (
            routing(alert_reviewer="audit1", evidence_contact="yi"),
            routing(alert_reviewer="audit2", evidence_contact="ding"),
        ):
            self.start(change)
            for user in ("audit1", "audit2", "jia", "yi", "ding"):
                with self.assertRaises(Hidden):
                    self.board.detail(old["id"], user)
            current = self.open_case(change["enterprise"]["scopes"]["joint"]["alert_reviewer"])
            self.assertNotIn("原范围专用说明", str(current))
            self.assertNotEqual(old["id"], current["id"])
        self.start(self.cfg)
        self.assertEqual(self.board.detail(old["id"], "audit2"), old)

    def test_drop_during_request_revokes_contact_even_on_another_crossing(self):
        d = self.open_case("audit2")
        self.act(d, "audit2", "request", comment="核实当期口径")
        ticket = self.board.detail(d["id"], "jia")
        self.act(self.pair[1], "biz2", "review", decision="reject", reason="authority")
        self.assertFalse(self.cases("jia"))
        self.assertFalse(self.board.updates("jia", d["id"])["current"])
        ended = self.board.detail(d["id"], "audit2")
        self.assertEqual(ended["state"], "SCALE_ENDED")
        self.assertEqual(ended["events"][-1]["reason"], "below")
        self.send("ding", ((3, 3),))
        new = self.open_case("audit2")
        self.act(new, "audit2", "request", comment="请核实本轮口径")
        self.assertNotEqual(new["id"], d["id"])
        with self.assertRaises(Hidden):
            self.act(ticket, "jia", "material", comment="过期材料")
        self.assertNotIn("过期材料", str(self.board.detail(new["id"], "audit2")))

    def test_conflicting_decisions_from_two_tabs_have_one_winner(self):
        d = self.open_case("audit2")

        def attempt(i):
            try:
                return self.resolve(d, "audit2", f"核对完成第 {i} 次")["state"]
            except Conflict:
                return "conflict"

        with ThreadPoolExecutor(max_workers=5) as pool:
            states = list(pool.map(attempt, range(10)))
        self.assertEqual(states.count("SCALE_CLOSED"), 1)
        self.assertEqual(states.count("conflict"), 9)
        self.start(self.cfg)
        final = self.board.detail(d["id"], "audit2")
        self.assertEqual(sum(e["event"] == "resolve" for e in final["events"]), 1)

    def test_gate_checks_current_same_scope_on_server_and_allows_rejection(self):
        task = self.pair[0]
        b = self.read_copy(task, "biz1")
        self.act(b, "biz1", "review", decision="approve", checks=b["checks"])
        c = self.read_copy(task, "audit1")
        self.assertTrue(c["scale_gate"]["required"])
        self.assertEqual(c["scale_gate"]["pending"], 1)
        self.assertEqual(
            self.board.updates("audit1", c["id"], c["seq"])["scale_gate"], c["scale_gate"]
        )
        self.assertFalse(self.cases("audit1"))
        with self.assertRaisesRegex(Conflict, "预警"):
            self.act(c, "audit1", "review", decision="approve", checks=c["checks"])
        self.assertEqual(self.board.detail(task["id"], "audit1")["state"], "COMPLIANCE")
        self.resolve(self.open_case("audit2"), "audit2")
        self.assertEqual(self.board.detail(task["id"], "audit1")["scale_gate"]["pending"], 0)
        self.assertEqual(
            self.board.updates("audit1", c["id"], c["seq"])["scale_gate"]["pending"], 0
        )
        result = self.act(c, "audit1", "review", decision="approve", checks=c["checks"])
        self.assertEqual(result["state"], "REVIEWED")
        self.assertTrue(result["events"][-1]["scale_checked"])
        approved = self.board.detail(task["id"], "jia")
        archived = self.act(approved, "jia", "archive")
        report = self.act(archived, "jia", "report")["markdown"]
        self.assertIn("已完成规模预警前置核验", report)
        self.assertNotIn("已核对台账，完成内部处置", report)
        self.assertNotIn("audit2", report)
        self.assertNotIn("wrn-", report)
        another = self.send("ding", ((4, 4),))
        b = self.read_copy(another, "biz1")
        self.act(b, "biz1", "review", decision="approve", checks=b["checks"])
        c = self.board.detail(another["id"], "audit1")
        # One new vehicle warning and a recheck of the person count.
        self.assertEqual(c["scale_gate"]["pending"], 2)
        self.assertEqual(
            {r["metric"] for r in self.cases("audit2") if r["mine"]},
            {"vehicles", "domestic_people"},
        )
        self.assertEqual(
            self.act(c, "audit1", "review", decision="reject", reason="scope")["state"], "RETURNED"
        )


@unittest.skipUnless(find_spec("werkzeug"), "optional workbench dependency")
class CaseAPITests(CaseTest):
    def setUp(self):
        super().setUp()
        from werkzeug.test import Client

        from vdc.workbench.server import Web

        self.start(routing(evidence_contact="jia"))
        self.cross()
        self.web = Web(self.board, self.root)
        self.client = Client(self.web)
        self.item = self.open_case()
        self.url = "tasks/" + self.item["id"]

    def call(self, user, path, method="GET", **kwargs):
        headers = {"X-VDC-Token": self.web.secret}
        if user:
            headers["X-VDC-Session"] = self.web.logins.enter({"code": self.web.logins.codes[user]})
        return self.client.open(
            "/api/" + path,
            base_url="http://127.0.0.1:8765",
            environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            method=method,
            headers=headers,
            **kwargs,
        )

    def test_list_detail_updates_and_actions_are_authorized_separately(self):
        self.assertEqual(self.call(None, self.url).status_code, 401)
        for target in ("audit2", "audit3", "biz1", "jia", "yi"):
            for path in (self.url, "tasks/wrn-0000000000000000"):
                self.assertEqual(self.call(target, path).status_code, 404)
                self.assertEqual(
                    self.call(target, path + "/resolve", "POST", json={}).status_code, 404
                )
            projected = self.call(target, "tasks?current=" + self.item["id"])
            self.assertEqual(projected.status_code, 200)
            self.assertIsNone(projected.json["current"])
            self.assertNotIn(self.item["id"], projected.text)
        for path in (self.url + "?user=audit2", self.url + "/request?contact=yi"):
            self.assertEqual(self.call("audit1", path).status_code, 400)
        self.assertEqual(self.call("audit1", self.url + "/resolve").status_code, 405)
        self.assertEqual(
            self.call("audit1", self.url + "/resolve", "POST", data="bad").status_code, 415
        )
        self.assertEqual(
            self.call(
                "audit1",
                self.url + "/opinion",
                "POST",
                data=b"x" * 220000,
                content_type="application/json",
            ).status_code,
            413,
        )
        observed = self.call("audit1", self.url)
        self.assertEqual(observed.json, self.item)
        self.assertIn("no-store", observed.headers["Cache-Control"])
        self.assertEqual(len(self.call("audit1", "tasks").json["tasks"]), 1)
        self.assertNotIn("trigger", self.call("audit1", "tasks").text)
        self.assertIsNone(
            self.call("audit1", "tasks?current=" + self.item["id"] + "&after=1").json["current"]
        )
        payload = {"seq": self.item["seq"], "revision": None, "comment": "请补充去重说明"}
        waiting = self.call("audit1", self.url + "/request", "POST", json=payload)
        self.assertEqual(waiting.status_code, 200)
        current = self.call("jia", self.url)
        self.assertEqual(current.json["allowed"], ["material"])
        payload["seq"] = current.json["seq"]
        self.assertEqual(
            self.call("jia", self.url + "/opinion", "POST", json=payload).status_code, 403
        )
        payload["file"] = {"type": "txt", "text": "台账核算已复核"}
        self.assertEqual(
            self.call("jia", self.url + "/material", "POST", json=payload).json, {"submitted": True}
        )
        self.assertEqual(self.call("jia", self.url).status_code, 404)
        self.assertEqual(
            self.call("audit1", self.url + "/material", "POST", json=payload).status_code, 409
        )
        self.assertIn("台账核算已复核", self.call("audit1", self.url).text)
        for path in ("alerts", "tasks", "status"):
            for user in ("audit1", "audit2", "jia", "yi", "biz1"):
                self.assertNotIn("台账核算已复核", self.call(user, path).text)
        data = self.call("audit1", "tasks?current=" + self.item["id"] + "&after=1").json
        self.assertEqual(data["current"]["state"], "SCALE_READY")
        self.assertNotIn("events", data["tasks"][0])

    def test_private_role_does_not_gain_access_to_dormant_ledger(self):
        self.start({k: v for k, v in registry().items() if k != "enterprise"})
        self.assertEqual(self.board.tasks("audit1"), [])
        with self.assertRaises(Hidden):
            self.board.detail(self.item["id"], "audit1")


class EpisodeTests(CaseTest):
    def test_newly_reached_rule_reopens_closed_internal_case_instead_of_duplicating(self):
        from vdc.grading.cumulative import size_test

        # A low substitute size condition exercises transitions, not the legal values.
        def limits(name):
            return ("PI", 4) if name == "domestic_people" else size_test(name)

        with patch("vdc.grading.alerts.size_test", side_effect=limits):
            self.start(routing(limits={"domestic_people": 3}))
            self.cross()
            first = self.open_case()
            self.resolve(first)
            fourth = self.send("ding", ((4, 4),))
            new = self.open_case()
            self.assertEqual(len(self.cases()), 1)
            self.assertEqual(new["id"], first["id"])
            self.assertEqual(new["trigger"]["lines"], ["internal"])
            self.assertEqual(new["current"]["lines"], ["rule", "internal"])
            self.assertEqual(new["events"][-1]["event"], "escalated")
            self.assertEqual(new["events"][-1]["lines"], ["rule"])
            self.resolve(new)
            self.act(fourth, "biz1", "review", decision="reject", reason="evidence")
            # The rule line clears but the internal line remains reached.
            lower = self.open_case()
            self.assertEqual(lower["events"][-1]["recheck"], {"cause": "decrease", "previous": 4})
            self.send("ding", ((4, 4),))
            later = self.open_case()
            self.assertEqual(later["id"], first["id"])
            self.assertEqual(len(self.cases()), 1)
            self.assertEqual([e["event"] for e in later["events"]].count("escalated"), 2)

    def test_rule_and_internal_reached_together_share_one_frozen_cause(self):
        from vdc.grading.cumulative import size_test

        with patch(
            "vdc.grading.alerts.size_test",
            side_effect=lambda name: ("PI", 3) if name == "domestic_people" else size_test(name),
        ):
            self.cross()
            self.assertEqual(len(self.cases()), 1)
            self.assertEqual(self.open_case()["trigger"]["lines"], ["rule", "internal"])
            self.assertEqual(len(self.open_case()["events"]), 1)

    def test_processing_records_case_before_first_request_or_view_after_restart(self):
        import sqlite3
        from contextlib import closing

        self.cross()
        path = self.root / ".scale-reviews.sqlite3"
        self.assertTrue(path.is_file())
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
            self.assertEqual(
                db.execute("SELECT state, live FROM scale_cases").fetchall(), [("SCALE_REVIEW", 1)]
            )
        with ThreadPoolExecutor(max_workers=6) as jobs:
            views = list(jobs.map(lambda _: self.open_case(), range(18)))
        self.assertTrue(all(d == views[0] for d in views))
        self.assertEqual(len(self.cases()), 1)

    def test_optional_gate_and_contact_do_not_block_existing_workflow(self):
        task, _ = self.cross()
        case = self.open_case()
        self.assertNotIn("request", case["allowed"])
        with self.assertRaises(Conflict):
            self.act(case, "audit1", "request", comment="未指定联系人")
        for actor in ("biz1", "audit1"):
            d = self.read_copy(task, actor)
            result = self.act(d, actor, "review", decision="approve", checks=d["checks"])
        self.assertEqual(result["state"], "REVIEWED")
        self.assertNotIn("scale_checked", result["events"][-1])
        self.assertEqual(self.open_case()["id"], case["id"])

    def test_active_exercise_does_not_block_live_approval_or_other_scopes(self):
        from pathlib import Path

        from vdc.workbench.samples import example

        from .test_intake import sheet

        self.start(routing(review_before_approval=True))
        for user, sample in (("jia", "orders-a"), ("yi", "orders-b")):
            self.send(user, files=sheet(example(sample, Path())[1]))
        demo = self.open_case()
        self.assertTrue(demo["exercise"])
        ordinary = self.send(population={"outbound": "internal"})
        for actor in ("biz1", "audit1"):
            t = self.read_copy(ordinary, actor)
            passed = self.act(t, actor, "review", decision="approve", checks=t["checks"])
        self.assertEqual(passed["state"], "REVIEWED")
        self.send("yi", ((3, 3),))
        rows = self.cases()
        self.assertEqual({x["exercise"] for x in rows}, {False, True})
        self.assertEqual(len(rows), 2)
        self.resolve(demo)
        self.assertFalse(self.open_case()["exercise"])
        self.assertFalse(self.cases("audit3"))
        self.assertEqual(len(self.cases()), 2)

    def test_stale_gate_cannot_approve_after_new_batch_crosses(self):
        self.start(routing(review_before_approval=True))
        t = self.send()
        biz = self.read_copy(t, "biz1")
        self.act(biz, "biz1", "review", decision="approve", checks=biz["checks"])
        prior = self.read_copy(t, "audit1")
        self.assertEqual(prior["scale_gate"]["pending"], 0)
        self.send("yi", ((3, 3),))
        with self.assertRaisesRegex(Conflict, "预警"):
            self.act(prior, "audit1", "review", decision="approve", checks=prior["checks"])
        self.assertEqual(self.board.detail(t["id"], "audit1")["state"], "COMPLIANCE")

    def test_temporarily_unavailable_ledger_retries_and_never_allows_approval(self):
        self.start(routing(review_before_approval=True))
        t = self.send()
        biz = self.read_copy(t, "biz1")
        self.act(biz, "biz1", "review", decision="approve", checks=biz["checks"])
        prior = self.read_copy(t, "audit1")
        with patch.object(self.board.reviews, "reconcile", side_effect=OSError("simulated")):
            other = self.send("yi", ((3, 3),))
            self.assertEqual(other["state"], "BUSINESS")
            with self.assertRaises((OSError, Conflict)):
                self.act(prior, "audit1", "review", decision="approve", checks=prior["checks"])
        self.assertEqual(len(self.cases()), 1)
        self.assertEqual(self.board.detail(t["id"], "audit1")["state"], "COMPLIANCE")

    def test_repeated_material_request_has_one_current_assignee_only(self):
        self.start(routing(evidence_contact="jia", review_before_approval=True))
        self.cross()
        d = self.open_case()
        self.act(d, "audit1", "request", comment="请核对来源")
        contact = self.board.detail(d["id"], "jia")

        def submit(_):
            try:
                return self.act(contact, "jia", "material", comment="已核实来源")["submitted"]
            except (Hidden, Conflict):
                return False

        with ThreadPoolExecutor(max_workers=4) as jobs:
            results = list(jobs.map(submit, range(8)))
        self.assertEqual(results.count(True), 1)
        self.assertFalse(self.cases("jia"))
        case = self.open_case()
        self.assertEqual(sum(e["event"] == "material" for e in case["events"]), 1)
        self.assertNotIn("request", str(self.board.alerts("audit2")))

    def test_private_install_has_no_ledger_or_scale_tasks(self):
        import tempfile
        from pathlib import Path

        from vdc.workbench.board import Board

        with tempfile.TemporaryDirectory() as base:
            b = Board(Path(base))
            try:
                self.assertFalse(b.tasks("audit01"))
                self.assertFalse((Path(base) / ".scale-reviews.sqlite3").exists())
            finally:
                b.close()
