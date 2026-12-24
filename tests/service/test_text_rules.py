"""All contact data here is synthetic. Assertions cover the original character offsets."""

import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from vdc.cli import main
from vdc.files import as_json, csv_bytes, csv_rows, read_job
from vdc.service.demo import generate
from vdc.service.preflight import inspect_job
from vdc.service.redact import redact, residuals
from vdc.workflow import run


class TextRulesTests(unittest.TestCase):
    def test_known_vins_and_ids_keep_non_ascii_and_literal_offsets(self):
        key = "ZZZ90000000000001"
        text = "ß🔧" + key.lower() + "，" + key + "。工单号：A.7，A-7，1.2。"
        spans = []
        cleaned, counts = redact(
            text, {key: "vin", "A.7": "order_id", "1": "vehicle_id"}, evidence=spans
        )
        self.assertEqual(cleaned, "ß🔧[VIN]，[VIN]。工单号：[工单号]，A-7，1.2。")
        self.assertEqual(counts, {"vin": 2, "order_id": 1})
        self.assertEqual([(e["start"], e["end"]) for e in spans[:2]], [(2, 19), (20, 37)])

    def test_fixed_text_evaluation_keeps_holds_separate_from_correct_replacements(self):
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["benchmark", "--notes"]), 0)
        scores = json.loads(out.getvalue())
        self.assertIn("fixture_sha256", scores)
        for label in ("standard", "cn_extended"):
            group = scores[label]
            self.assertEqual(group["incorrect_output"], 0)
            self.assertEqual(group["unsafe_auto"], 0)
            self.assertEqual(
                group["exact"] + group["held"] + group["incorrect_output"], scores["redact_rows"]
            )
            self.assertEqual(group["unchanged"], scores["keep_rows"])
        self.assertGreater(scores["cn_extended"]["exact"], scores["standard"]["exact"])
        self.assertNotIn("1990000", out.getvalue())
        self.assertNotIn("@example", out.getvalue())

    def test_version_suffix_is_not_a_version_marker(self):
        self.assertEqual(redact("SUV 19900000001，联系确认", {})[0], "SUV [电话]，联系确认")
        self.assertEqual(redact("版本 v19900000001，重启", {})[0], "版本 v19900000001，重启")
        self.assertEqual(
            redact("车主电话：19900000001，车机重启", {})[0], "车主电话：[电话]，车机重启"
        )
        self.assertEqual(redact("座机 010-00000000 转 0123", {})[0], "座机 [电话]")
        self.assertEqual(redact("电话：199-0000-0001 ext. 012", {})[0], "电话：[电话]")

    def test_split_or_mixed_records_never_silently_pass(self):
        for note in (
            "回复 user-19900000001@example.invalid",
            "备用 test @ example.invalid",
            "号牌 京 A·00000",
            "车牌：京A-1234警",
            "编号 000000 20000101 000X",
            "车辆识别码：LTES T770 000000001",
        ):
            with self.subTest(note=note), self.assertRaises(ValueError):
                redact(note, {})

    def test_ambiguous_extensions_and_nonlocal_labels_are_not_partially_removed(self):
        for note in (
            "号码 19900000001-1234",
            "回访 19900000001 分机123456789",
            "车主电话：一九九零零零零零零零一",
            "车牌号码 ABC-12345",
            "牌照 京A00000领",
            "车牌：京AB12345-6",
            "境外 +44 19900000001",
            "联系 +1 (202) 555-0100",
            "证件号：123450001",
            "热线400-000-0000",
        ):
            with self.subTest(note=note), self.assertRaises(ValueError):
                redact(note, {}, profile="cn_extended")
        for phone in ("010-00000001#1234", "19900000001 ＃123"):
            self.assertEqual(redact("回访 " + phone, {})[0], "回访 [电话]")

    def test_extended_tokens_keep_punctuation_and_original_positions(self):
        pieces = (
            ("车主的车牌号：", "京A00000", "plate", "[号牌]"),
            ("车主邮箱：", "test@example.invalid", "email", "[邮箱]"),
            ("车主身份证号码：", "00000020000101000X", "id_card", "[证件号]"),
            ("车主的 VIN：", "ZZZ90000000000001", "vin", "[VIN]"),
            ("客户邮箱：", "test-19900000001@example.invalid", "email", "[邮箱]"),
            ("车牌：", "京 A·00000", "plate", "[号牌]"),
            ("牌号为", "粤Ｂ１２３４５６", "plate", "[号牌]"),
            ("号牌", "京A-1234警", "plate", "[号牌]"),
            ("号码 ", "000000 20000101 000X", "id_card", "[证件号]"),
            ("车辆识别码：", "LTES T770 000000001", "vin", "[VIN]"),
            ("热线：", "(010) 00000001", "phone", "[电话]"),
            ("回访 ", "199·0000·0001", "phone", "[电话]"),
        )
        for prefix, secret, kind, token in pieces:
            with self.subTest(kind=kind):
                prefix = "🔧" + prefix
                suffix = "，升级后仍重启。"
                evidence = []
                text = prefix + secret + suffix
                result = redact(text, {}, profile="cn_extended", evidence=evidence)
                self.assertEqual(result, (prefix + token + suffix, {kind: 1}))
                (first,) = evidence
                self.assertEqual(text[first["start"] : first["end"]], secret)
                self.assertFalse(residuals(result[0], {}))
                self.assertEqual(redact(result[0], {}, profile="cn_extended"), (result[0], {}))

    def test_extended_profile_keeps_ambiguous_cases_for_review(self):
        for text in (
            "备用 test @ example.invalid",
            "联系人李甲未确认",
            "电话：+81-0000",
            "车架号：LTES-123",
            "车牌号：京A12??",
            "邮件 a..b@example.invalid",
            "联系 \u202e19910000001",
            "邮箱 foo@bar",
            "车主邮箱：malformed",
            "车牌：京A123456789",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                redact(text, {}, profile="cn_extended")
        with self.assertRaises(ValueError):
            redact("描述", {}, profile="unknown")

    def test_rules_read_only_preview_and_end_to_end(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input"
            generate(source, 1)
            job = source / "job.json"
            order = source / "orders.csv"
            headers, rows = csv_rows(order.read_bytes(), "orders")
            rows = [dict(zip(headers, row, strict=True)) for row in rows]
            rows[0]["备注"] = "邮箱：foo@example.invalid，牌照：京A00000，版本 v2.1"
            order.write_bytes(csv_bytes(headers, rows))
            before = order.read_bytes()
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main(["inspect", str(job), "--notes"]), 3)
            status = json.loads(out.getvalue())
            self.assertEqual(status["notes"]["review_rows"], [1])
            self.assertEqual(
                status["notes"]["review_signals"], [{"row": 1, "classes": ["email", "plate"]}]
            )
            self.assertNotIn("foo@", str(status))
            self.assertFalse((root / "work").exists())
            original = json.loads(job.read_bytes())
            job.write_bytes(as_json(original | {"note_profile": "cn_extended"}))
            result = inspect_job(job, notes=True)
            self.assertEqual(result["state"], "READY")
            self.assertEqual(result["notes"]["rules"]["cn.plate"], 1)
            self.assertEqual(result["notes"]["rules"]["email"], 1)
            result = run(job, root / "work")
            folder = root / "work" / "demo-01" / result["digest"]
            self.assertIn(
                "邮箱：[邮箱]，牌照：[号牌]，版本 v2.1",
                (folder / "candidate/orders.csv").read_text(),
            )
            for f in folder.glob("*.json*"):
                self.assertNotIn("foo@", f.read_text())
                self.assertNotIn("京A00000", f.read_text())
            self.assertIn('"cn.plate"', (folder / "findings.jsonl").read_text())
            self.assertEqual(order.read_bytes(), before)
            job.write_bytes(as_json(original | {"note_profile": "off"}))
            with self.assertRaises(ValueError):
                read_job(job)
