"""Separate public remediation from private historical assessment and immutable archives."""

from concurrent.futures import ThreadPoolExecutor

from vdc.files import as_json, parse_json, sha
from vdc.workbench.access import Denied, Hidden
from vdc.workbench.records import Conflict

from .test_scale_reviews import routing
from .test_task_impact import ImpactCase, ImpactHttpCase

REQUIREMENT = "核对授权有效期并补充过期副本清理记录"
INTERNAL = "历史复核内部意见仅限原复核人"
PRIVATE = "内部验收依据不对外公开"
MATERIAL = "已核实并清理到期副本"
REASON = "请说明清理后的回查结果"
FILE = {"type": "md", "text": "已核查副本范围\n未保留额外副本"}


class RemedyCase(ImpactCase):
    def initiate(self, reviewer="audit1", *, archive=True):
        old = self.first(reviewer, archive=archive)
        self.increase()
        self.follow(old, reviewer)
        return old

    def follow(self, task, reviewer="audit1", requirement=REQUIREMENT):
        return self.conclude(
            self.view(task, reviewer),
            reviewer,
            decision="followup",
            comment=INTERNAL,
            requirement=requirement,
        )

    def submit(self, task, **args):
        actor = task["actor"]
        return self.handle(
            self.view(task, actor), actor, "submit", **(args or {"comment": MATERIAL})
        )

    def accept(self, task, reviewer="audit1"):
        return self.handle(
            self.view(task, reviewer), reviewer, "accept", checked=True, comment=PRIVATE
        )

    def reject(self, task, reviewer="audit1"):
        return self.handle(self.view(task, reviewer), reviewer, "return", reason=REASON)

    def remedy(self, task, user="audit1"):
        return self.view(task, user)["impact"]["remediation"]

    def check_step(self, task, user, step):
        rows = self.todo(task, user)
        self.assertEqual(len(rows), 1)
        self.assertIn(step, rows[0]["step"])
        self.assertNotIn("impact", rows[0])
        self.assertNotIn("remediation", rows[0])
        for word in (REQUIREMENT, MATERIAL, PRIVATE, INTERNAL, REASON):
            self.assertNotIn(word, str(rows))


class LifecycleTests(RemedyCase):
    def test_resolution_invites_only_applicant_and_persists_resubmission_and_acceptance(self):
        old = self.first()
        signed = self.internal(old, "audit1", include_scale=True)
        public = self.internal(old, "jia")
        self.increase()
        original = self.board.cards[old["id"]].path.read_bytes()
        case = self.open_case()
        private = self.follow(old)
        self.assertEqual(private["impact"]["state"], "done")
        self.assertEqual(private["impact"]["remediation"]["state"], "requested")
        self.assertFalse(self.todo(old, "audit1"))
        self.check_step(old, "jia", "提交整改材料")
        applicant = self.view(old, "jia")
        self.assertNotIn("events", applicant["impact"])
        self.assertNotIn("state", applicant["impact"])
        self.assertEqual(applicant["impact"]["remediation"]["allowed"], ["submit"])
        self.assertIn(REQUIREMENT, str(applicant["impact"]))
        for word in (case["id"], "wrn-", "domestic_people", "previous", "内部管理线", INTERNAL):
            self.assertNotIn(word, str(applicant["impact"]))
        sent = self.submit(old, comment=MATERIAL, file=FILE)
        self.assertEqual(sent["impact"]["remediation"]["state"], "submitted")
        self.assertFalse(self.todo(old, "jia"))
        self.check_step(old, "audit1", "整改验收")
        self.assertEqual(self.remedy(old)["allowed"], ["accept", "return"])
        self.assertEqual(
            self.remedy(old)["cycles"][0]["events"][-1]["file"]["sha256"],
            sha(FILE["text"].encode()),
        )
        self.reject(old)
        self.check_step(old, "jia", "重新提交整改材料")
        self.assertIn(REASON, str(self.remedy(old, "jia")))
        self.assertFalse(self.todo(old, "audit1"))
        self.start(self.cfg)
        self.submit(old, comment="已完成回查")
        self.accept(old)
        self.start(self.cfg)
        result = self.remedy(old)
        self.assertEqual(result["allowed"], [])
        self.assertEqual(result["state"], "accepted")
        self.assertEqual(len(result["cycles"]), 1)
        rounds = result["cycles"][0]["events"]
        self.assertEqual(
            [e["kind"] for e in rounds], ["issue", "submit", "return", "submit", "accept"]
        )
        self.assertTrue(all(e["at"] for e in rounds))
        self.assertIn(PRIVATE, str(rounds))
        self.assertNotIn(PRIVATE, str(self.remedy(old, "jia")))
        self.assertNotIn(INTERNAL, str(self.remedy(old, "jia")))
        for user in ("jia", "audit1"):
            self.assertFalse(self.todo(old, user))
        self.assertNotIn("impact", self.view(old, "biz1"))
        self.assertEqual(self.open_case(), case)
        self.assertEqual(self.board.cards[old["id"]].path.read_bytes(), original)
        self.assertEqual(self.internal(old, "audit1", include_scale=True), signed)
        self.assertEqual(self.internal(old, "jia"), public)

    def test_followup_requires_separate_safe_instructions_and_maintain_creates_no_remedy(self):
        old = self.first()
        self.increase()
        pending = self.view(old)
        for extra in (
            {},
            {"requirement": ""},
            {"requirement": "电话 13800138000"},
            {"requirement": "参考 wrn-1234567890abcdef"},
            {"requirement": "<b>公开</b>"},
            {"requirement": ["未授权"]},
            {"requirement": "甲" * 601},
        ):
            with self.subTest(keys=list(extra)), self.assertRaises(ValueError):
                self.conclude(pending, decision="followup", **extra)
        with self.assertRaises(ValueError):
            self.conclude(pending, requirement=REQUIREMENT)
        self.conclude(pending)
        self.assertFalse(self.todo(old, "jia"))
        self.assertNotIn("remediation", self.view(old)["impact"])
        self.assertNotIn("impact", self.view(old, "jia"))

    def test_wrong_phase_or_wrong_owner_cannot_close_send_or_replay(self):
        old = self.initiate("audit2")
        reviewer = self.view(old, "audit2")
        invite = self.view(old, "jia")
        self.assertNotIn("items", reviewer["impact"])
        self.assertNotIn("wrn-", str(reviewer["impact"]))
        with self.assertRaises(Denied):
            self.handle(reviewer, "audit2", "accept", checked=True, comment=PRIVATE)
        with self.assertRaises(Denied):
            self.handle(reviewer, "audit2", "submit", comment=MATERIAL)
        for who in ("audit1", "audit3", "yi", "ding", "biz2"):
            with self.assertRaises(Hidden):
                self.handle(invite, who, "submit", comment=MATERIAL)
        with self.assertRaises(Denied):
            self.handle(invite, "biz1", "submit", comment=MATERIAL)
        self.submit(old, file=FILE)
        with self.assertRaises(Conflict):
            self.handle(invite, "jia", "submit", comment=MATERIAL)
        with self.assertRaises(Denied):
            self.handle(self.view(old, "jia"), "jia", "accept", checked=True, comment=PRIVATE)
        self.check_step(old, "audit2", "整改验收")
        self.assertFalse(self.todo(old, "audit1"))
        self.accept(old, "audit2")
        self.assertEqual(self.preview(self.open_case())["impacts"], [])
        self.assertNotIn(REQUIREMENT, self.single(self.open_case())["markdown"])
        self.assertNotIn("整改验收", self.single(self.open_case())["markdown"])


class ReportAndRoundTests(RemedyCase):
    def test_redacted_report_follows_every_stage_even_after_alert_disposition(self):
        old = self.initiate()
        case = self.resolve(self.open_case())

        def check(state, label, sent, returned):
            view = self.preview(case)
            summary = view["remediation_counts"]
            self.assertEqual((summary["total"], summary[state]), (1, 1))
            self.assertEqual(summary["pending_versions"], 0 if state == "accepted" else 1)
            row = view["impacts"][0]
            self.assertEqual((row["state"], row["outcome"]), ("done", "另行整改"))
            record = row["remediation"]
            self.assertEqual((record["state"], record["status"]), (state, label))
            self.assertEqual((record["submissions"], record["returns"]), (sent, returned))
            self.assertEqual(self.view(old)["impact"]["items"][0]["remediation"], record)
            outputs = [self.single(case), self.bulk(state="SCALE_CLOSED")]
            for report in outputs:
                md = report["markdown"]
                for value in (
                    "历史任务影响",
                    "整改跟进",
                    label,
                    row["ref"],
                    "另行整改",
                    f"提交 {sent} 次",
                    f"退回 {returned} 次",
                ):
                    self.assertIn(value, md)
                self.assertEqual(report["receipt"]["sha256"], sha(md.encode()))
                self.assert_private(md, old)
                for item in (md, str(view)):
                    for text in (
                        REQUIREMENT,
                        MATERIAL,
                        REASON,
                        PRIVATE,
                        INTERNAL,
                        FILE["text"],
                        sha(FILE["text"].encode()),
                    ):
                        self.assertNotIn(text, item)
            return outputs[0]

        early = check("requested", "待整改", 0, 0)
        self.submit(old, file=FILE, comment=MATERIAL)
        check("submitted", "待验收", 1, 0)
        self.reject(old)
        check("returned", "已退回待整改", 1, 1)
        self.submit(old)
        check("submitted", "待验收", 2, 1)
        self.accept(old)
        end = check("accepted", "已验收", 2, 1)
        self.assertEqual(early["receipt"]["sha256"], sha(early["markdown"].encode()))
        self.assertNotEqual(early["receipt"]["sha256"], end["receipt"]["sha256"])
        self.assertNotIn("验收通过", early["markdown"])
        self.assertIn("验收通过", end["markdown"])
        self.assertEqual(
            [e["kind"] for e in self.preview(case)["impacts"][0]["remediation"]["timeline"]],
            ["issue", "submit", "return", "submit", "accept"],
        )

    def test_same_version_open_case_is_consolidated_multiple_indicators_and_additional_requirements(
        self,
    ):
        cfg = routing(limits={"vehicles": 2, "domestic_people": 2})
        self.start(cfg)
        metrics = ("vehicles", "domestic_people")
        task = self.compliance(self.send())

        def resolve_all():
            for metric in metrics:
                self.resolve(self.open_case(metric=metric))

        resolve_all()
        self.approve(task, "audit1")
        old = self.archive(task)
        self.increase()
        self.follow(old)
        self.check_step(old, "jia", "提交整改材料")
        self.assertEqual(len(self.view(old)["impact"]["items"]), 2)
        self.assertEqual(len(self.remedy(old)["cycles"]), 1)
        self.submit(old)
        waiting = self.view(old)
        resolve_all()
        self.increase(4)
        self.check_step(old, "audit1", "整改验收")
        self.check_step(old, "audit1", "历史任务复核")
        with self.assertRaises(Conflict):
            self.handle(waiting, "audit1", "accept", comment=PRIVATE, checked=True)
        self.follow(old)
        self.assertEqual(self.remedy(old)["state"], "submitted")
        self.assertEqual(len(self.remedy(old)["cycles"][0]["events"]), 2)
        self.assertFalse(self.todo(old, "jia"))
        resolve_all()
        self.increase(5)
        self.follow(old, requirement="请补充授权期限的复查结果")
        self.check_step(old, "jia", "提交整改材料")
        self.assertFalse(self.todo(old, "audit1"))
        history = self.remedy(old, "jia")["cycles"]
        self.assertEqual(len(history), 1)
        self.assertEqual([e["kind"] for e in history[0]["events"]], ["issue", "submit", "issue"])
        self.assertIn(MATERIAL, str(history))
        self.start(cfg)
        self.submit(old)
        self.accept(old)
        resolve_all()
        self.increase(6)
        self.follow(old)
        self.assertEqual(
            [r["state"] for r in self.remedy(old)["cycles"]], ["accepted", "requested"]
        )
        for metric in metrics:
            preview = self.preview(self.open_case(metric=metric))
            self.assertEqual(
                [r["remediation"]["state"] for r in preview["impacts"]],
                ["accepted"] * 3 + ["requested"],
            )
            self.assertEqual(preview["remediation_counts"]["total"], 1)
            self.assertEqual(preview["remediation_counts"]["requested"], 1)
        self.check_step(old, "jia", "提交整改材料")

    def test_independent_new_review_does_not_hide_older_unaccepted_remediation(self):
        old = self.initiate()
        self.resolve(self.open_case())
        self.increase(4)
        self.conclude(self.view(old))
        view = self.preview(self.open_case())
        self.assertEqual([r["outcome"] for r in view["impacts"]], ["另行整改", "维持原审批"])
        self.assertIn("remediation", view["impacts"][0])
        self.assertNotIn("remediation", view["impacts"][1])
        self.assertEqual(view["remediation_counts"]["pending_versions"], 1)
        self.check_step(old, "jia", "提交整改材料")
        self.submit(old)
        self.accept(old)
        self.assertEqual(
            self.preview(self.open_case())["remediation_counts"]["pending_versions"], 0
        )


class GuardTests(RemedyCase):
    def test_pending_archived_submission_remains_trackable_without_an_extra_todo(self):
        old = self.initiate()
        self.submit(old, file=FILE)
        for who in ("jia", "audit1"):
            current = self.view(old, who)
            rows = [row for row in self.board.tasks(who) if row["id"] == old["id"]]
            self.assertEqual(len(rows), 1)
            for row in (rows[0], current):
                self.assertEqual(row["handler_role"], "compliance")
                self.assertEqual(row["handler"], "audit1")
                self.assertEqual(row["step"], "整改验收")
                self.assertEqual(row["mine"], who == "audit1")
            self.assertNotIn(FILE["text"], str(rows))
        self.assertIsNone(self.view(old, "biz1")["handler"])
        self.reject(old)
        self.assertEqual(self.view(old, "audit1")["handler"], "jia")
        self.assertFalse(self.todo(old, "audit1"))
        self.submit(old)
        self.accept(old)
        for who in ("jia", "audit1", "biz1"):
            self.assertIsNone(self.view(old, who)["handler"])

    def test_an_incorrect_terminal_index_never_allows_removing_unaccepted_evidence(self):
        old = self.initiate()
        self.submit(old, file=FILE)
        pending = self.view(old, "jia")
        db = self.board.reviews.db
        for status in ("", "accepted"):
            with db:
                db.execute("UPDATE scale_impacts SET remedy=?", (status,))
            current = self.view(old, "jia")
            self.assertNotIn("purge", current["allowed"])
            with self.assertRaises(Conflict):
                self.act(pending, "jia", "purge", confirm=old["id"])
        with db:
            db.execute("UPDATE scale_impacts SET remedy='submitted'")
        self.accept(old)
        self.assertIn("purge", self.view(old, "jia")["allowed"])

    def test_attachment_limit_preserves_history_and_permits_a_text_only_response(self):
        old = self.initiate()
        for i in range(16):
            self.submit(old, file=FILE | {"text": f"回查批次 {i}"})
            self.reject(old)
        self.start(self.cfg)
        with self.assertRaisesRegex(ValueError, "16 份"):
            self.submit(old, file=FILE)
        self.check_step(old, "jia", "重新提交整改材料")
        self.submit(old, comment="本轮仅提交说明")
        self.accept(old)
        events = self.remedy(old)["cycles"][0]["events"]
        self.assertEqual(
            [e["file"]["text"] for e in events if "file" in e], [f"回查批次 {n}" for n in range(16)]
        )
        report = self.single(self.open_case())["markdown"]
        self.assertIn("提交 17 次，退回 16 次", report)
        self.assertNotIn("回查批次", report)

    def test_invalid_material_unsafe_text_and_wrong_fields_have_no_side_effects(self):
        task = self.initiate()
        invite = self.view(task, "jia")
        for fields in (
            {},
            {"file": None},
            {"file": {}},
            {"comment": " "},
            {"file": {"type": "csv", "text": " "}},
            {"file": {"type": "png", "text": "材料"}},
            {"file": FILE | {"filename": "明文.txt"}},
            {"file": {"type": "txt", "text": "甲" * 11000}},
            {"file": {"type": "md", "text": "<script>"}},
            {"comment": "引用 vdc-abcdef012345"},
            {"comment": "13800138000"},
            {"file": {"type": "csv", "text": "车主,电话\n用户,13800138000"}},
            {"comment": MATERIAL, "actor": "jia"},
            {"comment": MATERIAL, "user": "yi"},
            {"comment": MATERIAL, "scope": "other"},
            {"comment": MATERIAL, "decision": "verified"},
        ):
            with self.subTest(keys=list(fields)), self.assertRaises(ValueError):
                # Direct action also covers a forged user field.
                self.act(
                    invite, "jia", "impact", op="submit", token=invite["impact"]["token"], **fields
                )
        self.assertEqual(invite["impact"], self.view(task, "jia")["impact"])
        self.submit(task, file={"type": "txt", "text": "a" * 32768})
        pending = self.view(task)
        for op, fields in (
            ("return", {}),
            ("return", {"reason": "电话 13800138000"}),
            ("return", {"reason": "  "}),
            ("accept", {"comment": "确认", "checked": 1}),
            ("accept", {"comment": "确认", "checked": False}),
            ("accept", {"comment": " ", "checked": True}),
            ("accept", {"comment": PRIVATE, "checked": True, "actor": "audit2"}),
        ):
            with self.subTest(op=op), self.assertRaises(ValueError):
                self.handle(pending, "audit1", op, **fields)
        self.assertEqual(pending["impact"], self.view(task)["impact"])
        self.accept(task)

    def test_only_one_submission_and_one_decision_is_written_even_under_parallel_requests(self):
        old = self.initiate()

        def race(task, account, build):
            def act(n):
                op, fields = build(n)
                try:
                    self.handle(task, account, op, **fields)
                    return op
                except Conflict:
                    return None

            with ThreadPoolExecutor(max_workers=6) as pool:
                return [o for o in pool.map(act, range(10)) if o]

        self.assertEqual(
            race(self.view(old, "jia"), "jia", lambda n: ("submit", {"comment": MATERIAL})),
            ["submit"],
        )
        ops = race(
            self.view(old),
            "audit1",
            lambda n: (
                ("accept", {"checked": True, "comment": PRIVATE})
                if n % 2 == 0
                else ("return", {"reason": REASON})
            ),
        )
        self.assertEqual(len(ops), 1)
        self.start(self.cfg)
        cycle = self.remedy(old)["cycles"][0]
        self.assertEqual([e["kind"] for e in cycle["events"]], ["issue", "submit", ops[0]])
        self.assertEqual(len(self.todo(old, "jia")), int(ops[0] == "return"))
        self.assertFalse(self.todo(old, "audit1"))

    def test_approval_can_archive_during_work_but_cleanup_cannot_bypass_pending_acceptance(self):
        approved = self.initiate(archive=False)
        invite = self.view(approved, "jia")
        self.assertIn("archive", invite["allowed"])
        self.assertEqual(len(self.todo(approved, "jia")), 1)
        old = self.archive(approved)
        with self.assertRaises(Conflict):
            self.handle(invite, "jia", "submit", comment=MATERIAL)
        original = self.internal(old, "audit1", include_scale=True)
        for transition in (self.submit, self.reject, self.submit, self.accept):
            current = self.view(old, "jia")
            self.assertNotIn("purge", current["allowed"])
            with self.assertRaises(Conflict):
                self.act(current, "jia", "purge", confirm=old["id"])
            transition(old)
        self.assertEqual(self.internal(old, "audit1", include_scale=True), original)
        self.assertIn("purge", self.view(old, "jia")["allowed"])
        self.assertEqual(self.remedy(old)["state"], "accepted")
        self.assertEqual(self.view(old)["impact"]["items"][0]["stage"], "REVIEWED")

    def test_reassignment_and_department_move_hide_both_work_and_report_content(self):
        from copy import deepcopy

        old = self.initiate()
        self.submit(old, file=FILE)
        current = self.view(old)
        case = self.open_case()
        alias = self.preview(case)["impacts"][0]["ref"]
        self.start(
            routing(limits={"domestic_people": 2}, alert_reviewer="audit2", evidence_contact="yi")
        )
        self.assertNotIn("impact", self.view(old))
        self.assertNotIn("impact", self.view(old, "jia"))
        self.assertFalse(self.todo(old, "audit1"))
        with self.assertRaises(Denied):
            self.handle(current, "audit1", "return", reason=REASON)
        with self.assertRaises(Hidden):
            self.view(old, "audit2")
        moved = deepcopy(self.cfg)
        dep = moved["enterprise"]["departments"]
        dep["svc"]["applicants"].remove("jia")
        dep["lab"]["applicants"].append("jia")
        self.start(moved)
        for user in ("jia", "yi", "biz1", "biz2", "audit1", "audit2"):
            self.assertFalse(self.todo(old, user))
            with self.assertRaises(Hidden):
                self.view(old, user)
        text = self.single(self.fresh(case))["markdown"]
        for value in (alias, REQUIREMENT, FILE["text"], "整改跟进"):
            self.assertNotIn(value, text)
        self.start(self.cfg)
        self.assertEqual(self.remedy(old)["state"], "submitted")
        self.assertEqual(len(self.todo(old, "audit1")), 1)
        self.accept(old)

    def test_failing_write_does_not_split_review_and_assignment_or_leave_a_partial_submission(self):
        task = self.first()
        self.increase()
        db = self.board.reviews.db

        def fail_write(sql):
            db.execute(
                "CREATE TEMP TRIGGER fail_remedy AFTER UPDATE ON scale_impacts BEGIN SELECT RAISE(ABORT,'stop'); END"
            )
            try:
                import sqlite3

                with self.assertRaises(sqlite3.IntegrityError):
                    sql()
            finally:
                db.execute("DROP TRIGGER fail_remedy")

        fail_write(lambda: self.follow(task))
        self.assertEqual(self.view(task)["impact"]["state"], "review")
        self.assertNotIn("impact", self.view(task, "jia"))
        self.follow(task)
        fail_write(lambda: self.submit(task, file=FILE))
        self.assertEqual(self.remedy(task)["state"], "requested")
        self.assertNotIn(FILE["text"], str(self.view(task)))
        self.check_step(task, "jia", "提交整改材料")

    def test_existing_legacy_decision_is_never_disclosed_and_is_routed_for_instructions_once(self):
        old = self.initiate()
        archive = self.internal(old, "audit1", include_scale=True)
        db = self.board.reviews.db
        original = parse_json(db.execute("SELECT body FROM scale_impacts").fetchone()[0])
        entry = original["events"][-1]
        del entry["requirement"], entry["actor"]
        legacy = as_json(original)
        with db:
            db.execute("UPDATE scale_impacts SET body=?,token=?", (legacy, sha(legacy)))
            db.execute(
                "CREATE TABLE prior(binding TEXT,source_tag TEXT,version_tag TEXT,state TEXT,updated TEXT,body BLOB,token TEXT,PRIMARY KEY(binding,version_tag))"
            )
            db.execute(
                "INSERT INTO prior SELECT binding,source_tag,version_tag,state,updated,body,token FROM scale_impacts"
            )
            db.execute("DROP TABLE scale_impacts")
            db.execute("ALTER TABLE prior RENAME TO scale_impacts")
        for _ in range(2):
            self.start(self.cfg)
            self.check_step(old, "audit1", "明确整改要求")
            self.assertNotIn("impact", self.view(old, "jia"))
            current = self.view(old)
            self.assertEqual(current["impact"]["remediation"]["allowed"], ["issue"])
            self.assertEqual(
                self.board.reviews.db.execute("SELECT body FROM scale_impacts").fetchone()[0],
                legacy,
            )
        self.handle(current, "audit1", "issue", requirement=REQUIREMENT)
        self.check_step(old, "jia", "提交整改材料")
        self.assertNotIn(INTERNAL, str(self.view(old, "jia")))
        self.submit(old)
        self.accept(old)
        self.start(self.cfg)
        self.assertEqual(self.remedy(old)["state"], "accepted")
        self.assertFalse(self.todo(old, "audit1"))
        self.assertEqual(self.internal(old, "audit1", include_scale=True), archive)

    def test_corrupted_attachment_or_routing_index_cannot_be_used_for_approval(self):
        old = self.initiate()
        archive = self.internal(old, "audit1", include_scale=True)
        self.submit(old, file=FILE)
        pending = self.view(old)
        db = self.board.reviews.db
        original = db.execute("SELECT body FROM scale_impacts").fetchone()[0]
        bad = parse_json(original)
        bad["events"][-1]["file"]["text"] = "内容已经发生变动"
        for blob, stage in ((original, "returned"), (as_json(bad), "submitted")):
            with db:
                db.execute(
                    "UPDATE scale_impacts SET body=?, token=?,remedy=?", (blob, sha(blob), stage)
                )
            for user in ("jia", "audit1"):
                self.assertEqual(self.view(old, user)["impact"], {"unavailable": True})
            with self.assertRaises(Conflict):
                self.handle(pending, "audit1", "accept", comment=PRIVATE, checked=True)
            with self.assertRaises(Conflict):
                self.single(self.open_case())
            self.assertEqual(self.internal(old, "audit1", include_scale=True), archive)

    def test_event_role_corruption_or_an_unrecognized_step_stops_processing(self):
        old = self.initiate()
        self.submit(old, file=FILE)
        db = self.board.reviews.db
        saved = db.execute("SELECT body FROM scale_impacts").fetchone()[0]
        for idx, fields in (
            (-1, {"actor": "yi"}),
            (-2, {"actor": "audit2"}),
            (-1, {"kind": "foreign"}),
            (
                -1,
                {
                    "file": FILE
                    | {
                        "type": "exe",
                        "bytes": len(FILE["text"].encode()),
                        "sha256": sha(FILE["text"].encode()),
                    }
                },
            ),
        ):
            with self.subTest(step=idx, fields=list(fields)):
                journal = parse_json(saved)
                journal["events"][idx].update(fields)
                altered = as_json(journal)
                with db:
                    db.execute("UPDATE scale_impacts SET body=?,token=?", (altered, sha(altered)))
                for who in ("jia", "audit1"):
                    self.assertEqual(self.view(old, who)["impact"], {"unavailable": True})
                with self.assertRaises(Conflict):
                    self.single(self.open_case())


class RemediationHttpTests(ImpactHttpCase):
    def test_live_role_projections_checked_submissions_and_actions_across_sessions(self):
        def post(user, data, status=200):
            result = self.call(user, data=data)
            self.assertEqual(result.status_code, status)
            payload = result.get_json()
            if status != 200:
                for word in (REQUIREMENT, INTERNAL, MATERIAL, PRIVATE, REASON):
                    self.assertNotIn(word, str(payload))
            return payload

        def polling(user):
            url = f"/api/tasks?current={self.task['id']}&after={self.viewed['seq']}"
            result = self.call(user, url, "GET").get_json()
            self.assertIsNone(result["current"])
            for word in (REQUIREMENT, INTERNAL, MATERIAL, PRIVATE, REASON):
                self.assertNotIn(word, str(result["tasks"]))
            return result.get("impact")

        common = {k: self.payload[k] for k in ("seq", "revision", "token")}
        resolution = common | {
            "op": "resolve",
            "decision": "followup",
            "comment": INTERNAL,
            "checked": True,
            "requirement": REQUIREMENT,
        }
        post("audit1", resolution)
        post("audit1", resolution, 409)
        notice = polling("jia")
        self.assertIn(REQUIREMENT, str(notice))
        self.assertNotIn(INTERNAL, str(notice))
        for other in ("yi", "ding", "audit2", "audit3", "biz1"):
            self.assertIsNone(polling(other))
        send = common | {"token": notice["token"], "op": "submit", "comment": MATERIAL}
        for who, status in (
            (None, 401),
            ("biz1", 403),
            ("audit1", 403),
            ("audit2", 404),
            ("yi", 404),
            ("ding", 404),
        ):
            post(who, send, status)
        for extra in (
            {"actor": "yi"},
            {"scope": "other"},
            {"user": "yi"},
            {"file": FILE | {"filename": "x.md"}},
            {"checked": True},
        ):
            post("jia", send | extra, 400)
        self.assertEqual(
            self.call("jia", self.base + "/impact?scope=other", data=send).status_code, 400
        )
        message = "核" * 10922 + "ok"
        post("jia", send | {"file": {"type": "txt", "text": message}})
        post("jia", send, 409)
        pending = polling("audit1")
        self.assertEqual(pending["remediation"]["cycles"][0]["events"][-1]["file"]["bytes"], 32768)
        reject = common | {"op": "return", "reason": REASON, "token": pending["token"]}
        post("jia", reject, 403)
        post("audit1", reject)
        invite = polling("jia")
        self.assertIn(REASON, str(invite))
        self.assertNotIn(INTERNAL, str(invite))
        post("jia", send | {"token": invite["token"]})
        post("audit1", reject, 409)
        close = common | {
            "token": polling("audit1")["token"],
            "op": "accept",
            "checked": True,
            "comment": PRIVATE,
        }
        post("audit1", close)
        post("audit1", close, 409)
        self.assertEqual(polling("jia")["remediation"]["state"], "accepted")
        self.assertNotIn(PRIVATE, str(polling("jia")))
        self.assertNotIn(REASON, str(self.call("biz1", self.base, "GET").get_json()))
        self.assertIn(PRIVATE, str(polling("audit1")))
