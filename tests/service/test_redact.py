import unittest

from vdc.service.redact import redact, residuals


class NoteTests(unittest.TestCase):
    def test_short_notes_with_non_ascii_or_incomplete_formats_still_raise_signals(self):
        for note, kind in (
            ("邮箱：_", "email"),
            ("电子邮箱：．", "email"),
            ("＠", "email"),
            ("手机：一二三四五六七", "phone"),
            ("电话：(待查", "phone"),
            ("电话：١٢٣٤", "phone"),
            ("[电话]转７", "phone"),
            ("VIN：AB", "vin"),
            ("地址：演示", "address"),
            ("样本路三号", "address"),
            ("京 A B2345", "plate"),
            ("证件号：AB", "id_card"),
            ("车主是未知", "owner_name"),
        ):
            with self.subTest(note=note):
                self.assertIn(kind, residuals(note, {}))
        self.assertIn("owner_name", residuals("请转交小样", {"小样": "owner_name"}))

    def test_name_boundaries(self):
        for field in ("车主姓名：", "车主为", "联系人姓名："):
            text, hits = redact(field + "李四，等待复查。", {})
            self.assertEqual(text, field + "[姓名]，等待复查。")
            self.assertEqual(hits, {"owner_name": 1})
        with self.assertRaises(ValueError):
            redact("联系人李同学待确认", {})

    def test_sample_notes(self):
        self.assertEqual(
            redact("回访电话：199.0000.0001，交车点：示例市测试路1号，升级后再次重启。", {}),
            ("回访电话：[电话]，交车点：[地址]，升级后再次重启。", {"phone": 1, "address": 1}),
        )
        self.assertEqual(
            redact("上门地址：示例市测试路2号，故障码 P0420，等待复查。", {}),
            ("上门地址：[地址]，故障码 P0420，等待复查。", {"address": 1}),
        )

    def test_repeated_phones_width_and_variants(self):
        known = {"19900000001": "phone"}
        text = "回访电话：＋８６ １９９．００００．０００１，199-0000-0001\n备用 199 0000 0001"
        result, counts = redact(text, known)
        self.assertEqual(result, "回访电话：[电话]，[电话]\n备用 [电话]")
        self.assertEqual(counts, {"phone": 3})
        self.assertFalse(residuals(result, known))
        self.assertEqual(redact(result, known), (result, {}))

    def test_case_insensitive_vin_and_labeled_contacts(self):
        text = "姓名：张三 联系电话：021-00000001，VIN：ltest770000000001"
        self.assertEqual(
            redact(text, {"张三": "owner_name", "LTEST770000000001": "vin"}),
            ("姓名：[姓名] 联系电话：[电话]，VIN：[VIN]", {"owner_name": 1, "phone": 1, "vin": 1}),
        )
        self.assertEqual(redact("车架号：LTEST770000000001", {})[0], "车架号：[VIN]")

    def test_known_values_are_literals(self):
        known = {"(示例)+甲": "owner_name", "甲路(东)[3]号": "address"}
        text = "在甲路(东)[3]号联系(示例)+甲，稍后重启"
        self.assertEqual(redact(text, known)[0], "在[地址]联系[姓名]，稍后重启")

    def test_short_ids_do_not_change_version_or_time(self):
        text = "工单号：12，车机版本 12.2.1，12 秒后重启，故障码P0012，车辆编号 V003"
        self.assertEqual(
            redact(text, {"12": "order_id", "V003": "vehicle_id"}),
            (
                "工单号：[工单号]，车机版本 12.2.1，12 秒后重启，故障码P0012，车辆编号 [车辆编号]",
                {"order_id": 1, "vehicle_id": 1},
            ),
        )
        text = "版本19900000003，P0111，车机首次重启。"
        self.assertEqual(redact(text, {}), (text, {}))
        self.assertEqual(redact("", {}), ("", {}))

    def test_outer_span_does_not_duplicate_inner_replacement(self):
        text = "交车点：示例市测试路1号，等待复查"
        self.assertEqual(
            redact(text, {"测试路1号": "address"}), ("交车点：[地址]，等待复查", {"address": 1})
        )

    def test_ambiguous_or_broken_text_pauses_without_disclosing_values(self):
        for text in (
            "上门地址：示例市测试路1号车机再次重启",
            "联系 199\n0000 0001",
            "回访电话：+81-0000000",
            "联系人：张三\u202e",
            "示例市测试路1号，继续复核",
            "车架号：LTEST7700X",
        ):
            with self.subTest(note=text):
                with self.assertRaises(ValueError) as err:
                    redact(text, {})
                self.assertEqual(str(err.exception), "备注中有无法安全处理的片段，请人工复核")

    def test_rescan_flags_whole_note_and_different_delimiters(self):
        hits = residuals(
            "199·0000·0001，交车点：模拟区，车主：李四，工单号 WE-110", {"WE-110": "order_id"}
        )
        self.assertEqual(hits, {"phone", "address", "owner_name", "order_id"})
        self.assertEqual(residuals("等待复核[地址]，电话：[电话]，车主：[姓名]", {}), set())

    def test_ambiguous_partial_overlap_is_not_silently_dropped(self):
        with self.assertRaises(ValueError):
            redact("甲乙丙丁", {"甲乙丙": "address", "乙丙丁": "owner_name"})

    def test_unsupported_entities_are_held_for_review(self):
        for text, reason in (
            ("联系 service@example.invalid", "email"),
            ("车牌：测试京A00000", "plate"),
            ("证件号：00000020000101000X", "id_card"),
            ("姓名：\n张三", "owner_name"),
        ):
            with self.subTest(category=reason):
                self.assertIn(reason, residuals(text, {}))
                with self.assertRaises(ValueError):
                    redact(text, {})

    def test_full_known_value_beats_version_shape(self):
        self.assertEqual(
            redact("版本19900000001", {"19900000001": "phone"}),
            ("版本[电话]", {"phone": 1}),
        )


if __name__ == "__main__":
    unittest.main()
