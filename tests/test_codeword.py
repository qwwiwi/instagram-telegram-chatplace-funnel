"""Tests for codeword.py: variants, validation, call plan and the create flow on a fake API."""
from __future__ import annotations

import contextlib
import dataclasses
import io
import os
import unittest
from pathlib import Path
from unittest import mock

import helpers
import codeword
from cp_client import ChatPlaceError
from helpers import make_client

EXAMPLE = helpers.ROOT / "skills" / "chatplace-funnels" / "examples" / "codeword.example.json"


def good_config() -> codeword.CodewordConfig:
    return codeword.load_config(EXAMPLE)


class VariantsTests(unittest.TestCase):
    def test_case_variants_order_and_dedup(self) -> None:
        self.assertEqual(codeword.case_variants("ГАЙД"), ["ГАЙД", "Гайд", "гайд"])
        self.assertEqual(codeword.case_variants("123"), ["123"])

    def test_extra_words_are_appended(self) -> None:
        cfg = dataclasses.replace(good_config(), extra_words=["guide"])
        self.assertEqual(codeword.all_variants(cfg),
                         ["ГАЙД", "Гайд", "гайд", "GUIDE", "Guide", "guide"])


class ValidateTests(unittest.TestCase):
    def test_example_config_is_valid(self) -> None:
        self.assertEqual(codeword.validate(good_config()), [])

    def problems(self, **changes: object) -> str:
        return " | ".join(codeword.validate(dataclasses.replace(good_config(), **changes)))

    def test_link_in_first_message_rejected(self) -> None:
        self.assertIn("ссылка в первом сообщении", self.problems(welcome_message="Тут https://example.com"))

    def test_too_few_or_duplicate_answers(self) -> None:
        self.assertIn("минимум", self.problems(auto_answers=["Кинул в директ", "Смотри директ"]))
        self.assertIn("повторы", self.problems(auto_answers=["Кинул в директ"] * 3))

    def test_emoji_and_long_answers_rejected(self) -> None:
        answers = ["Кинул в директ \U0001F525", "Смотри директ", "Уже в личке",]
        self.assertIn("без эмодзи", self.problems(auto_answers=answers))
        long = ["Это слишком длинный публичный ответ", "Смотри директ", "Уже в личке"]
        self.assertIn("2–4 слова", self.problems(auto_answers=long))

    def test_dm_limit_and_bad_slug_and_bad_word(self) -> None:
        self.assertIn("лимит директа", self.problems(link_message="я" * 1001))
        self.assertIn("slug", self.problems(slug="Плохой Slug"))
        self.assertIn("одно слово", self.problems(word="два слова"))

    def test_button_link_must_be_https(self) -> None:
        self.assertIn("https", self.problems(button_link="http://example.com"))


class ArgsTests(unittest.TestCase):
    def test_quick_setup_uses_one_spelling_and_base_template(self) -> None:
        args = codeword.quick_setup_args(good_config(), "BOT", "ГАЙД")
        self.assertEqual(args["startMessages"], ["ГАЙД"])
        self.assertEqual(args["templateType"], "base")
        self.assertEqual(args["triggerType"], ["commentContains", "messageEquals"])
        self.assertEqual(len(args["autoAnswers"]), 15)
        self.assertNotIn("photoId", args)

    def test_triggers_are_cumulative(self) -> None:
        cfg = good_config()
        self.assertEqual(codeword.triggers_args(cfg, "A", 2)["startMessages"], ["ГАЙД", "Гайд"])
        self.assertEqual(codeword.triggers_args(cfg, "A", 3)["startFrequency"], 0)

    def test_plan_pauses_right_after_quick_setup(self) -> None:
        calls = codeword.plan(good_config(), "BOT", comment_rule=True)
        self.assertEqual(calls[0][0], "automations_quick_setup")
        self.assertEqual(calls[1], ("automations_change_status", {"automationId": "<AUTOMATION_ID>", "status": "paused"}))
        self.assertIn("comments_create", [t for t, _ in calls])


class Api:
    """ChatPlace stand-in: quick_setup adds the funnels in ``born`` to the ones in ``old``."""

    def __init__(self, old: tuple[str, ...] = ("Другая",), born: tuple[str, ...] = ("«WORD» to Direct or Comment",),
                 answer_id: str = "") -> None:
        self.funnels = [{"id": f"old-{i}", "name": n} for i, n in enumerate(old)]
        self.born = [{"id": f"auto-{i + 1}", "name": n} for i, n in enumerate(born)]
        self.answer_id = answer_id
        self.status = "active"

    def __call__(self, tool: str, args: dict) -> object:
        if tool == "automations_quick_setup":
            # ChatPlace puts the word it got into the name, upper-cased
            word = args["startMessages"][0].upper()
            self.born = [{**f, "name": f["name"].replace("WORD", word)} for f in self.born]
            self.funnels = self.funnels + self.born
            return {"success": True, **({"automationId": self.answer_id} if self.answer_id else {})}
        if tool == "automations_list":
            return list(self.funnels)
        if tool == "automations_change_status":
            self.status = args["status"]
        if tool == "automations_get_detail":
            return {"status": self.status, "steps": [{"messages": [{"id": "m1", "text": "<p>Привет</p>"}]}]}
        return {"ok": True}


class CreateFlowTests(unittest.TestCase):
    def test_create_pauses_before_it_edits_anything(self) -> None:
        # quick_setup creates the funnel switched on, so the pause cannot wait for the edits
        client, transport = make_client(Api())
        aid = codeword.create(client, good_config(), "BOT")
        self.assertEqual(aid, "auto-1")
        self.assertEqual(transport.tools(), [
            "automations_list", "automations_quick_setup", "automations_list", "automations_change_status",
            "automations_get_detail", "automations_get_detail", "automations_messages_update",
            "automations_triggers_set", "automations_triggers_set", "automations_triggers_set",
            "automations_list", "automations_update", "automations_list"])
        self.assertEqual(transport.args_of("automations_messages_update"), [{"messageId": "m1", "text": "Привет"}])
        self.assertEqual(transport.args_of("automations_change_status"),
                         [{"automationId": "auto-1", "status": "paused"}])

    def test_activate_flag_sets_active_at_the_end(self) -> None:
        client, transport = make_client(Api())
        codeword.create(client, good_config(), "BOT", activate=True)
        self.assertEqual(transport.calls[-2:], [
            ("automations_change_status", {"automationId": "auto-1", "status": "active"}),
            ("automations_get_detail", {"automationId": "auto-1"})])

    def test_invalid_config_makes_no_calls(self) -> None:
        client, transport = make_client(Api())
        bad = dataclasses.replace(good_config(), auto_answers=["Один"])
        with self.assertRaises(ChatPlaceError):
            codeword.create(client, bad, "BOT")
        self.assertEqual(transport.calls, [])

    def test_old_funnel_with_the_word_in_its_name_is_left_alone(self) -> None:
        client, transport = make_client(Api(old=("«ГАЙДЫ» to Direct or Comment",)))
        self.assertEqual(codeword.create(client, good_config(), "BOT"), "auto-1")
        edited = {a.get("automationId") for _, a in transport.calls if "automationId" in a}
        self.assertEqual(edited, {"auto-1"})

    def test_no_new_funnel_changes_nothing(self) -> None:
        client, transport = make_client(Api(old=("«ГАЙД» to Direct or Comment",), born=()))
        with self.assertRaises(ChatPlaceError):
            codeword.create(client, good_config(), "BOT")
        self.assertNotIn("automations_change_status", transport.tools())
        self.assertNotIn("automations_triggers_set", transport.tools())

    def test_two_new_funnels_are_told_apart_by_the_word_in_any_case(self) -> None:
        client, _ = make_client(Api(born=("Чужая", "«WORD» to Direct or Comment")))
        self.assertEqual(codeword.create(client, good_config(), "BOT"), "auto-2")

    def test_id_from_quick_setup_answer_is_used(self) -> None:
        client, transport = make_client(Api(answer_id="from-answer"))
        self.assertEqual(codeword.create(client, good_config(), "BOT"), "from-answer")
        self.assertEqual(transport.tools()[:3], ["automations_list", "automations_quick_setup",
                                                 "automations_change_status"])


class PauseFailureTests(unittest.TestCase):
    def test_a_failed_pause_says_the_funnel_may_be_on(self) -> None:
        api = Api()

        def answer(tool: str, args: dict) -> object:
            if tool == "automations_change_status":
                return {"type": "error"}  # refused: the funnel stays as quick_setup made it, switched on
            return api(tool, args)

        client, _ = make_client(answer)
        with mock.patch("cp_client.time.sleep"), self.assertRaisesRegex(ChatPlaceError, "ВКЛЮЧЁННОЙ"):
            codeword.create(client, good_config(), "BOT")


class CommentRuleTests(unittest.TestCase):
    """A comment rule lives apart from the funnel: pausing the funnel does not pause it."""

    class Api(Api):
        def __call__(self, tool: str, args: dict) -> object:
            if tool == "comments_create":
                return {"id": "rule-1"}  # the real API answers with the rule itself, status Active
            return super().__call__(tool, args)

    def test_rule_is_born_on_a_throwaway_word_paused_then_gets_the_words(self) -> None:
        client, transport = make_client(self.Api())
        codeword.create(client, good_config(), "BOT", comment_rule=True)
        born = transport.args_of("comments_create")[0]
        self.assertNotIn("ГАЙД", born["startMessages"])
        self.assertEqual(born["type"], "contains")  # the funnel listens to commentContains
        ours = [(t, a) for t, a in transport.calls if t.startswith("comments_")]
        self.assertEqual([t for t, _ in ours],
                         ["comments_create", "comments_change_status", "comments_list", "comments_update"])
        self.assertEqual(ours[1][1], {"commentId": "rule-1", "status": "paused"})
        self.assertEqual(ours[3][1]["startMessages"], ["ГАЙД", "Гайд", "гайд"])

    def test_rule_replaces_the_hidden_auto_answers(self) -> None:
        # both at once would answer one comment twice
        client, transport = make_client(self.Api())
        codeword.create(client, good_config(), "BOT", comment_rule=True)
        self.assertNotIn("autoAnswers", transport.args_of("automations_quick_setup")[0])

    def test_activate_switches_the_rule_on_too(self) -> None:
        client, transport = make_client(self.Api())
        codeword.create(client, good_config(), "BOT", comment_rule=True, activate=True)
        self.assertEqual(transport.args_of("comments_change_status")[-1], {"commentId": "rule-1", "status": "active"})


class CliTests(unittest.TestCase):
    def run_cli(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = codeword.main(list(argv))
        return code, out.getvalue()

    def test_dry_run_needs_no_key_and_prints_plan(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            code, out = self.run_cli("create", str(EXAMPLE), "--bot-id", "BOT", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("automations_quick_setup", out)
        self.assertNotIn("Bearer", out)

    def test_check_example_ok(self) -> None:
        code, out = self.run_cli("check", str(EXAMPLE))
        self.assertEqual((code, "готов" in out), (0, True))

    def test_create_without_bot_id_fails(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            code, _ = self.run_cli("create", str(EXAMPLE))
        self.assertEqual(code, 1)

    def test_missing_config(self) -> None:
        code, _ = self.run_cli("check", str(Path("/nonexistent/none.json")))
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
