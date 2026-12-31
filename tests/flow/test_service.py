"""End-to-end processing through file uploads and the HTTP boundary."""

import csv
import io
import json
import shutil
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path
from threading import Event
from unittest.mock import patch

from vdc.cli import main
from vdc.flow.session import TIMEOUT
from vdc.workbench.samples import EXAMPLE

BASE = "http://127.0.0.1:8765"


@unittest.skipUnless(find_spec("werkzeug"), "Requires the web extra")
class LocalFlow(unittest.TestCase):
    def setUp(self):
        from werkzeug.test import Client

        from vdc.flow.server import Tool

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tool = Tool(self.root, self.root, "opa")
        self.addCleanup(self.tool.close)
        self.client = Client(self.tool)
        self.key = ""
        self.jobs = self.tool.sessions

    def call(
        self, path="batch", method="GET", *, base=BASE, remote="127.0.0.1", headers=None, **kw
    ):
        return self.client.open(
            "/api/" + path,
            method=method,
            base_url=base,
            headers={"X-VDC-Token": self.tool.secret, "X-Batch": self.key, **(headers or {})},
            environ_overrides={"REMOTE_ADDR": remote},
            **kw,
        )

    def post(self, path, **kw):
        return self.call(path, "POST", json=kw)

    def wait(self):
        self.jobs.lane.submit(lambda: None).result(timeout=30)
        return self.call().json

    def submit(self, *files):
        data = {"files": [(io.BytesIO(raw), name) for name, raw in files]}
        res = self.call("submit", "POST", data=data, content_type="multipart/form-data")
        self.assertEqual(res.status_code, 202, res.get_data())
        self.key = res.json["key"]
        return self.wait()

    def edit(self, version, edits=None, facts=None, *, path="tag", status=200):
        res = self.post(path, revision=version, edits=edits or {}, facts=facts or {})
        self.assertEqual(res.status_code, status, res.get_data()[:240])
        return res.json

    def mask(self, version):
        res = self.post("mask", revision=version)
        self.assertEqual(res.status_code, 202, res.get_data()[:240])
        return self.wait()

    def read(self, name):
        with self.call("result/" + name) as response:
            self.assertEqual(response.status_code, 200)
            self.assertIn("attachment", response.headers["Content-Disposition"])
            return response.get_data()

    def test_default_launch_needs_no_review_account(self):
        with (
            patch("vdc.flow.server.serve", return_value=0) as app,
            patch("vdc.workbench.server.serve", return_value=0) as legacy,
        ):
            self.assertEqual(main(["local"]), 0)
            app.assert_called_once()
            legacy.assert_not_called()
            self.assertEqual(main(["local", "--review"]), 0)
            legacy.assert_called_once()
        index = self.client.get("/", base_url=BASE, environ_overrides={"REMOTE_ADDR": "127.0.0.1"})
        self.assertIn("汽车数据智能脱敏", index.text)
        for term in ["__VDC_", "审批", "复核人", "预警", "登录", "归档"]:
            self.assertNotIn(term, index.text)
        self.assertIn("no-store", index.headers["Cache-Control"])
        self.assertIn("frame-ancestors 'none'", index.headers["Content-Security-Policy"])

    def test_only_uploaded_files_can_start_a_batch(self):
        settings = self.call("options")
        self.assertEqual(settings.status_code, 200)
        self.assertNotIn("examples", settings.json)
        self.assertIn("通用场景", settings.json["scenes"].values())
        for data in (
            {},
            {"sample": "service"},
            {"sample": "image"},
            {"sample": "video"},
            {"sample": "service", "files": (io.BytesIO(EXAMPLE), "orders.csv")},
            {"other": (io.BytesIO(EXAMPLE), "orders.csv")},
            {"files": (io.BytesIO(b""), "empty.csv")},
        ):
            with self.subTest(fields=list(data)):
                res = self.call("submit", "POST", data=data, content_type="multipart/form-data")
                self.assertEqual(res.status_code, 400)
                self.assertNotRegex(res.json["error"], "示例|演示|模拟")
        self.assertEqual(self.post("submit", sample="service").status_code, 400)
        self.assertFalse(self.jobs.jobs)
        self.assertFalse(list(self.root.iterdir()))

    def test_routes_reject_foreign_origin_legacy_api_and_unrelated_sessions(self):
        job = self.submit(("orders.csv", EXAMPLE))
        self.assertEqual(job["stage"], "tags")
        for forbidden in [
            {"base": "http://example.org:8765"},
            {"remote": "192.0.2.1"},
            {"headers": {"Origin": "http://localhost:8765"}},
            {"headers": {"X-VDC-Token": ""}},
        ]:
            self.assertEqual(self.call(**forbidden).status_code, 403)
        self.assertEqual(self.call("tasks").status_code, 404)
        self.assertEqual(self.call("batch?uid=1").status_code, 403)
        self.assertEqual(self.call("preview/1/0").status_code, 400)
        self.assertEqual(self.call("result/tags.csv").status_code, 409)
        old = self.key
        self.key = "other"
        for method, path in (
            ("GET", "batch"),
            ("DELETE", "batch"),
            ("GET", "preview/1/0"),
            ("POST", "mask"),
            ("GET", "result/01-redacted.csv"),
        ):
            self.assertEqual(self.call(path, method).status_code, 404)
        self.key = old
        self.assertEqual(self.call().json, job)

    def test_uploaded_orders_policy_preview_changes_and_three_outputs(self):
        job = self.submit(("orders.csv", EXAMPLE))
        self.assertEqual(job["stage"], "tags")
        self.assertEqual(job["items"][0]["metrics"]["vin_count"], 2)
        fields = {i["label"]: i["id"] for i in reversed(job["items"])}
        self.assertEqual(job["report"]["scene"], "service")
        self.assertNotIn("19900000001", str(job))
        self.assertNotIn("ZZZ90000000000001", str(job))
        changes = {
            fields["version"]: {"action": "generalize"},
            fields["phone"]: {"action": "clear"},
        }
        suggested = self.edit(1, changes, path="suggest")
        self.assertEqual(self.call().json, job)
        updated = self.edit(1, changes)
        self.assertEqual(updated["items"], suggested["items"])
        self.assertEqual(self.post("mask", revision=1).status_code, 409)
        self.assertEqual(self.post("mask", revision=2, files=[]).status_code, 400)
        result = self.mask(2)
        self.assertEqual(result["stage"], "done", result["error"])
        self.assertEqual(result["result"]["edited"], 2)
        self.assertEqual(self.post("mask", revision=2).status_code, 409)
        body = self.read("01-redacted.csv").decode("utf-8-sig")
        a, b, c = list(csv.DictReader(io.StringIO(body)))
        self.assertEqual(a["车架号"], b["车架号"])
        self.assertNotEqual(a["车架号"], c["车架号"])
        self.assertEqual(a["回访电话"], "")
        self.assertEqual(a["软件版本"], "1.0.x")
        self.assertIn("车机重启", a["备注"])
        preview = self.call("preview/1/0").json["text"]
        self.assertIn("1.0.x", preview)
        tags = self.read("tags.csv").decode("utf-8-sig")
        summary = self.read("summary.md").decode()
        self.assertIn("泛化", tags)
        self.assertIn("待核实", summary)
        self.assertNotRegex(tags + summary, "本机|本地处理|离线处理|示例|演示|模拟")
        self.assertEqual(len(list(csv.reader(io.StringIO(tags)))), len(job["items"]) + 1)
        for v in ["19900000001", "ZZZ90000000000001", "示例市测试路1号", "WO-000001"]:
            self.assertNotIn(v, body + preview + tags + summary)
        self.assertEqual((self.jobs.jobs[self.key].root / "1.csv").read_bytes(), EXAMPLE)
        self.assertEqual(self.post("reopen", revision=1).status_code, 409)
        again = self.post("reopen", revision=result["revision"]).json
        self.assertEqual(again["stage"], "tags")
        self.assertNotIn("output", again["files"][0])
        self.assertEqual(self.call("result/01-redacted.csv").status_code, 409)
        self.assertEqual(self.mask(again["revision"])["stage"], "done")

    def test_stricter_text_protection_replaces_the_whole_text(self):
        job = self.submit(("note.txt", "复现导航重启".encode()))
        self.assertEqual(job["items"][0]["action"], "redact")
        edited = self.edit(1, {"0": {"grade": "important"}})
        row = edited["items"][0]
        self.assertEqual(row["action"], "mask")
        self.assertNotIn("redact", row["actions"])
        self.assertEqual(self.mask(2)["stage"], "done")
        self.assertNotIn("导航", self.read("01-redacted.txt").decode())

    def test_edits_are_checked_not_blindly_merged(self):
        job = self.submit(("orders.csv", EXAMPLE))
        phone = next(r["id"] for r in job["items"] if r["label"] == "phone")
        for patchset in [
            {"action": "keep"},
            {"grade": "normal"},
            {"label": "plain", "action": "keep"},
            {"label": "face"},
            {"count": 0},
            {"boxes": []},
            {"restricted": False},
            {"label": []},
            {"action": {}},
            {"grade": False},
            {"reason": "ok"},
        ]:
            self.edit(1, {phone: patchset}, status=400)
        for facts in (
            {"untrusted": None},
            {"outbound": "1"},
            {"scene": "xxx"},
            {"domestic_people": True},
            {"domestic_people": -1},
            {"external": 0},
        ):
            self.edit(1, facts=facts, status=400)
        self.assertEqual(self.call().json, job)
        ok = self.edit(1, {phone: {"grade": "sensitive", "action": "alias"}})
        self.assertTrue(ok["items"][int(phone)]["edited"])
        original = self.edit(2, {phone: {"label": None}})
        self.assertEqual(original["items"], job["items"])

    @unittest.skipUnless(shutil.which("opa"), "Requires OPA")
    def test_fact_reevaluation_and_raw_evidence_after_reclassification(self):
        j = self.submit(("secret.csv", "电话,纬度\n19900000001,38.12345".encode()))
        self.assertEqual(set(j["report"]["missing"]), {"domestic_people", "area"})
        self.assertEqual(j["items"][1]["action"], "generalize")
        self.edit(1, {"1": {"action": "generalize"}, "0": {"grade": "sensitive"}})
        j = self.edit(2, facts={"domestic_people": 100001, "area": True})
        self.assertIn("个人信息主体去重数 > 100,000 人（PI）", j["report"]["summary"])
        self.assertTrue(all(x["grade"] == "important" for x in j["items"]))
        self.assertEqual(j["items"][1]["action"], "mask")
        j = self.edit(3, {"1": {"label": "plain"}})
        self.assertEqual(j["items"][1]["grade"], "important")
        self.assertNotIn("keep", j["items"][1]["actions"])
        self.assertEqual(self.mask(4)["stage"], "done")
        data = self.read("01-redacted.csv")
        self.assertNotIn(b"38.12", data)
        self.assertNotIn(b"1990", data)

    def test_unconfirmed_fields_require_a_decision_and_can_be_overridden(self):
        job = self.submit(("example.csv", "c01,c02\n钱甲,试驾".encode()))
        self.assertEqual(sum(r["unresolved"] for r in job["items"]), 2)
        self.assertEqual(self.post("mask", revision=1).status_code, 400)
        j = self.edit(1, {"0": {"label": "owner_name"}, "1": {"action": "clear"}})
        self.assertFalse(any(r["unresolved"] for r in j["items"]))
        self.assertEqual(self.mask(2)["stage"], "done")
        self.assertIn("[姓名],", self.read("01-redacted.csv").decode())

    def test_manual_identity_match_in_another_file_blocks_entire_batch_until_addressed(self):
        j = self.submit(("a.csv", "c01\n钱甲".encode()), ("b.txt", "等钱甲到场。".encode()))
        self.assertEqual(j["items"][0]["label"], "unknown")
        self.edit(1, {"0": {"label": "owner_name"}})
        failure = self.mask(2)
        self.assertIn("残留", failure["error"])
        self.assertNotIn("钱甲", failure["error"])
        self.assertEqual(failure["stage"], "tags")
        self.assertEqual(self.call("result/01-redacted.csv").status_code, 409)
        self.edit(3, {"1": {"action": "mask"}})
        self.assertEqual(self.mask(4)["stage"], "done")
        self.assertNotIn("钱甲", self.read("02-redacted.txt").decode())

    def test_batch_linkage_without_alias_leak_in_metadata(self):
        vin = "ZZZ90000000000001"
        files = [
            ("vin.csv", ("VIN\n" + vin).encode()),
            ("b.json", json.dumps([{"VIN": vin}]).encode()),
        ]
        j = self.submit(*files)
        self.assertEqual(j["items"][0]["metrics"]["vin_count"], 1)
        self.assertEqual(self.mask(1)["stage"], "done")
        alias = self.read("01-redacted.csv").decode().splitlines()[1]
        self.assertEqual(json.loads(self.read("02-redacted.json"))[0]["VIN"], alias)
        self.assertNotIn(alias, self.read("tags.csv").decode())
        self.assertNotIn(vin, self.read("summary.md").decode())
        self.assertEqual(self.call("result/../1.csv").status_code, 404)

    def test_tampered_source_and_output_are_rejected(self):
        self.submit(("orders.csv", EXAMPLE))
        raw = self.jobs.jobs[self.key].root / "1.csv"
        raw.write_bytes(b"changed")
        self.assertEqual(self.mask(1)["stage"], "tags")
        self.assertEqual(self.call("result/tags.csv").status_code, 409)
        self.submit(("orders.csv", EXAMPLE))
        self.assertEqual(self.mask(1)["stage"], "done")
        out = self.jobs.jobs[self.key].output / "01-redacted.csv"
        out.write_bytes(b"unexpected")
        self.assertEqual(self.call("result/01-redacted.csv").status_code, 409)
        self.assertEqual(self.call("preview/1/0").status_code, 409)

    def test_invalid_documents_do_not_disclose_input_or_path(self):
        for name in ("bad.exe", "a.png"):
            res = self.call("submit", "POST", data={"files": (io.BytesIO(EXAMPLE), name)})
            self.assertEqual(res.status_code, 400)
        broken = self.submit(("private-person.json", b'{"secret":"test-private-data";}'))
        self.assertEqual(broken["stage"], "failed")
        self.assertNotIn("private", str(broken))
        self.assertNotIn(str(self.root), str(broken))

    def test_expiry_and_clear_remove_own_batch_only(self):
        self.submit(("orders.csv", EXAMPLE))
        key = self.key
        first = self.jobs.jobs[key]
        self.submit(("orders.csv", EXAMPLE))
        first.last -= TIMEOUT + 1
        self.jobs.expire()
        self.assertFalse(first.root.exists())
        self.assertEqual(self.call().status_code, 200)
        self.assertEqual(self.call(method="DELETE").status_code, 200)
        self.assertEqual(self.call().status_code, 404)
        self.assertFalse(list(self.root.iterdir()))

    def test_cancel_queued_work_revokes_access(self):
        gate = Event()
        self.addCleanup(gate.set)
        self.jobs.lane.submit(gate.wait, 4)
        j = self.jobs.new([("orders.csv", io.BytesIO(EXAMPLE))])
        self.key = j.key
        self.assertEqual(self.call(method="DELETE").status_code, 200)
        self.assertEqual(self.call().status_code, 404)
        gate.set()
        self.jobs.lane.submit(lambda: None).result(timeout=8)
        self.assertFalse(j.root.exists())
