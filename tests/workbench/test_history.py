import io
import os
import shutil
import unittest
from datetime import timedelta
from importlib.util import find_spec
from pathlib import Path

from vdc.files import parse_json
from vdc.grading.cumulative import today
from vdc.rule_history import replay
from vdc.workbench.intake import Upload
from vdc.workbench.records import Conflict
from vdc.workbench.samples import example

from .test_board import BoardCase, service
from .test_intake import sheet

OPA = shutil.which("opa")
MEDIA = (
    OPA
    and os.getenv("VDC_MODEL_DIR")
    and os.getenv("VDC_FIXTURES")
    and find_spec("av")
    and find_spec("cv2")
)


def identity(n):
    partial = f"99000019900101{n:03d}"
    weights = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
    return (
        partial + "10X98765432"[sum(int(x) * y for x, y in zip(partial, weights, strict=True)) % 11]
    )


def orders(*pairs):
    return sheet(
        (
            "order_id,vin,model,version,id_card\n"
            + "".join(
                f"W{i},ZZZ9000000000{v:04d},Test-A,1.0,{identity(p)}\n"
                for i, (v, p) in enumerate(pairs)
            )
        ).encode()
    )


def fleet(*vehicles):
    raw = "vin,domestic\n" + "".join(f"ZZZ9000000000{n:04d},yes\n" for n in vehicles)
    return Upload("collectors", "sensitive.csv", io.BytesIO(raw.encode()))


def confirm(detail, **fields):
    return {"token": detail["history"]["token"], "choices": fields}


class HistoryTests(BoardCase):
    def record(self, pairs, *, group=1, outbound=None, rules=False):
        registry = {"group": group}
        if outbound:
            registry["outbound"] = outbound
        scope = self.new(service(rules=rules, population=registry), orders(*pairs))
        self.assertEqual(scope["state"], "SCOPE")
        return self.run_job()

    def test_history_is_local_to_owner_group_and_verified_versions(self):
        self.record([(1, 1), (2, 2)])
        first = self.key
        self.record([(4, 4)], group=2)
        self.new(service(), orders((5, 5)))  # A pending scope is not a confirmed source
        self.record([(3, 3), (1, 1)])
        detail = self.board.detail(self.key, "owner01")
        self.assertNotIn("history", self.board.detail(self.key, "biz"))
        history = detail["history"]
        self.assertEqual(history["batches"], 2)
        self.assertEqual(history["rows"]["vehicles"]["total"], 3)
        self.assertEqual(history["rows"]["domestic_people"]["overlap"], 1)
        self.assertEqual(history["links"]["repeated"], 1)
        for name in (first, "ZZZ900", "990000", "W0", "uploads.csv"):
            self.assertNotIn(name, str(history))
        self.board.close()
        self.open()
        self.assertEqual(self.board.detail(self.key, "owner01")["history"], history)
        self.item = self.board.detail(self.key, "owner01")
        self.action("review", "biz", decision="reject", reason="scope")
        self.action("narrow", omit=["model"])
        self.wait()
        updated = self.run_job()
        self.assertEqual(updated["history"]["batches"], 2)

    def test_separate_applicants_and_rejected_tasks(self):
        self.record([(1, 1)])
        self.action("review", "biz", decision="reject", reason="scope")
        old = self.key
        self.new(service(), orders((2, 2)), parent=old)
        self.run_job()
        cfg = service()
        k = self.board.submit(cfg, orders((3, 3)), user="other")["id"]
        self.board.wait(k, 30)
        detail = self.board.detail(k, "other")
        self.assertEqual(detail["history"]["batches"], 1)
        self.assertEqual(detail["history"]["rows"]["vehicles"]["total"], 1)
        self.assertEqual(self.record([(4, 4)])["history"]["batches"], 2)

    def test_registration_is_typed_and_cannot_supply_precomputed_totals(self):
        for payload in (
            [],
            {"group": True},
            {"group": -1},
            {"group": 1000},
            {"outbound": True},
            {"outbound": (today() + timedelta(days=1)).isoformat()},
            {"outbound": "2026-02-30"},
            {"vehicles": 1},
            {"token": "a"},
            {"collectors": [1]},
        ):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.new(service(population=payload), orders((1, 1)))
        with self.assertRaises(ValueError):
            self.new(service(), orders((1, 1)) + [fleet(1)])
        self.assertEqual(self.board.tasks("owner01"), [])

    @unittest.skipUnless(OPA, "local OPA required")
    def test_confirmation_recalculates_preserves_both_channels_and_archive(self):
        year = today().year
        self.record([(1, 1), (2, 2)], outbound=f"{year - 1}-12-31")
        self.record([(1, 1), (3, 3)], outbound=f"{year}-01-01")
        detail = self.record([(2, 2), (1, 1)], rules=True, outbound=today().isoformat())
        hist = detail["history"]
        self.assertEqual(hist["rows"]["outbound_ytd_people"]["total"], 3)
        self.assertEqual(hist["rows"]["domestic_people"]["total"], 3)
        self.assertEqual(hist["annual_batches"], 2)
        self.assertNotIn("batch_offer", detail)
        selected = confirm(detail, outbound_ytd_people="total", domestic_people="total")
        for bad in (
            {**selected, "token": "invalid"},
            {**selected, "choices": {}},
            confirm(detail, domestic_people=0),
            confirm(detail, linked_person="total"),
            confirm(detail, domestic_people="unique"),
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.action("supplement", facts={}, use_history=bad)
        for extra in ({"facts": {"domestic_people": 0}}, {"facts": {}, "use_batch": True}):
            with self.assertRaises(ValueError):
                self.action("supplement", use_history=selected, **extra)
        self.action("supplement", facts={}, use_history=selected)
        plan = self.wait()["plan"]
        self.assertIn("跨批", str(plan["grading_scope"]))
        detail = self.run_job()
        self.assertEqual(detail["state"], "BUSINESS")
        task = self.board.engine(self.key)
        for stage in ("source", "candidate"):
            info = parse_json((task / detail["revision"] / f"facts.{stage}.json").read_bytes())
            self.assertEqual(info["facts"]["outbound_ytd_people"], 3)
            self.assertEqual(info["additional"][0]["domestic_people"], 3)
            self.assertIn("跨批", str(detail["grading"][stage]["sources"]))
            self.assertNotIn("linked_person", info["facts"])
        self.assertEqual(replay(task)["state"], "MATCH")
        for role in ("biz", "legal"):
            self.preview()
            self.finish_tables(role)
            self.approve(role)
        self.action("archive")
        report = self.action("report")["markdown"]
        self.assertIn("跨批", report)
        self.assertIn("3 批", report)
        self.assertNotIn(hist["token"], report)
        self.assertNotIn(identity(1), report)
        self.assertNotIn("ZZZ900", report)
        self.assertNotIn("history", self.board.detail(self.key, "owner01"))

    @unittest.skipUnless(OPA, "local OPA required")
    def test_stale_and_tampered_history_cannot_be_accepted(self):
        self.record([(1, 1)])
        prior = self.key
        old = self.record([(2, 2)], rules=True)
        accept = confirm(old, domestic_people="total")
        current = self.key
        self.record([(3, 3)])
        self.key, self.item = current, old
        with self.assertRaises(Conflict):
            self.action("supplement", facts={}, use_history=accept)
        current_detail = self.board.detail(self.key, "owner01")
        self.assertEqual(current_detail["history"]["batches"], 3)
        accept = confirm(current_detail, domestic_people="total")
        origin = self.board.source(prior) / "orders.csv"
        origin.write_bytes(origin.read_bytes().replace(b"1.0", b"2.0"))
        with self.assertRaises(ValueError):
            self.action("supplement", facts={}, use_history=accept)
        info = self.board.detail(self.key, "owner01")
        self.assertEqual(info["history"]["unverified"], 1)
        self.assertFalse(info["history"]["rows"]["domestic_people"]["options"])
        self.assertNotIn("batch_offer", info)
        self.assertEqual(info["generation"], 1)

    @unittest.skipUnless(MEDIA, "local OPA and models required")
    def test_image_and_video_share_verified_collectors_without_counting_plates(self):
        def road(kind, *v, scene="product_test"):
            ext, body = example(kind, Path(os.environ["VDC_FIXTURES"]))
            files = [Upload("file", "private." + ext, io.BytesIO(body)), fleet(*v)]
            cfg = service(kind="auto", rules=True, scene=scene)
            self.new(cfg, files)
            return self.run_job()

        road("image", 1, 2, 2)
        self.assertNotIn(b"ZZZ900", self.board.cards[self.key].job.read_bytes())
        road("image", 4, scene="perception")
        last = road("video", 2, 3)
        hist = last["history"]
        self.assertEqual(hist["batches"], 2)
        self.assertEqual(hist["rows"]["source_images"]["total"], 1)
        self.assertEqual(hist["rows"]["domestic_vehicles"]["total"], 3)
        self.assertEqual(hist["rows"]["domestic_vehicles"]["overlap"], 1)
        self.assertNotIn("sensitive.csv", str(last))
        actual = hist["rows"]["source_real_hours"]["options"]["total"]
        self.assertGreater(actual, 0)
        selected = confirm(
            last, domestic_vehicles="total", source_real_hours="total", source_images="total"
        )
        self.action("supplement", facts={}, use_history=selected)
        self.wait()
        last = self.run_job()
        for stage in ("source", "candidate"):
            record = parse_json(
                (
                    self.board.engine(self.key) / last["revision"] / f"facts.{stage}.json"
                ).read_bytes()
            )
            facts = record["facts"]
            self.assertEqual(facts["domestic_vehicles"], 3)
            self.assertEqual(facts["source_images"], 1)
            self.assertEqual(facts["source_real_hours"], actual)
        last = road("image", 2)
        image = last["history"]["rows"]["source_images"]
        self.assertEqual(image["options"], {"total": 2, "unique": 1})
        self.action("supplement", facts={}, use_history=confirm(last, source_images="unique"))
        self.wait()
        last = self.run_job()
        self.assertIn("重复提交", str(last["grading"]["source"]))

    def test_phone_or_email_overlap_is_a_lead_only(self):
        for i, (mobile, email) in enumerate(
            (("+86 199-0000-1234", "test@example.org"), ("19900001234", "test@EXAMPLE.ORG"))
        ):
            rows = f"order_id,vin,version,phone,email\nWO1,ZZZ9000000000000{i},1,{mobile},{email}\n"
            self.new(service(), sheet(rows.encode()))
            result = self.run_job()
        data = result["history"]
        self.assertEqual(data["links"]["shared_contacts"], 2)
        self.assertEqual(data["links"]["shared"], 0)
        self.assertEqual(data["rows"]["domestic_people"]["total"], 0)
        self.assertTrue(data["rows"]["domestic_people"]["partial"])
        self.assertNotIn("199000", str(result))
        self.assertNotIn("@", str(data))

    def test_partial_identifier_coverage_and_no_side_effects_on_old_card(self):
        old = self.record([(1, 1), (2, 2)])
        key = self.key
        card = self.board.cards[key]
        snapshot = card.path.read_bytes()
        other = self.new(
            service(), sheet(b"order_id,vin,version,phone\nF,ZZZ90000000000001,1.0,19900001234\n")
        )
        self.assertEqual(other["history"]["links"]["seen_with_id"], 1)
        self.assertTrue(other["history"]["rows"]["domestic_people"]["partial"])
        self.assertEqual(other["history"]["rows"]["domestic_people"]["total"], 2)
        self.assertEqual(snapshot, card.path.read_bytes())
        self.assertNotIn(old["id"], str(other["history"]))
        self.assertEqual(self.run_job()["history"]["batches"], 2)
        self.assertEqual(snapshot, card.path.read_bytes())

    def test_fleet_is_sanitized_and_scoped_and_invalid_files_leave_no_task(self):
        from vdc.workbench.registration import register

        config = {"actor": "owner01", "kind": "image"}
        rows = b"vin,domestic\nzzz90000000000001,yes\nZZZ90000000000001,yes\nZZZ90000000000002,no\nZZZ90000000000003,unknown\n"

        def read(cfg, raw):
            data = Upload("collectors", "input.csv", io.BytesIO(raw))
            return register(cfg, [data], self.root)

        result = read(config, rows)["fleet"]
        self.assertNotIn("ZZZ900", str(result))
        self.assertEqual(result["unknown"], 1)
        self.assertEqual(len(result["members"]), 1)
        self.assertEqual((self.root / ".collectors.key").stat().st_mode & 0o077, 0)
        self.assertEqual(result, read(config, rows)["fleet"])
        for update in ({"actor": "other"}, {"population": {"group": 2}}):
            self.assertNotEqual(
                result["members"], read({**config, **update}, rows)["fleet"]["members"]
            )
        for value in (
            b"vin\nZZZ90000000000001\n",
            b"vin,domestic\nsome,yes\n",
            "vin,domestic\nßZ90000000000001,yes\n".encode(),
            b"vin,domestic\nZZZ90000000000001,\n",
            b"x" * (1024**2 + 1),
        ):
            with self.assertRaises(ValueError):
                read(config, value)
        self.assertEqual(self.board.tasks("owner01"), [])

    @unittest.skipUnless(OPA, "local OPA required")
    def test_lapsed_preview_purge_and_history_is_not_a_lower_bound_override(self):
        old = self.record([(1, 1)], rules=True)
        detail = self.record([(2, 2)], rules=True)
        key = self.key
        claim = confirm(detail, domestic_people="total")
        with self.assertRaises(ValueError):
            self.action("supplement", facts={}, use_batch=True)
        self.key, self.item = old["id"], old
        self.action("purge", confirm=old["id"])
        self.assertNotIn(old["id"], self.board.history.cache)
        self.key, self.item = key, detail
        with self.assertRaises(Conflict):
            self.action("supplement", facts={}, use_history=claim)
        refreshed = self.board.detail(key, "owner01")
        self.assertEqual(refreshed["history"]["batches"], 1)
        self.assertEqual(refreshed["history"]["rows"]["domestic_people"]["total"], 1)
        self.assertIn("batch_offer", refreshed)

    @unittest.skipUnless(OPA, "local OPA required")
    def test_year_rollover_requires_fresh_confirmation(self):
        from datetime import date
        from unittest.mock import patch

        prior = today().year - 1
        self.record([(1, 1)], outbound=f"{prior}-01-01")
        with patch("vdc.workbench.history.today", return_value=date(prior, 12, 31)):
            detail = self.record([(2, 2)], rules=True, outbound=f"{prior}-12-31")
            self.assertEqual(detail["history"]["rows"]["outbound_ytd_people"]["total"], 2)
        with self.assertRaises(Conflict):
            self.action(
                "supplement", facts={}, use_history=confirm(detail, outbound_ytd_people="total")
            )
        refreshed = self.board.detail(self.key, "owner01")
        self.assertEqual(refreshed["history"]["rows"]["outbound_ytd_people"]["total"], 0)
        self.assertEqual(refreshed["history"]["rows"]["domestic_people"]["total"], 2)

    @unittest.skipUnless(OPA, "local OPA required")
    def test_concurrent_views_use_no_foreign_card_locks_and_no_foreign_approval_mutation(self):
        from concurrent.futures import ThreadPoolExecutor

        first = self.record([(1, 1)], rules=True)
        second = self.record([(1, 1), (2, 2)], rules=True)
        self.board.close()
        self.open()

        def view(key):
            return self.board.detail(key, "owner01")["history"]["rows"]["domestic_people"]["total"]

        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = [pool.submit(view, m["id"]) for m in (first, second, first, second)]
            self.assertEqual([f.result(timeout=15) for f in jobs], [2] * 4)

    @unittest.skipUnless(MEDIA, "local OPA and models required")
    def test_incomplete_fleet_keeps_known_subset_and_mixed_namespaces_never_merge(self):
        ext, body = example("image", Path(os.environ["VDC_FIXTURES"]))

        def send(roster):
            files = [Upload("media", "file." + ext, io.BytesIO(body)), roster]
            self.new(service(kind="image", rules=True, scene="product_test"), files)
            return self.run_job()

        roster = Upload(
            "collectors",
            "fleet.csv",
            io.BytesIO(b"vin,domestic\nZZZ90000000000001,yes\nZZZ90000000000002,unknown\n"),
        )
        prev = send(roster)
        fleet_row = prev["history"]["rows"]["domestic_vehicles"]
        self.assertEqual(fleet_row["total"], 1)
        self.assertFalse(fleet_row["options"])
        key = self.root / ".collectors.key"
        # Simulate two workspaces merged without the same local comparison key.
        key.write_bytes(os.urandom(32))
        current = send(fleet(1))
        self.assertNotIn("domestic_vehicles", current["history"]["rows"])
        self.assertIn("不同密钥", str(current["history"]["notes"]))
        self.assertEqual(current["history"]["rows"]["source_images"]["total"], 2)
        with self.assertRaises(ValueError):
            self.action(
                "supplement", facts={}, use_history=confirm(current, domestic_vehicles="total")
            )

    def test_two_synthetic_batches_have_independent_scope_from_unrelated_orders(self):
        self.record([(4, 4)], group=1)
        self.new(service(population={"group": 0}), sheet())
        self.run_job()
        for key in ("orders-a", "orders-b"):
            _, body = example(key, Path())
            visible = self.new(service(), sheet(body))
            self.assertEqual(visible["state"], "SCOPE")
            self.assertTrue(visible["plan"]["population"]["exercise"])
            last = self.run_job()
        self.assertEqual(last["history"]["batches"], 2)
        self.assertEqual(last["history"]["rows"]["domestic_people"]["total"], 3)
        self.assertEqual(last["history"]["rows"]["outbound_ytd_people"]["total"], 0)
        self.assertEqual(last["history"]["rows"]["vehicles"]["overlap"], 1)
        self.assertEqual(self.record([(5, 5)])["history"]["batches"], 2)

    @unittest.skipUnless(OPA, "local OPA required")
    def test_new_source_after_confirmation_requires_explicit_reopening_not_silent_regrade(self):
        from vdc.workbench.access import Denied

        self.record([(1, 1)])
        current = self.record([(2, 2)], rules=True)
        self.action("supplement", facts={}, use_history=confirm(current, domestic_people="total"))
        self.wait()
        agreed = self.run_job()
        self.assertEqual(agreed["state"], "HOLD")
        self.assertFalse(agreed["history"]["changed"])
        with self.assertRaises(ValueError):
            self.action("supplement", refresh_history=agreed["history"]["token"])
        owner_key = self.key
        self.record([(3, 3)])
        self.key = owner_key
        self.item = self.board.detail(self.key, "owner01")
        self.assertEqual(self.item["revision"], agreed["revision"])
        self.assertEqual(self.item["history"]["rows"]["domestic_people"]["total"], 3)
        self.assertIn("domestic_people", self.item["history"]["changed"])
        self.assertIn("合计 2 人", str(self.item["grading"]["source"]))
        with self.assertRaises((ValueError, Denied)):
            self.action("supplement", "biz", refresh_history=self.item["history"]["token"])
        with self.assertRaises(ValueError):
            self.action(
                "supplement",
                refresh_history=self.item["history"]["token"],
                facts={"domestic_people": 0},
            )
        with self.assertRaises(Conflict):
            self.action("supplement", refresh_history=agreed["history"]["token"])
        self.action("supplement", refresh_history=self.item["history"]["token"])
        self.wait()
        refreshed = self.run_job()
        self.assertFalse(refreshed["history"]["changed"])
        self.assertIn("domestic_people", {q["key"] for q in refreshed["questions"]})
        self.assertEqual(refreshed["history"]["rows"]["domestic_people"]["options"], {"total": 3})
        self.assertEqual(
            replay(self.board.engine(self.key), digest=agreed["revision"])["state"], "MATCH"
        )

    @unittest.skipUnless(OPA, "local OPA required")
    def test_equal_count_replacement_changes_confirmed_membership_not_frozen_report(self):
        previous = self.record([(1, 1)], rules=True)
        current = self.record([(2, 2)], rules=True)
        self.action("supplement", facts={}, use_history=confirm(current, domestic_people="total"))
        self.wait()
        frozen = self.run_job()
        self.assertFalse(frozen["history"]["changed"])
        self.assertNotIn("cohort", frozen["history"])
        self.key = previous["id"]
        self.item = self.board.detail(self.key, "owner01")
        self.action("supplement", facts={}, use_history=confirm(self.item, domestic_people="total"))
        self.wait()
        self.run_job()
        self.assertFalse(self.board.detail(frozen["id"], "owner01")["history"]["changed"])
        self.action("purge", confirm=self.key)
        self.record([(3, 3)], rules=True)
        self.board.close()
        self.open()
        latest = self.board.detail(frozen["id"], "owner01")
        self.assertEqual(latest["revision"], frozen["revision"])
        self.assertEqual(latest["history"]["rows"], frozen["history"]["rows"])
        self.assertIn("domestic_people", latest["history"]["changed"])
        self.assertEqual(replay(self.board.engine(frozen["id"]))["state"], "MATCH")
