"""Read-only weekly summaries from the handoff ledger."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from relay.ledger import Ledger
from relay.models import CHAIN, DISPLAY, Entry
from relay.util import money, parse_ts


def weekly_report(root: Path) -> str:
    """Summarize the latest recorded ISO week, without opening an engine.

    Weeks use each timestamp's recorded timezone, like the scheduler. Handoffs
    are non-internal ledger rows, including WAIT/STOP/KILL, not bot wakes.
    Pending yeses use each idea's latest Buyer row, including older waits.
    Spend comes from Buyer's DONE notes, in integer cents, not mutable state.
    """
    entries = Ledger(root / "ledger.jsonl").read()
    if not entries:
        return "No ledger entries yet (ledger.jsonl is missing or empty).\n"

    def week(entry: Entry) -> tuple[int, int]:
        year, number, _day = parse_ts(entry.ts).isocalendar()
        return year, number

    latest_week = max(week(entry) for entry in entries)
    counts: Counter[str] = Counter()
    latest_buyer: dict[str, Entry] = {}
    spent = 0
    for entry in entries:
        if entry.idea_id.startswith("_"):
            continue
        if entry.bot == "buyer":
            latest_buyer[entry.idea_id] = entry
        if week(entry) != latest_week:
            continue
        counts[entry.bot] += 1
        if entry.bot == "buyer" and entry.status == "DONE":
            purchase = re.fullmatch(r"bought \$(\d+)\.(\d{2})", entry.note)
            if purchase:
                spent += int(purchase[1]) * 100 + int(purchase[2])

    waiting = sorted(
        idea_id
        for idea_id, entry in latest_buyer.items()
        if entry.status == "WAIT"
    )
    year, number = latest_week
    lines = [
        f"weekly report {year}-W{number:02d}",
        "handoffs per bot (ledger rows, not wakes):",
    ]
    for bot in (*CHAIN, *sorted(counts.keys() - set(CHAIN))):
        lines.append(f"  {DISPLAY.get(bot, bot)}: {counts[bot]}")
    lines.append(
        "waiting for a human yes (latest ledger state): "
        + (", ".join(waiting) if waiting else "none")
    )
    lines.append(f"total spend this week: {money(spent)}")
    return "\n".join(lines) + "\n"
