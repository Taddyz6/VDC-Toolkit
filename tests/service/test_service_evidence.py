import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from vdc.files import csv_rows, read_job, sha
from vdc.service.demo import generate
from vdc.service.preflight import load_tables
from vdc.service.transform import transform
from vdc.storage import SCHEMA


class ServiceEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript(SCHEMA)
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "input"
            generate(source, 1)
            job, files = read_job(source / "job.json")
        self.data = load_tables(files, job["comments"])
        self.first, self.second = self.data.tables["orders"]

    def correction(self, piece, label="owner_name", row=1):
        text = self.data.tables["orders"][row - 1]["note"]
        start = text.index(piece)
        return {
            "row": row,
            "start": start,
            "end": start + len(piece),
            "label": label,
            "source_sha256": sha(text.encode()),
        }

    def test_all_read_cells_including_excluded_and_empty(self):
        extra = {"vin": "ZZZ90000000000003", "vehicle_id": "CAR-00003", "model": "测试车B"}
        self.data.tables["vehicles"].append(extra)
        self.data.master[extra["vin"]] = extra
        self.data.internal[extra["vehicle_id"]] = extra["vin"]
        self.data.tables["faults"][0]["fault_id"] = ""
        self.first["note"] = ""
        self.second["note"] = "升级后再次重启。"
        evidence = []
        result = transform(self.db, self.data, evidence=evidence)
        self.assertEqual(result, transform(self.db, self.data, corrections=[]))
        keys = [
            (table, number, field)
            for table, rows in self.data.tables.items()
            for number, row in enumerate(rows, 1)
            for field in row
        ]
        self.assertEqual([(x["table"], x["row"], x["field"]) for x in evidence], keys)
        cells = dict(zip(keys, evidence, strict=True))
        for field in extra:
            self.assertEqual(cells["vehicles", 2, field]["action"], "exclude")
        for table, row, field, action in (
            ("vehicles", 1, "vehicle_id", "resolve"),
            ("orders", 1, "vin", "map"),
            ("orders", 1, "phone", "remove"),
            ("orders", 1, "address", "remove"),
            ("orders", 1, "version", "retain"),
            ("orders", 1, "note", "no_match"),
            ("orders", 2, "note", "no_match"),
            ("faults", 1, "fault_id", "no_match"),
            ("faults", 2, "fault_id", "map"),
            ("faults", 2, "elapsed_seconds", "retain"),
        ):
            with self.subTest(field=field, row=row):
                item = cells[table, row, field]
                self.assertEqual(item["action"], action)
                self.assertEqual(item["counts"], {})
                self.assertEqual(item["spans"], [])

    def test_manual_and_automatic_spans_use_original_python_offsets(self):
        original = "  🔧车主李甲，\r\n１９９．００００．０００１，海湾镇，升级后再次重启。 "
        self.first["note"] = original
        name = self.correction("李甲")
        address = self.correction("海湾镇", "address")
        phone = self.correction("１９９．００００．０００１", "phone")
        evidence = []
        corrections = [address, name]
        files, stats = transform(self.db, self.data, evidence=evidence, corrections=corrections)
        self.assertEqual((files, stats), transform(self.db, self.data, corrections=corrections))
        self.assertEqual(self.first["note"], original)
        _, rows = csv_rows(files["orders.csv"], "orders")
        self.assertEqual(rows[0][-1], "  🔧车主[姓名]，\r\n[电话]，[地址]，升级后再次重启。 ")
        self.assertEqual(stats["replacements"], {"phone": 1, "owner_name": 1, "address": 2})
        first, second = [e for e in evidence if e["field"] == "note"]
        self.assertEqual(first["action"], "redact")
        self.assertEqual(first["counts"], {"phone": 1, "owner_name": 1, "address": 1})
        self.assertEqual(
            first["spans"],
            [
                {"start": s["start"], "end": s["end"], "label": s["label"], "origin": origin}
                for s, origin in ((name, "manual"), (phone, "auto"), (address, "manual"))
            ],
        )
        self.assertEqual(second["counts"], {"address": 1})
        encoded = json.dumps(evidence, ensure_ascii=False)
        for secret in (
            "ZZZ90000",
            "WO-",
            "FT-",
            "CAR-",
            "李甲",
            "海湾镇",
            "１９９",
            "示例市",
            "contact_col",
            "重启",
            "P0420",
            "1.0.1",
            "sha256",
            name["source_sha256"],
        ):
            self.assertNotIn(secret, encoded)

    def test_wrong_version_row_label_or_shape_never_degrades_to_automatic(self):
        self.first["note"] = "  李乙试车"
        valid = self.correction("李乙")
        for invalid in (
            valid,
            [None],
            [{}],
            [dict(valid, row=2)],
            [dict(valid, row=True)],
            [dict(valid, row=0)],
            [dict(valid, row=3)],
            [dict(valid, start=-1)],
            [dict(valid, start=True)],
            [dict(valid, end=4.0)],
            [dict(valid, start=4)],
            [dict(valid, end=7)],
            [dict(valid, start=0, end=2)],
            [dict(valid, label="version")],
            [dict(valid, label=[])],
            [dict(valid, field="version")],
            [dict(valid, action="retain")],
            [dict(valid, source_sha256=None)],
            [dict(valid, source_sha256="0" * 64)],
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                transform(self.db, self.data, corrections=invalid)
        self.first["note"] += " "
        with self.assertRaises(ValueError):
            transform(self.db, self.data, corrections=[valid])
        del self.first["note"]
        with self.assertRaises(ValueError):
            transform(self.db, self.data, corrections=[valid])

    def test_overlap_with_auto_or_other_corrections_is_blocked(self):
        self.first["note"] = "李乙与张甲，电话：19900000001，升级后再次重启。"
        for pieces in (
            ["李乙", "李乙"],
            ["李乙", "乙与"],
            ["李乙与张甲", "张甲"],
            ["19900000001"],
            ["199"],
            ["电话：19900000001"],
            ["0001，升级"],
        ):
            with self.subTest(pieces=pieces), self.assertRaises(ValueError):
                transform(self.db, self.data, corrections=[self.correction(p) for p in pieces])

    def test_manual_addition_cannot_break_up_a_suspected_phone(self):
        for number, partial in (
            ("199·0000·0001", "·"),
            ("199·0000·0001", "199·0000"),
            ("１９９（００００）０００１", "（００００）"),
            ("199\r\n0000 0001", "199"),
            ("+86 199·0000·0001", "199·0000·0001"),
            ("021·0000·0001", "0000"),
        ):
            self.first["note"] = f"🔧联系 {number}，升级后再次重启。"
            for label in ("phone", "address", "owner_name"):
                with self.subTest(number=number, partial=partial, label=label):
                    evidence = []
                    with self.assertRaises(ValueError):
                        transform(
                            self.db,
                            self.data,
                            evidence=evidence,
                            corrections=[self.correction(partial, label)],
                        )
                    self.assertEqual(evidence, [])
            correction = self.correction(number, "phone")
            files, _ = transform(self.db, self.data, corrections=[correction])
            _, rows = csv_rows(files["orders.csv"], "orders")
            self.assertEqual(rows[0][-1], "🔧联系 [电话]，升级后再次重启。")

    def test_clipping_a_field_hint_cannot_hide_the_unmasked_value(self):
        for note, partial, label in (
            ("回访电话：+81-0000000，重启。", "回访电话", "phone"),
            ("回访电话：+81-0000000，重启。", "+81", "phone"),
            ("车架号：LTEST7700X，重启。", "车架号", "vin"),
            ("车架号：LTEST7700X，重启。", "LTEST", "vin"),
            ("测试路23号，重启。", "23", "address"),
            ("车主李甲反馈重启。", "车主", "owner_name"),
            ("车主李甲，重启。", "李", "owner_name"),
        ):
            self.first["note"] = note
            with self.subTest(note=note, partial=partial), self.assertRaises(ValueError):
                transform(self.db, self.data, corrections=[self.correction(partial, label)])

    def test_failed_checks_leave_no_partial_evidence_or_sensitive_error(self):
        self.second["note"] = "李乙，联系 test@example.invalid"
        item = self.correction("李乙", row=2)
        evidence = []
        with self.assertRaises(ValueError) as error:
            transform(self.db, self.data, evidence=evidence, corrections=[item])
        self.assertEqual(evidence, [])
        self.assertNotIn("李乙", str(error.exception))
        self.assertNotIn("example", str(error.exception))
        self.assertNotIn(item["source_sha256"], str(error.exception))
        self.second["note"] = self.first["address"]
        with self.assertRaises(ValueError):
            transform(self.db, self.data, evidence=evidence)
        self.assertEqual(evidence, [])
