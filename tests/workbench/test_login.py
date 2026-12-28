"""The shared page token never identifies a user. Invitations stay on disk only."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from vdc.workbench.access import Roster
from vdc.workbench.login import Logins, Unauthorized


class LocalLoginTests(unittest.TestCase):
    def setUp(self):
        self.roster = Roster()
        self.sessions = Logins(self.roster)
        self.entry = self.sessions.codes["apply01"]

    def test_distinct_session_logout_expiry_and_restart(self):
        with patch("vdc.workbench.login.monotonic", return_value=10):
            key = self.sessions.enter({"code": self.entry})
            another = self.sessions.enter({"code": self.entry})
            self.assertNotEqual(key, another)
            self.assertNotEqual(key, self.entry)
            self.assertEqual(self.sessions.resolve(key), "apply01")
            self.sessions.leave(key)
            with self.assertRaises(Unauthorized):
                self.sessions.resolve(key)
            self.assertEqual(self.sessions.resolve(another), "apply01")
            with self.assertRaises(Unauthorized):
                Logins(self.roster).resolve(another)
        with (
            patch("vdc.workbench.login.monotonic", return_value=10 + 8 * 3600),
            self.assertRaises(Unauthorized),
        ):
            self.sessions.resolve(another)
        for invalid in (
            {},
            {"code": self.entry, "actor": "biz01"},
            {"code": None},
            {"code": "biz01"},
        ):
            with self.assertRaises(Unauthorized):
                self.sessions.enter(invalid)

    def test_portal_is_local_private_and_not_served(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.sessions.launcher(Path(tmp), 8765) as page:
                self.assertEqual(page.parent, Path(tmp))
                if os.name != "nt":
                    self.assertEqual(page.stat().st_mode & 0o777, 0o600)
                html = page.read_text()
                self.assertIn("127.0.0.1:8765/#entry=" + self.entry, html)
                self.assertNotIn("?entry=", html)
                self.assertIn("业务复核人", html)
                self.assertNotIn("<script", html)
                self.assertEqual(html.count('class="vdc-sky"'), 1)
                self.assertEqual(html.count('class="vdc-brand"'), 1)
                self.assertNotIn("__VDC_", html)
                self.assertNotIn('<link rel="stylesheet"', html)
            self.assertFalse(page.exists())

    def test_roster_file_rejects_duplicate_ids_and_invalid_data(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "users.json"
            for bad in (
                "{}",
                '{"applicant":["a"],"business":["A"],"compliance":["c"]}',
                '{"applicant":["a"],"business":["b"],"compliance":["<test>"]}',
            ):
                path.write_text(bad)
                with self.assertRaises(ValueError):
                    Roster.load(path)
            path.write_text('{"applicant":["A"],"business":["B","B2"],"compliance":["C"]}')
            group = Roster.load(path)
            self.assertEqual(group.identity("a")["role"], "applicant")
            self.assertEqual(group.profile("a")["assignees"]["business"], ["b", "b2"])
            self.assertEqual(group.profile("b")["assignees"], {})
