import io
import json
import re
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path

from vdc.workbench.board import Board
from vdc.workbench.samples import EXAMPLE, OVERLAP


def service():
    return {"kind": "service", "authorized": True, "business": "biz01", "compliance": "audit01"}


URL = "http://127.0.0.1:8765"


@unittest.skipUnless(find_spec("werkzeug"), "Optional web dependencies required")
class HttpTests(unittest.TestCase):
    def setUp(self):
        from werkzeug.test import Client

        from vdc.workbench.server import Web

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.board = Board(Path(tmp.name) / "test")
        self.addCleanup(self.board.close)

        class LocalClient(Client):
            def run_wsgi_app(self, environ, buffered=False):
                environ.setdefault("REMOTE_ADDR", "127.0.0.1")
                return super().run_wsgi_app(environ, buffered=buffered)

        self.web = Web(self.board, Path(tmp.name))
        self.client = LocalClient(self.web)
        self.shell = self.client.get("/", base_url=URL)
        self.token = re.search(r'name="vdc-token" content="([^"]+)"', self.shell.text)[1]
        self.headers = {"X-VDC-Token": self.token}
        self.signin("apply01")

    def signin(self, user):
        resp = self.post("/api/login", json={"code": self.web.logins.codes[user]})
        self.assertEqual(resp.status_code, 200)
        self.headers["X-VDC-Session"] = resp.json["session"]

    def test_workspace_shell_and_brand_stay_local(self):
        html = self.shell.text
        self.assertEqual(html.count('class="vdc-sky"'), 1)
        self.assertEqual(html.count('class="vdc-brand"'), 1)
        self.assertNotIn("__VDC_", html)
        self.assertIn('aria-label="工作台导航"', html)
        self.assertIn('role="search"', html)
        self.assertNotIn("<style", html)
        self.assertNotIn("https://", html)
        css = self.get("/static/style.css").text
        self.assertIn(".vdc-sky", css)
        self.assertNotIn("@import", css)
        self.assertNotIn("https://", css)
        self.assertIn("style-src 'self';", self.shell.headers["Content-Security-Policy"])

    def test_role_login_logout_and_static_separation(self):
        self.assertEqual(self.get("/static/portal.html").status_code, 404)
        self.assertEqual(self.get("/api/status").json["me"]["id"], "apply01")
        for code in self.web.logins.codes.values():
            self.assertNotIn(code, self.shell.text)
        self.assertEqual(self.post("/api/logout").status_code, 200)
        self.assertEqual(self.get("/api/tasks").status_code, 401)
        self.headers.pop("X-VDC-Session")
        self.assertEqual(self.get("/api/status").status_code, 401)
        self.assertEqual(self.post("/api/login", json={"code": "biz01"}).status_code, 401)
        self.assertEqual(
            self.post(
                "/api/login", json={"code": self.web.logins.codes["apply01"], "role": "business"}
            ).status_code,
            401,
        )
        self.signin("biz01")
        self.assertEqual(self.get("/api/status").json["assignees"], {})
        self.assertEqual(self.get("/api/sample/service").status_code, 403)
        for name in OVERLAP:
            self.assertEqual(self.get("/api/sample/" + name).status_code, 403)
        self.assertEqual(self.post("/api/tasks").status_code, 403)

    def get(self, url, **extra):
        return self.client.get(url, base_url=URL, headers=self.headers, **extra)

    def post(self, url, **extra):
        return self.client.post(url, base_url=URL, headers=self.headers, **extra)

    def test_read_only_grading_requires_a_session_and_a_local_engine(self):
        self.assertEqual(self.get("/static/grading.js").status_code, 200)
        self.web.status["rules"] = False
        self.assertEqual(self.post("/api/grading", json={"cases": [{}]}).status_code, 503)
        self.post("/api/logout")
        self.assertEqual(self.get("/api/grading").status_code, 401)
        self.assertEqual(self.post("/api/grading", json={"cases": [{}]}).status_code, 401)

    def test_grading_scope_reasons_and_export_are_read_only_across_roles(self):
        if not self.web.status["rules"]:
            self.skipTest("OPA required")
        root = self.board.root
        before = list(root.iterdir())
        request = {
            "cases": [
                {
                    "scene": "road_analysis",
                    "item": "traffic_metrics",
                    "facts": {"full_intersection": True, "over_one_month": True},
                },
                {"scene": "vehicle", "item": "raw_vin", "facts": {"linked_person": True}},
            ]
        }
        for account in ("apply01", "biz01", "audit01"):
            self.signin(account)
            cat = self.get("/api/grading")
            self.assertEqual(cat.status_code, 200)
            self.assertIn("linked_person", cat.json["fields"])
            self.assertEqual(cat.json["derivations"]["domestic_vehicles"], "union")
            response = self.post("/api/grading", json=request)
            self.assertEqual(response.status_code, 200)
            self.assertIn("no-store", response.headers["Cache-Control"])
            data = response.json
            self.assertEqual(data["hit_cases"], [1])
            self.assertEqual(data["pending_cases"], [1, 2])
            self.assertEqual(data["results"][0]["hits"], ["T3"])
            self.assertEqual(data["edition"], cat.json["edition"])
            for token in (
                "完整路口",
                "出境台账负责人",
                "1,000,000",
                data["rule_hash"],
                "待补证",
                "不能据此",
            ):
                self.assertIn(token, data["markdown"])
            self.assertEqual(self.get("/api/tasks").json["tasks"], [])
        self.assertEqual(self.post("/api/grading", data="{}").status_code, 415)
        bad = self.post("/api/grading", json={"cases": [{"private": "secret.log"}]})
        self.assertEqual(bad.status_code, 400)
        self.assertNotIn("secret", bad.text)
        self.assertEqual(
            self.post(
                "/api/grading", data='{"cases":[],"cases":[{}]}', content_type="application/json"
            ).status_code,
            400,
        )
        self.assertEqual(self.post("/api/grading", json={"cases": ["x" * 135000]}).status_code, 413)
        self.assertEqual(before, list(root.iterdir()))

    def test_field_check_is_applicant_only_authorized_and_creates_no_receipt_or_task(self):
        raw = EXAMPLE.replace("车架号".encode(), b"vehicle_id")
        root = self.board.root
        before = list(root.iterdir())

        def check(**overrides):
            config = {"authorized": True, "kind": "service", **overrides}
            return self.post(
                "/api/fields",
                data={
                    "config": json.dumps(config),
                    "sheet": (io.BytesIO(raw), "private.csv"),
                },
            )

        self.assertEqual(check(authorized=False).status_code, 400)
        self.assertEqual(check(parent="other").status_code, 400)
        self.assertEqual(check(kind="video").status_code, 400)
        result = check()
        self.assertEqual(result.status_code, 200)
        self.assertIn("no-store", result.headers["Cache-Control"])
        self.assertEqual(result.json["proposal"]["column"], 2)
        self.assertNotRegex(result.text, "private|199000|ZZZ900|示例市")
        self.assertEqual(check(vin_definition=result.json["proposal"]).json["status"], "READY")
        self.assertEqual(self.get("/api/tasks").json["tasks"], [])
        self.assertEqual(before, list(root.iterdir()))
        for account in ("biz01", "audit01"):
            self.signin(account)
            self.assertEqual(check().status_code, 403)

    def test_direct_intake_returns_only_the_ambiguous_field_for_confirmation(self):
        raw = EXAMPLE.replace("车架号".encode(), b"vehicle_id")
        before = list(self.board.root.iterdir())

        def submit(data=raw, **options):
            return self.post(
                "/api/tasks",
                data={
                    "config": json.dumps({**service(), **options}),
                    "sheet": (io.BytesIO(data), "private.csv"),
                },
            )

        self.assertEqual(submit(authorized=False).status_code, 400)
        review = submit()
        self.assertEqual(review.status_code, 200)
        self.assertNotIn("id", review.json)
        self.assertNotRegex(review.text, "private|199000|ZZZ900|示例市")
        field = review.json["field_review"]
        self.assertEqual(field["status"], "NEEDS_REVIEW")
        self.assertEqual(field["proposal"]["column"], 2)
        self.assertEqual(field["issue_count"], 1)
        self.assertEqual(before, list(self.board.root.iterdir()))
        self.assertEqual(self.get("/api/tasks").json["tasks"], [])
        changed = raw.replace(b"Test-A", b"Test-C")
        self.assertEqual(submit(changed, vin_definition=field["proposal"]).status_code, 400)
        created = submit(vin_definition=field["proposal"])
        self.assertEqual(created.status_code, 202)
        self.board.wait(created.json["id"], 10)
        self.assertEqual(self.get("/api/tasks/" + created.json["id"]).json["state"], "SCOPE")

    def test_origin_token_host_and_static_boundaries(self):
        self.assertEqual(self.shell.status_code, 200)
        self.assertIn("no-store", self.shell.headers["Cache-Control"])
        self.assertIn("frame-ancestors 'none'", self.shell.headers["Content-Security-Policy"])
        self.assertEqual(self.client.get("/api/tasks", base_url=URL).status_code, 403)
        self.assertEqual(
            self.client.get("/", base_url="http://untrusted.test:8765").status_code, 403
        )
        self.assertEqual(
            self.get("/api/tasks", environ_overrides={"REMOTE_ADDR": "192.0.2.1"}).status_code, 403
        )
        self.assertEqual(
            self.get(
                "/api/tasks", environ_overrides={"HTTP_ORIGIN": "https://untrusted.test"}
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get("/api/tasks", base_url=URL, headers={"X-VDC-Token": "bad"}).status_code,
            403,
        )
        for url in (
            "/source",
            "/../vdc/cli.py",
            "/work/workbench",
            "/static/../server.py",
            "/api/export",
            "/api/tasks/fake/../../source",
        ):
            self.assertEqual(self.get(url).status_code, 404)
        for url in (
            "/static/app.js",
            "/static/navigation.js",
            "/static/style.css",
            "/static/shell.css",
            "/static/review.js",
            "/static/inspection.js",
            "/static/fields.js",
            "/static/history.js",
        ):
            r = self.get(url)
            self.assertEqual(r.status_code, 200)
            self.assertNotIn(self.token, r.text)
        self.assertEqual(self.get("/api/tasks").json["tasks"], [])
        self.assertEqual(self.get("/api/sample/service").data, EXAMPLE)
        for name, content in OVERLAP.items():
            self.assertEqual(self.get("/api/sample/" + name).data, content)
        self.assertTrue(self.get("/api/status").json["local"])

    def test_poll_merges_visibility_and_current_task_without_invalidating_detail_access(self):
        key = self.post(
            "/api/tasks",
            data={"config": json.dumps(service()), "sheet": (io.BytesIO(EXAMPLE), "test.csv")},
        ).json["id"]
        self.board.wait(key, 10)
        poll = "/api/tasks?current=" + key
        detail = "/api/tasks/" + key
        response = self.get(poll).json
        self.assertEqual(response["current"]["id"], key)
        self.assertEqual(response["current"]["seq"], response["tasks"][0]["seq"])
        self.assertIsNone(
            self.get(poll + "&after=" + str(response["current"]["seq"])).json["current"]
        )
        for query in (
            "?current=no",
            "?after=1",
            "?current=" + key + "&current=" + key,
            "?current=" + key + "&after=xyz",
            "?current=" + key + "&after=1&after=0",
        ):
            self.assertEqual(self.get("/api/tasks" + query).status_code, 400)
        self.signin("audit01")
        self.assertEqual(self.get(detail).status_code, 404)
        self.assertEqual(self.get(poll).json, {"tasks": [], "current": None})
        self.assertEqual(self.get(poll.replace(key, "vdc-000000000000")).json, self.get(poll).json)
        self.signin("biz01")
        visible = self.get(poll).json["current"]
        scope = {"seq": visible["seq"], "revision": None, "decision": "reject", "reason": "scope"}
        self.assertEqual(self.post(detail + "/scope", json=scope).status_code, 200)
        closed = self.get(poll + "&after=" + str(visible["seq"])).json
        self.assertEqual(closed["current"]["state"], "RETURNED")
        self.assertNotIn("events", closed["tasks"][0])
        self.signin("apply01")
        self.assertEqual(
            self.post(
                detail + "/purge",
                json={"confirm": key, "revision": None, "seq": closed["current"]["seq"]},
            ).status_code,
            200,
        )
        self.signin("biz01")
        self.assertEqual(self.get(poll).json, {"tasks": [], "current": None})
        self.assertEqual(self.get(detail).status_code, 404)

    def test_upload_defaults_to_automatic_when_opa_available_with_explicit_opt_out(self):
        for enabled in (self.web.status["rules"], False):
            self.web.status["rules"] = enabled
            response = self.post(
                "/api/tasks",
                data={"config": json.dumps(service()), "sheet": (io.BytesIO(EXAMPLE), "auto.csv")},
            )
            self.assertEqual(response.status_code, 202)
            key = response.json["id"]
            self.board.wait(key, 10)
            item = self.get("/api/tasks/" + key).json
            self.assertEqual(item["rules"], enabled)
            self.assertEqual(item["plan"]["classification"]["kind"], "service")
            if enabled:
                self.assertEqual(item["plan"]["grading_scope"]["item"], "原始 VIN")
            else:
                self.assertNotIn("grading_scope", item["plan"])

    def test_generic_file_upload_routes_one_kind_but_never_bypasses_content_checks(self):
        config = {**service(), "kind": "auto"}

        def post(body, name):
            return self.post(
                "/api/tasks", data={"config": json.dumps(config), "file": (io.BytesIO(body), name)}
            )

        success = post(EXAMPLE, "private.CSV")
        self.assertEqual(success.status_code, 202)
        self.assertEqual(success.json["kind"], "service")
        self.assertEqual(post(b"bad", "private.csv").status_code, 400)
        self.assertEqual(post(EXAMPLE, "private.exe").status_code, 400)
        self.assertNotIn("private", str(self.get("/api/tasks").json))
        bad = self.post(
            "/api/tasks",
            data={
                "config": json.dumps(config),
                "file": [(io.BytesIO(EXAMPLE), "private.csv"), (io.BytesIO(b"x"), "private.jpg")],
            },
        )
        self.assertEqual(bad.status_code, 400)

    def test_real_http_contract_and_safe_failures(self):
        response = self.post(
            "/api/tasks",
            data={
                "config": json.dumps(service() | {"rules": False}),
                "sheet": (io.BytesIO(EXAMPLE), "../../sensitive.csv"),
            },
        )
        self.assertEqual(response.status_code, 202)
        key = response.json["id"]
        url = "/api/tasks/" + key
        self.board.wait(key, 10)
        item = self.get(url).json
        self.assertEqual(item["state"], "SCOPE")
        payload = {
            "seq": item["seq"],
            "revision": None,
            "decision": "approve",
            "confirmed": True,
        }
        self.assertEqual(self.post(url + "/scope", json=payload).status_code, 403)
        self.signin("audit01")
        self.assertEqual(self.get(url).status_code, 404)
        self.assertEqual(self.get("/api/tasks").json["tasks"], [])
        self.signin("biz01")
        self.assertTrue(self.get(url).json["mine"])
        self.assertEqual(
            self.post(url + "/scope", json=payload | {"actor": "apply01"}).status_code, 403
        )
        self.assertTrue(self.post(url + "/scope", json=payload).status_code < 300)
        self.assertEqual(self.post(url + "/scope", json=payload).status_code, 409)
        self.board.wait(key, 10)
        item = self.get(url).json
        self.assertEqual(item["state"], "BUSINESS")
        self.assertNotIn("sensitive.csv", str(item))
        self.assertNotIn("19900000001", str(item))
        self.assertNotIn(str(self.board.root), str(item))
        self.assertEqual(self.get(url + "/preview").status_code, 405)
        self.assertEqual(
            self.post(url + "/review", data=b"{}", content_type="text/plain").status_code, 415
        )
        self.assertEqual(
            self.post(url + "/review", data=b"{}", content_type="application/json").status_code, 409
        )
        self.assertEqual(self.post(url + "/export", json=payload).status_code, 404)
        self.assertEqual(self.get("/api/tasks").json["tasks"][0]["id"], key)

    def test_reject_spoofed_uploads_duplicate_fields_and_invalid_json(self):
        for data in (
            {"config": json.dumps(service()), "sheet": (io.BytesIO(b"secret"), "secret.exe")},
            {"config": [json.dumps(service())] * 2, "sheet": (io.BytesIO(EXAMPLE), "secret.csv")},
            {
                "config": json.dumps(service()),
                "path": "secret",
                "sheet": (io.BytesIO(EXAMPLE), "secret.csv"),
            },
            {"config": json.dumps(service()), "sheet": (io.BytesIO(b"secret"), "secret.csv")},
            {
                "config": '{"actor":"secret","actor":"dup"}',
                "sheet": (io.BytesIO(EXAMPLE), "secret.csv"),
            },
        ):
            res = self.post("/api/tasks", data=data)
            self.assertEqual(res.status_code, 400)
            self.assertNotIn("secret", res.text)
        self.assertEqual(self.board.tasks("apply01"), [])
