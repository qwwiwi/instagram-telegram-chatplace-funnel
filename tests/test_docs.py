"""Offline checks of the skill texts: agents follow them literally, so wrong API facts are bugs."""
from __future__ import annotations

import re
import unittest
from collections.abc import Iterator
from pathlib import Path

import helpers

SKILLS = helpers.ROOT / "skills"

# The argument list right after mailings_update (prose, JSON or a python call) with a scheduling field.
SCHEDULE_IN_UPDATE = re.compile(r"mailings_update`?[\s\"',]*[({][^)}]*sent(At|Timezone)")


def skill_files() -> Iterator[tuple[Path, str]]:
    for path in sorted(SKILLS.rglob("*")):
        if path.suffix in {".md", ".py", ".json", ".html"}:
            yield path.relative_to(helpers.ROOT), path.read_text(encoding="utf-8")


class MailingApiTests(unittest.TestCase):
    def test_schedule_is_never_passed_to_mailings_update(self) -> None:
        bad = [str(p) for p, text in skill_files() if SCHEDULE_IN_UPDATE.search(text)]
        self.assertEqual(bad, [])

    def test_every_text_about_mailings_update_names_mailings_send(self) -> None:
        bad = [str(p) for p, text in skill_files() if "mailings_update" in text and "mailings_send" not in text]
        self.assertEqual(bad, [])

    def test_tool_list_names_mailings_send(self) -> None:
        text = (SKILLS / "chatplace-funnels" / "references" / "mcp-tools.md").read_text(encoding="utf-8")
        self.assertIn("mailings_send", text)


if __name__ == "__main__":
    unittest.main()
