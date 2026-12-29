"""Classification, applicable evidence, minimization and archive regression."""

import io
import shutil
import unittest

from tests.workbench.test_board import BoardCase, service
from tests.workbench.test_fields import AMBIGUOUS, CHECK
from tests.workbench.test_intake import sheet
from vdc.evaluation.probes import rule_cases
from vdc.evaluation.score import rule_score
from vdc.grading.aggregate import derive
from vdc.grading.cases import prepare
from vdc.policy import evaluate
from vdc.service.benchmark import VINS
from vdc.service.classify import classify
from vdc.service.protection import suppressed, validate, version
from vdc.service.redact import redact
from vdc.service.scope import layout_for
from vdc.workbench.intake import Upload, inspect_fields
from vdc.workbench.samples import EXAMPLE


class FieldSignals(unittest.TestCase):
    def test_domain_qualified_and_bilingual_keys(self):
        for name in (
            "DMS.ChassisNo",
            "车架号（VIN）",
            "底盘号",
            "TSP_VIN",
            "VIN码",
            "VIN号",
            "VIN（车辆识别代号）",
        ):
            with self.subTest(name=name):
                self.assertEqual(classify(name, "", list(VINS), kind="vehicles")["label"], "vin")
                self.assertIsNone(classify(name, "", ["broken"], kind="orders")["label"])
        self.assertEqual(classify("CRM.ContactMobile", "", [], kind="orders")["label"], "phone")
        self.assertEqual(
            classify("OBD.dtc_code", "", ["P0420"], kind="faults")["label"], "fault_code"
        )
        self.assertIsNone(classify("customer_driving", "", list(VINS), kind="orders")["label"])

    def test_signal_dictionary_disambiguates_identifiers_and_lamp_status(self):
        for field, expected in (("VIN", "vin"), ("Model", "model"), ("LicensePlate", "plate")):
            result = classify(
                "Vehicle.VehicleIdentification." + field,
                "",
                list(VINS) if field == "VIN" else [],
                kind="vehicles",
            )
            self.assertEqual(result["label"], expected)
            self.assertIn("VSS", result["reason"])
        for header, hint in (
            ("Vehicle.Body.Lights.LicensePlate.IsDefect", "License plate"),
            ("Vehicle.VehicleIdentification.VehicleModelDate", "vehicle model"),
            ("Vehicle.Diagnostics.DTCCount", "DTC"),
            ("Vehicle.Diagnostics.DTCList", "Diagnostic trouble code"),
            ("Vehicle.VehicleIdentification.VIN.slice", "VIN"),
            ("Vehicle.VehicleIdentification.Model", "车架号"),
        ):
            with self.subTest(path=header):
                self.assertIsNone(classify(header, hint, list(VINS), kind="vehicles")["label"])

    def test_identifier_fragments_and_year_are_never_full_vins(self):
        for name, comment in (
            ("VIN_1_10", "VIN"),
            ("VIN (1-10)", "Vehicle Identification Number"),
            ("车架号后六位", "车架号"),
            ("hashed_vin", "VIN"),
            ("vehicle_id", "VIN 哈希"),
            ("model_year", "This is the model year of the vehicle."),
            ("unknown", "VIN prefix"),
        ):
            with self.subTest(name=name):
                self.assertIsNone(classify(name, comment, list(VINS), kind="vehicles")["label"])
        self.assertEqual(
            classify("model", "Model decoded from VIN.", ["Test-A"], kind="vehicles")["label"],
            "model",
        )
        self.assertIsNone(classify("model", "VIN", ["Test-A"], kind="vehicles")["label"])

    def test_three_table_comments_enable_unknown_optional_field_without_exposing_it(self):
        files = {
            "vehicles": f"VIN,colA\n{VINS[0]},CarA\n",
            "orders": f"order_id,vehicle_id,version,c01\nO1,{VINS[0]},1.2.3,19900000001\n",
            "faults": "order_id,dtc,elapsed_seconds\nO1,P0421,0\n",
        }
        notes = {"orders": {"c01": "回访电话"}, "vehicles": {"colA": "车型"}}
        controls = inspect_fields(
            {**CHECK, "annotations": notes, "strategy": {"model_min": 2}},
            [Upload(t, "table.csv", io.BytesIO(raw.encode())) for t, raw in files.items()],
        )
        self.assertEqual(controls["status"], "READY")
        self.assertEqual(controls["columns"]["orders"][1]["label"], "vin")
        self.assertEqual(controls["columns"]["orders"][3]["action"], "remove")
        self.assertEqual(controls["columns"]["vehicles"][1]["action"], "suppress_rare")
        for private in ("colA", "c01", "19900000001", "CarA", VINS[0]):
            self.assertNotIn(private, str(controls))

    def test_csv_dictionary_import_is_equivalent_to_json_and_rejects_duplicates(self):
        csv = "\ufeff表,字段名,字段注释\r\nsheet,vehicle_id,车辆识别代号\r\n"
        ref = inspect_fields(
            {**CHECK, "annotations": '{"sheet":{"vehicle_id":"车辆识别代号"}}'}, sheet(AMBIGUOUS)
        )
        self.assertEqual(ref["status"], "READY")
        self.assertEqual(ref, inspect_fields({**CHECK, "annotations": csv}, sheet(AMBIGUOUS)))
        for bad in (
            csv + "sheet,vehicle_id,车辆内部编号\n",
            csv.replace("sheet", "orders"),
            csv.replace("字段注释", "备注"),
            "x" * 32769,
        ):
            with self.assertRaises(ValueError):
                inspect_fields({**CHECK, "annotations": bad}, sheet(AMBIGUOUS))

    def test_annotations_do_not_override_conflicts_or_mismatched_headers(self):
        for value in (
            '{"sheet":{"vehicle_id":"VIN","vehicle_id":"VIN"}}',
            {"sheet": {"missing": "VIN"}},
            {"other": {"vehicle_id": "VIN"}},
            {"sheet": {"vehicle_id": 12}},
            {"sheet": None},
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                inspect_fields({**CHECK, "annotations": value}, sheet(AMBIGUOUS))
        profile = inspect_fields(
            {**CHECK, "annotations": {"sheet": {"vehicle_id": "车架号或系统内部编号"}}},
            sheet(AMBIGUOUS),
        )
        self.assertEqual(profile["status"], "NEEDS_REVIEW")
        self.assertNotIn("proposal", profile)
        self.assertNotIn("车架号或系统内部编号", str(profile))


class Protection(unittest.TestCase):
    def test_rare_models_count_only_participating_distinct_vehicles(self):
        master = {
            "a": {"model": "X"},
            "b": {"model": "X"},
            "c": {"model": "Y"},
            "d": {"model": "Y"},
        }
        self.assertEqual(suppressed(master, ["a", "b", "c", "c"], {"model_min": 2}), {"Y"})
        self.assertFalse(suppressed(master, ["a"], {}))

    def test_invalid_strategy_versions_and_external_scope_fail_closed(self):
        self.assertEqual(version("v02.03.042-B1", {"version": "minor"}), "v02.03.x")
        for v in ("1.0", "invalid", "1.2.3.", "=1.2.3", "VIN-2.1.0"):
            with self.subTest(v=v), self.assertRaises(ValueError):
                version(v, {"version": "minor"})
        for strategy in (
            None,
            {"version": "full"},
            {"keep": "phone"},
            {"model_min": True},
            {"model_min": 1},
            {"model_min": 2.0},
        ):
            with self.subTest(strategy=strategy), self.assertRaises(ValueError):
                validate(strategy)
        with self.assertRaises(ValueError):
            validate({"model_min": 2}, ["model"])
        with self.assertRaises(ValueError):
            layout_for(
                {
                    "request": {},
                    "internal": {"omit": [], "orders_only": False, "strategy": {"model_min": 2}},
                }
            )
        result = inspect_fields(
            {**CHECK, "strategy": {"version": "minor"}}, sheet(EXAMPLE.replace(b"1.0.1", b"1.0"))
        )
        self.assertEqual(result["status"], "NEEDS_REVIEW")

    def test_context_matches_preserve_labels_offsets_and_old_profile(self):
        note = "报修人张小甲，电话19900000001，地址：示例省新城市中区测试路15号3栋2室"
        expected = "报修人[姓名]，电话[电话]，地址：[地址]"
        evidence = []
        self.assertEqual(redact(note, {}, profile="cn_context", evidence=evidence)[0], expected)
        self.assertEqual(
            [note[item["start"] : item["end"]] for item in evidence],
            ["张小甲", "19900000001", "示例省新城市中区测试路15号3栋2室"],
        )
        self.assertEqual(redact(expected, {}, profile="cn_context"), (expected, {}))
        previously = "报修人张小甲，电话19900000001"
        self.assertIn("张小甲", redact(previously, {}, profile="cn_extended")[0])
        with self.assertRaises(ValueError):
            redact("报修人待核人，电话19900000001", {}, profile="cn_context")

    def test_context_never_releases_prior_hold_and_manual_correction_works(self):
        note = "居住地示例省新城市中区测试路15号3栋2室"
        for profile in ("cn_extended", "cn_context"):
            with self.assertRaises(ValueError):
                redact(note, {}, profile=profile)
        evidence = []
        result = redact(
            note, {}, profile="cn_context", manual=[(3, len(note), "address")], evidence=evidence
        )
        self.assertEqual(result[0], "居住地[地址]")
        self.assertEqual(evidence[0]["origin"], "manual")

    def test_other_documents_and_payment_are_held_not_counted_as_redacted(self):
        for note in (
            "护照号码 E12345678",
            "银行账号：0000-0000-0000-0000",
            "Passport No. A1234567",
            "驾驶证号123456789012345678",
            "信用卡号：１２３４５６７８９",
        ):
            with self.subTest(note=note), self.assertRaises(ValueError):
                redact(note, {}, profile="cn_context")
        for note in ("护照信息未提供。", "支持银行卡支付", "车机软件版本 1.2.3"):
            self.assertEqual(redact(note, {}, profile="cn_context"), (note, {}))

    def test_conversation_edges_keep_positions_and_handle_unfamiliar_names(self):
        for source, result in (
            ("我叫赵小乙，车机重启。", "我叫[姓名]，车机重启。"),
            ("尊敬的张小甲先生，车辆已完成检修。", "尊敬的[姓名]先生，车辆已完成检修。"),
            ("请联系王一，电话19900000001。", "请联系[姓名]，电话[电话]。"),
            ("联系方式：19900000001。", "联系方式：[电话]。"),
            ("回访人钱小壹，19900000001", "回访人[姓名]，[电话]"),
            ("欧阳小甲的电话19900000001", "[姓名]的电话[电话]"),
            ("谢谢，电话19900000001", "谢谢，电话[电话]"),
        ):
            with self.subTest(result=result):
                self.assertEqual(redact(source, {}, profile="cn_context")[0], result)
                self.assertEqual(redact(result, {}, profile="cn_context")[0], result)
        with self.assertRaises(ValueError):
            redact("我叫示例甲，故障已复现。", {}, profile="cn_context")

    def test_automotive_terms_are_not_substituted_as_people(self):
        for term in (
            "高温",
            "蓝牙",
            "方向盘",
            "白屏",
            "系统",
            "路测",
            "车辆",
            "试车",
            "回访",
            "江淮",
            "吉利",
            "蓝屏",
            "周五",
            "高压",
            "高德",
            "高配",
            "温度",
        ):
            with self.subTest(term=term):
                self.assertEqual(
                    redact(term + "，电话19900000001", {}, profile="cn_context")[0],
                    term + "，电话[电话]",
                )


class Evidence(unittest.TestCase):
    def test_linkage_requires_independent_evidence_and_zero_requires_exhaustion(self):
        for n, checked, complete, expected in (
            (1, False, False, True),
            (0, False, True, None),
            (0, True, False, None),
            (0, True, True, False),
        ):
            evidence = {
                "complete": complete,
                "batches": [{"associated": True, "confirmed_results": n, "fully_checked": checked}],
            }
            result, note = derive("linked_person", evidence)
            self.assertIs(result, expected)
            self.assertIn("不计入累计规模", note)
        for patch in (
            {"associated": False},
            {"result": True},
            {"confirmed_results": True},
            {"confirmed_results": -1},
        ):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                derive(
                    "linked_person",
                    {"batches": [{"associated": True, "confirmed_results": 1, **patch}]},
                )

    def test_wrong_statistical_units_never_create_hits_even_with_complete_ledger(self):
        for field, measure in (
            ("domestic_vehicles", "qualified"),
            ("domestic_people", "visits"),
            ("source_real_hours", "distance"),
            ("source_images", "frames"),
            ("outbound_ytd_people", "cars"),
        ):
            data = {"complete": True, "measure": measure, "batches": [{"value": 100000000}]}
            if field.startswith("source_"):
                data["traced"] = True
            if field == "outbound_ytd_people":
                data.update(as_of="2026-10-01", batches=[{"on": "2026-01-01", "value": 2000000}])
            result, explanation = derive(field, data)
            self.assertIsNone(result)
            self.assertIn("不能换算", explanation)
            with self.assertRaises(ValueError):
                derive(field, {**data, "measure": "bad"})

    @unittest.skipUnless(shutil.which("opa"), "Requires offline OPA")
    def test_real_engine_on_all_clauses_and_missing_evidence(self):
        examples = rule_cases()
        result = rule_score({"cases": examples}, "opa", lambda n: None)
        self.assertFalse(result.failures)
        self.assertEqual(result.counts["rule"], [len(examples)] * 2)
        self.assertEqual(result.counts["missing"], [len(examples)] * 2)
        self.assertTrue(any("未查全" in c["title"] for c in result.details["checks"]))

    @unittest.skipUnless(shutil.which("opa"), "Requires offline OPA")
    def test_unit_boundaries_and_combined_gate(self):
        facts, _ = prepare(
            {
                "scene": "product_test",
                "item": "test_video",
                "facts": {
                    "source_real_hours": 1999.995,
                    "traffic": False,
                    "plate_short_px": 16,
                    "domestic_vehicles": 100001,
                },
            }
        )
        decision = evaluate(facts, explain=True)
        rows = {r["id"]: r for r in decision["basis"]["rows"]}
        self.assertIn("0.005", rows["R8"]["explanation"])
        self.assertIn("恰好", rows["R6"]["explanation"])
        self.assertIn("超过", rows["R7"]["explanation"])
        self.assertNotIn("days", decision["missing"])


class WorkflowChecks(BoardCase):
    def test_dialogue_defaults_reach_preview_and_survive_audited_archive(self):
        sample = (
            EXAMPLE.decode("utf-8-sig")
            .replace("回访电话：199.0000.0001", "请联系张小样 phone：199.0000.0001")
            .replace("交车点：示例市测试路2号", "快递寄到示例新村17号")
            .encode("utf-8-sig")
        )
        plan = self.new(service(), sheet(sample))["plan"]
        self.assertFalse(plan["issues"])
        self.run_job()
        for role in ("biz", "legal"):
            rows = self.preview()["rows"]
            self.assertEqual(rows[0][-1], "请联系[姓名] phone：[电话]，行驶中车机重启。")
            self.assertEqual(rows[1][-1], "快递寄到[地址]，升级后再次重启。")
            self.assertEqual(rows[2][-1], "冷启动后仪表正常，车机重启。")
            self.finish_tables(role)
            self.approve(role)
        self.action("archive")
        report = self.action("report")["markdown"]
        for raw in ("张小样", "示例新村", "199.0000.0001"):
            self.assertNotIn(raw, str(plan) + report)
        self.board.close()
        self.open()
        self.item = self.board.detail(self.key, "owner01")
        self.assertEqual(self.item["state"], "ARCHIVED")
        self.assertEqual(self.action("report")["markdown"], report)

    def test_review_archive_and_strategy_replay(self):
        config = service(
            annotations='{"sheet":{"vehicle_id":"车辆识别代号"}}',
            strategy={"version": "minor", "model_min": 2},
        )
        plan = self.new(config, sheet(AMBIGUOUS))["plan"]
        self.assertEqual(plan["receipt"][0]["annotations"]["columns"], [2])
        self.assertEqual(plan["receipt"][0]["vin_definition"]["column"], 2)
        self.assertEqual(plan["strategy"], config["strategy"])
        self.assertIn("1 辆车的不同版本将无法区分", plan["strategy_effects"][0])
        self.assertIn("2 种低频车型涉及 2 辆车", plan["strategy_effects"][1])
        self.assertNotIn("1.0.1", str(plan["strategy_effects"]))
        self.assertNotIn("Test-A", str(plan["strategy_effects"]))
        with self.assertRaises(ValueError):
            self.action("scope", decision="approve", confirmed=True)
        self.action("scope", decision="approve", confirmed=True, verified_vin_column=2)
        self.wait()
        self.assertTrue(self.item["evidence"]["matched"])
        rows = self.preview()
        self.assertEqual(rows["rows"][0][1], rows["rows"][1][1])
        self.assertNotEqual(rows["rows"][1][1], rows["rows"][2][1])
        self.assertEqual([r[2] for r in rows["rows"]], ["1.0.x", "1.0.x", "2.1.x"])
        cars = self.action("preview", table="vehicles")
        self.assertEqual([r[1] for r in cars["rows"]], ["", ""])
        self.action("preview", table="faults")
        self.approve("biz")
        self.preview()
        self.finish_tables("legal")
        self.approve("legal")
        self.action("archive")
        report = self.action("report")["markdown"]
        self.assertIn("来源字段注释", report)
        self.assertIn("少于 2 辆", report)
        self.assertIn("泛化至次版本", report)
        self.assertIn(plan["strategy_effects"][0], report)
        self.assertIn("低频车型置空", report)
        self.assertNotIn("19900000001", report)
        self.board.close()
        self.open()
        self.assertEqual(self.board.detail(self.key, "owner01")["state"], "ARCHIVED")

    def test_narrow_removes_model_policy_not_version(self):
        self.new(service(strategy={"version": "minor", "model_min": 3}))
        self.action("scope", decision="reject", reason="scope")
        self.action("narrow", "owner01", omit=["model"])
        plan = self.wait()["plan"]
        self.assertEqual(plan["strategy"], {"version": "minor"})
        self.assertEqual(plan["outputs"]["vehicles"], ["vehicle_alias"])
