"""What a beginner copies from the docs must run: recipes, commands, module names, Python version."""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest import mock

import helpers

ROOT = helpers.ROOT
BROADCAST = ROOT / "skills" / "telegram-broadcast"


def docs() -> list[Path]:
    return [ROOT / "README.md", *sorted((ROOT / "skills").rglob("*.md"))]


class FakeBot:
    """Enough of ChatPlace for the registration recipe."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.said: list[str] = []
        self.made = 0

    def __call__(self, tool: str, args: dict[str, Any], timeout: int = 120) -> Any:
        self.calls.append((tool, args))
        if tool in ("tags_list", "variables_list"):
            return []
        if tool == "automations_get_detail":
            return {"steps": [{"id": "step", "messages": [{"id": "announce"}]}]}
        if tool == "chats_list":
            return [{"id": "broken"}, {"id": "me"}]
        if tool == "chats_messages":
            if args["chatId"] == "broken":
                raise RuntimeError("HTTP 500")
            return [{"side": "client", "message": text} for text in self.said]
        if tool.endswith("_create"):
            self.made += 1
            return {"id": args.get("name") if tool == "tags_create" else f"id{self.made}"}
        return {"ok": True}

    def args_of(self, tool: str) -> list[dict[str, Any]]:
        return [a for t, a in self.calls if t == tool]


class RegistrationRecipeTests(unittest.TestCase):
    def setUp(self) -> None:
        text = (BROADCAST / "references" / "registration.md").read_text(encoding="utf-8")
        self.build, self.publish = re.findall(r"```python\n(.*?)```", text, re.S)
        self.bot = FakeBot()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cwd = tmp.name

    def run_block(self, code: str) -> None:
        client = ModuleType("broadcast_client")
        client.call = self.bot  # type: ignore[attr-defined]
        client.ChatPlaceError = RuntimeError  # type: ignore[attr-defined]
        with mock.patch.dict(sys.modules, {"broadcast_client": client}), \
                mock.patch.dict(os.environ, {"CHATPLACE_TG_BOT_ID": "BOT"}), \
                mock.patch.object(sys, "path", list(sys.path)), \
                contextlib.redirect_stdout(io.StringIO()):
            previous = os.getcwd()  # contextlib.chdir needs 3.11, the kit promises 3.10
            os.chdir(self.cwd)
            try:
                exec(compile(code, "registration.md", "exec"), {"__name__": "__main__"})
            finally:
                os.chdir(previous)

    def test_build_makes_the_whole_chain_and_opens_it_only_to_the_tester(self) -> None:
        self.run_block(self.build)
        next_of = {a["triggerMessageId"]: a["sendMessageId"] for a in self.bot.args_of("automations_messages_connect")}
        start = self.bot.args_of("automations_buttons_connect")[0]["nextMessageId"]
        chain = [start]
        while chain[-1] in next_of:
            chain.append(next_of[chain[-1]])
        self.assertEqual(len(chain), len(self.bot.args_of("automations_messages_create")))
        subactions = {a["messageId"]: a["subActions"] for a in self.bot.args_of("automations_actions_setup")}
        order = [s for block in chain for s in subactions.get(block, [])]
        labels = [s["actionLabel"] for s in order]
        self.assertLess(labels.index("request_phone"), labels.index("user_response"))
        registered = [i for i, s in enumerate(order) if "зарегистрирован" in s.get("tagIds", [])]
        self.assertEqual(len(registered), 1)
        self.assertGreater(registered[0], labels.index("user_response"))
        word = self.bot.args_of("automations_triggers_set")[0]["startMessages"]
        self.assertNotEqual(word, ["webinar"])
        self.assertNotIn("ref_links_create", [t for t, _ in self.bot.calls])

    def test_publish_needs_the_test_then_sets_the_word_and_the_link(self) -> None:
        self.run_block(self.build)
        with self.assertRaises(SystemExit):
            self.run_block(self.publish)
        self.assertEqual(self.bot.args_of("ref_links_create"), [])
        self.bot.said = [self.bot.args_of("automations_triggers_set")[0]["startMessages"][0]]
        self.run_block(self.publish)
        self.assertEqual(self.bot.args_of("automations_triggers_set")[-1]["startMessages"], ["webinar"])
        self.assertIn("записан", self.bot.args_of("ref_links_create")[0]["tagIds"])


class CommandPathTests(unittest.TestCase):
    def test_every_script_command_works_from_the_repository_root(self) -> None:
        command = re.compile(r"(?:python3\s+|(?<![\w/.<>-])(?=scripts/))([\w./-]+\.(?:py|sh))\b")
        bad: list[str] = []
        for path in docs():
            for block in re.findall(r"```(?:bash)?\n(.*?)```", path.read_text(encoding="utf-8"), re.S):
                bad += [f"{path.relative_to(ROOT)}: {script}" for script in command.findall(block)
                        if not (ROOT / script).is_file()]
        self.assertEqual(bad, [])

    def test_script_modules_have_unique_names(self) -> None:
        names = [p.stem for p in (ROOT / "skills").glob("*/scripts/*.py")]
        self.assertEqual(sorted(names), sorted(set(names)))

    def test_python_version_is_the_same_everywhere(self) -> None:
        bad = [str(p.relative_to(ROOT)) for p in docs() if re.search(r"3\.9\+", p.read_text(encoding="utf-8"))]
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
