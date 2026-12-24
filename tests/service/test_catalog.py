import io
import json
from contextlib import redirect_stdout

from vdc import workflow
from vdc.cli import main
from vdc.service.schema import ACTIONS

from .test_scope import ServiceCase, read


class CatalogTests(ServiceCase):
    def test_catalog_separates_ambiguous_headings(self):
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["catalog"]), 0)
        result = json.loads(out.getvalue())
        self.assertEqual(set(result["elements"]), set(ACTIONS))
        self.assertNotIn("vehicle_id", result["elements"]["vin"]["aliases"])
        self.assertIn("vehicle_id", result["ambiguous_vehicle_keys"])
        self.assertIn("车架号", result["elements"]["vin"]["aliases"])
        self.assertEqual(result["elements"]["phone"]["default_action"], "remove")
        self.assertEqual(result["elements"]["note"]["omitted_action"], "remove")

    def test_trace_is_bound_to_revision(self):
        self.narrow()
        self.build()
        path = self.folder / "catalog.json"
        catalog = read(path)
        item = catalog["sources"]["orders"]["phone"]
        self.assertEqual(item["column"], 3)
        self.assertEqual(item["format_hits"], {"phone": 6})
        self.assertEqual(item["observed"], {"remove": 6})
        self.assertEqual(item["source_rows"], 6)
        self.assertIsNone(item["output"])
        self.assertIsNone(catalog["sources"]["orders"]["note"]["output"])
        self.assertEqual(catalog["sources"]["orders"]["vin"]["output"], "vehicle_alias")
        self.assertIn("orders.order_id", catalog["lineage"]["faults"]["vehicle_alias"]["inputs"])
        self.assertEqual(catalog["lineage"]["orders"]["vehicle_alias"]["necessity"], "same_vehicle")
        for word in ["contact_col", "199.0000", "ZZZ9000", "synthetic-test", "测试路", "首次重启"]:
            self.assertNotIn(word, path.read_text())
        report = (self.folder / "report.md").read_text()
        self.assertIn("范围核对", report)
        self.assertIn("车辆", report)
        self.assertIn("不输出备注", report)
        self.assertNotIn("请检查未命中的备注", report)
        path.write_text("{}")
        with self.assertRaises(ValueError):
            workflow.verify(self.task)
