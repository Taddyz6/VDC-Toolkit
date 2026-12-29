"""A prefilter must never remove a supported match, including a second match."""

import unittest

from vdc.service import context, patterns, speakers
from vdc.service.redact import _review_labels, folded_view, redact, residuals


class ScanTests(unittest.TestCase):
    def test_role_and_document_filters_match_the_full_scanners(self):
        for label in (
            "CUSTOMER",
            "owner",
            "technician",
            "CC",
            "to",
            "Mr.",
            "Ms",
            "Mrs.",
            "DR.",
            "attn",
        ):
            for name in ("青溪 王", "李\t小甲", "许  宁"):
                view = label + ": " + name + "。"
                with self.subTest(text=view):
                    self.assertIsNotNone(speakers._ENGLISH.search(view))
                    self.assertIsNotNone(speakers._ENGLISH_CUE.search(view))
                    self.assertIn("owner_name", {m[2] for m in speakers.matches(view)})
        for label in (
            "驾驶证",
            "通行证",
            "护照",
            "pAsSport",
            "DRIVER'S LICENSE",
            "储蓄卡",
            "开户账号",
            "银行账户",
            "信用卡",
            "Credit Card",
            "bAnK_aCcOuNt",
        ):
            value = label + ": A00000000"
            with self.subTest(text=value):
                self.assertTrue(context._PAYMENT.search(value) or context._DOCUMENT.search(value))
                self.assertTrue(context.outside_scope(value))
        for unit in "号栋幢楼室":
            self.assertIn("address", residuals("青石街88" + unit, {}))

    def test_residual_filters_do_not_drop_unresolved_numbers_or_plates(self):
        for value in (
            "服务热线：四零零一二三四五",
            "联系方式为测试，联系方式 400-001",
            "联系电话：一三九一二三四",
            "手机号码：八八七七六六零",
            "座机: 800-132",
            "＋４９ １２３４５６７",
            "车牌号 ABC",
            "号牌：X123",
            "牌照：沪A",
            "更换后新 a12345",
            "重新安装 皖 A· 12345",
        ):
            view = folded_view(value)
            expected = {k for k, p in patterns.SIGNALS.items() if p.search(view)}
            with self.subTest(value=value):
                self.assertTrue(expected)
                self.assertEqual(set(_review_labels(view, "cn_dialogue_v2")), expected)
        for label in ("座机", "手机", "联系电话", "联系方式", "回访电话"):
            with self.subTest(label=label):
                self.assertIn("phone", residuals(label + "：42", {}))

    def test_all_declared_formats_still_reach_their_scanners(self):
        probes = (
            "A@a.cn",
            "京A12345",
            "京 A-1.2.3.4.5",
            "19900000001",
            "199 0000 0002 分机123",
            "+86 199 · 0000 · 0003",
            "+86          199 0000 0005",
            "0086------19900000006 分机1",
            "A 0086 · 19900000008",
            "19900000001 和 +86   19900000002",
            "A 0086 199.0000.0007",
            "0١٢-٣٤٥٦٧٨٩",
            "199.0000.0004，199-0000-0005",
            "000-1234567",
            "(010) 1234 5678",
            "021 1234 5678 转9",
            "11010119800101001X",
            "110101-20000101-001X",
            "00000000000000000",
            "VINABCDEFGHJKLMNPRST",
            "ViN: 1 2 3 4 5 6 7 8 9 0 1 2 3 4 5 6 7",
            "车架号:ABCDEFGHJKLMNPRST",
            "车辆识别代码为多个片段，车辆识别码 A A A A A A A A A A A A A A A A A",
        )
        exercised = set()
        for profile in patterns.PROFILES:
            formats = patterns.BASIC + (() if profile == "standard" else patterns.EXTENDED)
            for text in probes:
                expected = []
                for rule, label, pattern in formats:
                    for match in pattern.finditer(text):
                        location = (
                            match.span("value") if "value" in match.groupdict() else match.span()
                        )
                        expected.append((*location, label, rule))
                        exercised.add(rule)
                with self.subTest(text=text, profile=profile):
                    self.assertEqual(list(patterns.matches(text, profile)), expected)
        self.assertEqual(exercised, {rule for rule, _, _ in patterns.BASIC + patterns.EXTENDED})

    def test_no_shortcut_around_compacted_and_unresolved_identifiers(self):
        for token, category in (
            ("1.9.9.0.0.0.0.0.0.0.1", "phone"),
            ("0 (1) 0 1 2 3 4 5 6 7 8", "phone"),
            ("0 ١ ٢ ٣ ٤ ٥ ٦ ٧ ٨ ٩", "phone"),
            ("车辆识别代号:ABC", "vin"),
            ("vIn：12", "vin"),
            ("车架号:AB1", "vin"),
            ("00000000000000000", "vin"),
            ("上门地点：云端大厦", "address"),
            ("交车地点：测试街", "address"),
            ("送车点：门口", "address"),
            ("上门地址：西门", "address"),
            ("送修人待核对", "owner_name"),
            ("车主甲", "owner_name"),
            ("姓名：周小甲", "owner_name"),
            ("联系人张小乙", "owner_name"),
        ):
            with self.subTest(text=token):
                self.assertIn(category, residuals(token, {}))
        with self.assertRaises(ValueError):
            redact("甲", {}, profile="unknown")

    def test_name_matches_keep_original_indices_at_boundaries_and_after_numbers(self):
        for text, gold in (
            ("陈小甲先生说车机重启。", [(0, 3)]),
            (" 许小甲先生，明天见", [(1, 4)]),
            ("工单（1）和钱甲，电话19900000001", [(6, 8), (11, 22)]),
            ("编号82王小甲的电话19900000001", [(4, 7), (10, 21)]),
            ("19900000001王甲的电话", [(0, 11), (11, 13)]),
            ("我叫赵小甲。", [(2, 5)]),
            ("林小甲：请联系王小乙。", [(0, 3), (7, 10)]),
            ("张甲请给我回电", [(0, 2)]),
            ("王甲的消息", [(0, 2)]),
            ("📞；王甲的消息", [(2, 4)]),
        ):
            for profile in ("cn_dialogue", "cn_dialogue_v2"):
                with self.subTest(text=text, profile=profile):
                    evidence = []
                    result, _ = redact(text, {}, profile=profile, evidence=evidence)
                    self.assertEqual([(e["start"], e["end"]) for e in evidence], gold)
                    self.assertEqual(redact(result, {}, profile=profile), (result, {}))
