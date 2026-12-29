"""Chinese conversational redaction regression; generated data only."""

import unittest

from vdc.service.redact import redact

PHONE = "19900000001"
EMAIL = "qa@example.org"


def dialogue(text, **kwargs):
    return redact(text, {}, profile="cn_dialogue", **kwargs)


class DialogueCase(unittest.TestCase):
    def check(self, text, expected, *terms):
        evidence = []
        result, counts = dialogue(text, evidence=evidence)
        self.assertEqual(result, expected)
        self.assertEqual([text[e["start"] : e["end"]] for e in evidence], list(terms))
        self.assertEqual(sum(counts.values()), len(terms))
        self.assertEqual(dialogue(expected), (expected, {}))
