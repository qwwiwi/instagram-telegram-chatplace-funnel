"""Offline tests of the telegram-broadcast skill: its client, funnel snapshot and mailing rules."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest import mock

import helpers

SKILL = helpers.ROOT / "skills" / "telegram-broadcast"


def load(name: str, client: ModuleType | None = None) -> ModuleType:
    """Import a script of this skill; its ``broadcast_client`` must not be the one of chatplace-funnels."""
    spec = importlib.util.spec_from_file_location(f"broadcast_{name}", SKILL / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with mock.patch.dict(sys.modules, {spec.name: module, **({"broadcast_client": client} if client else {})}), \
            mock.patch.object(sys, "path", list(sys.path)):
        spec.loader.exec_module(module)
    return module


class ClientTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = load("broadcast_client")

    def answer(self, result: Any) -> str:
        return json.dumps({"result": {"content": [{"type": "text", "text": json.dumps(result)}]}})

    def test_checked_mailing_send_goes_as_one_tool_call(self) -> None:
        with mock.patch.object(self.client, "_post", return_value=self.answer({"ok": True})) as post:
            self.assertEqual(self.client.call("mailings_send", {"mailingId": "M1"}, send_checked=True), {"ok": True})
        self.assertEqual(post.call_args.args[0]["params"], {"name": "mailings_send", "arguments": {"mailingId": "M1"}})

    def test_tool_error_answer_raises(self) -> None:
        with mock.patch.object(self.client, "_post", return_value=self.answer({"type": "error", "message": "x"})):
            with self.assertRaises(self.client.ChatPlaceError):
                self.client.call("mailings_update", {})


class FunnelStageTests(unittest.TestCase):
    def test_stage_is_counted_from_messages(self) -> None:
        stage = load("funnel_stage", load("broadcast_client"))
        client = lambda text: {"side": "client", "message": text}  # noqa: E731
        self.assertEqual(stage.stage_of([client("/start")], "Записаться", "Оставь телефон"), stage.STAGES[3])
        self.assertEqual(stage.stage_of([client("Записаться")], "Записаться", "Оставь телефон"), stage.STAGES[2])
        self.assertEqual(stage.stage_of([client("contact:+10000000000")], "Записаться", ""), stage.STAGES[1])
        self.assertEqual(stage.stage_of([client("contact:+10000000000"), client("a@example.com")], "", ""),
                         stage.STAGES[0])


class SnapshotCommandTests(unittest.TestCase):
    """One chat from before the announcement, one that got it, one empty."""

    CHATS = {
        "old": [{"side": "client", "message": "contact:+10000000000", "createdAt": 1},
                {"side": "client", "message": "a@example.com", "createdAt": 2}],
        "new": [{"side": "client", "message": "b@example.com", "createdAt": 5},
                {"side": "bot", "message": "<b>Открыта запись</b> на эфир", "createdAt": 10},
                {"side": "client", "message": "Записаться", "createdAt": 11}],
        "empty": [],
    }

    def run_snapshot(self, *argv: str) -> str:
        client = load("broadcast_client")
        client.call = lambda tool, args, timeout=0: (  # type: ignore[attr-defined]
            [{"id": c, "clientName": c} for c in self.CHATS] if tool == "chats_list" else self.CHATS[args["chatId"]])
        stage = load("funnel_stage", client)
        with mock.patch.object(sys, "argv", ["funnel_stage.py", *argv]), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(stage.main(), 0)
        return out.getvalue()

    def test_announce_limits_the_snapshot_to_one_funnel(self) -> None:
        out = self.run_snapshot("--announce", "Открыта запись", "--button", "Записаться")
        self.assertIn("CHATS: 1", out)
        self.assertIn("2. pressed button: 1", out)
        self.assertNotIn("phone and email:", out)

    def test_without_announce_it_says_that_all_funnels_are_mixed(self) -> None:
        out = self.run_snapshot("--button", "Записаться")
        self.assertIn("ВНИМАНИЕ", out)
        self.assertIn("CHATS: 2", out)  # the empty chat saw nothing

    def test_csv_goes_into_a_folder_that_does_not_exist_yet(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "out" / "stages.csv"
            self.run_snapshot("--csv", str(path))
            self.assertTrue(path.is_file())


class ExportCommandTests(unittest.TestCase):
    def test_documented_export_counts_every_stage_into_an_ignored_folder(self) -> None:
        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        exports = [line for line in text.splitlines() if "funnel_stage.py" in line and "--csv" in line]
        self.assertTrue(exports)
        for line in exports:
            self.assertIn("--button", line)
            self.assertIn("--phone-prompt", line)
            self.assertIn("--csv out/", line)


class CsvTests(unittest.TestCase):
    def test_telegram_name_cannot_become_a_spreadsheet_formula(self) -> None:
        stage = load("funnel_stage", load("broadcast_client"))
        for name in ("=1+1", "+1", "-1", "@x"):
            self.assertEqual(stage.csv_safe(name), "'" + name)
        self.assertEqual(stage.csv_safe("Анна"), "Анна")
        self.assertEqual(stage.csv_safe(""), "")


class SkillTextTests(unittest.TestCase):
    def test_send_is_never_in_the_code_block_that_builds_the_mailing(self) -> None:
        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        for block in text.split("```")[1::2]:
            if "mailings_create" in block:
                self.assertNotIn("mailing.py send", block)
        self.assertIn("`mailings_send` не повторяй", text)

    def test_mailing_steps_and_place_in_system(self) -> None:
        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        for command in ("mailing.py test-setup", "mailing.py test ", "mailing.py send"):
            self.assertIn(command, text)
        self.assertIn("multipleClick", text)
        self.assertIn("## Место в системе", (SKILL / "README.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
