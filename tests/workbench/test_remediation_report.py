"""Current task-level remediation facts must never alter an archive or disclose private evidence."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from vdc.files import as_json, parse_json, sha
from vdc.workbench.access import Denied, Hidden
from vdc.workbench.records import Conflict

from .test_scale_reviews import routing
from .test_task_impact import ImpactHttpCase
from .test_task_remediation import (
    FILE,
    INTERNAL,
    MATERIAL,
    PRIVATE,
    REASON,
    REQUIREMENT,
    RemedyCase,
)

SECTION = "## 历次整改跟进"


def option(task):
    return {"include_remediation": True, "remediation_token": task["impact"]["token"]}


class ReportCase(RemedyCase):
    def issue(self, old, reviewer="audit1"):
        return self.conclude(
            self.view(old, reviewer),
            reviewer,
            decision="followup",
            requirement=REQUIREMENT,
            category="retention",
            comment=INTERNAL,
        )

    def export(self, old, who="audit1", **kwargs):
        current = self.view(old, who)
        return self.act(current, who, "report", **(option(current) | kwargs))

    def appendix(self, old, who="audit1", **kwargs):
        report = self.export(old, who, **kwargs)
        self.assertEqual(report["markdown"].count(SECTION), 1)
        return report["markdown"].split(SECTION)[1]

    def assert_redacted(self, value, *extra):
        text = str(value)
        for word in (
            REQUIREMENT,
            INTERNAL,
            MATERIAL,
            REASON,
            PRIVATE,
            FILE["text"],
            sha(FILE["text"].encode()),
            "audit1",
            "biz1",
            "jia",
            "wrn-",
            "sra-",
            "ZZZ900",
            "990000",
            *extra,
        ):
            self.assertNotIn(word, text)


class HistoryTests(ReportCase):
    def test_frozen_text_plus_dated_progress_through_all_stages_and_restart(self):
        old = self.first()
        plain = self.internal(old)
        frozen = self.internal(old, "audit1", include_scale=True)
        approvals = self.view(old)["events"]
        self.increase()
        self.follow(old)
        issued = self.export(old, "jia")
        self.assertTrue(issued["markdown"].startswith(plain))
        self.assertIn("-review-remediation-", issued["filename"])
        self.assertIn(SECTION, issued["markdown"])
        self.assertIn(sha(plain.encode()), issued["markdown"])
        self.assertIn("待整改", issued["markdown"])
        self.assertIn("未标注类别", issued["markdown"])
        self.assertNotIn("验收通过", issued["markdown"])
        self.assert_redacted(issued, self.view(old)["impact"]["token"])
        self.submit(old, comment=MATERIAL, file=FILE)
        pending = self.appendix(old)
        self.assertIn("待验收", pending)
        self.assertIn("说明和文本附件", pending)
        self.reject(old)
        returned = self.appendix(old, "jia")
        self.assertIn("已退回待整改", returned)
        self.assertIn("退回补正", returned)
        self.submit(old, comment="第二次说明仅留在任务内部")
        self.accept(old)
        self.start(self.cfg)
        current = self.view(old)
        for who in ("jia", "audit1"):
            view = self.view(old, who)
            records = view["impact"]["remediation"]["cycles"][0]["events"]
            self.assertEqual(
                [entry["kind"] for entry in records],
                ["issue", "submit", "return", "submit", "accept"],
            )
            self.assertEqual(records[0]["requirement"], REQUIREMENT)
            self.assertEqual(records[1]["file"]["text"], FILE["text"])
            self.assertEqual(records[2]["reason"], REASON)
            self.assertEqual("comment" in records[-1], who == "audit1")
            result = self.export(old, who)
            self.assertNotEqual(issued["filename"], result["filename"])
            text = result["markdown"]
            self.assertTrue(text.startswith(plain))
            self.assert_redacted(text, "第二次说明仅留在任务内部", current["impact"]["token"])
            appendix = text.split(SECTION)[-1]
            for piece in (
                "北京时间",
                "归档",
                "导出",
                "第 1 轮",
                "已验收",
                "提交 2 次",
                "退回 1 次",
                "下达要求",
                "退回补正",
                "重新提交材料",
                "验收通过",
            ):
                self.assertIn(piece, appendix)
            self.assertEqual(appendix.count("未标注类别"), 2)
            self.assertLess(appendix.index("退回补正"), appendix.index("重新提交材料"))
            self.assertLess(appendix.index("重新提交材料"), appendix.index("验收通过"))
            self.assertNotIn("wrn-", text)
        self.assert_redacted((pending, returned))
        self.assertEqual(current["events"][: len(approvals)], approvals)
        self.assertEqual(current["state"], "ARCHIVED")
        self.assertEqual(current["seq"], old["seq"])
        self.assertEqual(current["revision"], old["revision"])
        self.assertEqual(plain, self.internal(old))
        self.assertEqual(plain, self.internal(old, "biz1"))
        self.assertEqual(frozen, self.internal(old, "audit1", include_scale=True))
        self.assertNotIn(SECTION, plain)
        self.assertNotIn(SECTION, frozen)
        self.assertNotIn("验收通过", issued["markdown"])

    def test_only_fixed_categories_reach_the_report_with_independent_scale_permission(self):
        old = self.first()
        frozen = self.internal(old, "audit1", include_scale=True)
        self.increase()
        self.issue(old)
        self.submit(old, file=FILE)
        self.handle(self.view(old), "audit1", "return", reason=REASON, category="incomplete")
        self.submit(old)
        self.accept(old)
        current = self.view(old, "jia")
        cycle = current["impact"]["remediation"]["cycles"][0]
        self.assertEqual(cycle["events"][0]["category"], "retention")
        self.assertEqual(cycle["events"][2]["category"], "incomplete")
        combined = self.export(old, include_scale=True)
        self.assertIn("-review-scale-remediation-", combined["filename"])
        self.assertTrue(combined["markdown"].startswith(frozen))
        self.assertIn(self.open_case()["id"], combined["markdown"])
        addendum = combined["markdown"].split(SECTION)[1]
        self.assertIn(sha(frozen.encode()), addendum)
        self.assertIn("原归档报告（含受限预警附录） SHA-256", addendum)
        for text in (addendum, self.appendix(old, "jia"), self.appendix(old, "audit1")):
            self.assertIn("副本留存与清理", text)
            self.assertIn("材料不完整", text)
            self.assertIn("仅文本附件", text)
            self.assertIn("仅说明", text)
            self.assertNotIn("未标注类别", text)
            self.assert_redacted(text)
        with self.assertRaises(Denied):
            self.export(old, "jia", include_scale=True)
        self.assertNotIn("材料不完整", self.single(self.open_case())["markdown"])

    def test_later_maintain_does_not_erase_earlier_round_or_duplicate_multi_metric_history(self):
        self.start(routing(limits={"vehicles": 2, "domestic_people": 2}))

        def resolve_all():
            for metric in ("vehicles", "domestic_people"):
                self.resolve(self.open_case(metric=metric))

        target = self.compliance(self.send())
        resolve_all()
        old = self.archive(self.approve(target, "audit1"))
        self.increase()
        self.issue(old)
        self.submit(old)
        resolve_all()
        self.increase(4)
        self.issue(old)
        self.accept(old)
        resolve_all()
        self.increase(5)
        self.follow(old, requirement="另行核查授权使用期限")
        self.submit(old, file=FILE)
        self.reject(old)
        resolve_all()
        self.increase(6)
        self.conclude(self.view(old))
        self.assertEqual(self.view(old)["impact"]["state"], "done")
        text = self.appendix(old)
        self.assertEqual(text.count("下达要求"), 2)
        self.assertEqual(text.count("验收通过"), 1)
        self.assertIn("第 1 轮整改 · 已验收", text)
        self.assertIn("第 2 轮整改 · 已退回待整改", text)
        self.assertIn("其中已验收 1 轮，累计提交 2 次，退回 1 次", text)
        self.assertEqual(text.count("退回补正"), 1)
        self.assert_redacted(text, "另行核查授权使用期限")
        self.assertEqual(len(self.todo(old, "jia")), 1)

    def test_racing_approval_and_download_cannot_mix_snapshots_or_change_the_original(self):
        old = self.initiate()
        base = self.internal(old)
        self.submit(old, comment=MATERIAL, file=FILE)
        pending = self.view(old, "jia")
        barrier = Barrier(2, timeout=10)

        def download():
            barrier.wait()
            try:
                return self.act(pending, "jia", "report", **option(pending))["markdown"]
            except Conflict as error:
                self.assertIn("整改记录已更新", str(error))
                return None

        def approve():
            barrier.wait()
            self.accept(old)

        with ThreadPoolExecutor(max_workers=2) as pool:
            request = pool.submit(download)
            pool.submit(approve).result(timeout=15)
            first = request.result(timeout=15)

        receipts = self.view(old, "jia").get("remediation_reports", [])
        self.assertEqual(len(receipts), int(first is not None))
        if first is not None:
            self.assertTrue(first.startswith(base))
            self.assertIn("待验收", first)
            self.assertNotIn("验收通过", first)
            self.assertEqual(receipts[0]["state"], "submitted")
            self.assertEqual(receipts[0]["sha256"], sha(first.encode()))
        with self.assertRaises(Conflict):
            self.act(pending, "jia", "report", **option(pending))
        final = self.export(old, "jia")["markdown"]
        self.assertTrue(final.startswith(base))
        self.assertIn("验收通过", final)
        self.assertEqual(len(self.view(old, "jia")["remediation_reports"]), len(receipts) + 1)
        self.assertEqual(self.internal(old), base)
        self.assert_redacted((first, final))

    def test_recorded_export_digest_is_private_and_only_written_after_success(self):
        old = self.initiate()
        export = self.export(old, "jia")
        digest = sha(export["markdown"].encode())
        receipts = self.view(old, "jia")["remediation_reports"]
        self.assertEqual(len(receipts), 1)
        self.assertEqual(receipts[0]["sha256"], digest)
        self.assertEqual(receipts[0]["state"], "requested")
        self.assertEqual(receipts[0]["cycle"], 1)
        for who in ("audit1", "biz1"):
            self.assertNotIn(digest, str(self.view(old, who)))
        for who in ("jia", "audit1", "biz1"):
            self.assertNotIn(digest, str(self.board.tasks(who)))
            self.assertNotIn("remediation_export", str(self.view(old, who)["events"]))
        self.submit(old)
        self.accept(old)
        personal = self.export(old, "audit1", include_scale=True)
        self.start(self.cfg)
        self.assertEqual(self.view(old, "jia")["remediation_reports"], receipts)
        reviewer = self.view(old)["remediation_reports"]
        self.assertEqual(reviewer[0]["state"], "accepted")
        self.assertEqual(reviewer[0]["sha256"], sha(personal["markdown"].encode()))
        self.assertTrue(reviewer[0]["restricted"])
        self.assertNotIn("remediation_reports", self.view(old, "biz1"))
        self.assertNotIn(reviewer[0]["sha256"], str(self.view(old, "jia")))
        self.assertNotIn(digest, self.internal(old))
        self.assertNotIn(digest, self.single(self.open_case())["markdown"])


class PermissionTests(ReportCase):
    def test_task_assignee_can_follow_up_without_scope_access_and_never_exports_case_data(self):
        old = self.initiate("audit2")
        self.submit(old, file=FILE)
        request = self.view(old, "audit2")
        self.assertNotIn("items", request["impact"])
        self.assertNotIn("items", request["scale_review"])
        for who in ("jia", "audit2"):
            self.assert_redacted(self.export(old, who), "audit2", "内部管理线")
            with self.assertRaises(Denied):
                self.export(old, who, include_scale=True)
        for who in ("audit1", "audit3", "yi", "ding", "biz2"):
            with self.subTest(who=who), self.assertRaises(Hidden):
                self.act(request, who, "report", **option(request))
        with self.assertRaises(Denied):
            self.act(request, "biz1", "report", **option(request))
        self.assertNotIn("整改跟进", self.single(self.open_case())["markdown"])
        self.assertNotIn("impact", self.view(old, "biz1"))
        self.assertNotIn("remediation_reports", self.view(old, "biz1"))

    def test_changed_grant_or_department_and_later_recovery_hide_private_history_and_receipts(self):
        from copy import deepcopy

        old = self.initiate()
        self.submit(old, file=FILE)
        approved = self.view(old)
        export = self.export(old, "jia")
        digest = sha(export["markdown"].encode())
        self.start(
            routing(limits={"domestic_people": 2}, alert_reviewer="audit2", evidence_contact="yi")
        )
        for user in ("audit1", "jia", "biz1"):
            d = self.view(old, user)
            self.assertNotIn("impact", d)
            self.assertNotIn("remediation_reports", d)
            self.assertNotIn(digest, str(d))
            with self.assertRaises(Denied):
                self.act(approved, user, "report", **option(approved))
        moved = deepcopy(self.cfg)
        deps = moved["enterprise"]["departments"]
        deps["svc"]["applicants"].remove("jia")
        deps["lab"]["applicants"].append("jia")
        self.start(moved)
        for user in ("jia", "audit1", "biz1", "yi", "audit2"):
            with self.assertRaises(Hidden):
                self.act(approved, user, "report", **option(approved))
        self.start(self.cfg)
        self.assertEqual(self.view(old, "jia")["remediation_reports"][0]["sha256"], digest)
        self.assertIn("待验收", self.appendix(old))

    def test_stale_token_and_other_task_or_failed_export_do_not_create_a_receipt(self):
        one, two = self.verified_pair()
        self.resolve(self.open_case())
        for task in (one, two):
            self.approve(task, "audit1")
            self.archive(task)
        self.increase(4)
        self.follow(one)
        self.follow(two)
        first = self.view(one)
        second = self.view(two)
        self.submit(one, file=FILE)
        before = self.view(one)
        self.assertEqual(first["seq"], before["seq"])
        self.assertEqual(first["revision"], before["revision"])
        for stale in (first, second):
            with self.assertRaisesRegex(Conflict, "整改记录已更新"):
                self.act(before, "audit1", "report", **option(stale))
        with (
            self.assertRaisesRegex(Conflict, "过大"),
            patch(
                "vdc.workbench.scale_report.MAX_BYTES",
                len(self.internal(before, "audit1").encode()) + 60,
            ),
        ):
            self.export(one)
        self.assertNotIn("remediation_reports", self.view(one))
        self.assertNotIn("remediation_reports", self.view(two))
        self.assertEqual(self.view(one)["impact"], before["impact"])
        self.assertEqual(self.view(two)["impact"], second["impact"])

    def test_repeated_reads_of_the_same_verified_journal_do_not_rescan_attachment_text(self):
        from vdc.workbench import scale_review

        old = self.initiate()
        self.submit(old, file=FILE)
        original = self.view(old)["impact"]
        db = self.board.reviews.db
        body = db.execute("SELECT body FROM scale_impacts").fetchone()[0]
        with patch(
            "vdc.workbench.scale_review.checked_text", wraps=scale_review.checked_text
        ) as scan:
            for who in ("jia", "audit1", "jia"):
                self.assertIn("仅文本附件", self.appendix(old, who))
            # The exact body has already passed its text scan. Access checks,
            # content digest and assignee checks still run on every read.
            self.assertFalse(any(call.kwargs.get("multiline") for call in scan.call_args_list))
            with self.assertRaises(Denied):
                self.act(
                    old,
                    "biz1",
                    "report",
                    include_remediation=True,
                    remediation_token=original["token"],
                )
            changed = parse_json(body)
            changed["events"][-1]["file"] = scale_review.checked_material(
                {"text": "已更新说明", "type": "md"}
            )
            encoded = as_json(changed)
            scan.reset_mock()
            with db:
                db.execute("UPDATE scale_impacts SET body=?", (encoded,))
            self.assertEqual(self.view(old)["impact"], {"unavailable": True})
            with db:
                db.execute("UPDATE scale_impacts SET token=?", (sha(encoded),))
            self.assertIn("已更新说明", str(self.view(old, "jia")["impact"]))
            self.assertTrue(any(call.kwargs.get("multiline") for call in scan.call_args_list))
            with self.assertRaises(Conflict):
                self.act(
                    old,
                    "jia",
                    "report",
                    include_remediation=True,
                    remediation_token=original["token"],
                )

    def test_unarchived_no_followup_or_corrupt_ledger_cannot_authorize_an_appendix(self):
        approved = self.initiate(archive=False)
        with self.assertRaises(Denied):
            self.export(approved)
        self.submit(approved, file=FILE)
        old = self.archive(approved)
        base = self.internal(old)
        pending = self.view(old)
        db = self.board.reviews.db
        saved = db.execute("SELECT body FROM scale_impacts").fetchone()[0]
        for idx, field in (
            (-1, {"at": "[伪造链接](file:///secret)"}),
            (-1, {"at": "2026-10-01T10:20:33"}),
            (-1, {"category": "retention"}),
            (-2, {"category": "|原文|"}),
            (-2, {"at": "9999-12-31T23:59:00+00:00"}),
            (-2, {"requirement": False}),
            (-2, {"requirement": "<非法标记>"}),
            (-1, {"comment": 42}),
            (-1, {"file": None, "comment": MATERIAL}),
            (
                -1,
                {
                    "file": dict(
                        FILE,
                        text="已完成\n<不应进入页面>",
                        bytes=len("已完成\n<不应进入页面>".encode()),
                        sha256=sha("已完成\n<不应进入页面>".encode()),
                    )
                },
            ),
            (-1, {"file": FILE | {"bytes": 1, "sha256": "0" * 64}}),
        ):
            tampered = parse_json(saved)
            tampered["events"][idx].update(field)
            blob = as_json(tampered)
            with db:
                db.execute(
                    "UPDATE scale_impacts SET body=?,token=?,updated=?",
                    (blob, sha(blob), tampered["events"][-1]["at"]),
                )
            with self.subTest(idx=idx, field=list(field)):
                self.assertEqual(self.view(old)["impact"], {"unavailable": True})
                with self.assertRaises(Conflict):
                    self.act(
                        pending,
                        "audit1",
                        "report",
                        **(option(pending) | {"remediation_token": sha(blob)}),
                    )
                self.assertEqual(self.internal(old), base)
                self.assertNotIn("remediation_reports", self.view(old))
        with db:
            db.execute(
                "UPDATE scale_impacts SET body=?,token=?,updated=?",
                (saved, sha(saved), parse_json(saved)["events"][-1]["at"]),
            )
        self.assertIn("待验收", self.appendix(old))

    def test_no_new_implicit_permissions_or_fields_for_ordinary_reports(self):
        old = self.first()
        for who in ("jia", "biz1", "audit1"):
            with self.assertRaises(Denied):
                self.act(old, who, "report", include_remediation=True, remediation_token="1" * 64)
            self.assertNotIn(SECTION, self.internal(old, who))
        self.increase()
        self.conclude(self.view(old))
        record = self.view(old)
        with self.assertRaises(Denied):
            self.act(record, "audit1", "report", **option(record))
        self.assertNotIn("remediation_reports", self.view(old))

    def test_untyped_reason_is_never_accepted_as_a_category(self):
        old = self.first()
        self.increase()
        pending = self.view(old)
        for category in ("", "incomplete", [], None, False, REQUIREMENT):
            with self.assertRaises(ValueError):
                self.conclude(
                    pending, decision="followup", category=category, requirement=REQUIREMENT
                )
        with self.assertRaises(ValueError):
            self.conclude(pending, decision="maintain", category="retention")
        self.issue(old)
        invite = self.view(old, "jia")
        with self.assertRaises(ValueError):
            self.handle(invite, "jia", "submit", comment=MATERIAL, category="scope")
        self.submit(old)
        submitted = self.view(old)
        for category in ("retention", {}, 12, REASON):
            with self.assertRaises(ValueError):
                self.handle(submitted, "audit1", "return", reason=REASON, category=category)
        self.assertEqual(self.view(old)["impact"], submitted["impact"])

    def test_private_legacy_draft_can_only_be_reported_by_the_reviewer(self):
        old = self.initiate()
        db = self.board.reviews.db
        body = parse_json(db.execute("SELECT body FROM scale_impacts").fetchone()[0])
        entry = body["events"][-1]
        del entry["actor"], entry["requirement"]
        legacy = as_json(body)
        with db:
            db.execute(
                "UPDATE scale_impacts SET body=?,token=?,remedy='draft'", (legacy, sha(legacy))
            )
        current = self.view(old)
        self.assertIn("待明确整改要求", self.appendix(old))
        self.assertNotIn("impact", self.view(old, "jia"))
        with self.assertRaises(Denied):
            self.act(current, "jia", "report", **option(current))
        self.handle(current, "audit1", "issue", requirement=REQUIREMENT, category="authority")
        public = self.appendix(old, "jia")
        self.assertIn("授权与有效期", public)
        self.assert_redacted(public)


class ReportHttpTests(ImpactHttpCase):
    def test_endpoint_rejects_unassigned_or_manipulated_payloads_and_stale_progress(self):
        original = self.conclude(
            self.viewed, decision="followup", requirement=REQUIREMENT, comment=INTERNAL
        )
        payload = option(original) | {key: original[key] for key in ("seq", "revision")}

        def post(who, status, fields=payload, suffix=""):
            response = self.call(who, self.base + "/report" + suffix, data=fields)
            self.assertEqual(response.status_code, status)
            self.assertIn("no-store", response.headers["Cache-Control"])
            output = response.get_json()
            for word in (INTERNAL, REQUIREMENT, FILE["text"], payload["remediation_token"]):
                self.assertNotIn(word, str(output))
            return output

        for who, code in ((None, 401), ("yi", 404), ("ding", 404), ("audit2", 404), ("biz1", 403)):
            post(who, code)
        for more in (
            {"actor": "audit1"},
            {"scope": "joint"},
            {"include_scale": False},
            {"remediation": {"state": "accepted"}},
            {"include_remediation": "true"},
            {"include_remediation": False},
            {"include_remediation": 1},
            {"remediation_token": True},
            {"include_scale": 1},
            {"category": "retention"},
            {"file": FILE},
            {"events": []},
            {"reason": REASON},
        ):
            post("jia", 403, payload | more)
        post("jia", 400, suffix="?scope=joint")
        for missing in ("include_remediation", "remediation_token"):
            post("jia", 403, {k: v for k, v in payload.items() if k != missing})
        post("jia", 403, payload | {"include_scale": True})
        post("jia", 409, payload | {"seq": original["seq"] + 1})
        post("jia", 409, payload | {"revision": "0" * 64})
        self.assertEqual(
            len([e for e in self.view(self.task)["events"] if e["event"] == "report"]), 0
        )
        issued = post("jia", 200)
        self.assertIn(SECTION, issued["markdown"])
        self.handle(self.view(self.task, "jia"), "jia", "submit", file=FILE)
        post("audit1", 409)
        accepted = post(
            "audit1", 200, payload | option(self.view(self.task)) | {"include_scale": True}
        )
        self.assertIn("待验收", accepted["markdown"])
        self.assertIn("受限预警附录", accepted["markdown"])
        digest = sha(issued["markdown"].encode())
        for who in ("biz1", "audit1", "jia"):
            d = self.call(who, self.base, "GET").get_json()
            self.assertEqual(digest in str(d), who == "jia")
