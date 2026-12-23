"""Synthetic examples only. No inference from a value's appearance alone."""

import unittest

from vdc.service.classify import classify

VIN = "LTEST0000A0000001"
OTHER = "LTEST0000A0000002"


class ClassificationTests(unittest.TestCase):
    def test_standard_columns(self):
        for label in (
            "vin",
            "vehicle_id",
            "order_id",
            "fault_id",
            "phone",
            "address",
            "owner_name",
            "note",
            "model",
            "version",
            "fault_code",
            "elapsed_seconds",
        ):
            value = {"vin": VIN, "vehicle_id": "V001", "elapsed_seconds": "12.5"}.get(label, "")
            with self.subTest(label=label):
                self.assertEqual(classify(label, "", [value], kind="vehicles")["label"], label)

    def test_metadata_normalization(self):
        aliases = {
            "ＶＩＮ": "vin",
            "vehicleIdentificationNumber": "vin",
            "车架号": "vin",
            "车 辆 识 别 代 号": "vin",
            "ticket-id": "order_id",
            "工单编号": "order_id",
            "faultId": "fault_id",
            "ＤＴＣ": "fault_code",
            "软件版本": "version",
            "softwareVersion": "version",
            "联系 电话": "phone",
            "收车地址": "address",
            "车主姓名": "owner_name",
            "备 注": "note",
            "车型": "model",
        }
        for header, label in aliases.items():
            with self.subTest(header=header):
                samples = ["  " + VIN.lower() + "  "] if label == "vin" else []
                self.assertEqual(classify(header, "", samples, kind="orders")["label"], label)

    def test_unknowns_and_ambiguous_metadata(self):
        for header, comment, value in [
            ("c01", "", VIN),
            ("c02", "", "13800000000"),
            ("ord", "driving mode", VIN),
            ("x", "vın", VIN),
            ("unknown", "hotel", "123"),
            ("VIN", "VIN and phone", VIN),
            ("phone", "software version number", "13800000000"),
            ("VIN", "工单号", VIN),
            ("phone", "版本号", "13800000000"),
            ("vehicle_id", "工单号", VIN),
            ("vehicle_id", "内部车辆编号或车架号", VIN),
            ("vehicle_id", "非 VIN", VIN),
            ("vehicle_id", "可能是车架号", VIN),
        ]:
            with self.subTest(header=header, comment=comment):
                result = classify(header, comment, [value], kind="orders", vin_keys={VIN})
                self.assertIsNone(result["label"])
        self.assertIsNone(classify("vin", "", [VIN], kind="unknown")["label"])

    def test_comments_supply_semantic_evidence(self):
        for header, comment, value, expected in [
            ("vehicleId", "车辆识别代号（VIN）", VIN, "vin"),
            ("vehicle_id", "系统内部车辆主键", "001", "vehicle_id"),
            ("c1", "联系电话", "", "phone"),
            ("c2", "车主联系电话", "", "phone"),
            ("code", "车架号", VIN, "vin"),
            ("车辆编号", "内部主键", "001", "vehicle_id"),
            ("vehicle_id", "车辆 ID（内部主键）", "001", "vehicle_id"),
            ("code", "original vehicle identification number", VIN, "vin"),
        ]:
            with self.subTest(header=header, comment=comment):
                result = classify(header, comment, [value], kind="orders")
                self.assertEqual(result["label"], expected)

    def test_vin_format(self):
        for bad in [
            VIN[:-1],
            VIN + "0",
            VIN[:4] + "-" + VIN[5:],
            "Ｌ" + VIN[1:],
            "I" + VIN[1:],
            "O" + VIN[1:],
            "Q" + VIN[1:],
            "q" + VIN[1:],
        ]:
            with self.subTest(bad=bad):
                self.assertIsNone(classify("vin", "", [VIN, bad], kind="vehicles")["label"])
        self.assertIsNone(classify("vin", "", ["", "  "], kind="vehicles")["label"])

    def test_master_key_evidence(self):
        def resolve(samples, ids):
            return classify(
                "vehicleId", "", samples, kind="faults", vin_keys={VIN}, id_keys=set(ids)
            )["label"]

        self.assertEqual(resolve([VIN.lower(), " ", VIN], ["001"]), "vin")
        self.assertEqual(resolve([" 001 "], ["001"]), "vehicle_id")
        self.assertIsNone(resolve(["001"], ["1"]))
        self.assertIsNone(resolve(["v1"], ["V1"]))
        self.assertIsNone(resolve([VIN], [VIN]))  # Both domains match.
        self.assertIsNone(resolve([VIN, "001"], ["001"]))  # Mixed column.
        self.assertIsNone(resolve([OTHER], []))
        self.assertIsNone(resolve([], []))
        self.assertIsNone(classify("vehicle_id", "", [VIN], kind="orders")["label"])
        self.assertIsNone(classify("vehicle_id", "", ["001"], kind="orders")["label"])

    def test_master_local_keys(self):
        self.assertEqual(
            classify("vehicle_id", "", ["V001", "002"], kind="vehicles")["label"], "vehicle_id"
        )
        self.assertIsNone(classify("vehicle_id", "", [VIN], kind="vehicles")["label"])

    def test_explicit_key_conflicts(self):
        self.assertIsNone(classify("vin", "", [OTHER], kind="orders", vin_keys={VIN})["label"])
        self.assertIsNone(
            classify("vehicle_id", "内部车辆编号", ["1"], kind="orders", id_keys={"001"})["label"]
        )

    def test_seconds_reject_absolute_time_and_non_finite_values(self):
        for value in ["2024-01-01", "1s", "-1", "nan", "inf"]:
            self.assertIsNone(classify("elapsed_seconds", "", [value], kind="faults")["label"])

    def test_no_raw_values_in_result(self):
        result = classify("secret_foo", "secret_bar", [VIN, "", "  ", "hidden"], kind="orders")
        self.assertEqual(set(result), {"label", "reason", "nonempty"})
        self.assertEqual(result["nonempty"], 2)
        self.assertTrue(result["reason"])
        for raw in ["secret_foo", "secret_bar", VIN, "hidden"]:
            self.assertNotIn(raw, str(result))
