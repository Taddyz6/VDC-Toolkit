"""Public evidence, local processing and format boundaries on synthetic files."""

import csv
import json
import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from vdc.flow import records
from vdc.flow.errors import FlowError
from vdc.workbench.samples import EXAMPLE, OVERLAP


def choose(items, **actions):
    return [
        dict(row, action=actions.get(row["label"], "redact" if row["label"] == "note" else "mask"))
        for row in items
    ]


class RecordTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)

    def scan(self, suffix, raw):
        path = self.root / ("upload" + suffix)
        path.write_bytes(raw.encode() if isinstance(raw, str) else raw)
        return records.scan(path)

    def test_orders_cover_every_row_and_keep_only_approved_content(self):
        plan, items = self.scan(".csv", EXAMPLE)
        self.assertEqual((plan.rows, plan.vin_count), (3, 2))
        self.assertNotIn("unknown", {i["label"] for i in items})
        self.assertNotIn("19900000001", str(items))
        original = self.root / "upload.csv"
        target = self.root / "out.csv"
        choices = choose(
            items, vin="alias", order_id="alias", model="keep", version="generalize", note="redact"
        )
        records.apply(plan, choices, {}, target)
        self.assertEqual(original.read_bytes(), EXAMPLE)
        with target.open(encoding="utf-8-sig", newline="") as f:
            a, b, c = list(csv.DictReader(f))
        self.assertEqual(a["车架号"], b["车架号"])
        self.assertNotEqual(a["车架号"], c["车架号"])
        self.assertNotEqual(a["工单号"], b["工单号"])
        self.assertEqual(b["软件版本"], "1.0.x")
        self.assertEqual(a["备注"], "回访电话：[电话]，行驶中车机重启。")
        self.assertEqual(b["备注"], "交车点：[地址]，升级后再次重启。")
        self.assertEqual(c["备注"], "冷启动后仪表正常，车机重启。")
        self.assertNotIn("示例市", target.read_text())

    def test_alias_and_lexical_counts_span_files_but_not_batches(self):
        left, right = [self.scan(".csv", blob)[0] for blob in OVERLAP.values()]
        self.assertEqual(
            records.metrics([left, right]), {"rows": 4, "vin_count": 3, "subject_count": 3}
        )
        csv_plan, csv_items = self.scan(".csv", "VIN\nZZZ90000000000001")
        plan, items = self.scan(
            ".json", '[{"car":{"vin":"zzz90000000000001"}},{"car":{"vin":null}}]'
        )
        aliases = {}
        target = self.root / "out.csv"
        records.apply(csv_plan, choose(csv_items, vin="alias"), aliases, target)
        token = target.read_text().splitlines()[1]
        target = self.root / "out.json"
        records.apply(plan, choose(items, vin="alias"), aliases, target)
        self.assertEqual(
            json.loads(target.read_text()), [{"car": {"vin": token}}, {"car": {"vin": None}}]
        )
        records.apply(plan, choose(items, vin="alias"), {}, target)
        self.assertNotIn(token, target.read_text())

    def test_text_edits_are_per_category_and_replay_from_original(self):
        body = "客户姓名：钱甲，手机：19900000001。\n地址：示例市清泉路2号。\r\n欧丽请打开车窗"
        plan, items = self.scan(".txt", body)
        self.assertEqual(plan.rows, 3)
        self.assertEqual([x["label"] for x in items], ["owner_name", "phone", "address", "note"])
        self.assertIn("第 2 行", items[2]["name"])
        self.assertNotIn("钱甲", repr(items))
        target = self.root / "out.txt"
        records.apply(plan, choose(items, phone="clear", note="redact"), {}, target)
        self.assertEqual(
            target.read_bytes().decode(),
            "客户姓名：[姓名]，手机：。\n地址：[地址]。\r\n欧丽请打开车窗",
        )
        records.apply(plan, choose(items, phone="mask", note="redact"), {}, target)
        self.assertIn("手机：[电话]", target.read_text())

    def test_unknown_field_needs_choice_and_unsupported_value_cannot_be_kept(self):
        plan, items = self.scan(".csv", "c01,note\n演示,银行卡号：6222021234567890000")
        self.assertEqual([x["label"] for x in items], ["unknown", "unknown"])
        self.assertFalse(items[0]["restricted"])
        self.assertTrue(items[1]["restricted"])
        choices = [dict(i, label="plain", action="keep") for i in items]
        path = self.root / "out.csv"
        with self.assertRaises(FlowError):
            records.apply(plan, choices, {}, path)
        self.assertFalse(path.exists())
        choices[1].update(label="unknown", action="clear")
        records.apply(plan, choices, {}, path)
        self.assertIn("演示,", path.read_text())
        self.assertNotIn("622202", path.read_text())

    def test_json_preserves_datatypes_and_coordinate_generalization(self):
        body = {
            "packets": [
                {"gps": {"lat": 31.123451, "lon": "-117.32551"}, "fault_code": 3, "flag": True},
                {},
            ]
        }
        plan, items = self.scan(".json", json.dumps(body))
        choices = choose(items, latitude="generalize", longitude="generalize", fault_code="keep")
        choices[-1].update(label="plain", action="keep")
        target = self.root / "out.json"
        records.apply(plan, choices, {}, target)
        body["packets"][0]["gps"] = {"lat": 31.12, "lon": "-117.33"}
        self.assertEqual(json.loads(target.read_text()), body)

    def test_unknown_and_conflicting_classification_prevent_unsafe_relabels(self):
        for header, value in [
            ("vehicle_id", "ZZZ90000000000001"),
            ("version", "19900000001"),
            ("lat", "-93.3"),
            ("VIN", "abc"),
        ]:
            with self.subTest(header=header):
                plan, items = self.scan(".csv", header + "\n" + value)
                self.assertEqual(items[0]["label"], "unknown")
                self.assertTrue(items[0]["restricted"])
                with self.assertRaises(FlowError):
                    records.apply(
                        plan, [{"label": "model", "action": "keep"}], {}, self.root / "out.csv"
                    )

    def test_ambiguous_vehicle_key_needs_a_unique_match(self):
        vin = "ZZZ90000000000001"
        data = {"repairs": [{"vehicle_id": vin.lower()}], "cars": [{"vin": vin}]}
        plan, items = self.scan(".json", json.dumps(data))
        self.assertEqual([i["label"] for i in items], ["vin", "vin"])
        target = self.root / "out.json"
        records.apply(plan, choose(items, vin="alias"), {}, target)
        out = json.loads(target.read_text())
        self.assertEqual(out["cars"][0]["vin"], out["repairs"][0]["vehicle_id"])
        data["cars"][0]["internal_vehicle_id"] = vin.lower()
        plan, items = self.scan(".json", json.dumps(data))
        self.assertEqual(items[0]["label"], "unknown")

    def test_choice_is_not_allowed_to_introduce_a_spreadsheet_formula(self):
        plan, items = self.scan(".csv", "备注\n19900000001=1+1")
        self.assertEqual(items[0]["label"], "phone")
        target = self.root / "out.csv"
        with self.assertRaises(FlowError):
            records.apply(plan, choose(items, phone="clear"), {}, target)
        self.assertFalse(target.exists())

    def test_supported_field_names_are_not_mistaken_for_personal_values(self):
        _, items = self.scan(".csv", "车主联系地址,驾驶员姓名,姓名信息\n示例路1号,钱甲,周乙")
        self.assertEqual([i["label"] for i in items], ["address", "owner_name", "owner_name"])

    def test_malformed_files_are_not_echoed(self):
        for suffix, data in (
            (".txt", b"\xff"),
            (".txt", "a" * 8193),
            (".txt", "\u200e隐藏"),
            (".csv", "phone,Phone\n1,2"),
            (".csv", "vin\n1,2"),
            (".csv", "地址\n =1+2"),
            (".csv", "姓名\n＠运行"),
            (".json", '{"a":1,"a":2}'),
            (".json", "[NaN]"),
            (".json", "[0.12345678901234567890123]"),
            (".json", '{"19900000001":2}'),
            (".json", "[" * 25 + "1" + "]" * 25),
            (".xlsx", b"not excel"),
        ):
            with self.subTest(suffix=suffix), self.assertRaises(FlowError) as caught:
                self.scan(suffix, data)
            self.assertNotIn("19900000001", str(caught.exception))

    def test_cross_line_phone_in_text_is_not_silently_released(self):
        plan, items = self.scan(".txt", "19900\n000001")
        with self.assertRaises(FlowError):
            records.apply(plan, choose(items, note="redact"), {}, self.root / "out.txt")
        records.apply(plan, choose(items, note="clear"), {}, self.root / "out.txt")
        self.assertFalse((self.root / "out.txt").read_text().strip())

    @unittest.skipUnless(find_spec("openpyxl") and find_spec("defusedxml"), "Excel extras")
    def test_workbook_is_rebuilt_without_old_values_and_metadata(self):
        from openpyxl import Workbook, load_workbook

        source = self.root / "upload.xlsx"
        book = Workbook()
        book.properties.creator = "private-creator"
        book.active.title = "private-sheet"
        book.active.append(["姓名", "备注"])
        book.active.append(["钱甲", "钱甲报修"])
        second = book.create_sheet()
        second.append(["车型", "电话"])
        second.append(["Example", 19900000001])
        second.append(["Example"])
        book.save(source)
        plan, items = records.scan(source)
        path = self.root / "out.xlsx"
        records.apply(plan, choose(items, model="keep"), {}, path)
        with ZipFile(path) as z:
            output = b"".join(z.read(name) for name in z.namelist())
            self.assertNotIn(b"private-", output)
            self.assertNotIn(b"19900000001", output)
        result = load_workbook(path)
        self.assertEqual(result.active["B2"].value, "[姓名]报修")
        self.assertEqual(result.worksheets[1]["B2"].value, "[电话]")
        self.assertIsNone(result.worksheets[1]["B3"].value)
        result.close()
        second["B3"] = "=SUM(1)"
        book.save(source)
        with self.assertRaisesRegex(FlowError, "公式"):
            records.scan(source)

    def test_changed_label_checks_all_cells_including_mixed_text_and_user_can_recover(self):
        plan, items = self.scan(".csv", "c01,备注\n钱甲,等钱甲到场，电话19900000001\n周乙,车机重启")
        choices = choose(items)
        choices[0].update(label="owner_name", action="mask")
        target = self.root / "out.csv"
        records.apply(plan, choices, {}, target)
        with self.assertRaisesRegex(FlowError, "文件 1 · 第 2 列 · 第 2 行.*其余文本") as caught:
            records.verify_outputs([(plan, choices, target)])
        self.assertNotIn("钱甲", str(caught.exception))
        for decision in choices:
            if decision["label"] == "note":
                decision["action"] = "clear"
        records.apply(plan, choices, {}, target)
        records.verify_outputs([(plan, choices, target)])
        self.assertNotIn("钱甲", target.read_text())
        self.assertIn("[电话]", target.read_text())

    def test_known_original_is_not_exposed_in_another_record_or_file(self):
        plan, items = self.scan(".csv", "姓名,备注\n钱甲,到场\n周乙,等钱甲到场")
        choices = choose(items)
        choices[0].update(label="plain", action="mask")
        target = self.root / "out.csv"
        records.apply(plan, choices, {}, target)
        with self.assertRaisesRegex(FlowError, "第 3 行"):
            records.verify_outputs([(plan, choices, target)])
        choices[1]["action"] = "mask"
        records.apply(plan, choices, {}, target)
        second, notes = self.scan(".txt", "欧丽请打开车窗\n等钱甲到场")
        settings = [dict(row, file=5) for row in choose(notes)]
        out = self.root / "out.txt"
        records.apply(second, settings, {}, out)
        with self.assertRaisesRegex(FlowError, "文件 5 · 正文第 2 行"):
            records.verify_outputs([(plan, choices, target), (second, settings, out)])
        settings[0]["action"] = "mask"
        records.apply(second, settings, {}, out)
        records.verify_outputs([(plan, choices, target), (second, settings, out)])

    def test_scanned_known_text_fragments_do_not_create_phantom_decisions(self):
        plan, items = self.scan(".txt", "19900000001")
        self.assertEqual([i["label"] for i in items], ["phone"])
        choices = choose(items)
        target = self.root / "out.txt"
        records.apply(plan, choices, {}, target)
        records.verify_outputs([(plan, choices, target)])
        target.write_text("changed")
        with self.assertRaisesRegex(FlowError, "已发生变化"):
            records.verify_outputs([(plan, choices, target)])

    def test_masks_short_keys_and_coarse_coordinates_do_not_cause_false_hits(self):
        plan, items = self.scan(
            ".csv", "姓名,工单号,相对秒数,纬度,备注\n姓名,12,12,39.12345,王甲说打开车窗。"
        )
        choices = choose(items, elapsed_seconds="keep", order_id="alias", latitude="generalize")
        target = self.root / "out.csv"
        records.apply(plan, choices, {}, target)
        records.verify_outputs([(plan, choices, target)])
        self.assertIn("39.12", target.read_text())
        self.assertIn("[姓名]", target.read_text())
        second, notes = self.scan(".txt", "坐标 39.123450。")
        out = self.root / "out.txt"
        settings = choose(notes)
        records.apply(second, settings, {}, out)
        with self.assertRaisesRegex(FlowError, "文件 2 · 正文"):
            records.verify_outputs([(plan, choices, target), (second, settings, out)])

    def test_same_vin_alias_is_not_a_residue_but_literal_in_a_second_file_is(self):
        first, items = self.scan(".csv", "VIN\nZZZ90000000000001")
        primary = choose(items, vin="alias")
        aliases = {}
        target = self.root / "out.csv"
        records.apply(first, primary, aliases, target)
        other, found = self.scan(
            ".json", '[{"vehicle":{"VIN":"ZZZ90000000000001"},"note":"版本 zzz90000000000001"}]'
        )
        choices = choose(found, vin="alias")
        out = self.root / "out.json"
        records.apply(other, choices, aliases, out)
        self.assertIn(target.read_text().splitlines()[1], out.read_text())
        with self.assertRaisesRegex(FlowError, "文件 2 · JSON 字段 2"):
            records.verify_outputs([(first, primary, target), (other, choices, out)])
        choices[-1]["action"] = "mask"
        records.apply(other, choices, aliases, out)
        records.verify_outputs([(first, primary, target), (other, choices, out)])

    def test_dynamic_heading_is_not_a_backdoor_for_known_values(self):
        plan, items = self.scan(".json", '{"姓名":"钱甲","钱甲":{}}')
        choices = choose(items)
        target = self.root / "out.json"
        records.apply(plan, choices, {}, target)
        with self.assertRaisesRegex(FlowError, "JSON 第 2 个不同键.*字段名") as exc:
            records.verify_outputs([(plan, choices, target)])
        self.assertNotIn("钱甲", str(exc.exception))

    def test_spacing_variants_and_mixed_short_keys_require_complete_tokens(self):
        plan, items = self.scan(".csv", "工单号,姓名\nA003,钱甲")
        primary = choose(items, order_id="alias")
        out = self.root / "out.csv"
        records.apply(plan, primary, {}, out)
        for body, blocked in [
            ("版本 ABBA003X", False),
            ("已处理A003。", True),
            ("等待钱 甲到场", True),
        ]:
            with self.subTest(body=body):
                second, found = self.scan(".txt", body)
                choices = choose(found)
                target = self.root / "out.txt"
                records.apply(second, choices, {}, target)
                batches = [(plan, primary, out), (second, choices, target)]
                if blocked:
                    with self.assertRaises(FlowError):
                        records.verify_outputs(batches)
                else:
                    records.verify_outputs(batches)
