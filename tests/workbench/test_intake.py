import io
import tempfile
import unittest
from pathlib import Path

from vdc.files import csv_rows, read_job
from vdc.workbench.intake import Upload, create, preflight
from vdc.workbench.samples import EXAMPLE


def sheet(body=EXAMPLE, name="uploads.csv"):
    return [Upload("sheet", name, io.BytesIO(body))]


def service(**extra):
    return {"kind": "service", "actor": "owner01", "authorized": True, **extra}


class IntakeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name)
        self.id = "local-000001"

    def test_one_sheet_uses_native_checks_no_stored_client_path(self):
        job = create(self.source, self.id, service(omit=["model"]), sheet(name="../../secret.CSV"))
        data, sources = read_job(job)
        self.assertEqual(data["internal"], {"orders_only": False, "omit": ["model"]})
        self.assertNotIn("secret", str(sources))
        self.assertFalse((self.source / "scope.json").exists())
        plan = preflight(job)
        self.assertEqual(plan["issues"], [])
        self.assertLess(plan["counts"]["vehicles"], plan["counts"]["orders"])
        self.assertNotIn("model", plan["outputs"]["vehicles"])
        self.assertIn("remove", [x["action"] for x in plan["columns"]["orders"]])
        self.assertNotIn("ZZZ", str(plan))

    def test_flattened_order_with_multiple_events_and_empty_fault(self):
        header = "车架号,工单号,软件版本,故障码,相对秒数\n"
        one = "ZZZ90000000000001,O1,2.0,U01,0\n"
        two = "ZZZ90000000000001,O1,2.0,U02,1\n"
        three = "ZZZ90000000000002,O2,2.0,,\n"
        job = create(self.source, self.id, service(), sheet((header + one + two + three).encode()))
        self.assertEqual(preflight(job)["counts"], {"vehicles": 2, "orders": 2, "faults": 2})

    def test_no_fabricated_fault_or_unavailable_optional_output(self):
        files = sheet(b"vin,order_id,version\nZZZ90000000000001,W01,2\n")
        job = create(
            self.source,
            self.id,
            service(),
            files,
        )
        self.assertEqual(files[0].receipt["positions"], {"vin": 1, "order_id": 2, "version": 3})
        plan = preflight(job)
        self.assertEqual(plan["outputs"]["orders"], ["order_alias", "vehicle_alias", "version"])
        self.assertEqual(plan["issues"], [])
        self.assertEqual(plan["counts"]["faults"], 0)
        self.assertTrue(read_job(job)[0]["internal"]["orders_only"])

    def test_refuse_ambiguous_or_unsupported_data(self):
        for body in (
            b"vehicle_id,order_id,version\nZZZ90000000000001,O1,2\n",
            b"vin,order_id,version,bank_account\nZZZ90000000000001,O1,2,secret\n",
            b"vin,order_id,version\nZZZ90000000000001,O1,2\nZZZ90000000000001,O1,3\n",
            b"vin,order_id,version,fault_code\nZZZ90000000000001,O1,2,9\n",
        ):
            with self.subTest(body=body), self.assertRaises(ValueError):
                create(self.source, self.id, service(), sheet(body))

    def test_upload_controls(self):
        for config, uploads in (
            (service(), sheet(name="test.html")),
            (service(authorized=False), sheet()),
            (service(authorized=1), sheet()),
            (service(actor="A B"), sheet()),
            (service(omit=["version"]), sheet()),
            (service(request={}), sheet()),
            (service(kind="video"), sheet()),
            (service(), sheet() + sheet()),
            (service(), [Upload("vehicles", "test.csv", io.BytesIO(EXAMPLE))]),
        ):
            with self.subTest(config=config), self.assertRaises(ValueError):
                create(self.source, self.id, config, uploads)

    def test_three_tables_and_known_comment(self):
        from vdc.service.demo import generate

        demo = self.source / "fixture"
        generate(demo)
        uploads = [
            Upload(path.stem, path.name, io.BytesIO(path.read_bytes()))
            for path in demo.glob("*.csv")
        ]
        job = create(self.source, self.id, service(contact=True), uploads)
        report = preflight(job)
        self.assertFalse(report["issues"])
        self.assertEqual(report["counts"]["orders"], 6)
        self.assertEqual(len(csv_rows(read_job(job)[1]["faults.csv"], "faults")[1]), 9)
