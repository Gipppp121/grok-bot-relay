"""Weekly CLI summaries never mutate the workspace or open sockets."""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from relay.cli import main
from relay.demo import simulate_week
from relay.ledger import Ledger
from relay.models import Entry
from relay.workspace import init_workspace

REPO = Path(__file__).resolve().parents[1]
NO_LEDGER = "No ledger entries yet (ledger.jsonl is missing or empty).\n"


class ReportTests(unittest.TestCase):
    def report(self, root: Path) -> str:
        output = io.StringIO()
        with patch("socket.socket", side_effect=AssertionError("no sockets")):
            with contextlib.redirect_stdout(output):
                code = main(["report", "--root", str(root)])
        self.assertEqual(code, 0)
        return output.getvalue()

    def snapshot(self, root: Path) -> dict:
        return {
            str(path.relative_to(root)): (
                path.stat().st_mtime_ns,
                path.read_bytes() if path.is_file() else None,
            )
            for path in [root, *root.rglob("*")]
        }

    def test_missing_workspace_stays_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "missing"
            self.assertEqual(self.report(root), NO_LEDGER)
            self.assertFalse(root.exists())

    def test_missing_ledger_with_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_workspace(root)
            (root / "ledger.jsonl").unlink()
            before = self.snapshot(root)
            self.assertEqual(self.report(root), NO_LEDGER)
            self.assertEqual(self.snapshot(root), before)

    def test_empty_ledger_after_init(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_workspace(root)
            before = self.snapshot(root)
            self.assertEqual(self.report(root), NO_LEDGER)
            self.assertEqual(self.snapshot(root), before)

    def test_demo_week_is_read_only_and_offline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_workspace(root)
            with patch("socket.socket", side_effect=AssertionError("no sockets")):
                simulate_week(root)
            ledger_before = (root / "ledger.jsonl").read_bytes()
            before = self.snapshot(root)
            self.assertEqual(
                self.report(root),
                "weekly report 2026-W44\n"
                "handoffs per bot (ledger rows, not wakes):\n"
                "  Scout: 13\n"
                "  Pain Miner: 13\n"
                "  Judge: 13\n"
                "  Builder: 9\n"
                "  Pitch: 9\n"
                "  Buyer: 9\n"
                "  Chief: 6\n"
                "waiting for a human yes (latest ledger state): idea-12, idea-13\n"
                "total spend this week: $39.00\n",
            )
            self.assertEqual((root / "ledger.jsonl").read_bytes(), ledger_before)
            self.assertEqual(self.snapshot(root), before)

    def test_latest_iso_week_and_waiting_backlog_without_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = Ledger(root / "ledger.jsonl")
            rows = [
                ("2026-10-26T09:00:00+00:00", "buyer", "old-buy", "DONE", "bought $2.00"),
                ("2026-10-26T09:01:00+00:00", "buyer", "still-waiting", "WAIT", "needs human yes"),
                ("2026-10-26T09:02:00+00:00", "buyer", "resolved", "WAIT", "needs human yes"),
                ("2026-11-02T09:00:00+00:00", "buyer", "resolved", "DONE", "bought $1.05"),
                ("2026-11-02T09:01:00+00:00", "buyer", "over-cap", "STOP", "spend cap"),
                ("2026-11-02T09:02:00+00:00", "judge", "not-buyer", "WAIT", "not a purchase"),
                ("2026-11-02T09:03:00+00:00", "scout", "_clock", "DONE", "clock"),
                # The last row need not have the maximum timestamp.
                ("2026-10-26T09:03:00+00:00", "buyer", "old-buy-2", "DONE", "bought $9.00"),
            ]
            for row in rows:
                ledger.append(Entry(*row))
            before = self.snapshot(root)
            text = self.report(root)
            self.assertIn("weekly report 2026-W45\n", text)
            self.assertIn("  Scout: 0\n", text)
            self.assertIn("  Buyer: 2\n", text)
            self.assertIn("latest ledger state): still-waiting\n", text)
            self.assertIn("total spend this week: $1.05\n", text)
            self.assertEqual(self.snapshot(root), before)

    def test_later_scout_handoff_does_not_hide_buyer_wait(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = Ledger(root / "ledger.jsonl")
            ledger.append(Entry(
                "2026-10-26T09:00:00+00:00", "buyer", "idea-12",
                "WAIT", "needs human yes",
            ))
            ledger.append(Entry(
                "2026-11-02T09:00:00+00:00", "scout", "idea-12",
                "DONE", "found again",
            ))
            before = self.snapshot(root)
            text = self.report(root)
            self.assertIn("weekly report 2026-W45\n", text)
            self.assertIn("latest ledger state): idea-12\n", text)
            self.assertEqual(self.snapshot(root), before)

    def test_iso_year_boundary_and_no_waits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = Ledger(root / "ledger.jsonl")
            ledger.append(Entry("2027-01-03T23:00:00+00:00", "buyer", "old", "DONE", "bought $9.99"))
            ledger.append(Entry("2027-01-04T00:00:00+00:00", "buyer", "new", "DONE", "bought $0.01"))
            text = self.report(root)
            self.assertIn("weekly report 2027-W01\n", text)
            self.assertIn("latest ledger state): none\n", text)
            self.assertIn("total spend this week: $0.01\n", text)

    def test_cli_from_workspace_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = os.environ.copy()
            env["PYTHONPATH"] = str(REPO)
            result = subprocess.run(
                [sys.executable, "-B", "-m", "relay", "report"],
                cwd=root, env=env, text=True, capture_output=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, NO_LEDGER)
            self.assertEqual(result.stderr, "")
            self.assertEqual(list(root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
