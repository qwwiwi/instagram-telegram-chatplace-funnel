"""Offline tests of the telegram-broadcast skill: its client, funnel snapshot and mailing rules."""
from __future__ import annotations

import importlib.util
import json
import sys
import unittest
from types import ModuleType
from typing import Any
from unittest import mock

import helpers

SKILL = helpers.ROOT / "skills" / "telegram-broadcast"


def load(name: str, client: ModuleType | None = None) -> ModuleType:
    """Import a script of this skill; its ``cp_client`` must not be the one of chatplace-funnels."""
    spec = importlib.util.spec_from_file_location(f"broadcast_{name}", SKILL / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with mock.patch.dict(sys.modules, {spec.name: module, **({"cp_client": client} if client else {})}), \
            mock.patch.object(sys, "path", list(sys.path)):
        spec.loader.exec_module(module)
    return module


class ClientTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = load("cp_client")

    def answer(self, result: Any) -> str:
        return json.dumps({"result": {"content": [{"type": "text", "text": json.dumps(result)}]}})

    def test_mailing_send_goes_as_one_tool_call(self) -> None:
        with mock.patch.object(self.client, "_post", return_value=self.answer({"ok": True})) as post:
            self.assertEqual(self.client.call("mailings_send", {"mailingId": "M1"}), {"ok": True})
        self.assertEqual(post.call_args.args[0]["params"], {"name": "mailings_send", "arguments": {"mailingId": "M1"}})

    def test_tool_error_answer_raises(self) -> None:
        with mock.patch.object(self.client, "_post", return_value=self.answer({"type": "error", "message": "x"})):
            with self.assertRaises(self.client.ChatPlaceError):
                self.client.call("mailings_update", {})


class FunnelStageTests(unittest.TestCase):
    def test_stage_is_counted_from_messages(self) -> None:
        stage = load("funnel_stage", load("cp_client"))
        client = lambda text: {"side": "client", "message": text}  # noqa: E731
        self.assertEqual(stage.stage_of([client("/start")], "Записаться", "Оставь телефон"), stage.STAGES[3])
        self.assertEqual(stage.stage_of([client("Записаться")], "Записаться", "Оставь телефон"), stage.STAGES[2])
        self.assertEqual(stage.stage_of([client("contact:+10000000000")], "Записаться", ""), stage.STAGES[1])
        self.assertEqual(stage.stage_of([client("contact:+10000000000"), client("a@example.com")], "", ""),
                         stage.STAGES[0])


class CsvTests(unittest.TestCase):
    def test_telegram_name_cannot_become_a_spreadsheet_formula(self) -> None:
        stage = load("funnel_stage", load("cp_client"))
        for name in ("=1+1", "+1", "-1", "@x"):
            self.assertEqual(stage.csv_safe(name), "'" + name)
        self.assertEqual(stage.csv_safe("Анна"), "Анна")
        self.assertEqual(stage.csv_safe(""), "")


class SkillTextTests(unittest.TestCase):
    def test_send_is_never_in_the_code_block_that_builds_the_mailing(self) -> None:
        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        sending = [b for b in text.split("```")[1::2] if 'call("mailings_send"' in b]
        self.assertTrue(sending)
        for block in sending:
            self.assertNotIn("mailings_create", block)
            self.assertNotIn("mailings_update", block)
            self.assertNotIn("datetime(2026", block)
        self.assertIn("`mailings_send` не повторяй", text)

    def test_mailing_steps_and_place_in_system(self) -> None:
        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn('call("mailings_send"', text)
        self.assertIn("multipleClick", text)
        self.assertIn("## Место в системе", (SKILL / "README.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
