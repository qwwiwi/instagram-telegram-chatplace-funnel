"""chain.py: the chain after the material is created paused, in one call, with an exit for buyers. Offline."""
from __future__ import annotations

import dataclasses
import unittest
from typing import Any

import helpers
from test_broadcast import SKILL, load

chain = load("chain")
EXAMPLE = SKILL / "examples" / "chain.example.json"


class ChainTests(unittest.TestCase):
    def cfg(self) -> Any:
        return chain.load_config(EXAMPLE)

    def test_example_is_valid(self) -> None:
        self.assertEqual(chain.validate(self.cfg()), [])

    def test_rules(self) -> None:
        cfg = self.cfg()
        late = dataclasses.replace(cfg.messages[1], after_hours=0)
        self.assertTrue(chain.validate(dataclasses.replace(cfg, messages=[cfg.messages[0], late])))
        for change in ({"button": "я" * 21}, {"button": "Жми."}, {"url": "http://example.com"},
                       {"text": "см. https://example.com"}):
            bad = dataclasses.replace(cfg.messages[0], **change)
            self.assertTrue(chain.validate(dataclasses.replace(cfg, messages=[bad])), change)
        self.assertTrue(chain.validate(dataclasses.replace(cfg, buyer_tag="")))

    def test_schema_waits_and_drops_buyers_before_every_later_message(self) -> None:
        steps = {s["stepId"]: s for s in chain.schema(self.cfg())}
        seen: list[str] = []
        block, delays = steps[steps[1]["condition"]["failedStepId"]], []  # past the exit check
        while block is not None:
            seen.append(block["type"])
            if block["type"] == "action":
                delays.append((block["action"]["value"]["type"], block["action"]["value"]["delay"]))
            if block["type"] == "condition":
                self.assertEqual(block["condition"]["tagNames"], ["купил", "отписался"])
                self.assertIsNone(block["condition"]["nextStepId"])  # has the tag: the chain ends
                block = steps[block["condition"]["failedStepId"]]
            else:
                block = steps.get(block["nextStepId"])
        self.assertEqual(seen, ["message"] + ["action", "condition", "message"] * 4)
        self.assertEqual(delays, [("3", "1"), ("3", "23"), ("3", "48"), ("3", "48")])

    def test_exit_tags_are_checked_before_the_first_message(self) -> None:
        cfg = self.cfg()
        self.assertIn("отписался", cfg.exit_tags)
        for messages in (cfg.messages, cfg.messages[:1]):
            steps = {s["stepId"]: s for s in chain.schema(dataclasses.replace(cfg, messages=messages))}
            self.assertEqual(steps[1]["type"], "condition")
            self.assertEqual(steps[1]["condition"]["tagNames"], cfg.exit_tags)
            self.assertIsNone(steps[1]["condition"]["nextStepId"])
            self.assertEqual(steps[steps[1]["condition"]["failedStepId"]]["content"], messages[0].text)

    def test_fast_test_waits_a_minute_each_time(self) -> None:
        delays = [s["action"]["value"] for s in chain.schema(self.cfg(), fast=True) if s["type"] == "action"]
        self.assertEqual(delays, [{"type": "2", "delay": "1"}] * 4)

    def test_build_is_one_paused_call_on_a_secret_word(self) -> None:
        calls: list[tuple[str, dict[str, Any]]] = []

        def api(tool: str, args: dict[str, Any], **kwargs: Any) -> Any:
            calls.append((tool, args))
            return {"id": "A1"}

        chain.call = api
        aid, word = chain.build(self.cfg(), "BOT")
        self.assertEqual((aid, [t for t, _ in calls]), ("A1", ["automations_create_from_schema"]))
        args = calls[0][1]
        self.assertEqual(args["status"], "paused")
        self.assertEqual(args["triggers"]["startMessages"], [word])
        self.assertTrue(word.startswith("chain"))
        self.assertGreater(len(word), 10)


if __name__ == "__main__":
    unittest.main()
