"""Independent answer keys, metric denominators, comparison safety and geometry."""

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from vdc.evaluation.compare import changes, compare, failures
from vdc.evaluation.datasets import FORMAT, builtin, media_set, template, text_set
from vdc.evaluation.engine import execute
from vdc.evaluation.media import frame_result
from vdc.evaluation.public import independent, measures, pii
from vdc.evaluation.score import Score, text_score
from vdc.evaluation.structured import score_tables
from vdc.files import as_json, sha


def score(raw, profile="current"):
    return text_score(
        text_set(as_json({"format": FORMAT, **raw})).records, profile, lambda i: None
    ).result()


def row(**overrides):
    return {"text": "电话19900000001", "expect": "redact", "spans": [[2, 13, "phone"]], **overrides}


def labels(**overrides):
    return (
        as_json(
            {
                "asset_id": "untrusted",
                "source_sha256": sha(b"image"),
                "frame": 0,
                "objects": [{"track_id": "anonymous", "kind": "face", "box": [1, 2, 30, 40]}],
                **overrides,
            }
        ).replace(b"\n", b"")
        + b"\n"
    )


class Validation(unittest.TestCase):
    def test_deterministic_distinct_versions_and_examples(self):
        sample = text_set(template())
        self.assertEqual(sample.total, 4)
        changed = json.loads(template())
        changed["fields"][0]["gold"] = None
        self.assertNotEqual(sample.digest, text_set(as_json(changed)).digest)
        self.assertEqual(
            sample.digest, text_set(json.dumps(json.loads(template())).encode()).digest
        )
        self.assertEqual({builtin(k).total for k in ("photos", "clip")}, {12, 28})

    def test_templates_and_unknown_fields_fail_closed(self):
        for raw in (
            b'{"format":"vdc.eval.v1","format":"vdc.eval.v1"}',
            b"[]",
            b"{}",
            as_json({"format": FORMAT, "fields": [], "notes": []}),
            as_json({"format": FORMAT, "models": ["A", "=1"]}),
            as_json(
                {
                    "format": FORMAT,
                    "fields": [{"gold": "vin", "table": "bad", "values": [], "header": "VIN"}],
                }
            ),
            as_json({"format": FORMAT, "notes": [row()], "path": "/private"}),
            as_json({"format": FORMAT, "notes": [row(text="●" * 2050)]}),
            as_json(
                {
                    "format": FORMAT,
                    "cases": [
                        {
                            "case": {"scene": "vehicle", "item": "raw_vin"},
                            "expected": None,
                            "code": "BAD",
                            "missing": ["linked_person"],
                        }
                    ],
                }
            ),
        ):
            with self.subTest(size=len(raw)), self.assertRaises(ValueError):
                text_set(raw)

    def test_strict_unicode_offsets(self):
        for spans in (
            [[False, 1, "phone"]],
            [[0, 0, "phone"]],
            [[0, 500, "phone"]],
            [[0, 3, "other"]],
            [[0, 2, "phone"], [1, 6, "owner_name"]],
            [[2, 8, "email"], [0, 1, "vin"]],
            [],
            [[]],
        ):
            with self.subTest(spans=spans), self.assertRaises(ValueError):
                score({"notes": [row(spans=spans)]})
        with self.assertRaises(ValueError):
            score({"notes": [row(expect="keep")]})
        with self.assertRaises(ValueError):
            score({"notes": [row(private=True)]})
        with self.assertRaises(ValueError):
            score({"notes": [row(text=" a", spans=[[0, 1, "phone"]])]})

    def test_media_digest_order_boundaries_and_untrusted_names(self):
        sample = media_set(labels(), b"image", ".jpg")
        self.assertEqual(sample.total, 1)
        self.assertNotIn("untrusted", str(sample.records))
        for raw in (
            labels(source_sha256="0" * 64),
            labels(frame=True),
            labels(frame=1),
            labels() + labels(),
            labels(objects=[{"track_id": "x", "kind": "face", "box": [0, 0, 0, 0]}]),
            labels(
                objects=[{"track_id": "x", "kind": "face", "box": [0, 0, 1, 1], "private": "bad"}]
            ),
            labels(asset_id="../other"),
            labels(file="other.mp4"),
        ):
            with self.subTest(size=len(raw)), self.assertRaises(ValueError):
                media_set(raw, b"image", ".mp4")
        video = media_set(labels() + labels(frame=1, objects=[]), b"image", ".mp4")
        self.assertEqual(video.total, 2)

    def test_unapproved_public_snapshots_cannot_be_substituted(self):
        for convert in (pii, independent):
            with self.assertRaises(ValueError):
                convert(b"{}")
        with self.assertRaises(ValueError):
            measures("未注明口径")


class Metrics(unittest.TestCase):
    def test_no_raw_data_in_failures_and_null_denominators(self):
        data = {
            "fields": [
                {
                    "table": "orders",
                    "header": "private-column",
                    "values": ["19900000001"],
                    "gold": "phone",
                }
            ],
            "notes": [row(text="秘密代号", spans=[[0, 4, "owner_name"]])],
        }
        result = score(data)
        for token in ("秘密代号", "19900000001", "private-column"):
            self.assertNotIn(token, str(result))
        metrics = result["metrics"]
        self.assertEqual(metrics["classification"]["count"], 0)
        self.assertEqual(metrics["field_miss"]["count"], 1)
        self.assertEqual(metrics["entity_miss"]["count"], 1)
        self.assertEqual(metrics["redaction"]["count"], 0)
        self.assertEqual(metrics["keep"]["total"], 0)
        self.assertEqual(result["failed"], 2)

    def test_uncovered_filters_identify_the_problem_not_every_neighboring_category(self):
        item = row(text="示例甲 19900000001", spans=[[0, 3, "owner_name"], [4, 15, "phone"]])
        result = score({"notes": [item]})
        self.assertEqual(result["groups"]["owner_name"]["uncovered"], 1)
        self.assertEqual(result["groups"]["phone"]["uncovered"], 0)
        self.assertEqual(failures(result, label="phone")["total"], 0)
        failure = failures(result, label="owner_name")["items"][0]
        self.assertEqual(failure["reason"], "存在未全遮实体")
        self.assertIn("[0,3)", failure["uncovered"])
        self.assertNotIn("示例甲", str(failure))

    def test_held_and_exact_are_independent_of_coverage(self):
        result = score(
            {
                "notes": [
                    row(),
                    row(spans=[[2, 11, "phone"]]),
                    row(text="联系 user @ example.invalid", spans=[[3, 25, "email"]]),
                ]
            }
        )
        metrics = result["metrics"]
        self.assertEqual(metrics["redaction"]["count"], 1)
        self.assertEqual(metrics["entity_miss"]["count"], 2)
        self.assertEqual(metrics["held"]["count"], 1)
        self.assertEqual(metrics["uncovered"]["count"], 0)
        self.assertEqual(metrics["uncovered"]["total"], 2)
        self.assertEqual(metrics["auto_miss"]["count"], 1)
        self.assertEqual(result["groups"]["email"]["held"], 1)
        self.assertEqual(result["failures"][0]["reason"], "区间或类别不符")

    def test_partial_labelled_text_is_never_credited_for_full_redaction(self):
        result = score({"notes": [row(expect="observe")]})
        self.assertEqual(result["metrics"]["redaction"]["total"], 0)
        self.assertEqual(result["metrics"]["entity_miss"]["total"], 1)
        self.assertEqual(result["details"]["observe"], 1)

    def test_non_sensitive_controls_do_not_inflate_results(self):
        result = score({"notes": [row(expect="keep", spans=[]), row(expect="review", spans=[])]})
        self.assertEqual(result["metrics"]["redaction"]["total"], 0)
        self.assertEqual(result["metrics"]["review"]["count"], 0)
        self.assertEqual(result["metrics"]["keep"]["count"], 0)
        self.assertEqual(result["failed"], 2)

    def test_real_structured_runs_have_same_input_and_fresh_aliases(self):
        inputs = []
        for current in (False, True):
            with tempfile.TemporaryDirectory() as directory:
                sample = text_set(
                    as_json({"format": FORMAT, "models": ["Test-A", "Test-A", "Test-B"]})
                )
                result = score_tables(sample, current, Path(directory), lambda i: None)
                inputs.append(result.details["inputs"])
                self.assertEqual(result.counts["masked"], [6, 6])
                self.assertTrue(result.details["reconciled"])
                self.assertEqual(result.details["suppressed"], int(current))
                self.assertEqual(result.details["generalized"], 6 * current)
                self.assertNotIn("Test-A", str(result.result()))
                self.assertFalse(result.failures)
        self.assertEqual(inputs[0], inputs[1])

    def test_box_overlap_and_empty_frame_failures(self):
        scorecard = Score()
        face = {"kind": "face", "box": [1, 1, 12, 12], "track_id": "hidden"}
        mask = {"kind": "face", "box": [2, 2, 12, 12], "origin": "model"}
        wrong = {"kind": "plate", "box": [1, 1, 12, 12], "origin": "model"}
        frame_result(scorecard, 0, 0, 16, 16, [face], [mask, wrong], [face])
        frame_result(scorecard, 1, 1, 16, 16, [], [mask], [])
        self.assertEqual(scorecard.counts["false_mask"], [2, 3])
        self.assertEqual(scorecard.counts["plate_false"], [1, 1])
        self.assertEqual(scorecard.counts["face_false"], [1, 2])
        self.assertNotIn("hidden", str(scorecard.result()))
        self.assertEqual(scorecard.failures[0]["reason"], "漏遮与误遮")
        self.assertEqual(scorecard.failures[1]["frame"], 1)


class Comparison(unittest.TestCase):
    def result(self, profile):
        return execute(
            builtin("service"),
            profile,
            Path("."),
            lambda i: None,
            models=Path("."),
            fixtures=Path("."),
            opa="opa",
        )

    def test_fixed_persistent_new_and_counterfactual(self):
        a, b = self.result("reference"), self.result("current")
        diff = compare(a, b)
        self.assertGreater(diff["points"]["classification"], 0)
        self.assertEqual(diff["mode"], "策略变化")
        self.assertGreater(diff["differences"]["fixed"], 0)
        self.assertEqual(changes(b, a)["new"], changes(a, b)["fixed"])
        self.assertEqual(compare(a, a)["mode"], "同版本复跑")
        changed = copy.deepcopy(b)
        changed["version"]["source"] = "e" * 64
        self.assertEqual(compare(b, changed)["mode"], "版本变化")
        self.assertEqual(compare(a, changed)["mode"], "版本与策略变化")

    def test_pagination_search_and_categories(self):
        old, new = self.result("reference"), self.result("current")
        data = failures(new, base=old, group="fixed")
        self.assertGreater(data["total"], len(data["items"]))
        second = failures(new, base=old, group="fixed", page=2)
        self.assertTrue(second["items"])
        self.assertFalse({r["key"] for r in second["items"]} & {r["key"] for r in data["items"]})
        self.assertEqual(
            failures(old, query="t0001")["total"],
            int(any(r["key"] == "T0001" for r in old["failures"])),
        )
        for item in failures(old, label="vin")["items"]:
            self.assertIn("vin", item["labels"])
        with self.assertRaises(ValueError):
            failures(old, group="persistent")
        with self.assertRaises(ValueError):
            failures(new, page=True)

    def test_samples_inputs_and_metrics_must_match(self):
        a = self.result("current")
        for key in ("digest", "input_digest", "metric_version"):
            b = copy.deepcopy(a)
            (b["version"] if key == "metric_version" else b)[key] = "replaced"
            with self.assertRaises(ValueError):
                compare(a, b)

    def test_mid_run_revision_change_is_not_reported(self):
        with (
            patch("vdc.evaluation.engine.fingerprint", side_effect=["v1", "v2"]),
            self.assertRaises(ValueError),
        ):
            self.result("current")
