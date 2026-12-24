"""Re-evaluate recorded aggregates without modifying the decision under review."""

import io
import json
import shutil
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from vdc import workflow
from vdc.cli import main

from .service.test_scope import ServiceCase

CLEAR = {"state": "clear_for_tested_rules", "hits": [], "missing": []}
HIT = {"state": "hit", "hits": ["VIN"], "missing": []}
UNKNOWN = {"state": "unknown", "hits": [], "missing": ["linked_person"]}


class RuleHistoryTests(ServiceCase):
    def run_case(self, initial=CLEAR, final=CLEAR):
        self.update(
            self.job,
            rule_facts={
                "scene": "vehicle",
                "item": "raw_vin",
                "outbound_ytd_people": 1000000,
                "linked_person": True,
            },
        )
        with patch("vdc.workflow.evaluate", side_effect=[initial, final]):
            return self.build()

    def replay(self, *args, expected=0):
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["replay", str(self.task), *args]), expected)
        return json.loads(out.getvalue())

    def test_no_recorded_facts_never_imply_a_pass(self):
        self.build()
        result = self.replay("--opa", str(self.root / "absent"), expected=3)
        self.assertEqual(result["state"], "NEEDS_REVIEW")
        self.assertEqual(result["reason"], "not_evaluated")

    def test_changed_hits_missing_and_original_and_copy_stay_separate(self):
        self.run_case(CLEAR, HIT)
        before = workflow.verify(self.task)
        with patch("vdc.rule_history.evaluate", side_effect=[HIT, UNKNOWN]) as evaluate:
            result = self.replay(expected=3)
        source, copy = [x.args[0] for x in evaluate.call_args_list]
        self.assertEqual(source["item"], "raw_vin")
        self.assertEqual(copy["item"], "pseudonym_vin")
        self.assertIs(copy["recoverable"], True)
        self.assertEqual(result["source"]["added_hits"], ["VIN"])
        self.assertEqual(result["candidate"]["removed_hits"], ["VIN"])
        self.assertEqual(result["candidate"]["added_missing"], ["linked_person"])
        self.assertIn("合规复核人", str(result["candidate"]["follow_up"]))
        self.assertNotIn("synthetic-test", str(result))
        self.assertNotIn("outbound_ytd_people", str(result))
        self.assertEqual(before, workflow.verify(self.task))

    def test_replay_can_target_an_earlier_successful_attempt(self):
        first = self.run_case(HIT, HIT)
        self.update(self.job, corrections=[])
        self.run_case(CLEAR, CLEAR)
        with patch("vdc.rule_history.evaluate", return_value=HIT):
            result = self.replay("--digest", first["digest"])
        self.assertEqual(result["digest"], first["digest"])
        self.assertNotEqual(result["digest"], self.digest)
        self.assertEqual(result["state"], "MATCH")

    def test_version_change_even_if_decisions_unchanged(self):
        with patch("vdc.workflow._rule_hash", return_value="1" * 64):
            self.run_case()
        with patch("vdc.rule_history.evaluate", return_value=CLEAR):
            result = self.replay(expected=3)
        self.assertTrue(result["rule_changed"])
        self.assertFalse(result["source"]["changed"])

    def test_incomplete_or_tampered_record_stops_before_evaluation(self):
        self.run_case()
        (self.folder / "facts.candidate.json").write_text("{}")
        from vdc.rule_history import replay

        with patch("vdc.rule_history.evaluate") as evaluate:
            for digest in (None, "../escape", "0" * 64):
                with self.assertRaises(ValueError):
                    replay(self.task, digest=digest)
            evaluate.assert_not_called()

    @unittest.skipUnless(shutil.which("opa"), "requires local OPA")
    def test_real_opa_match_is_not_a_release(self):
        self.update(
            self.job,
            rule_facts={
                "scene": "vehicle",
                "item": "raw_vin",
                "linked_person": True,
                "outbound_ytd_people": 1000000,
            },
        )
        state = self.build()
        self.assertEqual(state["state"], "HOLD")
        result = self.replay()
        self.assertEqual(result["source"]["current"]["hits"], ["VIN"])
        self.assertEqual(result["candidate"]["current"]["hits"], ["VIN"])
        self.assertEqual(workflow.verify(self.task)["state"], "HOLD")
