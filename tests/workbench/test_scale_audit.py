"""History and report access must follow the exact live reviewer grant."""

import unittest
from importlib.util import find_spec
from unittest.mock import patch

from vdc.files import as_json, parse_json, sha
from vdc.workbench.access import Denied, Hidden
from vdc.workbench.records import Conflict

from .test_scale_reviews import CaseTest, routing


class AuditCase(CaseTest):
    def setUp(self):
        super().setUp()
        self.cfg = routing(evidence_contact="jia", review_before_approval=True)
        self.start(self.cfg)
        self.pair = self.cross()

    def search(self, user="audit1", **query):
        return self.board.scale_audit(user, query)

    def export(self, result, user="audit1", **kwargs):
        payload = {"filters": result["filters"], "snapshot": result["snapshot"], **kwargs}
        return self.board.audit_report(user, payload)

    def request(self):
        d = self.act(self.open_case(), "audit1", "opinion", comment="内部核查备注甲")
        return self.act(d, "audit1", "request", comment="请核对指定口径乙")

    def completed(self):
        t = self.request()
        answer = self.board.detail(t["id"], "jia")
        self.act(
            answer,
            "jia",
            "material",
            comment="材料说明丙",
            file={"type": "md", "text": "[保密材料](https://example.invalid/file)丁"},
        )
        return self.resolve(self.open_case(), message="已核对统计登记戊")


class HistoryTests(AuditCase):
    def test_only_assigned_reviewer_can_query_or_generate(self):
        waiting = self.request()
        self.assertTrue(self.board.roster.profile("audit1")["scale_audit"])
        for other in ("audit2", "audit4", "yi", "biz1", "jia", "guest"):
            with self.subTest(other=other):
                if other != "guest":
                    self.assertNotIn("scale_audit", self.board.roster.profile(other))
                with self.assertRaises(Denied):
                    self.search(other)
                with self.assertRaises(Denied):
                    self.export(self.search(), other)
                with self.assertRaises((Hidden, Denied)):
                    self.act(waiting, other, "report")
        self.assertEqual(self.search("audit3")["total"], 0)
        self.assertNotIn("joint", str(self.search("audit3")))
        for scope in ("separate", "unassigned"):
            with self.assertRaises(Hidden):
                self.search(scope=scope)
        self.assertNotIn("reports", self.board.detail(waiting["id"], "jia"))
        self.assertEqual(self.board.detail(waiting["id"], "jia")["allowed"], ["material"])

    def test_state_scene_filters_and_no_private_text_in_summary(self):
        self.assertEqual(self.search(scene="product_test")["total"], 0)
        self.assertEqual(self.search(batch="exercise")["total"], 0)
        self.assertEqual(self.search(state="SCALE_REVIEW")["total"], 1)
        self.assertEqual(self.search(by="resolved")["total"], 0)
        w = self.request()
        page = self.search(scope="joint", state="SCALE_MATERIAL", scene="service")
        self.assertEqual(page["total"], 1)
        self.assertEqual(page["items"][0]["id"], w["id"])
        self.assertEqual(page["items"][0]["value"], 3)
        self.assertEqual(page["items"][0]["opinions"], 1)
        self.assertEqual(page["items"][0]["materials"], 0)
        self.assertEqual(self.search(state="SCALE_REVIEW")["total"], 0)
        contact = self.board.detail(w["id"], "jia")
        self.act(
            contact,
            "jia",
            "material",
            comment="本次材料说明",
            file={"type": "txt", "text": "附件值一"},
        )
        ready = self.search(state="SCALE_READY")
        self.assertEqual(ready["items"][0]["materials"], 1)
        closed = self.resolve(self.open_case(), message="完成处置回执")
        summary = self.search(state="SCALE_CLOSED")
        item = summary["items"][0]
        self.assertEqual(item["decision"], "verified")
        self.assertEqual(item["opinions"], 2)
        self.assertTrue(item["resolved"])
        self.assertEqual(summary["total"], 1)
        self.assertEqual(self.search(state="SCALE_ENDED")["total"], 0)
        for p in (page, ready, summary):
            for text in (
                "内部核查备注",
                "请核对指定口径",
                "本次材料说明",
                "附件值",
                "完成处置回执",
                "events",
                "sha256",
                "trigger",
                "source",
                "audit1",
                "jia",
                "ZZZ900",
                "990000199",
                "file",
            ):
                self.assertNotIn(text, str(p))
        self.assertIn("完成处置回执", str(self.board.detail(closed["id"], "audit1")))

    def test_bad_or_ambiguous_filters_cannot_expand_result(self):
        for query in (
            {"actor": "audit1"},
            {"owner": "audit2"},
            {"enterprise": "motor"},
            {"include_notes": "true"},
            {"batch": "all"},
            {"by": "updated"},
            {"state": "CLOSED"},
            {"scene": "unknown"},
            {"start": "2026-02-29"},
            {"end": "2026-1-2"},
            {"end": "2026-12-13T00:00:00Z"},
            {"start": "2026-01-02", "end": "2026-01-01"},
            {"page": "0"},
            {"page": "01"},
            {"page": "-1"},
            {"page": True},
            {"page": "x"},
            {"batch": []},
            {"scope": None},
        ):
            with self.subTest(q=query), self.assertRaises(ValueError):
                self.search(**query)
        for changes in (
            {"page": "2"},
            {"filters": {"state": "SCALE_CLOSED"}},
            {"snapshot": True},
            {"filters": {"batch": "exercise"}},
            {"actor": "audit1"},
            {"filters": []},
            {"snapshot": ""},
        ):
            with self.subTest(keys=changes.keys()), self.assertRaises((Conflict, ValueError)):
                self.export(self.search(), **changes)

    def test_date_range_is_inclusive_in_beijing_and_uses_disposition_not_last_refresh(self):
        self.act(self.pair[1], "biz2", "review", decision="reject", reason="scope")
        with patch("vdc.workbench.scale_review.now", return_value="2027-01-31T16:00:00.000+00:00"):
            self.send("yi", ((3, 3),), population={"outbound": "internal"})
        with patch("vdc.workbench.scale_review.now", return_value="2027-02-28T15:59:59.999+00:00"):
            done = self.resolve(self.open_case())
        self.send("ding", ((3, 3),), population={"outbound": "internal"})
        closed = {"state": "SCALE_CLOSED"}
        for by, day in (("created", "2027-02-01"), ("resolved", "2027-02-28")):
            found = self.search(by=by, start=day, end=day, **closed)
            self.assertEqual([d["id"] for d in found["items"]], [done["id"]])
            self.assertIn(day, self.export(found)["markdown"])
        self.assertFalse(self.search(by="created", end="2027-01-31", **closed)["total"])
        self.assertFalse(self.search(by="resolved", start="2027-03-01", **closed)["total"])
        self.assertFalse(self.search(by="resolved", end="2027-02-27", **closed)["total"])
        self.assertEqual(self.search(state="SCALE_ENDED")["total"], 1)

    def test_new_grant_cannot_inherit_search_results_or_valid_export_tokens(self):
        d = self.completed()
        first = self.search()
        report = self.export(first)
        self.start(routing(alert_reviewer="audit2", evidence_contact="yi"))
        with self.assertRaises(Denied):
            self.search()
        other = self.search("audit2")
        self.assertEqual(other["total"], 1)
        self.assertNotIn(d["id"], str(other))
        with self.assertRaises(Conflict):
            self.export(first, "audit2")
        with self.assertRaises(Hidden):
            self.act(d, "audit2", "report")
        self.assertNotIn(report["receipt"]["id"], str(self.open_case("audit2")))
        self.start(self.cfg)
        self.assertEqual(self.search(), first)
        self.assertEqual(self.board.detail(d["id"], "audit1")["reports"]["count"], 1)


class ReportTests(AuditCase):
    def test_report_limit_aborts_whole_export_without_any_receipt(self):
        self.send("ding", ((4, 4),))
        query = self.search()
        self.assertEqual(query["total"], 2)
        with (
            patch("vdc.workbench.scale_report.MAX_BYTES", 1400),
            self.assertRaisesRegex(Conflict, "过大"),
        ):
            self.export(query)
        for row in query["items"]:
            self.assertEqual(self.board.detail(row["id"], "audit1")["reports"]["count"], 0)
        self.assertEqual(self.export(query)["receipt"]["count"], 2)

    def test_report_selection_detects_a_change_in_the_index(self):
        d = self.completed()
        query = self.search()
        db = self.board.reviews.db
        with db:
            db.execute("UPDATE scale_audit_index SET amount=999 WHERE id=?", (d["id"],))
        with self.assertRaises(Conflict):
            self.export(query)
        with self.assertRaises(Conflict):
            self.act(d, "audit1", "report")
        self.assertEqual(db.execute("SELECT count(*) FROM scale_exports").fetchone()[0], 0)

    def test_single_report_is_traceable_without_identifying_text_or_attachment_content(self):
        d = self.completed()
        self.assertEqual(d["reports"]["count"], 0)
        out = self.act(d, "audit1", "report")
        self.assertSafe(out)
        report = out["markdown"]
        for piece in (
            "规模预警复核报告",
            "售后工单",
            "个人信息主体",
            "正式批次",
            "触发依据",
            "内部管理线",
            "3 人",
            "处置时",
            "已核实并处置",
            "补件联系人",
            "补充材料",
            "复核意见",
            "北京时间",
            "单笔审批",
            d["id"],
        ):
            self.assertIn(piece, report)
        receipt = out["receipt"]
        self.assertEqual(receipt["sha256"], sha(report.encode()))
        self.assertIn(receipt["id"], report)
        self.assertTrue(out["filename"].endswith(".md"))
        after = self.board.detail(d["id"], "audit1")
        self.assertEqual(after["events"], d["events"])
        self.assertEqual(after["seq"], d["seq"])
        self.assertEqual(after["updated"], d["updated"])
        self.assertEqual(after["reports"]["count"], 1)
        self.assertEqual(after["reports"]["recent"][0]["sha256"], receipt["sha256"])
        self.start(self.cfg)
        self.assertEqual(self.board.detail(d["id"], "audit1"), after)
        self.assertNotIn(receipt["id"], str(self.board.tasks("audit1")))
        self.assertNotIn(receipt["id"], str(self.board.alerts("audit2")))
        self.assertNotIn(receipt["id"], str(self.board.detail(self.pair[0]["id"], "jia")))

    def assertSafe(self, out):
        for secret in (
            "audit1",
            "audit2",
            "jia",
            "biz1",
            "yi",
            "内部核查备注甲",
            "请核对指定口径乙",
            "材料说明丙",
            "保密材料",
            "example.invalid",
            "已核对统计登记戊",
            "990000199",
            "ZZZ900",
            "vdc-token",
            "sha256附件",
            "[",
            "<script",
            self.pair[0]["id"],
            self.pair[1]["id"],
        ):
            self.assertNotIn(secret, out["markdown"])
        self.assertNotIn("https:", out["markdown"])

    def test_unfinished_and_expired_reviews_are_not_reported_as_approved(self):
        pending = self.request()
        before = self.search()
        single = self.act(pending, "audit1", "report")
        self.assertIn("等待补充材料", single["markdown"])
        self.assertIn("未办结", single["markdown"])
        self.assertSafe(single)
        self.assertNotIn("reports", self.board.detail(pending["id"], "jia"))
        self.act(self.pair[1], "biz2", "review", decision="reject", reason="scope")
        ended = self.search(state="SCALE_ENDED")
        report = self.export(ended)
        self.assertIn("回落", report["markdown"])
        self.assertIn("未作人工处置", report["markdown"])
        self.assertNotIn("已核实并处置", report["markdown"])
        with self.assertRaises(Conflict):
            self.export(before)
        with self.assertRaises(Conflict):
            self.act(pending, "audit1", "report")

    def test_bulk_export_covers_all_matches_but_no_other_batch_or_unseen_change(self):
        from pathlib import Path

        from vdc.workbench.samples import example

        from .test_intake import sheet

        done = self.completed()
        self.send("jia", files=sheet(example("orders-a", Path())[1]))
        self.send("yi", files=sheet(example("orders-b", Path())[1]))
        formal = self.search()
        demo = self.search(batch="exercise")
        self.assertEqual(formal["total"], 1)
        self.assertEqual(demo["total"], 1)
        d = demo["items"][0]
        out = self.export(formal)
        self.assertIn(done["id"], out["markdown"])
        self.assertNotIn(d["id"], out["markdown"])
        self.assertNotIn("演练批次", out["markdown"])
        self.assertSafe(out)
        self.assertIn("演练批次", self.export(demo)["markdown"])
        self.assertNotIn(done["id"], self.export(demo)["markdown"])
        self.send("ding", ((4, 4),))
        with self.assertRaises(Conflict):
            self.export(formal)
        latest = self.search()
        self.assertEqual(latest["total"], 2)
        self.assertEqual(latest["counts"]["SCALE_REVIEW"], 2)
        self.assertEqual(self.open_case()["id"], done["id"])
        self.resolve(self.open_case())
        with self.assertRaises(Conflict):
            self.export(latest)
        latest = self.search()
        selected = self.search(state="SCALE_CLOSED")
        narrow = self.export(selected)
        self.assertIn("已处理", narrow["markdown"])
        self.assertEqual(narrow["receipt"]["count"], 1)
        self.assertNotIn("工单涉及车辆", narrow["markdown"])
        self.assertEqual(self.export(latest)["receipt"]["count"], 2)
        self.assertEqual(self.board.detail(done["id"], "audit1")["reports"]["count"], 3)

    def test_no_empty_forged_or_outdated_export_or_tampered_material(self):
        d = self.open_case()
        first = self.search()
        with self.assertRaises(Conflict):
            self.export(self.search(state="SCALE_CLOSED"))
        for args in ({"actor": "audit1"}, {"state": "SCALE_CLOSED"}, {"comment": "别的内容"}):
            with self.assertRaises(ValueError):
                self.act(d, "audit1", "report", **args)
        for bad in (False, 0, d["seq"] + 1):
            with self.assertRaises(Conflict):
                self.board.action(d["id"], "report", {"seq": bad, "revision": None}, user="audit1")
        done = self.completed()
        with self.assertRaises(Conflict):
            self.export(first)
        current = self.search()
        db = self.board.reviews.db
        with db:
            data = parse_json(
                db.execute("SELECT body FROM scale_cases WHERE id=?", (d["id"],)).fetchone()[0]
            )
            next(e["file"] for e in data["events"] if "file" in e)["text"] = "替换的附件"
            db.execute("UPDATE scale_cases SET body=? WHERE id=?", (as_json(data), d["id"]))
        with self.assertRaises(Conflict):
            self.act(done, "audit1", "report")
        with self.assertRaises(Conflict):
            self.export(current)
        self.assertEqual(db.execute("SELECT count(*) FROM scale_exports").fetchone()[0], 0)


@unittest.skipUnless(find_spec("werkzeug"), "optional web dependency")
class AuditHttpTests(AuditCase):
    def setUp(self):
        super().setUp()
        from werkzeug.test import Client

        from vdc.workbench.server import Web

        self.web = Web(self.board, self.root)
        self.client = Client(self.web)
        self.headers = {"X-VDC-Token": self.web.secret}
        self.list_url = "/api/scale-audit"
        self.bulk_url = self.list_url + "/report"

    def call(self, account, path, method="GET", **kwargs):
        headers = self.headers.copy()
        if account:
            headers["X-VDC-Session"] = self.web.logins.enter(
                {"code": self.web.logins.codes[account]}
            )
        return self.client.open(
            path,
            method=method,
            headers=headers,
            base_url="http://127.0.0.1:8765",
            environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            **kwargs,
        )

    def test_reader_and_contact_cannot_obtain_reports_or_cross_scope_summary(self):
        w = self.request()
        path = "/api/tasks/" + w["id"] + "/report"
        single = {"seq": w["seq"], "revision": None}
        listing = self.call(
            "audit1", self.list_url + "?scope=joint&scene=service&state=SCALE_MATERIAL"
        )
        self.assertEqual(listing.status_code, 200)
        self.assertIn("no-store", listing.headers["Cache-Control"])
        self.assertNotIn("内部核查备注", listing.text)
        payload = {k: listing.json[k] for k in ("filters", "snapshot")}
        for actor in (None, "biz1", "jia", "yi", "audit2", "audit4"):
            status = 403 if actor else 401
            self.assertEqual(self.call(actor, self.list_url).status_code, status)
            self.assertEqual(
                self.call(actor, self.bulk_url, "POST", json=payload).status_code, status
            )
            self.assertEqual(
                self.call(actor, path, "POST", json=single).status_code,
                403 if actor == "jia" else 404 if actor else 401,
            )
        unavailable = self.call("audit3", self.list_url + "?scope=joint")
        self.assertEqual(unavailable.status_code, 404)
        self.assertEqual(unavailable.text, self.call("audit3", self.list_url + "?scope=ghost").text)
        self.assertEqual(self.call("audit3", self.bulk_url, "POST", json=payload).status_code, 404)
        self.assertEqual(self.call("audit3", path, "POST", json=single).status_code, 404)
        for endpoint, data in ((path, single), (self.bulk_url, payload)):
            report = self.call("audit1", endpoint, "POST", json=data)
            self.assertEqual(report.status_code, 200)
            self.assertIn("no-store", report.headers["Cache-Control"])
            self.assertEqual(
                report.json["receipt"]["sha256"], sha(report.json["markdown"].encode())
            )
            self.assertNotIn("audit1", report.text)
            self.assertNotIn("内部核查备注", report.text)
        self.assertEqual(self.board.detail(w["id"], "audit1")["reports"]["count"], 2)
        self.assertNotIn("reports", self.call("jia", path[:-7]).text)
        self.assertNotIn("sra-", self.call("audit1", "/api/tasks").text)
        self.assertNotIn("sra-", self.call("audit2", "/api/alerts").text)

    def test_invalid_selectors_content_types_methods_and_stale_results(self):
        for arg in (
            "?scope=joint&scope=separate",
            "?actor=foo",
            "?state=APPROVED",
            "?by=bad",
            "?batch=all",
            "?scene=service&scene=",
            "?page=abc",
            "?start=bad",
        ):
            self.assertEqual(self.call("audit1", self.list_url + arg).status_code, 400)
        self.assertEqual(self.call("audit1", self.list_url, "POST", json={}).status_code, 405)
        self.assertEqual(self.call("audit1", self.bulk_url).status_code, 405)
        self.assertEqual(
            self.call("audit1", self.bulk_url + "?scope=joint", "POST", json={}).status_code, 400
        )
        self.assertEqual(self.call("audit1", self.bulk_url, "POST", data="bad").status_code, 415)
        self.assertEqual(
            self.call(
                "audit1", self.bulk_url, "POST", content_type="application/json", data=b" " * 12000
            ).status_code,
            413,
        )
        for data in (b'{"snapshot":"a","snapshot":"b"}', b"[]", b'{"filters":{}}'):
            self.assertEqual(
                self.call(
                    "audit1", self.bulk_url, "POST", data=data, content_type="application/json"
                ).status_code,
                400,
            )
        r = self.call("audit1", self.list_url)
        self.request()
        old = {k: r.json[k] for k in ("snapshot", "filters")}
        self.assertEqual(self.call("audit1", self.bulk_url, "POST", json=old).status_code, 409)


class PagingTests(AuditCase):
    def test_all_matches_across_pages_and_unseen_page_change_invalidates_export(self):
        previous = self.pair[1]
        with patch("vdc.workbench.scale_review.now", return_value="2027-01-23T08:00:00.000+00:00"):
            for _ in range(11):
                self.act(previous, "biz2", "review", decision="reject", reason="scope")
                previous = self.send("yi", ((3, 3),), population={"outbound": "internal"})
        first = self.search()
        other = self.search(page="2")
        joined = [t["id"] for t in first["items"] + other["items"]]
        self.assertEqual(len(set(joined)), 12)
        self.assertEqual(first["total"], 12)
        self.assertEqual(first["pages"], 2)
        self.assertEqual(self.search(page="99"), other)
        self.assertEqual(first["snapshot"], other["snapshot"])
        self.assertEqual(first["counts"]["SCALE_ENDED"], 11)
        self.assertEqual(first["counts"]["SCALE_REVIEW"], 1)
        md = self.export(other)
        self.assertEqual(md["receipt"]["count"], 12)
        for key in joined:
            self.assertEqual(md["markdown"].count(key), 1)
        self.request()
        for stale in (first, other):
            with self.assertRaises(Conflict):
                self.export(stale)
        self.assertEqual(self.search(state="SCALE_ENDED")["total"], 11)

    def test_existing_ledger_index_is_backfilled_without_modifying_case_events(self):
        d = self.completed()
        db = self.board.reviews.db
        before = db.execute("SELECT body,summary FROM scale_cases").fetchall()
        with db:
            db.execute("DROP TABLE scale_audit_index")
        self.start(self.cfg)
        search = self.search()
        self.assertEqual(search["items"][0]["decision"], "verified")
        self.assertEqual(self.board.detail(d["id"], "audit1"), d)
        self.assertEqual(
            self.board.reviews.db.execute("SELECT body,summary FROM scale_cases").fetchall(), before
        )
        self.assertEqual(self.export(search)["receipt"]["count"], 1)


class MultiGrantTests(AuditCase):
    def test_export_of_one_grant_does_not_depend_on_or_reveal_another(self):
        other = self.cfg["enterprise"]["scopes"]["separate"]
        other.update(
            compliance=["audit3", "audit1"],
            alert_reviewer="audit1",
            limits={"vehicles": 1},
            name="部门内部名称和联系方式",
        )
        self.start(self.cfg)
        done = self.completed()
        selected = self.search(scope="joint")
        self.send("bing", ((4, 4),), scope="separate")
        distinct = self.search(scope="separate")
        second = distinct["items"][0]["id"]
        self.assertEqual(selected, self.search(scope="joint"))
        self.assertEqual(self.search()["total"], 2)
        self.assertEqual(distinct["total"], 1)
        self.assertEqual({r["id"] for r in distinct["scopes"]}, {"joint", "separate"})
        narrow = self.export(selected)["markdown"]
        self.assertNotIn(second, narrow)
        self.assertNotIn("separate", narrow)
        self.assertIn(done["id"], narrow)
        combined = self.export(self.search())
        self.assertIn(second, combined["markdown"])
        self.assertIn(done["id"], combined["markdown"])
        self.assertNotIn(other["name"], combined["markdown"])
        self.assertTrue(self.board.alerts("audit3")["groups"])
        with self.assertRaises(Denied):
            self.search("audit3")
        with self.assertRaises(Hidden):
            self.act(self.board.detail(second, "audit1"), "audit3", "report")
        other.update(alert_reviewer="audit3")
        self.start(self.cfg)
        self.assertEqual(self.search()["total"], 1)
        receipt = self.board.detail(done["id"], "audit1")["reports"]
        self.assertEqual(receipt["count"], 2)
        self.assertNotIn("separate", str(receipt))
        self.assertNotIn(second, str(receipt))
        self.assertNotIn(combined["receipt"]["id"], str(self.search("audit3")))

    def test_escalation_keeps_prior_disposition_distinct_from_reopened_review(self):
        from vdc.grading.cumulative import size_test
        from vdc.workbench.monitor import Totals

        def limits(name):
            return ("PI", 4) if name == "domestic_people" else size_test(name)

        self.board.alert_totals = Totals()
        with patch("vdc.grading.alerts.size_test", side_effect=limits):
            old = self.completed()
            self.send("ding", ((4, 4),), population={"outbound": "internal"})
            active = self.search(by="resolved", state="SCALE_REVIEW")
            self.assertEqual(active["total"], 1)
            self.assertEqual(active["items"][0]["id"], old["id"])
            self.assertEqual(active["items"][0]["decision"], "verified")
            md = self.export(active)["markdown"]
            self.assertIn("本轮未办结", md)
            self.assertIn("新增达线条件", md)
            self.assertIn("累计 3 人", md)
            self.assertIn("累计 4 人", md)
            self.assertEqual(self.search(state="SCALE_CLOSED")["total"], 0)
            self.act(
                self.open_case(),
                "audit1",
                "resolve",
                decision="dismissed",
                checked=True,
                comment="核对排除",
            )
            done = self.search(by="resolved", state="SCALE_CLOSED")
            self.assertEqual(done["items"][0]["decision"], "dismissed")
            self.assertIn("核实后排除", self.export(done)["markdown"])

    def test_export_metadata_is_separate_from_contact_and_application_revisions(self):
        from concurrent.futures import ThreadPoolExecutor

        w = self.request()
        question = self.board.detail(w["id"], "jia")
        query = self.search()
        with ThreadPoolExecutor(max_workers=4) as pool:
            downloads = list(pool.map(lambda _: self.export(query), range(12)))
        self.assertEqual(len({r["receipt"]["id"] for r in downloads}), 12)
        self.assertEqual(self.board.detail(w["id"], "jia"), question)
        self.assertEqual(self.search(), query)
        self.assertEqual(self.board.detail(w["id"], "audit1")["seq"], w["seq"])
        history = self.board.detail(w["id"], "audit1")["reports"]
        self.assertEqual(history["count"], 12)
        self.assertEqual(len(history["recent"]), 10)
        self.act(question, "jia", "material", comment="本次内容已核实")
        self.assertEqual(self.open_case()["state"], "SCALE_READY")
