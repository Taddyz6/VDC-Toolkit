"""Reverse links require both a scope review and access to each source version."""

import json
import unittest
from datetime import date
from fractions import Fraction
from importlib.util import find_spec
from unittest.mock import patch

from vdc.grading import cumulative
from vdc.grading.cumulative import Batch
from vdc.workbench.access import Denied, Hidden
from vdc.workbench.records import Conflict

from .test_history import MEDIA
from .test_scale_reviews import routing
from .test_task_reviews import TaskCase


class ArithmeticTests(unittest.TestCase):
    def test_all_metrics_reconcile_with_existing_cumulative_measurements(self):
        from itertools import permutations

        day = date(2026, 5, 1)
        batches = [
            Batch(
                "service", vehicles=frozenset("abc"), people=frozenset("aj"), outbound="2026-04-13"
            ),
            Batch(
                "service", vehicles=frozenset("bcd"), people=frozenset("jkl"), outbound="internal"
            ),
            Batch(
                "service", vehicles=frozenset("de"), people=frozenset("ae"), outbound="2026-01-02"
            ),
        ]
        media = [
            Batch("image", images=("p", "p", "q"), fleet=frozenset("ab")),
            Batch("image", images=("q", "r", "q"), fleet=frozenset("ac")),
            Batch("video", video=("f", Fraction(1001, 30000)), fleet=frozenset("ab")),
            Batch("video", video=("f", Fraction(1001, 30000)), fleet=frozenset("d")),
        ]
        for metric, expected in (
            ("vehicles", 5),
            ("domestic_people", 5),
            ("outbound_ytd_people", 3),
            ("source_images", 3),
            ("source_real_hours", float(Fraction(1001, 108000000))),
            ("domestic_vehicles", 4),
        ):
            pool = (
                batches
                if metric in {"vehicles", "domestic_people", "outbound_ytd_people"}
                else media
            )
            for order in permutations(pool):
                selected = [
                    b
                    for b in order
                    if metric in cumulative.measured_fields(b, day, fleet_comparable=True)
                ]
                result = cumulative.breakdown(metric, selected)
                self.assertEqual(result["totals"]["unique"], expected)
                self.assertEqual(result["rows"][-1]["cumulative"], expected)
                if metric == "source_images":
                    self.assertEqual(
                        result["totals"], {"quantity": 6, "within": 2, "overlap": 1, "unique": 3}
                    )
                row = cumulative.summarize(list(order[:-1]), order[-1], day, exact_seconds=True)[
                    "rows"
                ][metric]
                raw = row["total"] / 3600 if metric == "source_real_hours" else row["total"]
                charged = result["totals"][
                    "quantity" if metric in {"source_images", "source_real_hours"} else "unique"
                ]
                self.assertEqual(float(raw), charged)

    def test_overlap_is_charged_once_across_earlier_batches_including_complete_repeats(self):
        batches = [Batch("service", people=frozenset(keys)) for keys in ("ab", "bc", "b", "bcd")]
        data = cumulative.breakdown("domestic_people", batches)
        self.assertEqual(data["totals"], {"quantity": 8, "overlap": 4, "unique": 4})
        self.assertEqual(
            [(r["quantity"], r["overlap"], r["added"], r["cumulative"]) for r in data["rows"]],
            [(2, 0, 2, 2), (2, 1, 1, 3), (1, 1, 0, 3), (3, 2, 1, 4)],
        )
        self.assertNotIn("bcd", str(data))

    def test_equal_images_in_one_batch_and_across_batches_are_not_subtracted_twice(self):
        batches = [Batch("image", images=("a", "a")), Batch("image", images=("a", "a", "b"))]
        data = cumulative.breakdown("source_images", batches)
        self.assertEqual(data["totals"], {"quantity": 5, "within": 2, "overlap": 1, "unique": 2})
        self.assertEqual(
            data["rows"][1], {"quantity": 3, "within": 1, "overlap": 1, "added": 1, "cumulative": 2}
        )

    def test_exact_fractional_video_hours_and_disagreeing_durations(self):
        repeats = [Batch("video", video=(digest, Fraction(1, 3))) for digest in ("aa", "aa", "bb")]
        data = cumulative.breakdown("source_real_hours", repeats)
        self.assertEqual(
            data["totals"],
            {"quantity": 1 / 3600, "within": 0, "overlap": 1 / 10800, "unique": 1 / 5400},
        )
        self.assertEqual(data["rows"][1]["added"], 0)
        with self.assertRaises(ValueError):
            cumulative.breakdown(
                "source_real_hours", [*repeats, Batch("video", video=("aa", Fraction(3)))]
            )


class SourcesCase(TaskCase):
    def sources(self, item, user="audit1", point=0, page=1):
        return self.act(item, user, "sources", point=point, page=page)

    def fresh(self, case):
        return self.board.detail(case["id"], "audit1")

    def ids(self, data):
        return [r["id"] for r in data["items"]]


class CurrentSourceTests(SourcesCase):
    def test_late_visibility_and_full_overlap_without_changing_the_alert(self):
        one, two = self.cross()
        case = self.open_case()
        self.assertNotIn("sources", case)
        self.assertFalse(self.sources(case)["items"])
        self.compliance(one)
        partial = self.sources(case)
        self.assertEqual(self.ids(partial), [one["id"]])
        self.assertEqual(partial["coverage"], "limited")
        self.assertEqual(partial["totals"], {"quantity": 2, "overlap": 0, "unique": 2})
        self.assertNotIn(two["id"], str(partial))
        self.compliance(two)
        full = self.sources(case)
        self.assertEqual(self.ids(full), [one["id"], two["id"]])
        self.assertEqual(full["coverage"], "complete")
        self.assertEqual(full["metric"], "domestic_people")
        self.assertEqual(full["totals"], {"quantity": 4, "overlap": 1, "unique": 3})
        first, second = full["items"]
        self.assertEqual(first["added"], 2)
        self.assertEqual(second["overlap"], 1)
        self.assertEqual(second["cumulative"], 3)
        self.assertIn("证件", second["basis"])
        self.assertIn("2 张工单", second["basis"])
        self.assertEqual(second["report"], "none")
        self.assertEqual(self.fresh(case), case)
        for key in (
            "jia",
            "yi",
            "lab",
            "svc",
            "biz1",
            "audit1",
            "ZZZ900",
            "990000",
            "contact",
            "receipt",
            "seal",
            "stamp",
            "actor",
            "sha256",
            "cohort",
            "revision",
        ):
            self.assertNotIn(key, json.dumps(full))
        self.assertNotRegex(str(full), r"[0-9a-f]{64}")
        for doc in (
            self.fresh(case),
            self.board.tasks("audit1"),
            self.board.alerts("audit1"),
            self.act(case, "audit1", "report"),
        ):
            if isinstance(doc, list):
                doc = [item for item in doc if item["kind"] == "scale"]
            self.assertNotIn(one["id"], str(doc))

    def test_no_hidden_predecessor_inference_and_no_department_oracle(self):
        first = self.send(pairs=((1, 1), (2, 2)), compliance="audit2")
        self.compliance(first)
        second = self.send("yi", ((1, 1), (3, 3)))
        third = self.send("ding", ((3, 3), (4, 4)))
        for task in (second, third):
            self.compliance(task)
        d = self.open_case()
        exposed = self.sources(d)
        self.assertEqual(self.ids(exposed), [second["id"], third["id"]])
        self.assertNotIn(first["id"], str(exposed))
        self.assertNotIn("audit2", str(exposed))
        self.assertEqual(exposed["coverage"], "limited")
        self.assertEqual(exposed["totals"], {"quantity": 4, "overlap": 1, "unique": 3})
        self.assertEqual(exposed["items"][0]["added"], 2)
        self.assertEqual(exposed["items"][0]["overlap"], 0)
        self.assertEqual(exposed["items"][1]["added"], 1)
        for who in ("audit2", "audit3", "audit4", "jia", "yi", "biz2"):
            with self.assertRaises((Denied, Hidden)):
                self.sources(d, who)
        with self.assertRaises(Hidden):
            self.board.detail(first["id"], "audit1")
        with self.assertRaises(Hidden):
            self.internal(first, "audit1")

    def test_separate_approval_gate_and_annual_population_even_if_every_task_is_visible(self):
        self.start(routing(limits={"outbound_ytd_people": 2, "domestic_people": 2, "vehicles": 2}))
        with patch("vdc.workbench.history.today", return_value=date(2026, 6, 1)):
            one = self.send(population={"outbound": "2026-02-14"})
            two = self.send("yi", ((1, 5), (3, 4)), population={"outbound": "2025-10-14"})
            three = self.send("ding", ((4, 7),), population={"outbound": "internal"})
            four = self.send(pairs=((5, 5),))
            for task in (one, two, three, four):
                self.compliance(task)
            annual = self.sources(self.open_case(metric="outbound_ytd_people"))
            self.assertEqual(self.ids(annual), [one["id"]])
            self.assertEqual(annual["coverage"], "complete")
            self.assertIn("2026", annual["items"][0]["basis"])
            self.assertNotIn("02-14", str(annual))
            people = self.sources(self.open_case())
            vehicles = self.sources(self.open_case(metric="vehicles"))
            self.assertEqual(self.ids(people), [one["id"], two["id"], three["id"], four["id"]])
            self.assertEqual(vehicles["items"][1]["overlap"], 1)
            self.assertEqual(people["items"][1]["overlap"], 0)
            self.assertEqual(people["items"][-1]["overlap"], 1)
            self.assertEqual(vehicles["items"][-1]["overlap"], 0)
            self.assertIn("VIN", vehicles["items"][0]["basis"])
            self.assertIn("车辆主表 2 条", vehicles["items"][0]["basis"])

    def test_contact_gets_no_source_counts_or_access_while_supplying_materials(self):
        self.start(routing(evidence_contact="yi"))
        t, u = self.cross()
        self.compliance(t)
        self.compliance(u)
        asked = self.act(self.open_case(), "audit1", "request", comment="请确认登记口径")
        contact = self.board.detail(asked["id"], "yi")
        self.assertNotIn("sources", contact)
        self.assertNotIn(t["id"], str(contact))
        for ticket in (asked, contact):
            with self.assertRaises((Denied, Hidden)):
                self.sources(ticket, "yi")
        info = self.sources(asked)
        self.assertNotIn("请确认登记口径", str(info))
        self.assertEqual(self.ids(info), [t["id"], u["id"]])

    def test_earlier_archive_joins_later_statistic_without_rewriting_the_report(self):
        one = self.finish(self.send())
        before = self.internal(one)
        two = self.send("yi", ((1, 1), (3, 3)))
        case = self.resolve(self.open_case())
        two = self.finish(two)
        data = self.sources(case)
        self.assertEqual(self.ids(data), [one["id"], two["id"]])
        self.assertEqual([r["report"] for r in data["items"]], ["separate", "linked"])
        self.assertEqual(self.internal(one), before)
        self.assertNotIn(case["id"], self.internal(one, "audit1"))
        self.assertIn(case["id"], self.internal(two, "audit1", include_scale=True))
        self.assertNotIn(one["id"], self.internal(two, "audit1", include_scale=True))
        self.assertNotIn(two["id"], self.act(case, "audit1", "report")["markdown"])


class SourceHistoryTests(SourcesCase):
    def test_trigger_resolution_and_live_can_differ_across_restarts(self):
        one, two = self.cross()
        d = self.open_case()
        for task in (one, two):
            self.compliance(task)
        third = self.send("ding", ((4, 4),))
        self.compliance(third)
        d = self.fresh(d)
        noted = self.act(d, "audit1", "opinion", comment="仅限经办的复核记事")
        resolved = self.resolve(noted)
        fourth = self.send("yi", ((4, 4), (5, 5)))
        self.compliance(fourth)
        self.start(routing())
        now = self.fresh(resolved)
        expected = [task["id"] for task in (one, two, third, fourth)]
        for point, n, raw, distinct in ((1, 2, 4, 3), (3, 3, 5, 4), (0, 4, 7, 5)):
            data = self.sources(now, point=point)
            self.assertEqual(self.ids(data), expected[:n])
            self.assertEqual(
                data["totals"], {"quantity": raw, "overlap": raw - distinct, "unique": distinct}
            )
            self.assertEqual(data["coverage"], "complete")
            self.assertEqual(data["point"], point)
            self.assertNotIn("仅限经办的复核记事", str(data))
        with self.assertRaises(ValueError):
            self.sources(now, point=2)
        with self.assertRaises(Conflict):
            self.sources(d, point=1)
        self.assertEqual(self.fresh(now), now)
        self.assertNotIn("source_sets", str(now))
        self.assertNotIn("vdc-", str(now))

    def test_same_amount_different_population_and_deleted_versions_are_not_joined(self):
        self.start(routing(limits={"domestic_people": 1}))
        gone = self.finish(self.send(pairs=((1, 1),)))
        alert = self.open_case()
        present = self.finish(self.send("yi", ((1, 1),)))
        self.act(gone, "jia", "purge", confirm=gone["id"])
        current = self.fresh(alert)
        self.assertEqual(current["current"]["row"]["value"], 1)
        historical = self.sources(current, point=1)
        self.assertEqual(historical["coverage"], "limited")
        self.assertEqual(historical["items"], [])
        self.assertNotIn(present["id"], str(historical))
        self.assertNotIn(gone["id"], str(historical))
        self.assertEqual(self.ids(self.sources(current)), [present["id"]])
        db = self.board.reviews.db
        for row in db.execute("SELECT body FROM scale_source_sets"):
            for token in (gone["id"], present["id"], "990000", "ZZZ900", "audit1", "jia", "yi"):
                self.assertNotIn(token.encode(), row[0])

    def test_ended_annual_period_keeps_original_sources_and_rejects_current_mode(self):
        with patch("vdc.workbench.history.today", return_value=date(2025, 12, 31)):
            t = self.send(pairs=((1, 1), (2, 2), (3, 3)), population={"outbound": "2025-12-20"})
            self.compliance(t)
            old = self.open_case(metric="outbound_ytd_people")
        with patch("vdc.workbench.history.today", return_value=date(2026, 1, 20)):
            other = self.send("yi", ((4, 1), (5, 4), (6, 6)), population={"outbound": "2026-01-01"})
            self.compliance(other)
            ended = self.fresh(old)
            new = self.open_case(metric="outbound_ytd_people")
            self.assertEqual(self.ids(self.sources(new, point=1)), [other["id"]])
            self.assertEqual(self.ids(self.sources(ended, point=1)), [t["id"]])
            self.assertIn("2025", self.sources(ended, point=1)["items"][0]["basis"])
            with self.assertRaises(ValueError):
                self.sources(ended)

    def test_disposition_new_line_and_new_resolution_stay_separate(self):
        self.start(routing(limits={"vehicles": 1}))
        first = self.send()
        self.compliance(first)
        d = self.resolve(self.open_case(metric="vehicles"))
        second = self.send("yi", ((3, 3),))
        self.compliance(second)
        self.start(routing(limits={"vehicles": 3}))
        changed = self.fresh(d)
        self.assertEqual(changed["events"][-1]["event"], "escalated")
        done = self.resolve(changed)
        for point in (1, 2):
            self.assertEqual(self.ids(self.sources(done, point=point)), [first["id"]])
        self.assertEqual(
            [e["event"] for e in done["events"]],
            ["triggered", "resolve", "reopened", "escalated", "resolve"],
        )
        for point in (0, 3, 4, 5):
            self.assertEqual(self.ids(self.sources(done, point=point)), [first["id"], second["id"]])

    def test_unverifiable_or_unavailable_archive_has_no_report_shortcut(self):
        one, two = self.cross()
        d = self.resolve(self.open_case())
        self.finish(one)
        self.compliance(two)
        db = self.board.reviews.db
        with db:
            db.execute("DELETE FROM scale_checkpoints WHERE phase='archive'")
        data = self.sources(d, point=1)
        self.assertEqual(data["items"][0]["report"], "unavailable")
        self.assertNotIn("report", self.board.detail(one["id"], "audit1")["allowed"])
        path = self.board.source(one["id"]) / "orders.csv"
        path.write_bytes(path.read_bytes().replace(b"1.0", b"3.9"))
        changed = self.fresh(d)
        sample = self.sources(changed, point=1)
        self.assertEqual(sample["coverage"], "limited")
        self.assertEqual(self.ids(sample), [two["id"]])
        self.assertEqual(sample["items"][0]["overlap"], 0)

    def test_missing_legacy_snapshots_are_explicit_and_never_backfilled(self):
        from vdc.files import as_json, parse_json
        from vdc.workbench import scale_audit

        a, b = self.cross()
        self.compliance(a)
        self.compliance(b)
        d = self.open_case()
        db = self.board.reviews.db
        with db:
            source = parse_json(
                db.execute("SELECT body FROM scale_cases WHERE id=?", (d["id"],)).fetchone()[0]
            )
            source.pop("source_sets", None)
            raw = as_json(source)
            db.execute("UPDATE scale_cases SET body=? WHERE id=?", (raw, d["id"]))
            scale_audit.index(db, source, raw)
        self.start(routing())
        self.assertEqual(self.ids(self.sources(d)), [a["id"], b["id"]])
        legacy = self.sources(d, point=1)
        self.assertEqual(legacy["coverage"], "legacy")
        self.assertEqual(legacy["items"], [])
        self.assertIsNone(legacy["totals"])
        done = self.resolve(d)
        self.assertEqual(self.sources(done, point=1), legacy)
        last = self.sources(done, point=2)
        self.assertEqual(self.ids(last), [a["id"], b["id"]])

    def test_mutated_or_lost_manifest_is_not_presented_as_no_participants(self):
        a, b = self.cross()
        self.compliance(a)
        self.compliance(b)
        d = self.open_case()
        db = self.board.reviews.db
        self.assertEqual(len(self.sources(d, point=1)["items"]), 2)
        for sql in ("UPDATE scale_source_sets SET body=x'0001'", "DELETE FROM scale_source_sets"):
            with db:
                db.execute(sql)
            with self.assertRaises(Conflict):
                self.sources(d, point=1)
            self.assertEqual(self.fresh(d), d)

    def test_changed_reviewer_rechecks_both_grants(self):
        one, two = self.cross()
        d = self.open_case()
        for task in (one, two):
            self.compliance(task)
        self.start(routing(alert_reviewer="audit2"))
        for user in ("audit1", "audit2"):
            with self.assertRaises(Hidden):
                self.sources(d, user, point=1)
        new = self.open_case("audit2")
        self.assertNotEqual(new["id"], d["id"])
        self.assertFalse(self.sources(new, "audit2", point=1)["items"])


@unittest.skipUnless(find_spec("werkzeug"), "optional workbench dependency")
class SourceHttpTests(SourcesCase):
    def setUp(self):
        super().setUp()
        from werkzeug.test import Client

        from vdc.workbench.server import Web

        self.start(routing(evidence_contact="yi"))
        private = self.send(compliance="audit2")
        self.compliance(private)
        self.hidden = private["id"]
        self.link = self.finish(self.send("yi", ((2, 2), (3, 3))))
        self.ticket = self.act(self.open_case(), "audit1", "request", comment="核对材料来源")
        self.web = Web(self.board, self.root)
        self.client = Client(self.web)
        self.base = "/api/tasks/" + self.ticket["id"] + "/sources"
        self.args = {"seq": self.ticket["seq"], "revision": None, "point": 1, "page": 1}

    def call(self, user="audit1", path=None, method="POST", **kw):
        headers = {"X-VDC-Token": self.web.secret}
        if user:
            headers["X-VDC-Session"] = self.web.logins.enter({"code": self.web.logins.codes[user]})
        return self.client.open(
            path or self.base,
            headers=headers,
            method=method,
            base_url="http://127.0.0.1:8765",
            environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            **kw,
        )

    def test_only_explicit_permitted_source_drilldown_releases_task_identifiers(self):
        allowed = self.call(json=self.args)
        self.assertEqual(allowed.status_code, 200, allowed.text[:100])
        self.assertEqual(self.ids(allowed.json), [self.link["id"]])
        self.assertEqual(allowed.json["items"][0]["report"], "linked")
        self.assertIn("no-store", allowed.headers["Cache-Control"])
        self.assertNotIn(self.hidden, allowed.text)
        self.assertNotIn("核对材料来源", allowed.text)
        for user in ("yi", "jia", "audit2", "audit3", "audit4", "biz1", "biz2", None):
            res = self.call(user, json=self.args)
            self.assertEqual(res.status_code, 404 if user else 401, user)
            self.assertNotIn("vdc-", res.text)
            self.assertNotIn("overlap", res.text)
            if user:
                fake = self.call(
                    user, path="/api/tasks/wrn-0000000000000000/sources", json=self.args
                )
                self.assertEqual(res.text, fake.text)
        for path in (self.base.removesuffix("/sources"), "/api/scale-audit", "/api/alerts"):
            data = self.call(path=path, method="GET")
            self.assertEqual(data.status_code, 200)
            self.assertNotIn(self.link["id"], data.text)
            self.assertNotIn("source_sets", data.text)
        self.assertEqual(self.fresh(self.ticket), self.ticket)

    def test_no_override_of_scope_paging_task_or_version(self):
        for spec, code in [
            ({"method": "GET"}, 405),
            ({"path": self.base + "?scope=joint", "json": self.args}, 400),
            ({"data": b""}, 415),
            ({"data": '{"page":1,"page":1}', "content_type": "application/json"}, 400),
            ({"data": "x" * 5000, "content_type": "application/json"}, 413),
            ({"json": {**self.args, "seq": self.args["seq"] - 1}}, 409),
            ({"json": {**self.args, "page": 2}}, 409),
            ({"path": "/api/tasks/" + self.link["id"] + "/sources", "json": self.args}, 404),
        ]:
            self.assertEqual(self.call(**spec).status_code, code, spec.get("method"))
        for fields in (
            {"point": -1},
            {"page": 0},
            {"point": 2},
            {"page": True},
            {"point": False},
            {"page": 1.0},
            {"scope": "joint"},
            {"actor": "audit1"},
            {"task": self.hidden},
            {"metric": "vehicles"},
            {"revision": "fake"},
            {"filters": {}},
            {"raw": True},
            {"include_scale": True},
        ):
            res = self.call(json=dict(self.args, **fields))
            self.assertEqual(res.status_code, 400, fields)
            self.assertNotIn(self.hidden, res.text)
            self.assertNotIn(self.link["id"], res.text)


class AdditionalSourceTests(SourcesCase):
    def test_pagination_cannot_reset_the_visible_deduplication_set(self):
        self.start(routing(limits={"domestic_people": 1}))
        tasks = []
        for i in range(1, 11):
            task = self.send(
                pairs=((1, 1), (i + 1, i + 1)), compliance="audit2" if i == 2 else "audit1"
            )
            self.compliance(task)
            if i != 2:
                tasks.append(task["id"])
        case = self.open_case()
        a = self.sources(case)
        b = self.sources(case, page=2)
        self.assertEqual(self.ids(a) + self.ids(b), tasks)
        self.assertEqual((b["pages"], b["total"]), (2, 9))
        self.assertEqual(b["totals"], a["totals"])
        self.assertEqual(b["totals"], {"quantity": 18, "overlap": 8, "unique": 10})
        self.assertEqual(b["items"][0]["overlap"], 1)
        self.assertEqual(b["items"][0]["cumulative"], 10)
        self.start(routing(limits={"domestic_people": 1}))
        self.assertEqual(self.sources(case, page=2), b)

    @unittest.skipUnless(MEDIA, "local models and media fixtures required")
    def test_road_scenes_media_reuploads_and_fleet_do_not_mix(self):
        import io
        import os
        from pathlib import Path

        from vdc.workbench.intake import Upload
        from vdc.workbench.samples import example

        from .test_history import fleet

        def capture(kind, who, cars, scene="perception"):
            ext, b = example(kind, Path(os.environ["VDC_FIXTURES"]))
            files = [Upload("media", "sensitive-name." + ext, io.BytesIO(b)), fleet(*cars)]
            task = self.send(who, kind=kind, scene=scene, files=files)
            biz = task["handlers"]["business"]
            view = self.board.detail(task["id"], biz)
            self.act(view, biz, "preview", asset="A001")
            self.act(view, biz, "review", decision="approve", checks=view["checks"])
            return task["id"]

        image = capture("image", "jia", (1, 2))
        video = capture("video", "yi", (2, 3))
        outside = capture("image", "jia", (4, 5), "product_test")
        more = capture("image", "yi", (1, 2))
        second = capture("video", "jia", (4,))
        stills = self.sources(self.open_case(metric="source_images"))
        clips = self.sources(self.open_case(metric="source_real_hours"))
        cars = self.sources(self.open_case(metric="domestic_vehicles"))
        self.assertEqual(self.ids(stills), [image, more])
        self.assertEqual(self.ids(clips), [video, second])
        self.assertEqual(self.ids(cars), [image, video, more, second])
        self.assertEqual(stills["totals"], {"quantity": 2, "overlap": 1, "within": 0, "unique": 1})
        self.assertEqual(clips["totals"]["quantity"], 2 * clips["totals"]["unique"])
        self.assertEqual(clips["items"][1]["added"], 0)
        self.assertEqual(clips["items"][1]["overlap"], clips["totals"]["unique"])
        self.assertEqual(cars["totals"], {"quantity": 7, "overlap": 3, "unique": 4})
        for result in (stills, clips, cars):
            self.assertNotIn(outside, str(result))
            self.assertNotIn("sensitive-name", str(result))
            self.assertNotRegex(str(result), r"[0-9a-f]{64}")
        self.assertIn("时长", clips["items"][0]["basis"])
        self.assertIn("12 帧", clips["items"][0]["basis"])
        self.assertIn("帧/秒", clips["items"][0]["basis"])
        self.assertIn("采集车清单 2 条", cars["items"][0]["basis"])
        self.assertIn("1 张原图", stills["items"][0]["basis"])


class SourceGuardTests(SourcesCase):
    def test_no_quantities_when_none_of_the_contributing_versions_are_visible(self):
        one, two = self.cross()
        d = self.open_case()
        for point in (0, 1):
            res = self.sources(d, point=point)
            self.assertIsNone(res["totals"])
            self.assertEqual(res["coverage"], "limited")
            self.assertEqual(res["items"], [])
            self.assertNotIn(one["id"], str(res))
        self.compliance(two)
        self.assertEqual(self.ids(self.sources(d)), [two["id"]])

    def test_unknown_amount_is_not_returned_as_a_verified_zero(self):
        a, b = self.cross()
        self.compliance(a)
        self.compliance(b)
        d = self.open_case()
        for current in (a, b):
            source = self.board.source(current["id"]) / "orders.csv"
            source.write_bytes(source.read_bytes().replace(b"1.0", b"2.0"))
        current = self.fresh(d)
        self.assertIsNone(current["current"]["row"]["value"])
        info = self.sources(current)
        self.assertEqual(info["items"], [])
        self.assertEqual(info["coverage"], "limited")
        self.assertIsNone(info["totals"])
        self.assertIsNone(self.sources(current, point=1)["totals"])

    def test_cannot_refresh_trust_in_an_altered_historical_set_by_adding_a_note(self):
        from vdc.files import as_json, parse_json

        a, b = self.cross()
        for task in (a, b):
            self.compliance(task)
        d = self.open_case()
        db = self.board.reviews.db
        with db:
            case = parse_json(
                db.execute("SELECT body FROM scale_cases WHERE id=?", (d["id"],)).fetchone()[0]
            )
            case["source_sets"]["1"] = "0" * 64
            db.execute("UPDATE scale_cases SET body=? WHERE id=?", (as_json(case), d["id"]))
        with self.assertRaises(Conflict):
            self.sources(d, point=1)
        with self.assertRaises(Conflict):
            self.act(d, "audit1", "opinion", comment="待重新核对来源")
        self.assertEqual(self.fresh(d)["seq"], d["seq"])

    def test_resolution_cannot_reuse_a_corrupted_snapshot_of_identical_members(self):
        a, b = self.cross()
        for task in (a, b):
            self.compliance(task)
        d = self.open_case()
        db = self.board.reviews.db
        with db:
            db.execute("UPDATE scale_source_sets SET body=x'00'")
        with self.assertRaises(Conflict):
            self.resolve(d)
        self.assertEqual(self.fresh(d)["state"], "SCALE_REVIEW")

    def test_removed_assignment_and_changed_department_do_not_reveal_historical_links(self):
        a, b = self.cross()
        for task in (a, b):
            self.compliance(task)
        d = self.open_case()
        self.assertEqual(len(self.sources(d, point=1)["items"]), 2)
        cfg = routing()
        groups = cfg["enterprise"]["departments"]
        groups["svc"]["applicants"].remove("jia")
        groups["lab"]["applicants"].append("jia")
        self.start(cfg)
        now = self.fresh(d)
        historical = self.sources(now, point=1)
        self.assertEqual(self.ids(historical), [b["id"]])
        self.assertEqual(historical["items"][0]["overlap"], 0)
        self.assertNotIn(a["id"], str(historical))
        with self.assertRaises(Hidden):
            self.board.detail(a["id"], "audit1")
