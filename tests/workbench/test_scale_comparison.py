"""Only the current owner and currently visible, verified versions can enter an export."""

import re
import unittest
from datetime import date
from fractions import Fraction
from importlib.util import find_spec
from unittest.mock import patch

from vdc.files import as_json, parse_json, sha
from vdc.grading import cumulative
from vdc.grading.cumulative import Batch
from vdc.workbench import scale_audit
from vdc.workbench.access import Hidden
from vdc.workbench.records import Conflict

from .test_history import MEDIA
from .test_scale_reviews import routing
from .test_scale_sources import SourcesCase


class ContributionTests(unittest.TestCase):
    def test_drop_charges_only_identifiers_absent_from_all_remaining_batches(self):
        def people(*keys):
            return Batch("service", people=frozenset(keys))

        first, second, third = people("hidden-key-a", "b"), people("b", "c"), people("c", "d")
        before = {"A": first, "B": second}
        after = {"B": second, "C": third, "D": third}
        for metric in ("domestic_people", "outbound_ytd_people"):
            changes = cumulative.movements(metric, before, after)
            self.assertEqual(changes, {"A": {"impact": -1}, "C": {"impact": 1}, "D": {"impact": 0}})
            self.assertNotIn("hidden-key-a", str(changes))
            self.assertEqual(
                cumulative.movements(metric, before, dict(reversed(before.items()))), {}
            )

    def test_replacing_a_batch_can_have_no_net_effect(self):
        for field, metric in (("vehicles", "vehicles"), ("fleet", "domestic_vehicles")):
            batch = Batch(
                "image" if field == "fleet" else "service", **{field: frozenset({"a", "b"})}
            )
            self.assertEqual(
                cumulative.movements(metric, {"A": batch}, {"B": batch}),
                {"A": {"impact": 0}, "B": {"impact": 0}},
            )

    def test_media_preserve_upload_impacts_and_count_byte_identity_separately(self):
        a = Batch("image", images=("a", "a", "b"))
        b = Batch("image", images=("b", "c", "c"))
        self.assertEqual(
            cumulative.movements("source_images", {"A": a}, {"B": b, "C": b}),
            {
                "A": {"impact": -3, "content": -1},
                "B": {"impact": 3, "content": 1},
                "C": {"impact": 3, "content": 0},
            },
        )
        v = Batch("video", video=("s", Fraction(1, 3)))
        self.assertEqual(
            cumulative.movements("source_real_hours", {"X": v}, {"X": v, "Y": v}),
            {"Y": {"impact": 1 / 10800, "content": 0}},
        )
        with self.assertRaises(ValueError):
            cumulative.movements(
                "source_real_hours", {"X": v}, {"Z": Batch("video", video=("s", Fraction(9)))}
            )
        with self.assertRaises(ValueError):
            cumulative.movements("unknown", {}, {})

    def test_same_version_cannot_change_under_a_comparison(self):
        with self.assertRaises(ValueError):
            cumulative.movements(
                "source_images",
                {"A": Batch("image", images=("x",))},
                {"A": Batch("image", images=("y",))},
            )


class EvidenceTests(SourcesCase):
    def test_public_batch_reference_is_stable_only_for_this_case_and_version(self):
        first, second = self.cross()
        for item in (first, second):
            self.compliance(item)
        case = self.open_case()
        refs = [item["ref"] for item in self.sources(case, point=1)["items"]]
        self.assertEqual(len(set(refs)), 2)
        for ref in refs:
            self.assertRegex(ref, r"^[A-Z]{4}-[A-Z]{4}-[A-Z]{4}$")
        self.start(routing())
        case = self.fresh(case)
        self.assertEqual([i["ref"] for i in self.sources(case)["items"]], refs)
        self.start(routing(limits={"vehicles": 1, "domestic_people": 3}))
        other = self.open_case(metric="vehicles")
        self.assertTrue(set(refs).isdisjoint(i["ref"] for i in self.sources(other)["items"]))
        self.assertNotIn(refs[0], str(self.fresh(case)))
        self.assertNotIn(refs[1], str(self.board.scale_audit("audit1", {})))
        self.assertNotIn(refs[0], str(self.board.detail(first["id"], "jia")))

    def test_returned_batch_is_historical_only_for_its_approved_verified_version(self):
        first, second = self.cross()
        check = self.compliance(first)
        self.compliance(second)
        d = self.resolve(self.open_case())
        self.act(check, "audit1", "review", decision="reject", reason="scope")
        ended = self.fresh(d)
        self.assertFalse(ended["live"])
        self.assertEqual(ended["events"][-1]["reason"], "below")
        self.assertEqual(ended["current"]["row"]["value"], 2)
        self.assertEqual(self.ids(self.sources(ended, point=1)), [first["id"], second["id"]])
        self.assertEqual(self.ids(self.sources(ended, point=len(ended["events"]))), [second["id"]])
        self.assertEqual(self.sources(ended, point=1)["items"][0]["report"], "none")
        self.assertEqual(self.report()["rows"]["domestic_people"]["value"], 2)
        with self.assertRaises(ValueError):
            self.sources(ended)
        with self.assertRaises(Hidden):
            self.sources(ended, "audit2", point=1)

    def test_business_rejection_does_not_grant_access_to_a_previous_contributor(self):
        first, second = self.cross()
        self.compliance(first)
        d = self.open_case()
        self.act(second, "biz2", "review", decision="reject", reason="authority")
        ended = self.fresh(d)
        snap = self.sources(ended, point=1)
        self.assertEqual(self.ids(snap), [first["id"]])
        self.assertEqual(snap["coverage"], "limited")
        self.assertNotIn(second["id"], str(snap))
        self.assertEqual(self.ids(self.sources(ended, point=len(ended["events"]))), [first["id"]])

    def test_ambiguous_batch_reference_fails_closed(self):
        for task in self.cross():
            self.compliance(task)
        d = self.open_case()
        with (
            patch("vdc.workbench.scale_sources.reference", return_value="AAAA-AAAA-AAAA"),
            self.assertRaises(Conflict),
        ):
            self.sources(d)


class ReportCase(SourcesCase):
    def preview(self, case, user="audit1", **data):
        return self.act(case, user, "comparison", **data)

    def single(self, case):
        return self.act(case, "audit1", "report")

    def bulk(self, **filters):
        page = self.board.scale_audit("audit1", filters)
        return self.board.audit_report("audit1", {k: page[k] for k in ("snapshot", "filters")})

    def assert_private(self, result, *tasks):
        for forbidden in [
            "vdc-",
            "actor",
            "version_tag",
            "source_sets",
            "membership",
            "audit1",
            "audit2",
            "biz1",
            "jia",
            "yi",
            "ZZZ900",
            "990000",
            "内部审批备注甲",
            "附件原文",
            "sha256",
            "receipt",
            "source_tag",
            "cohort",
            "https://",
            "<script",
            *(task["id"] for task in tasks),
        ]:
            self.assertNotIn(forbidden, str(result))
        self.assertNotRegex(str(result), r"[a-f0-9]{64}")

    def verified_pair(self):
        first, second = self.cross()
        return self.compliance(first), self.compliance(second)


class ReportTests(ReportCase):
    def test_comparison_and_both_reports_reconcile_reopened_points_without_identifiers(self):
        self.start(routing(limits={"domestic_people": 3}))
        first, second = self.verified_pair()
        d = self.open_case()
        third = self.compliance(self.send("ding", ((3, 3), (4, 4))))
        d = self.resolve(self.fresh(d), message="内部审批备注甲")
        fourth = self.compliance(self.send("yi", ((4, 4), (5, 5))))
        case = self.fresh(d)
        self.assertEqual(case["reports"]["count"], 0)
        before = self.board.scale_audit("audit1", {})
        view = self.preview(case)
        self.assertEqual(self.fresh(case), case)
        self.assertEqual(self.board.scale_audit("audit1", {}), before)
        self.assert_private(view, first, second, third, fourth)
        pts = view["points"]
        self.assertEqual([p["label"] for p in pts], ["触发时", "处置时", "第 1 次重开", "当前"])
        self.assertEqual([p["amount"] for p in pts], [3, 4, 5, 5])
        self.assertEqual([p["delta"] for p in pts], [None, 1, 1, 0])
        self.assertEqual([p["totals"]["overlap"] for p in pts], [1, 2, 3, 3])
        self.assertEqual([p["count"] for p in pts], [2, 3, 4, 4])
        self.assertEqual(pts[-1]["changes"], [])
        self.assertEqual(view["from_trigger"], 2)
        self.assertEqual(view["from_resolution"], 1)
        self.assertNotIn("basis", str(view))
        refs = [i["ref"] for i in self.sources(case)["items"]]
        for p, ref in zip(pts[1:-1], refs[2:], strict=True):
            self.assertEqual(
                [(c["ref"], c["kind"], c["impact"]) for c in p["changes"]], [(ref, "in", 1)]
            )
        for out in (self.single(case), self.bulk(scope="joint", state="SCALE_REVIEW")):
            report = out["markdown"]
            self.assertEqual(out["receipt"]["sha256"], sha(report.encode()))
            self.assert_private(report, first, second, third, fourth)
            for text in (
                "统计时点对比",
                "触发时",
                "处置时",
                "当前",
                "范围累计",
                "可见去重小计",
                "跨批重复",
                "批次变化与累计影响",
                "批次来源与去重明细",
                "核对车辆主表和 2 张工单",
                "按通过格式校验的证件号去重",
                "较触发时 +2 人",
                "较最近处置时 +1 人",
                "纳入统计",
                "去重累计",
                *refs,
            ):
                self.assertIn(text, report)
            self.assertIn("5 人 | +1 人", report)
            self.assertEqual(out["receipt"]["count"], 1)
        self.assertEqual(self.fresh(case)["reports"]["count"], 2)
        self.assertEqual(self.fresh(case)["events"], case["events"])

    def test_exit_and_overlap_reassignment_show_real_net_change_not_batch_size(self):
        a, _ = self.verified_pair()
        done = self.resolve(self.open_case())
        first, second = (row["ref"] for row in self.sources(done)["items"])
        self.act(a, "audit1", "review", decision="reject", reason="scope")
        closed = self.fresh(done)
        result = self.preview(closed)
        self.assertFalse(result["live"])
        pts = result["points"]
        self.assertEqual([p["label"] for p in pts], ["触发时", "处置时", "结束时"])
        self.assertEqual(pts[-1]["amount"], 2)
        self.assertEqual(pts[-1]["delta"], -1)
        changes = {x["ref"]: x for x in pts[-1]["changes"]}
        self.assertEqual((changes[first]["kind"], changes[first]["impact"]), ("out", -1))
        self.assertEqual(changes[first]["page"], 1)
        for change in changes.values():
            target = pts[-2] if change["kind"] == "out" else pts[-1]
            self.assertIn(
                change["ref"],
                [
                    i["ref"]
                    for i in self.sources(closed, point=target["point"], page=change["page"])[
                        "items"
                    ]
                ],
            )
        self.assertEqual((changes[second]["kind"], changes[second]["impact"]), ("overlap", 0))
        self.assertEqual((changes[second]["before"], changes[second]["after"]), (1, 0))
        self.compliance(self.send("ding", ((5, 5),)))
        doc = self.single(closed)["markdown"]
        self.assertIn("退出统计", doc)
        self.assertIn("重复量变化", doc)
        self.assertIn("本轮已结束", doc)
        self.assertIn("−1 人", doc)
        self.assertNotIn(self.open_case()["id"], doc)

    def test_no_disposition_and_duplicate_new_batch_are_not_suppressed(self):
        self.verified_pair()
        d = self.open_case()
        self.compliance(self.send("ding", ((2, 2), (3, 3))))
        d = self.fresh(d)
        preview = self.preview(d)
        point = preview["points"][-1]
        self.assertEqual(point["delta"], 0)
        self.assertEqual(point["changes"][0]["impact"], 0)
        self.assertIsNone(preview["from_resolution"])
        text = self.single(d)["markdown"]
        self.assertIn("尚无人工处置记录", text)
        self.assertIn("纳入统计", text)
        self.assertIn("0 人", text)

    def test_multiple_dispositions_are_all_named_and_reopening_cannot_overwrite_the_first(self):
        self.start(routing(limits={"vehicles": 1}))
        self.compliance(self.send())
        first = self.resolve(self.open_case(metric="vehicles"))
        self.compliance(self.send("yi", ((3, 3),)))
        self.start(routing(limits={"vehicles": 3}))
        reopened = self.fresh(first)
        self.assertEqual(self.preview(reopened)["from_resolution"], 1)
        second = self.resolve(reopened)
        complete = self.preview(second)
        self.assertEqual([p["amount"] for p in complete["points"]], [2, 2, 3, 3, 3, 3])
        self.assertEqual(complete["from_resolution"], 0)
        self.assertEqual(
            [v["event"] for v in complete["points"]],
            ["triggered", "resolve", "reopened", "escalated", "resolve", "current"],
        )
        text = self.single(second)["markdown"]
        for item in ("第 1 次处置", "第 2 次处置", "追加达线", "较最近处置时 0 台"):
            self.assertIn(item, text)
        self.assertEqual(
            sum("纳入统计" in row for row in text.splitlines() if row.startswith("|")), 1
        )

    def test_annual_end_is_neither_zero_nor_another_year(self):
        with patch("vdc.workbench.history.today", return_value=date(2025, 12, 30)):
            self.compliance(
                self.send(pairs=((1, 1), (2, 2), (3, 3)), population={"outbound": "2025-12-29"})
            )
            old = self.open_case(metric="outbound_ytd_people")
        with patch("vdc.workbench.history.today", return_value=date(2026, 1, 3)):
            self.compliance(
                self.send(
                    "yi", ((1, 1), (2, 2), (3, 3), (4, 4)), population={"outbound": "2026-01-01"}
                )
            )
            past = self.fresh(old)
            view = self.preview(past)
            self.assertFalse(view["live"])
            self.assertEqual([v["amount"] for v in view["points"]], [3])
            self.assertIsNone(view["from_trigger"])
            text = self.single(past)["markdown"]
            self.assertIn("2025 年已登记出境", text)
            self.assertIn("本轮已结束", text)
            self.assertNotIn("4 人", text)
            self.assertNotIn("2026 年已登记出境", text)


class ProtectionTests(ReportCase):
    def test_unseen_predecessor_neither_changes_dedup_nor_reveals_an_alias(self):
        self.start(routing(limits={"domestic_people": 3}))
        private = self.compliance(self.send(pairs=((1, 1), (2, 2)), compliance="audit2"))
        other = self.compliance(self.send("yi", ((2, 2), (3, 3))))
        d = self.resolve(self.open_case())
        self.compliance(self.send("ding", ((1, 1), (4, 4))))
        now = self.fresh(d)
        sources = self.sources(now)
        refs = {r["ref"] for r in sources["items"]}
        self.assertEqual(len(refs), 2)
        view = self.preview(now)
        self.assertEqual(view["points"][0]["count"], 1)
        self.assertEqual(view["points"][0]["totals"], {"quantity": 2, "unique": 2, "overlap": 0})
        self.assertEqual(view["points"][-1]["changes"], [])
        last = view["points"][-2]
        self.assertEqual(last["event"], "reopened")
        self.assertEqual(last["coverage"], "limited")
        self.assertEqual(last["delta"], 1)
        self.assertEqual(last["changes"][0]["impact"], 2)
        self.assertEqual(last["totals"]["overlap"], 0)
        for doc in (self.single(now), self.bulk(scope="joint", state="SCALE_REVIEW")):
            text = doc["markdown"]
            self.assert_private(text, private, other)
            self.assertEqual(set(re.findall(r"[A-Z]{4}-[A-Z]{4}-[A-Z]{4}", text)), refs)
            self.assertIn("仅在可见批次之间去重", text)
            self.assertIn("不能据此解释整个授权范围的变化", text)
            self.assertIn("+2 人", text)
        with self.assertRaises(Hidden):
            self.preview(now, "audit2")
        self.start(routing(alert_reviewer="audit2"))
        with self.assertRaises(Hidden):
            self.preview(now)
        with self.assertRaises(Hidden):
            self.single(now)

    def test_old_trigger_does_not_invent_changes_when_no_source_set_was_retained(self):
        self.verified_pair()
        d = self.open_case()
        db = self.board.reviews.db
        with db:
            case = parse_json(
                db.execute("select body from scale_cases where id=?", (d["id"],)).fetchone()[0]
            )
            case.pop("source_sets")
            body = as_json(case)
            db.execute("update scale_cases set body=? where id=?", (body, d["id"]))
            scale_audit.index(db, case, body)
        result = self.resolve(d)
        preview = self.preview(result)
        self.assertEqual(preview["points"][0]["coverage"], "legacy")
        self.assertIsNone(preview["points"][0]["totals"])
        self.assertEqual(preview["points"][1]["changes"], [])
        doc = self.single(result)["markdown"]
        self.assertIn("未留存批次凭据", doc)
        self.assertIn("无法核对批次变化", doc)
        self.assertNotIn("纳入统计", doc)
        self.assertEqual(self.fresh(result)["seq"], result["seq"])

    def test_lost_manifest_blocks_whole_report_and_preview_without_creating_receipts(self):
        self.verified_pair()
        first = self.open_case()
        self.compliance(self.send("ding", ((4, 4),)))
        d = self.fresh(first)
        self.assertTrue(self.preview(d))
        db = self.board.reviews.db
        with db:
            db.execute("delete from scale_source_sets where case_id=?", (d["id"],))
        for attempt in (lambda: self.preview(d), lambda: self.single(d), self.bulk):
            with self.assertRaises(Conflict):
                attempt()
        self.assertEqual(db.execute("select count(*) from scale_exports").fetchone()[0], 0)

    def test_uncertain_and_missing_entries_do_not_turn_into_confirmed_zero_or_an_exit(self):
        self.start(routing(limits={"domestic_people": 1}))
        gone = self.finish(self.send(pairs=((1, 1),)))
        d = self.open_case()
        previous_ref = self.sources(d, point=1)["items"][0]["ref"]
        self.compliance(self.send("yi", ((1, 1),)))
        self.act(gone, "jia", "purge", confirm=gone["id"])
        case = self.fresh(d)
        view = self.preview(case)
        self.assertIsNone(view["points"][0]["totals"])
        self.assertEqual(view["points"][1]["changes"], [])
        doc = self.single(case)["markdown"]
        self.assertNotIn(previous_ref, doc)
        self.assertNotIn("| 退出统计 |", doc)
        self.assertIn("未展示不代表退出统计", doc)
        self.assertIn("无可核对批次", doc)
        self.assertIn("无法核对批次变化", doc)

    def test_no_batch_can_be_injected_and_preview_does_not_record_a_download(self):
        self.verified_pair()
        d = self.open_case()
        for other in ("jia", "yi", "biz1", "audit2", "audit3"):
            with self.assertRaises(Hidden):
                self.preview(d, user=other)
        for data in (
            {"report": True},
            {"actor": "audit2"},
            {"scope": "joint"},
            {"include_raw": True},
            {"page": 2},
            {"id": "fake"},
            {"filters": {}},
            {"point": 1},
        ):
            with self.assertRaises(ValueError):
                self.preview(d, **data)
        self.preview(d)
        self.assertEqual(self.fresh(d), d)
        self.resolve(d)
        with self.assertRaises(Conflict):
            self.preview(d)


@unittest.skipUnless(find_spec("werkzeug"), "optional workbench dependency")
class ComparisonHttpTests(ReportCase):
    def test_comparison_requires_current_owner_and_exact_revision_without_report_side_effects(self):
        from werkzeug.test import Client

        from vdc.workbench.server import Web

        self.start(routing(evidence_contact="yi"))
        first, second = self.verified_pair()
        d = self.act(self.open_case(), "audit1", "request", comment="内部审批备注甲")
        web = Web(self.board, self.root)
        client = Client(web)
        path = "/api/tasks/" + d["id"] + "/comparison"
        body = {"seq": d["seq"], "revision": None}

        def post(user, target=path, method="POST", **args):
            headers = {"X-VDC-Token": web.secret}
            if user:
                headers["X-VDC-Session"] = web.logins.enter({"code": web.logins.codes[user]})
            return client.open(
                target,
                headers=headers,
                method=method,
                base_url="http://127.0.0.1:8765",
                environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
                **args,
            )

        for user in (None, "yi", "jia", "biz1", "biz2", "audit2", "audit3"):
            denied = post(user, json=body)
            self.assertEqual(denied.status_code, 404 if user else 401)
            if user:
                self.assertEqual(
                    denied.text,
                    post(user, target="/api/tasks/wrn-0000000000000000/comparison", json=body).text,
                )
        for spec, code in [
            ({"method": "GET"}, 405),
            ({"target": path + "?scope=joint", "json": body}, 400),
            ({"json": body | {"metric": "vehicles"}}, 400),
            ({"json": body | {"seq": True}}, 409),
            ({"json": body | {"seq": -1}}, 409),
            ({"json": body | {"revision": "x"}}, 409),
            ({"data": "x" * 4100, "content_type": "application/json"}, 413),
            ({"data": "not json"}, 415),
        ]:
            self.assertEqual(post("audit1", **spec).status_code, code)
        data = post("audit1", json=body)
        self.assertEqual(data.status_code, 200)
        self.assertIn("no-store", data.headers["Cache-Control"])
        self.assertEqual(data.json, self.preview(d))
        self.assert_private(data.text, first, second)
        self.assertEqual(self.fresh(d)["reports"]["count"], 0)
        self.assertEqual(
            post("audit1", target=path.replace("comparison", "report"), json=body).status_code, 200
        )
        self.assertEqual(self.fresh(d)["reports"]["count"], 1)


class CompletenessTests(ReportCase):
    def test_reports_include_all_visible_pages_once_and_ignore_unseen_earlier_contributor(self):
        self.start(routing(limits={"domestic_people": 1}))
        for i in range(1, 11):
            self.compliance(
                self.send(
                    pairs=((1, 1), (i + 1, i + 1)), compliance="audit2" if i == 2 else "audit1"
                )
            )
        d = self.open_case()
        rows = self.sources(d)["items"] + self.sources(d, page=2)["items"]
        self.assertEqual(len(rows), 9)
        preview = self.preview(d)
        self.assertEqual(
            preview["points"][-1]["totals"], {"quantity": 18, "overlap": 8, "unique": 10}
        )
        self.assertEqual(len(preview["points"][-1]["changes"]), 8)
        last = preview["points"][-1]["changes"][-1]
        self.assertEqual((last["kind"], last["page"], last["ref"]), ("in", 2, rows[-1]["ref"]))
        self.assertTrue(all(c["page"] == 1 for c in preview["points"][-1]["changes"][:-1]))
        refs = {item["ref"] for item in rows}
        for report in (self.single(d), self.bulk()):
            doc = report["markdown"]
            self.assertEqual(set(re.findall(r"[A-Z]{4}-[A-Z]{4}-[A-Z]{4}", doc)), refs)
            self.assertIn("18 人 | 8 人 | 10 人", doc)
            self.assert_private(doc)

    def test_incomplete_current_measurement_is_not_reported_as_a_drop(self):
        self.verified_pair()
        d = self.open_case()
        for i in self.sources(d)["items"]:
            csv = self.board.source(i["id"]) / "orders.csv"
            csv.write_bytes(csv.read_bytes().replace(b"1.0", b"2.0"))
        current = self.fresh(d)
        summary = self.preview(current)
        self.assertIsNone(summary["from_trigger"])
        point = summary["points"][-1]
        self.assertIsNone(point["amount"])
        self.assertIsNone(point["delta"])
        self.assertIsNone(point["totals"])
        self.assertEqual(point["changes"], [])
        text = self.single(current)["markdown"]
        self.assertIn("待核实", text)
        self.assertNotIn("−3 人", text)
        self.assertNotIn("| 退出统计 |", text)

    def test_latest_visibility_checked_even_if_case_revision_and_search_snapshot_stay_put(self):
        first, second = self.cross()
        d = self.open_case()
        page = self.board.scale_audit("audit1", {})
        token = {k: page[k] for k in ("filters", "snapshot")}
        before = self.board.audit_report("audit1", token)["markdown"]
        self.assertNotIn("批次来源与去重明细", before)
        self.assertIn("无可核对批次", before)
        self.compliance(first)
        self.assertEqual(self.fresh(d)["seq"], d["seq"])
        partial = self.board.audit_report("audit1", token)["markdown"]
        first_code = self.sources(d)["items"][0]["ref"]
        self.assertIn(first_code, partial)
        self.compliance(second)
        all_visible = self.board.audit_report("audit1", token)["markdown"]
        second_code = self.sources(d)["items"][1]["ref"]
        self.assertNotIn(second_code, partial)
        self.assertIn(second_code, all_visible)
        self.assertIn(first_code, all_visible)
        self.assert_private(all_visible, first, second)


@unittest.skipUnless(MEDIA, "local models and media fixtures required")
class MediaReportTests(ReportCase):
    def test_within_batch_repeat_is_visible_in_summary_and_not_charged_as_an_extra_cross_batch_repeat(
        self,
    ):
        import io
        import os
        from pathlib import Path

        from vdc.workbench.intake import Upload
        from vdc.workbench.samples import example

        ext, raw = example("image", Path(os.environ["VDC_FIXTURES"]))

        def pair(actor):
            files = [
                Upload("media", name + "." + ext, io.BytesIO(raw))
                for name in ("private1", "private2")
            ]
            x = self.send(actor, kind="image", scene="product_test", files=files)
            reviewer = x["handlers"]["business"]
            view = self.board.detail(x["id"], reviewer)
            for key in ("A001", "A002"):
                self.act(view, reviewer, "preview", asset=key)
            self.act(view, reviewer, "review", decision="approve", checks=view["checks"])

        pair("jia")
        d = self.resolve(self.open_case(metric="source_images"))
        pair("yi")
        now = self.fresh(d)
        points = self.preview(now)["points"]
        self.assertEqual(points[-1]["changes"], [])
        result = points[-2]
        self.assertEqual(result["event"], "reopened")
        self.assertEqual(result["totals"], {"quantity": 4, "within": 2, "overlap": 1, "unique": 1})
        self.assertEqual(result["changes"][0]["impact"], 2)
        self.assertEqual(result["changes"][0]["content"], 0)
        text = self.single(now)["markdown"]
        self.assertIn("可见上传量 | 批内同内容 | 跨批重复 | 内容去重参考值", text)
        self.assertIn("4 张 | 2 张 | 1 张 | 1 张", text)
        self.assertNotIn("private1", text)

    def test_duplicate_uploads_and_vehicle_union_are_distinct_from_impact_on_volume(self):
        import io
        import os
        from pathlib import Path

        from vdc.workbench.intake import Upload
        from vdc.workbench.samples import example

        from .test_history import fleet

        self.start(
            routing(
                limits={"source_images": 1, "source_real_hours": 0.000001, "domestic_vehicles": 2}
            )
        )

        def capture(kind, who, cars):
            ext, raw = example(kind, Path(os.environ["VDC_FIXTURES"]))
            files = [Upload("media", "private-filename." + ext, io.BytesIO(raw)), fleet(*cars)]
            task = self.send(who, kind=kind, scene="perception", files=files)
            actor = task["handlers"]["business"]
            view = self.board.detail(task["id"], actor)
            self.act(view, actor, "preview", asset="A001")
            self.act(view, actor, "review", decision="approve", checks=view["checks"])
            return task

        a = capture("image", "jia", (1, 2))
        photos = self.resolve(self.open_case(metric="source_images"))
        b = capture("video", "yi", (2, 3))
        clips = self.resolve(self.open_case(metric="source_real_hours"))
        second = capture("image", "yi", (1, 2))
        c = capture("video", "jia", (4,))
        images = self.fresh(photos)
        video = self.fresh(clips)
        vehicles = self.open_case(metric="domestic_vehicles")
        view = self.preview(images)
        self.assertEqual(view["from_trigger"], 1)
        p = view["points"][-2]
        self.assertEqual(p["event"], "reopened")
        self.assertEqual((p["amount"], p["totals"]["unique"]), (2, 1))
        self.assertEqual((p["changes"][0]["impact"], p["changes"][0]["content"]), (1, 0))
        pv = self.preview(video)["points"][-2]
        self.assertEqual(pv["event"], "reopened")
        self.assertAlmostEqual(pv["amount"], 2 * pv["totals"]["unique"])
        self.assertAlmostEqual(pv["changes"][0]["impact"], pv["amount"] / 2)
        self.assertEqual(pv["changes"][0]["content"], 0)
        self.assertEqual(self.preview(vehicles)["from_trigger"], 2)
        document = self.bulk(scene="perception")["markdown"]
        for label in (
            "图片数量",
            "视频时长",
            "境内采集车",
            "唯一内容影响",
            "上传量影响",
            "不冲减预警值",
            "采集车清单",
            "12 帧",
            "按上传总量预警",
            "核验 1 张原图",
            "跨批重复",
            "批内同内容",
        ):
            self.assertIn(label, document)
        self.assertNotIn("private-filename", document)
        self.assert_private(document, a, b, second, c)
        self.assertNotIn("12 帧", self.single(images)["markdown"])
        self.assertNotIn("核验 1 张原图", self.single(video)["markdown"])
        self.assertIn("秒", self.single(video)["markdown"])
        self.assertIn("台", self.single(vehicles)["markdown"])
        refs = [r["ref"] for case in (images, video, vehicles) for r in self.sources(case)["items"]]
        self.assertEqual(len(set(refs)), 8)
        self.assertEqual(set(re.findall(r"[A-Z]{4}-[A-Z]{4}-[A-Z]{4}", document)), set(refs))


class ConsistencyTests(ReportCase):
    def test_identical_members_aggregated_once_per_report_but_visibility_never_crosses_requests(
        self,
    ):
        first, second = self.cross()
        self.compliance(first)
        d = self.resolve(self.open_case())
        with patch("vdc.workbench.scale_sources.breakdown", wraps=cumulative.breakdown) as count:
            before = self.single(d)["markdown"]
            self.assertEqual(count.call_count, 1)
            self.compliance(second)
            complete = self.single(d)["markdown"]
            self.assertEqual(count.call_count, 2)
        self.assertIn("部分可核对", before)
        self.assertNotIn("部分可核对", complete)
        self.assertEqual(complete.count("| 批次代号 | 本批去重后"), 1)

    def test_matching_membership_does_not_excuse_a_mismatched_disposition_value(self):
        self.verified_pair()
        d = self.resolve(self.open_case())
        db = self.board.reviews.db
        with db:
            case = parse_json(
                db.execute("select body from scale_cases where id=?", (d["id"],)).fetchone()[0]
            )
            case["events"][-1]["basis"]["row"]["value"] += 1
            body = as_json(case)
            db.execute("update scale_cases set body=? where id=?", (body, d["id"]))
            scale_audit.index(db, case, body)
        for action in (lambda: self.preview(d), lambda: self.single(d), self.bulk):
            with self.assertRaises(Conflict):
                action()
        self.assertEqual(db.execute("select count(*) from scale_exports").fetchone()[0], 0)

    def test_departments_rechecked_on_old_case_and_export_withdraws_even_display_refs(self):
        self.verified_pair()
        done = self.resolve(self.open_case())
        a, b = (item["ref"] for item in self.sources(done)["items"])
        cfg = routing()
        groups = cfg["enterprise"]["departments"]
        groups["svc"]["applicants"].remove("jia")
        groups["lab"]["applicants"].append("jia")
        self.start(cfg)
        view = self.fresh(done)
        for out in (self.single(view), self.bulk()):
            text = out["markdown"]
            self.assertNotIn(a, text)
            self.assertIn(b, text)
            self.assertIn("部分可核对", text)
            self.assertNotIn("| 退出统计 |", text)
        self.assertNotIn(a, str(self.preview(view)))

    def test_malformed_historical_record_is_a_conflict_and_does_not_leave_receipts(self):
        self.verified_pair()
        d = self.open_case()
        db = self.board.reviews.db
        with db:
            db.execute("update scale_source_sets set body='bad' where case_id=?", (d["id"],))
        with self.assertRaises(Conflict):
            self.single(d)
        with self.assertRaises(Conflict):
            self.bulk()
        self.assertEqual(self.fresh(d)["reports"]["count"], 0)
