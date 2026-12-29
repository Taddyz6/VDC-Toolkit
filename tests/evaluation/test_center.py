"""Real offline API, bounded jobs, principal isolation and interrupted-run recovery."""

import io
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from vdc.evaluation.datasets import template, text_set
from vdc.files import sha
from vdc.workbench.access import Roster
from vdc.workbench.board import Board
from vdc.workbench.evaluations import principal
from vdc.workbench.records import Conflict

BASE = "http://127.0.0.1:8765"
API = "/api/evaluation"
STATUS = {"media": False, "examples": False, "rules": False}


class CenterCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.roster = Roster(
            {"applicant": ["alice"], "business": ["bob"], "compliance": ["carol", "david"]}
        )
        self.owner = principal(self.roster, "carol")
        self.reopen()

    def reopen(self):
        self.board = Board(
            self.root, roster=self.roster, models=Path(os.getenv("VDC_MODEL_DIR", ".tools/models"))
        )
        self.addCleanup(self.board.close)
        self.center = self.board.evaluation_center(
            Path(os.getenv("VDC_FIXTURES", ".tools/fixtures"))
        )

    def submit(self, key="service", profile="current"):
        return self.center.start(self.owner, key, profile, status=STATUS)["id"]

    def wait(self):
        self.board.worker.pool.submit(lambda: None).result(timeout=35)


class Storage(CenterCase):
    def test_concurrent_start_is_idempotent_and_cancellable(self):
        gate = threading.Event()
        self.board.worker.pool.submit(gate.wait, 15)
        self.addCleanup(gate.set)
        with ThreadPoolExecutor(max_workers=4) as pool:
            ids = set(pool.map(lambda _: self.submit(), range(8)))
        self.assertEqual(len(ids), 1)
        run = ids.pop()
        with self.assertRaises(Conflict):
            self.submit(profile="reference")
        with self.assertRaises(Conflict):
            self.center.discard(self.owner, run)
        self.center.cancel(self.owner, run)
        gate.set()
        self.wait()
        self.assertEqual(self.center.catalog(self.owner)["runs"][0]["status"], "cancelled")
        self.assertFalse(self.center.events)
        with self.assertRaises(Conflict):
            self.center.view(self.owner, run)
        self.center.discard(self.owner, run)
        self.assertEqual(self.center.catalog(self.owner)["runs"], [])

    def test_restart_and_stale_jobs_do_not_attest_a_result(self):
        job = self.submit()
        self.wait()
        path = self.center.root / "records.sqlite3"
        self.board.close()
        db = sqlite3.connect(path)
        with db:
            db.execute("UPDATE runs SET state='running',result=NULL")
        db.close()
        tmp = self.center.root / ".eval-work-stale"
        tmp.mkdir()
        (tmp / "private").write_bytes(b"test")
        self.reopen()
        self.assertFalse(tmp.exists())
        self.assertEqual(self.center.catalog(self.owner)["runs"][0]["status"], "interrupted")
        with self.assertRaises(Conflict):
            self.center.view(self.owner, job)

    def test_missing_prerequisites_and_invalid_profile_do_not_enqueue(self):
        for key, mode in (
            ("grading", "current"),
            ("photos", "current"),
            ("clip", "current"),
            ("service", "unsupported"),
            ("grading", "reference"),
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.submit(key, mode)
        self.assertFalse(self.center.catalog(self.owner)["runs"])

    def test_process_errors_are_generic_and_temporaries_cleaned(self):
        with patch.object(self.center, "_execute", side_effect=RuntimeError("never-return-me")):
            self.submit()
            self.wait()
        catalog = self.center.catalog(self.owner)
        self.assertEqual(catalog["runs"][0]["status"], "failed")
        self.assertNotIn("never-return-me", str(catalog))
        self.assertFalse(list(self.center.root.glob(".eval-work-*")))

    def test_modified_sample_never_runs(self):
        response = self.center.register(self.owner, "test", "r1", "synthetic", text_set(template()))
        with self.center.db:
            self.center.db.execute("UPDATE datasets SET records=?", (b"{}",))
        self.submit(response["id"])
        self.wait()
        self.assertEqual(self.center.catalog(self.owner)["runs"][0]["status"], "failed")

    def test_unsupported_set_name_and_provenance_are_rejected(self):
        for parts in (
            ("t", "v/1", "open"),
            ("<b>", "1", "open"),
            ("t", "1", "unknown"),
            ("t", "1", {}),
        ):
            with self.subTest(parts=parts), self.assertRaises(ValueError):
                self.center.register(self.owner, *parts, text_set(template()))


@unittest.skipUnless(find_spec("werkzeug"), "Optional web components required")
class Endpoints(CenterCase):
    def setUp(self):
        super().setUp()
        from werkzeug.test import Client

        from vdc.workbench.server import Web

        self.app = Web(self.board, self.center.fixtures)
        self.client = Client(self.app)
        self.headers = {"X-VDC-Token": self.app.secret}
        self.login("carol")

    def login(self, user):
        self.headers["X-VDC-Session"] = self.app.logins.enter({"code": self.app.logins.codes[user]})

    def call(self, path="", payload=None, *, data=None):
        return self.client.open(
            API + path,
            base_url=BASE,
            method="POST" if payload is not None or data is not None else "GET",
            headers=self.headers,
            environ_base={"REMOTE_ADDR": "127.0.0.1"},
            json=payload,
            data=data,
        )

    def upload(self, raw=None, media=None, **kwargs):
        cfg = {
            "authorized": True,
            "name": "评测样例",
            "revision": "test1",
            "source": "synthetic",
            **kwargs,
        }
        data = {
            "config": json.dumps(cfg),
            "labels": (io.BytesIO(template() if raw is None else raw), "secret.json"),
        }
        if media is not None:
            data["media"] = (io.BytesIO(media), "hidden.png")
        return self.call("/import", data=data)

    def test_sessions_roles_and_query_constraints_are_checked(self):
        for role in ("alice", "bob"):
            self.login(role)
            for path in ("", "/template", "/failures"):
                self.assertEqual(self.call(path).status_code, 403)
            self.assertEqual(self.upload().status_code, 403)
            self.assertEqual(
                self.call("/run", {"set": "service", "profile": "current"}).status_code, 403
            )
        self.login("carol")
        self.assertEqual(self.call("?owner=alice").status_code, 400)
        self.assertEqual(self.call("/template").json, json.loads(template()))
        self.assertEqual(
            self.call(
                "/run", {"set": "service", "profile": "current", "owner": "alice"}
            ).status_code,
            400,
        )
        self.headers.pop("X-VDC-Session")
        self.assertEqual(self.call().status_code, 401)
        self.headers.pop("X-VDC-Token")
        self.assertEqual(self.call().status_code, 403)

    def test_immutable_import_archive_restore_cleanup_and_no_business_task(self):
        self.assertEqual(self.upload(authorized=False).status_code, 400)
        self.assertEqual(self.upload(b'{"sensitive":"never echo"}').status_code, 400)
        data = self.upload()
        self.assertEqual(data.status_code, 201)
        key = data.json["id"]
        self.assertEqual(self.upload(revision="2").status_code, 409)
        self.assertEqual(
            self.upload(template().replace(b"19900000001", b"19900000002")).status_code, 409
        )
        self.assertEqual(
            self.upload(
                template().replace(b"19900000001", b"19900000002"), revision="2"
            ).status_code,
            201,
        )

        def act(action, confirm=True):
            return self.call("/manage", {"set": key, "action": action, "confirm": confirm})

        self.assertEqual(act("delete").status_code, 409)
        self.assertEqual(act("archive", False).status_code, 400)
        self.assertEqual(act("archive").status_code, 200)
        self.assertEqual(self.call("/run", {"set": key, "profile": "current"}).status_code, 409)
        self.assertEqual(act("restore").status_code, 200)
        response = self.call("/run", {"set": key, "profile": "current"})
        self.assertEqual(response.status_code, 202)
        self.wait()
        run = response.json["id"]
        self.assertEqual(self.call("/view", {"run": run}).status_code, 200)
        self.assertEqual(act("archive").status_code, 200)
        self.assertEqual(self.call("/view", {"run": run}).status_code, 200)
        self.assertEqual(act("delete").status_code, 200)
        self.assertEqual(self.call("/view", {"run": run}).status_code, 404)
        self.assertEqual(self.board.tasks("carol"), [])
        self.assertEqual(self.board.cards, {})
        self.assertEqual((self.center.root / "records.sqlite3").stat().st_mode & 0o077, 0)

    def test_one_owner_cannot_enumerate_read_modify_or_compare_anothers_runs(self):
        k = self.upload().json["id"]
        run = self.submit(k)
        self.wait()
        self.login("david")
        self.assertNotIn(k, self.call().text)
        self.assertNotIn(run, self.call().text)
        own = self.call("/run", {"set": "service", "profile": "current"}).json["id"]
        self.wait()
        for url, payload in (
            ("/run", {"set": k, "profile": "current"}),
            ("/view", {"run": run}),
            ("/view", {"run": own, "base": run}),
            ("/failures", {"run": run}),
            ("/cancel", {"run": run}),
            ("/discard", {"run": run, "confirm": True}),
            ("/manage", {"set": k, "action": "archive", "confirm": True}),
        ):
            with self.subTest(url=url):
                self.assertEqual(self.call(url, payload).status_code, 404)
        self.login("carol")
        self.assertEqual(self.call("/view", {"run": run}).status_code, 200)

    def test_safe_failures_recovery_metrics_and_compare(self):
        ids = []
        for p in ("reference", "current"):
            ids.append(self.submit(profile=p))
            self.wait()
        before, after = ids
        payload = {"run": after, "base": before}
        data = self.call("/view", payload).json
        self.assertNotIn("failures", data["result"])
        self.assertGreater(data["result"]["speed"]["cpu_s"], 0)
        self.assertEqual(data["result"]["speed"]["units"], 117)
        self.assertGreater(data["comparison"]["differences"]["fixed"], 0)
        self.assertEqual(self.call("/view", {"run": after, "base": after}).status_code, 400)
        self.assertEqual(
            self.call("/failures", {**payload, "filters": {"page": 0}}).status_code, 400
        )
        self.assertEqual(
            self.call("/failures", {**payload, "filters": {"owner": "david"}}).status_code, 400
        )
        diff = self.call("/failures", {**payload, "filters": {"group": "fixed"}}).json
        self.assertTrue(diff["items"])
        self.assertTrue(all(item["change"] == "fixed" for item in diff["items"]))
        for content in (str(data), str(diff), self.call().text):
            for private in (
                "1990000",
                "ZZZ900",
                "@example",
                "contact_col",
                "private",
                "secret.json",
            ):
                self.assertNotIn(private, content)
        self.assertFalse(list(self.center.root.glob(".eval-work-*")))
        self.board.close()
        self.reopen()
        self.assertEqual(self.center.view(self.owner, after, base=before), data)

    def test_no_caller_can_supply_paths_or_inject_execution_options(self):
        self.assertEqual(
            self.call(
                "/run", {"set": "service", "profile": "current", "models": "../"}
            ).status_code,
            400,
        )
        self.assertEqual(
            self.call("/run", {"set": "../../x", "profile": "current"}).status_code, 404
        )
        self.assertEqual(self.call("/run", {"set": "service", "profile": "?cmd"}).status_code, 400)
        self.assertEqual(self.upload(b'{"asset_id":"untrusted"}', b"image").status_code, 400)
        self.assertEqual(
            self.call(
                "/manage", {"set": "service", "action": "archive", "confirm": True}
            ).status_code,
            409,
        )

    def test_real_imported_image_checks_frame_and_offers_only_box_geometry(self):
        if not self.app.status["media"]:
            self.skipTest("Offline models required")
        from PIL import Image

        buffer = io.BytesIO()
        Image.new("RGB", (160, 128), (80, 80, 80)).save(buffer, format="PNG")
        image = buffer.getvalue()

        def truth(x):
            return json.dumps(
                {
                    "asset_id": "never-show-this",
                    "frame": 0,
                    "source_sha256": sha(image),
                    "objects": [
                        {"kind": "face", "track_id": "avoid-tracking", "box": [10, 10, x, 32]}
                    ],
                }
            ).encode()

        self.assertEqual(self.upload(truth(35), image + b"!").status_code, 400)
        for n, right in enumerate((35, 175)):
            k = self.upload(truth(right), image, revision="r" + str(n)).json["id"]
            run = self.submit_media(k)
            if n:
                self.assertEqual(self.call("/view", {"run": run}).status_code, 409)
                self.assertEqual(self.call().json["runs"][0]["status"], "failed")
                continue
            view = self.call("/view", {"run": run}).json["result"]
            self.assertEqual(view["metrics"]["face_miss"]["count"], 1)
            self.assertEqual(view["metrics"]["plate_miss"]["total"], 0)
            failures = self.call("/failures", {"run": run}).json
            self.assertEqual(failures["items"][0]["diagram"]["truth"], [["face", 10, 10, 35, 32]])
            for private in ("never-show-this", "avoid-tracking", "hidden.png", "base64"):
                self.assertNotIn(private, str(failures) + str(view))

    def submit_media(self, key):
        result = self.call("/run", {"set": key, "profile": "current"})
        self.assertEqual(result.status_code, 202)
        self.wait()
        return result.json["id"]
