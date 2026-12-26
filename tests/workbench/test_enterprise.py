"""Enterprise approvals and statistics operate under different permissions."""

import io
import json
import os
import shutil
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path

from vdc.files import parse_json
from vdc.grading.cumulative import today
from vdc.rule_history import replay
from vdc.workbench.access import Denied, Hidden, Roster
from vdc.workbench.board import Board
from vdc.workbench.intake import Upload
from vdc.workbench.records import Conflict
from vdc.workbench.samples import example

from .test_history import MEDIA, confirm, fleet, identity, orders
from .test_intake import sheet

OPA = shutil.which("opa")


def registry():
    return {
        "applicant": ["jia", "yi", "bing", "ding"],
        "business": ["biz1", "biz2", "biz3"],
        "compliance": ["audit1", "audit2", "audit3", "audit4"],
        "enterprise": {
            "id": "motor",
            "departments": {
                "svc": {"name": "售后", "applicants": ["jia", "ding"], "business": ["biz1"]},
                "lab": {"name": "研发", "applicants": ["yi"], "business": ["biz2"]},
                "other": {"name": "独立部门", "applicants": ["bing"], "business": ["biz3"]},
            },
            "scopes": {
                "joint": {
                    "name": "联合核查",
                    "departments": ["svc", "lab"],
                    "readers": ["yi"],
                    "compliance": ["audit1", "audit2"],
                    "near_percent": 75,
                    "limits": {
                        "vehicles": 4,
                        "domestic_people": 3,
                        "outbound_ytd_people": 3,
                        "domestic_vehicles": 3,
                        "source_images": 2,
                        "source_real_hours": 0.0005,
                    },
                },
                "separate": {
                    "name": "另一授权",
                    "departments": ["lab", "other"],
                    "compliance": ["audit3"],
                },
            },
        },
    }


def request(who, scope="joint", **extra):
    biz = {"jia": "biz1", "yi": "biz2", "ding": "biz1", "bing": "biz3"}[who]
    return {
        "kind": "service",
        "authorized": True,
        "scope": scope,
        "business": biz,
        "compliance": "audit1" if scope == "joint" else "audit3",
        "rules": False,
        **extra,
    }


class GrantTests(unittest.TestCase):
    def test_profiles_release_only_assignable_staff_and_own_scope(self):
        roster = Roster(registry())
        self.assertFalse(roster.profile("biz1").get("alerts"))
        self.assertFalse(roster.profile("audit4").get("alerts"))
        self.assertTrue(roster.profile("audit2")["alerts"])
        profile = roster.profile("jia")
        self.assertEqual(
            profile["assignees"], {"business": ["biz1"], "compliance": ["audit1", "audit2"]}
        )
        self.assertEqual(profile["enterprise"]["department"], "售后")
        self.assertEqual([s["id"] for s in profile["enterprise"]["scopes"]], ["joint"])
        self.assertFalse(profile["enterprise"]["scopes"][0]["read_totals"])
        self.assertTrue(roster.profile("yi")["enterprise"]["scopes"][0]["read_totals"])
        for x in ("另一授权", "bing", "biz2", "audit3", "yi", "limits", "readers"):
            self.assertNotIn(x, str(profile))
        self.assertNotIn("enterprise", roster.profile("audit1"))
        self.assertNotIn("alerts", Roster().profile("audit01"))

    def test_malformed_or_overbroad_grants_fail_closed(self):
        for field, value in (
            ("departments", ["svc", "missing"]),
            ("readers", ["bing"]),
            ("readers", ["biz1"]),
            ("compliance", ["jia"]),
            ("compliance", []),
            ("near_percent", 0),
            ("near_percent", True),
            ("near_percent", 100),
            ("limits", {"unknown": 5}),
            ("limits", {"domestic_people": False}),
            ("limits", {"source_images": 1.3}),
            ("limits", {"source_real_hours": float("inf")}),
            ("limits", {"vehicles": 0}),
            ("departments", ["lab", "lab"]),
            ("name", "<b>test</b>"),
            ("grant_all", True),
        ):
            cfg = registry()
            cfg["enterprise"]["scopes"]["joint"][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                Roster(cfg)
        for field, value in (("id", "a:b"), ("scopes", {}), ("departments", {})):
            cfg = registry()
            cfg["enterprise"][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                Roster(cfg)
        for role, value in (
            ("applicants", ["jia", "yi"]),
            ("business", ["audit2"]),
            ("applicants", ["yi", "YI"]),
        ):
            cfg = registry()
            cfg["enterprise"]["departments"]["lab"][role] = value
            with self.subTest(role=role), self.assertRaises(ValueError):
                Roster(cfg)


class EnterpriseCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.start(registry())

    def start(self, cfg):
        if hasattr(self, "board"):
            self.board.close()
        self.board = Board(
            self.root,
            roster=Roster(cfg),
            models=Path(os.environ.get("VDC_MODEL_DIR", ".tools/models")),
        )
        self.addCleanup(self.board.close)

    def send(self, who="jia", pairs=((1, 1), (2, 2)), *, files=None, ready=True, **config):
        submitted = self.board.submit(request(who, **config), files or orders(*pairs), user=who)
        key = submitted["id"]
        self.board.wait(key, 45)
        data = self.board.detail(key, who)
        self.assertEqual(data["state"], "SCOPE")
        if not ready:
            return data
        return self.run_task(data)

    def run_task(self, data):
        self.act(data, data["handlers"]["business"], "scope", decision="approve", confirmed=True)
        return self.wait(data)

    def wait(self, data):
        self.board.wait(data["id"], 45)
        return self.board.detail(data["id"], data["actor"])

    def act(self, data, who, operation, **args):
        return self.board.action(
            data["id"],
            operation,
            {"seq": data["seq"], "revision": data["revision"], **args},
            user=who,
        )

    def report(self, who="audit2", scope="joint", scene="service", exercise=False):
        return next(
            i
            for i in self.board.alerts(who)["groups"]
            if i["scope"] == scope and i["scene"] == scene and i["exercise"] == exercise
        )


class GrantUseTests(EnterpriseCase):
    def test_server_binds_enterprise_and_department_and_blocks_spoofing(self):
        for changes in (
            {"scope": "separate", "compliance": "audit3"},
            {"scope": None},
            {"scope": []},
            {"business": "biz2"},
            {"compliance": "audit3"},
            {"department": "lab"},
            {"authority": {}},
            {"population": {"scope": "joint"}},
            {"population": {"group": 1}},
            {"population": {"group": 0}},
            {"population": {"authority": {"org": "motor", "scope": "joint", "department": "lab"}}},
            {"actor": "yi"},
            {"org": "other"},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.board.submit(request("jia", **changes), orders((1, 1)), user="jia")
        cfg = request("jia")
        del cfg["scope"]
        with self.assertRaises(Denied):
            self.board.submit(cfg, orders((1, 1)), user="jia")
        self.assertEqual(self.board.tasks("jia"), [])
        task = self.send(ready=False)
        auth = {"org": "motor", "scope": "joint", "department": "svc"}
        self.assertEqual(task["authority"], auth)
        self.assertEqual(task["events"][0]["authority"], auth)
        self.assertEqual(task["plan"]["population"]["authority"], auth)
        self.assertNotIn("history", task)
        for user in ("yi", "ding", "biz2", "audit1", "audit2", "audit3"):
            with self.assertRaises(Hidden):
                self.board.detail(task["id"], user)
        self.assertEqual(self.board.detail(task["id"], "biz1")["allowed"], ["scope"])

    def test_enterprise_assignment_does_not_transfer_when_directory_changes(self):
        first = self.send()
        cfg = registry()
        cfg["enterprise"]["id"] = "unrelated"
        self.start(cfg)
        for user in ["jia", "biz1"]:
            self.assertEqual(self.board.tasks(user), [])
            with self.assertRaises(Hidden):
                self.board.detail(first["id"], user)
        self.assertEqual(self.board.missing_assignments(), 1)
        cfg = registry()
        cfg["enterprise"]["scopes"]["joint"]["compliance"] = ["audit2"]
        self.start(cfg)
        with self.assertRaises(Hidden):
            self.act(first, "biz1", "preview", table="orders")
        self.start({k: v for k, v in registry().items() if k != "enterprise"})
        self.assertFalse(self.board.tasks("jia"))
        self.start(registry())
        self.assertEqual(self.board.detail(first["id"], "jia")["revision"], first["revision"])

    def test_reapplication_cannot_move_history_or_leak_another_scope(self):
        first = self.send("yi", ready=False)
        returned = self.act(first, "biz2", "scope", decision="reject", reason="scope")
        with self.assertRaises(Conflict):
            self.board.submit(
                request("yi", scope="separate"), orders((1, 1)), user="yi", parent=first["id"]
            )
        same = self.board.submit(
            request("yi", compliance="audit2"), orders((1, 1)), user="yi", parent=returned["id"]
        )
        self.board.wait(same["id"], 45)
        self.assertEqual(self.board.detail(same["id"], "yi")["authority"], first["authority"])


class EnterpriseHistoryTests(EnterpriseCase):
    def test_applicant_access_requires_read_grant_and_confirmed_processing(self):
        a = self.send()
        self.assertNotIn("history", a)
        b = self.send("yi", ((2, 2), (3, 3)), ready=False)
        self.assertNotIn("history", b)
        done = self.run_task(b)
        scope = done["history"]
        self.assertTrue(scope["enterprise"])
        self.assertEqual(scope["batches"], 2)
        self.assertEqual(scope["rows"]["vehicles"]["total"], 3)
        self.assertEqual(scope["rows"]["domestic_people"]["total"], 3)
        for field in ("links", "cohort", "departments", "members", "annual_batches"):
            self.assertNotIn(field, scope)
        for row in scope["rows"].values():
            for field in ("before", "current", "overlap", "added"):
                self.assertNotIn(field, row)
        for private in [a["id"], "ZZZ900", identity(1), "jia", "biz1"]:
            self.assertNotIn(private, str(done))
        self.assertNotIn("history", self.board.detail(b["id"], "biz2"))
        self.assertEqual([x["id"] for x in self.board.tasks("yi")], [b["id"]])
        self.assertFalse(self.board.tasks("audit2"))
        for user in ("yi", "ding", "biz2", "audit1", "audit2"):
            with self.assertRaises(Hidden):
                self.board.detail(a["id"], user)

    @unittest.skipUnless(OPA, "requires local OPA")
    def test_cross_department_adoption_is_server_bound_rechecked_and_minimal(self):
        registration = {"outbound": "internal"}
        a = self.send(population=registration, rules=True)
        self.assertNotIn("batch_offer", a)
        with self.assertRaises(Denied):
            self.act(a, "jia", "supplement", facts={}, use_batch=True)
        first = self.send("yi", ((2, 2), (3, 3)), rules=True, population=registration)
        old = confirm(first, domestic_people="total", outbound_ytd_people="total")
        with self.assertRaises(Denied):
            self.act(a, "jia", "supplement", facts={}, use_history=old)
        with self.assertRaises(Denied):
            self.act(first, "yi", "supplement", facts={}, use_batch=True)
        self.send("ding", ((3, 3), (4, 4)), population=registration)
        with self.assertRaises(Conflict):
            self.act(first, "yi", "supplement", facts={}, use_history=old)
        new = self.board.detail(first["id"], "yi")
        self.assertEqual(new["history"]["rows"]["domestic_people"]["options"], {"total": 4})
        self.assertEqual(new["history"]["rows"]["outbound_ytd_people"]["options"], {"total": 0})
        self.act(new, "yi", "supplement", facts={}, use_history=confirm(new, **old["choices"]))
        scoped = self.wait(new)
        self.assertNotIn("history", scoped)
        data = self.run_task(scoped)
        self.assertEqual(data["state"], "BUSINESS")
        self.assertFalse(data["history"]["changed"])
        for channel in ("source", "candidate"):
            raw = data["grading"][channel]
            self.assertIn("企业授权范围 joint", str(raw))
            self.assertIn("合计 4 人", str(raw))
            self.assertNotIn("跨批重复", str(raw))
            self.assertNotIn(a["id"], str(raw))
        self.assertEqual(replay(self.board.engine(first["id"]))["state"], "MATCH")
        self.assertNotIn("history", self.board.detail(first["id"], "biz2"))
        self.assertFalse(self.board.tasks("audit2"))
        for user in ("biz2", "audit1"):
            owned = self.board.detail(first["id"], user)
            for table in ("vehicles", "orders", "faults"):
                self.act(owned, user, "preview", table=table)
            self.act(owned, user, "review", decision="approve", checks=owned["checks"])
        approved = self.board.detail(first["id"], "yi")
        archived = self.act(approved, "yi", "archive")
        report = self.act(archived, "yi", "report")["markdown"]
        self.assertIn("企业授权范围 joint", report)
        for value in [identity(1), "ZZZ900", "jia", a["id"], "跨批重复", old["token"]]:
            self.assertNotIn(value, report)
        self.send("jia", ((5, 5),))
        self.assertEqual(self.act(archived, "yi", "report")["markdown"], report)

    def test_private_tasks_cannot_join_a_named_grant_even_for_their_owner(self):
        self.start({k: v for k, v in registry().items() if k != "enterprise"})
        cfg = request("yi")
        del cfg["scope"]
        old = self.board.submit(cfg, orders((7, 7)), user="yi")
        old = self.run_task(self.wait(old))
        self.start(registry())
        d = self.send("yi", ((1, 1),))
        self.assertEqual(d["history"]["batches"], 1)
        self.assertEqual(self.board.detail(old["id"], "yi")["history"]["batches"], 1)
        self.assertEqual(self.report()["batches"], 1)

    def test_tampered_or_missing_authority_never_becomes_a_personal_task(self):
        d = self.send("yi")
        task = self.board.cards[d["id"]]
        for update in (
            {"authority": None},
            {"authority": {**d["authority"], "scope": "separate"}},
            {"handlers": {**d["handlers"], "applicant": "jia"}},
            {"actor": "jia"},
        ):
            state = task.meta
            try:
                task.meta = {**state, **update}
                for user in ("jia", "yi", "biz2"):
                    self.assertFalse(self.board.tasks(user))
                    with self.assertRaises(Hidden):
                        self.board.detail(d["id"], user)
            finally:
                task.meta = state

    @unittest.skipUnless(OPA, "requires local OPA")
    def test_removing_read_grant_invalidates_existing_offer(self):
        self.send()
        d = self.send("yi", rules=True)
        claim = confirm(d, domestic_people="total")
        cfg = registry()
        del cfg["enterprise"]["scopes"]["joint"]["readers"]
        self.start(cfg)
        self.assertNotIn("history", self.board.detail(d["id"], "yi"))
        with self.assertRaises(Denied):
            self.act(d, "yi", "supplement", facts={}, use_history=claim)


class ComplianceAlertsTests(EnterpriseCase):
    def test_threshold_uses_exact_video_duration_before_display_rounding(self):
        from fractions import Fraction
        from unittest.mock import patch

        from vdc.grading.cumulative import Batch
        from vdc.workbench.monitor import Totals, overview

        grants = self.board.roster.enterprise.monitored("audit2")
        grouped = {("joint", "product_test", False): []}
        for seconds, expected in (
            (Fraction(7200000) - Fraction(1, 10**10), "near"),
            (Fraction(7200000), "reached"),
        ):
            sample = Batch("video", video=("v", seconds))
            with patch.object(self.board.history, "collect", return_value=([sample], set(), 0)):
                data = overview(self.board.history, grants, grouped, today(), Totals())
            json.dumps(data)
            line = data["groups"][0]["rows"]["source_real_hours"]["rule"]
            self.assertEqual(line["level"], expected)
            self.assertEqual(line["remaining"] > 0, expected == "near")

    def test_no_cross_task_access_alerts_are_explicit_per_scope_and_compliance_only(self):
        for user in ("jia", "yi", "biz1", "biz2", "audit4", "someone"):
            with self.assertRaises(Denied):
                self.board.alerts(user)
        first = self.send(population={"outbound": today().isoformat()})
        pending = self.send(
            "yi", ((2, 2), (3, 3)), ready=False, population={"outbound": today().isoformat()}
        )
        self.assertEqual(self.report()["batches"], 1)
        latest = self.run_task(pending)
        self.send("bing", ((4, 4),), scope="separate")
        self.send("yi", ((3, 3),), scope="separate")
        view = self.board.alerts("audit2")
        self.assertEqual(len(view["groups"]), 1)
        self.assertEqual(view["counts"]["reached"], 2)
        self.assertEqual(view["counts"]["near"], 1)
        r = self.report()
        self.assertEqual(r["departments"], 2)
        self.assertEqual(r["batches"], 2)
        self.assertEqual(r["rows"]["vehicles"]["value"], 3)
        self.assertEqual(r["rows"]["vehicles"]["level"], "near")
        for key in ("domestic_people", "outbound_ytd_people"):
            self.assertEqual(r["rows"][key]["value"], 3)
            self.assertEqual(r["rows"][key]["level"], "reached")
        self.assertEqual(self.report("audit3", "separate")["rows"]["vehicles"]["value"], 2)
        self.assertEqual(self.board.tasks("audit2"), [])
        with self.assertRaises(Hidden):
            self.act(latest, "audit2", "preview", original=True, table="orders")
        for value in (
            first["id"],
            latest["id"],
            "ZZZ900",
            identity(1),
            "jia",
            "biz1",
            "audit1",
            "actor",
            "handlers",
            "receipt",
            "token",
            "links",
            "before",
            "overlap",
            "separate",
            "另一授权",
        ):
            self.assertNotIn(value, str(view))
        self.start(registry())
        self.assertEqual(self.report(), r)

    def test_partial_yearly_windows_and_withdrawal_recompute_without_changing_history(self):
        day = today()
        self.send(population={"outbound": f"{day.year - 1}-12-31"})
        second = self.send("yi", ((2, 2), (3, 3)), population={"outbound": day.isoformat()})
        rows = self.report()["rows"]
        self.assertEqual(rows["domestic_people"]["value"], 3)
        self.assertEqual(rows["outbound_ytd_people"]["value"], 2)
        current = self.send("jia", ((4, 4),))
        row = self.report()["rows"]["outbound_ytd_people"]
        self.assertTrue(row["uncertain"])
        self.assertEqual(row["level"], "review")
        returned = self.act(current, "biz1", "review", decision="reject", reason="scope")
        self.assertEqual(self.report()["rows"], rows)
        self.act(returned, "jia", "purge", confirm=current["id"])
        self.assertEqual(self.report()["batches"], 2)
        self.assertEqual(self.board.detail(second["id"], "yi")["revision"], second["revision"])

    def test_aggregate_rechecks_bytes_and_flags_corrupted_tasks_instead_of_false_clear(self):
        a = self.send()
        b = self.send("yi", ((3, 3),))
        snap = self.board.cards[b["id"]].path.read_bytes()
        self.assertEqual(self.report()["rows"]["domestic_people"]["level"], "reached")
        f = self.board.source(a["id"]) / "orders.csv"
        f.write_bytes(f.read_bytes().replace(b"1.0", b"2.0"))
        group = self.report()
        self.assertEqual(group["unverified"], 1)
        self.assertTrue(all(r["uncertain"] for r in group["rows"].values()))
        self.assertFalse(any(r["level"] == "below" for r in group["rows"].values()))
        self.assertEqual(self.board.cards[b["id"]].path.read_bytes(), snap)
        self.assertEqual(self.board.detail(a["id"], "jia")["state"], "INVALID")
        self.assertEqual(self.report()["unverified"], 1)
        self.assertFalse(
            self.board.detail(b["id"], "yi")["history"]["rows"]["domestic_people"]["options"]
        )

    def test_sample_cohort_cannot_raise_a_live_warning(self):
        self.send()
        for name, user in (("orders-a", "jia"), ("orders-b", "yi")):
            _, data = example(name, Path())
            self.send(user, files=sheet(data))
        result = self.board.alerts("audit1")
        self.assertEqual(self.report(exercise=True)["batches"], 2)
        self.assertEqual(self.report()["batches"], 1)
        self.assertEqual(result["counts"]["reached"], 0)
        self.assertEqual(result["demo_counts"]["reached"], 1)

    def test_unedited_download_template_stays_out_of_enterprise_counts(self):
        first = self.send("yi", files=sheet(example("service", Path())[1]))
        self.assertTrue(first["plan"]["population"].get("exercise"))
        self.assertEqual(
            self.board.alerts("audit2")["counts"], {"near": 0, "reached": 0, "review": 0}
        )
        self.assertEqual(self.report(exercise=True)["rows"]["vehicles"]["value"], 2)
        normal = self.send("yi", ((1, 1),))
        self.assertEqual(normal["history"]["rows"]["vehicles"]["total"], 1)
        self.assertEqual(self.report()["batches"], 1)

    @unittest.skipUnless(MEDIA, "local models required")
    def test_fleet_and_same_content_repeats_across_two_departments_and_scenes(self):
        def capture(kind, who, vehicles, scene="perception"):
            ext, data = example(kind, Path(os.getenv("VDC_FIXTURES")))
            return self.send(
                who,
                kind=kind,
                scene=scene,
                files=[Upload("media", "f." + ext, io.BytesIO(data)), fleet(*vehicles)],
            )

        img = capture("image", "jia", (1, 2))
        capture("image", "yi", (1, 2, 3))
        capture("video", "jia", (1, 2))
        capture("video", "yi", (2, 3))
        capture("image", "yi", (4, 5), "product_test")
        view = self.report(scene="perception")
        self.assertEqual(view["batches"], 4)
        self.assertEqual(view["departments"], 2)
        self.assertEqual(view["rows"]["domestic_vehicles"]["value"], 3)
        self.assertEqual(view["rows"]["domestic_vehicles"]["level"], "reached")
        item = view["rows"]["source_images"]
        self.assertEqual((item["value"], item["unique"], item["level"]), (2, 1, "reached"))
        video = view["rows"]["source_real_hours"]
        self.assertAlmostEqual(video["value"] * 3600, 2)
        self.assertAlmostEqual(video["unique"] * 3600, 1)
        self.assertTrue(video["uncertain"])
        self.assertEqual(self.report(scene="product_test")["rows"]["domestic_vehicles"]["value"], 2)
        reviews = [t for t in self.board.tasks("audit1") if t["kind"] == "scale"]
        self.assertEqual(len(reviews), 3)
        self.assertEqual(
            {t["metric"] for t in reviews},
            {"source_images", "source_real_hours", "domestic_vehicles"},
        )
        for item in reviews:
            self.assertTrue(item["mine"])
            self.assertEqual(item["scene"], "perception")
            info = self.board.detail(item["id"], "audit1")
            self.assertEqual(info["current"]["row"], view["rows"][item["metric"]])
            self.assertEqual(info["trigger"]["lines"], ["internal"])
        self.assertFalse(self.board.tasks("audit2"))
        history = self.board.scale_audit("audit1", {"scene": "perception"})
        self.assertEqual(history["total"], 3)
        self.assertEqual(self.board.scale_audit("audit1", {"scene": "product_test"})["total"], 0)
        report = self.board.audit_report("audit1", {k: history[k] for k in ("filters", "snapshot")})
        for phrase in (
            "联网运行 · 车路感知",
            "图片数量",
            "视频时长",
            "境内采集车",
            "唯一内容",
            "待核实",
        ):
            self.assertIn(phrase, report["markdown"])
        for forbidden in ("ZZZ900", "vin.csv", img["id"], "产品测试", "audit1"):
            self.assertNotIn(forbidden, report["markdown"])
        job = parse_json(self.board.cards[img["id"]].job.read_bytes())
        for key in (img["id"], job["population"]["fleet"]["members"][0], "ZZZ900", "applicant"):
            self.assertNotIn(key, str(view))


@unittest.skipUnless(find_spec("werkzeug"), "optional web dependency")
class EnterpriseAPITests(EnterpriseCase):
    def setUp(self):
        super().setUp()
        from werkzeug.test import Client

        from vdc.workbench.server import Web

        self.web = Web(self.board, self.root)
        self.client = Client(self.web)

    def call(self, user, method="GET", path="alerts", **kwargs):
        headers = {"X-VDC-Token": self.web.secret}
        if user:
            headers["X-VDC-Session"] = self.web.logins.enter({"code": self.web.logins.codes[user]})
        return self.client.open(
            "/api/" + path,
            base_url="http://127.0.0.1:8765",
            environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            method=method,
            headers=headers,
            **kwargs,
        )

    def test_summary_endpoint_requires_login_grant_and_no_selectors(self):
        record = self.send()
        self.assertEqual(self.call(None).status_code, 401)
        for user in ("jia", "yi", "biz1", "audit4"):
            self.assertEqual(self.call(user).status_code, 403)
        self.assertEqual(
            self.call("audit1", "POST", json={"limits": {"vehicles": 1}}).status_code, 405
        )
        for query in ("?scope=separate", "?user=audit3", "?all=true"):
            self.assertEqual(self.call("audit1", path="alerts" + query).status_code, 400)
        response = self.call("audit2")
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertNotIn("separate", response.text)
        self.assertNotIn(record["id"], response.text)
        self.assertEqual(response.json["groups"][0]["rows"]["vehicles"]["value"], 2)
        self.assertEqual(self.call("audit2", path="tasks/" + record["id"]).status_code, 404)
        self.assertEqual(self.call("audit3").json["groups"], [])
        self.assertEqual(self.call("audit1", path="tasks").json, {"tasks": []})
        self.assertNotIn("audit3", str(self.call("jia", path="status").json))

    def test_submit_does_not_trust_client_for_authorization_or_aggregate_quantities(self):
        def upload(**overrides):
            raw = orders((1, 1))[0].stream.read()
            return self.call(
                "jia",
                "POST",
                "tasks",
                data={
                    "config": json.dumps(request("jia", **overrides)),
                    "file": (io.BytesIO(raw), "synthetic.csv"),
                },
            )

        for fields in (
            {"scope": "separate"},
            {"business": "biz3"},
            {"scope": "fake"},
            {"compliance": "audit3"},
        ):
            self.assertEqual(upload(**fields).status_code, 403)
        self.assertEqual(upload(population={"vehicles": 100000}).status_code, 400)
        self.assertFalse(self.board.tasks("jia"))
        created = upload(kind="auto")
        self.assertEqual(created.status_code, 202)
        self.board.wait(created.json["id"], 45)
        record = self.call("jia", path="tasks/" + created.json["id"]).json
        self.assertEqual(record["authority"]["department"], "svc")
        self.assertNotIn("history", record)
        self.assertEqual(self.call("audit1").json["groups"], [])


class RecheckTests(EnterpriseCase):
    @unittest.skipUnless(OPA, "local OPA required")
    def test_revision_in_progress_is_not_a_clean_drop_below_the_line(self):
        self.send()
        second = self.send("yi", ((2, 2), (3, 3)), rules=True)
        self.assertEqual(self.report()["rows"]["domestic_people"]["level"], "reached")
        self.act(second, "yi", "narrow", omit=["model"])
        scoped = self.wait(second)
        self.assertEqual(scoped["state"], "SCOPE")
        partial = self.report()
        self.assertEqual(partial["batches"], 1)
        self.assertEqual(partial["pending"], 1)
        self.assertTrue(partial["rows"]["domestic_people"]["uncertain"])
        self.assertEqual(partial["rows"]["domestic_people"]["level"], "review")
        self.assertIn("重新", str(partial["notes"]))
        self.assertNotIn(second["id"], str(partial))
        self.start(registry())
        self.assertEqual(self.report(), partial)
        self.run_task(scoped)
        self.assertEqual(self.report()["pending"], 0)
        self.assertEqual(self.report()["rows"]["domestic_people"]["level"], "reached")

    def test_replacement_cannot_send_a_live_record_to_an_exercise_scope_or_back(self):
        data = example("orders-a", Path())[1]
        for inputs, next_inputs in [(orders((4, 4)), sheet(data)), (sheet(data), orders((5, 5)))]:
            first = self.send(files=inputs, ready=False)
            self.act(first, "biz1", "scope", decision="reject", reason="scope")
            with self.assertRaises(Conflict):
                self.board.submit(request("jia"), next_inputs, user="jia", parent=first["id"])
            self.assertFalse(self.board.detail(first["id"], "jia").get("superseded_by"))

    @unittest.skipUnless(OPA and MEDIA, "requires OPA and local models")
    def test_active_contributing_batch_cannot_move_scenes_via_replacement(self):
        ext, data = example("image", Path(os.getenv("VDC_FIXTURES")))

        def inputs():
            return [Upload("media", "road." + ext, io.BytesIO(data)), fleet(1, 2, 3)]

        a = self.send(kind="image", scene="perception", files=inputs(), rules=True)
        self.assertEqual(a["state"], "HOLD")
        active = self.report(scene="perception")
        self.assertEqual(active["rows"]["domestic_vehicles"]["level"], "reached")
        cfg = request("jia", kind="image", rules=True, scene="product_test")
        with self.assertRaises(Conflict):
            self.board.submit(cfg, inputs(), user="jia", parent=a["id"])
        self.assertEqual(self.report(scene="perception"), active)
        cfg["scene"] = "perception"
        edited = self.board.submit(cfg, inputs(), user="jia", parent=a["id"])
        self.board.wait(edited["id"], 45)
        self.assertEqual(self.report(scene="perception")["pending"], 1)
        self.run_task(self.board.detail(edited["id"], "jia"))
        self.assertEqual(self.report(scene="perception"), active)

    @unittest.skipUnless(OPA, "local OPA required")
    def test_unconfirmed_drafts_do_not_publish_or_hide_a_real_alert(self):
        d = self.send("jia", ((1, 1), (2, 2), (3, 3)), rules=True)
        baseline = self.report()
        self.send("jia", ready=False)
        self.assertEqual(baseline, self.report())
        self.assertEqual(baseline["rows"]["domestic_people"]["level"], "reached")
        self.act(d, "jia", "narrow", omit=["model"])
        self.wait(d)
        only = self.report()
        self.assertEqual(only["pending"], 1)
        self.assertTrue(all(v["value"] is None for v in only["rows"].values()))
        self.assertTrue(all(v["level"] == "review" for v in only["rows"].values()))

    def test_approval_preserves_the_scoped_evidence_even_without_auto_grade(self):
        d = self.send("jia")
        for user in ("biz1", "audit1"):
            t = self.board.detail(d["id"], user)
            for table in ("orders", "vehicles", "faults"):
                self.act(t, user, "preview", table=table)
            self.act(t, user, "review", decision="approve", checks=t["checks"])
        data = self.board.detail(d["id"], "jia")
        archived = self.act(data, "jia", "archive")
        body = self.act(archived, "jia", "report")["markdown"]
        self.assertIn("企业授权范围", body)
        self.assertIn("motor", body)
        self.assertIn("joint", body)
        self.assertIn("svc", body)
        for key in ("jia", "audit1", "biz1", "ZZZ900", identity(1)):
            self.assertNotIn(key, body)


class AlertRefreshTests(EnterpriseCase):
    def test_steady_refresh_works_even_when_subject_sets_do_not_fit_the_batch_cache(self):
        from unittest.mock import patch

        from vdc.workbench import history

        # A tiny cache simulates a scope larger than the per-task in-memory index.
        with (
            patch.object(history, "MAX_KEYS", 1),
            patch.object(history, "_read", wraps=history._read) as read,
        ):
            self.send()
            self.send("ding", ((3, 3),))
            first = self.report()
            self.assertEqual(first["rows"]["vehicles"]["value"], 3)
            read.reset_mock()
            first["rows"]["vehicles"]["value"] = 9999
            self.assertEqual(self.report("audit1")["rows"]["vehicles"]["value"], 3)
            self.assertEqual(self.report()["rows"]["vehicles"]["value"], 3)
            self.assertEqual(read.call_count, 0)
            self.send("ding", ((4, 4),))
            self.assertEqual(self.report()["rows"]["vehicles"]["value"], 4)
            self.assertTrue(read.called)

    def test_annual_counter_expires_while_scoped_union_and_old_workflow_remain(self):
        from datetime import date
        from unittest.mock import patch

        year = today().year - 1
        d = self.send(population={"outbound": f"{year}-12-31"})
        with patch("vdc.workbench.history.today", return_value=date(year, 12, 31)):
            prior = self.report()["rows"]
        now = self.report()["rows"]
        self.assertEqual(prior["outbound_ytd_people"]["value"], 2)
        self.assertEqual(now["outbound_ytd_people"]["value"], 0)
        self.assertEqual(prior["domestic_people"], now["domestic_people"])
        self.assertEqual(self.board.detail(d["id"], "jia")["revision"], d["revision"])

    def test_concurrent_rejection_while_gathering_does_not_return_a_stale_warning(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from unittest.mock import patch

        from vdc.workbench import monitor

        self.send()
        second = self.send("ding", ((3, 3),))
        ready, go = Event(), Event()
        # Processing now warms the aggregate cache before the first GET. Pause
        # that GET after aggregation, for both cached and uncached reads.
        aggregate = monitor.overview

        def slow(*args, **kwargs):
            result = aggregate(*args, **kwargs)
            if not ready.is_set():
                ready.set()
                self.assertTrue(go.wait(12))
            return result

        with (
            patch.object(monitor, "overview", side_effect=slow),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            view = pool.submit(self.report)
            try:
                self.assertTrue(ready.wait(10))
                self.act(second, "biz1", "review", decision="reject", reason="scope")
            finally:
                go.set()
            fresh = view.result(timeout=10)
        self.assertEqual(fresh["batches"], 1)
        self.assertEqual(fresh["rows"]["domestic_people"]["value"], 2)
        self.assertEqual(fresh, self.report())
        self.assertFalse(any(t["mine"] for t in self.board.tasks("audit1")))

    def test_unknown_and_unauthorized_reviewer_ids_return_same_failure(self):
        for reviewer in ("audit3", "not-a-member", "biz1", ""):
            with self.subTest(reviewer=reviewer), self.assertRaises(Denied):
                self.board.submit(request("jia", compliance=reviewer), orders((1, 1)), user="jia")


@unittest.skipUnless(find_spec("werkzeug"), "optional web dependency")
class ExampleTests(EnterpriseCase):
    def test_enterprise_portal_explains_departments_and_separate_monitor_rights(self):
        from vdc.workbench.login import Logins

        sessions = Logins(self.board.roster)
        with sessions.launcher(self.root, 8765) as path:
            page = path.read_text()
            self.assertTrue("所属部门" in page and "研发" in page)
            self.assertTrue("可查看授权范围的规模预警" in page)
            self.assertFalse("联合核查" in page)

    def test_read_only_access_to_adopted_figures_does_not_grant_reviewer_new_tasks(self):
        task = self.send("yi")
        self.assertTrue(self.report()["batches"] == 1)
        self.assertFalse(self.board.tasks("audit2"))
        with self.assertRaises(Hidden):
            self.act(task, "audit2", "review", decision="reject", reason="evidence")
        with self.assertRaises(Hidden):
            self.act(task, "audit2", "report")
