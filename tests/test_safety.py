"""Nothing may stay switched on unnoticed: failure paths of codeword, gate, the client and the printed commands."""
from __future__ import annotations

import contextlib
import http.client
import io
import json
import os
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import helpers
import codeword
import cp_client
import gate
from cp_client import ChatPlaceError
from helpers import make_client, mcp_answer
from test_broadcast import SKILL, load

FUNNELS = helpers.ROOT / "skills" / "chatplace-funnels" / "examples"
REJECTED = {"type": "error"}


class Api:
    """ChatPlace stand-in: quick_setup adds an ACTIVE funnel named after its word; status and name are kept."""

    def __init__(self) -> None:
        self.funnels = [{"id": "old-0", "name": "Другая"}]
        self.status = "Active"
        self.words: list[str] = []
        self.fail: dict[tuple[str, str], Any] = {}  # (tool, status or "") -> answer or exception

    def __call__(self, tool: str, args: dict) -> object:
        for key in ((tool, str(args.get("status", ""))), (tool, "")):
            if key in self.fail:
                if isinstance(self.fail[key], Exception):
                    raise self.fail[key]
                return self.fail[key]
        if tool == "automations_quick_setup":
            self.words = args["startMessages"]
            self.funnels.append({"id": "auto-1", "name": f"«{self.words[0].upper()}» to Direct or Comment"})
            return {"success": True}
        if tool == "automations_list":
            return [dict(f) for f in self.funnels]
        if tool == "automations_change_status":
            self.status = args["status"].capitalize()
        if tool == "automations_update":
            self.funnels[-1]["name"] = args["name"]
        if tool == "automations_get_detail":
            condition = [{"isNoMatchButton": False, "nextMessageId": "yes"},
                         {"isNoMatchButton": True, "nextMessageId": "no"}]
            return {"status": self.status, "steps": [{"messages": [
                {"id": "w", "isFirstMessage": True, "actionTypeName": "Message"},
                {"id": "c", "actionTypeName": "Condition", "conditionButtons": condition},
                {"id": "no"}, {"id": "yes"}]}]}
        if tool == "tags_list":
            return []
        if tool == "chats_list":
            return [{"id": "me"}]
        if tool == "chats_messages":
            return [{"side": "client", "message": w} for w in self.words]
        return {"id": "rule-1" if tool == "comments_create" else f"new-{tool}", "link": "https://t.me/your_bot"}


class Case(unittest.TestCase):
    def setUp(self) -> None:
        for target in ("cp_client.time.sleep",):
            patcher = mock.patch(target)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.api = Api()
        self.client, self.transport = make_client(self.api)
        self.word = codeword.load_config(FUNNELS / "codeword.example.json")
        self.gate = gate.load_config(FUNNELS / "gate.example.json", env={})

    def failure(self, run: Any) -> str:
        with self.assertRaises(ChatPlaceError) as ctx:
            run()
        return str(ctx.exception)

    def create(self, **kwargs: Any) -> str:
        return codeword.create(self.client, self.word, "BOT", **kwargs)

    def born_on(self, tool: str = "automations_quick_setup") -> str:
        return self.transport.args_of(tool)[0]["startMessages"][0]


class ToolErrorTests(Case):
    """B2."""

    def test_is_error_result_raises_and_an_ordinary_answer_passes(self) -> None:
        raw = json.loads(mcp_answer("pause rejected"))
        raw["result"]["isError"] = True
        with self.assertRaisesRegex(ChatPlaceError, "pause rejected"):
            cp_client.parse_response(json.dumps(raw))
        raw["result"]["isError"] = False
        self.assertEqual(cp_client.parse_response(json.dumps(raw)), "pause rejected")


class NewFunnelTests(Case):
    """B3."""

    def test_a_single_new_funnel_with_a_foreign_name_is_not_touched(self) -> None:
        def answer(tool: str, args: dict) -> object:
            if tool == "automations_quick_setup":
                self.api.funnels.append({"id": "x", "name": "Чужая"})
                return {"success": True}
            return self.api(tool, args)

        self.client, self.transport = make_client(answer)
        self.failure(self.create)
        self.assertFalse({"automations_change_status", "automations_triggers_set"} & set(self.transport.tools()))

    def test_the_word_must_be_exactly_the_one_between_the_quotes(self) -> None:
        for name in ("«{}2» to Direct", "«МОЙ {}» to Direct", "{} to Direct", "«{}» to Direct"):
            self.setUp()

            def answer(tool: str, args: dict) -> object:
                if tool == "automations_quick_setup":
                    self.api.funnels.append({"id": "x", "name": name.format(args["startMessages"][0].upper())})
                    return {"success": True}
                return self.api(tool, args)

            self.client, self.transport = make_client(answer)
            if name.startswith("«{}»"):
                self.assertEqual(self.create(), "x")
            else:
                self.failure(self.create)
                self.assertNotIn("automations_change_status", self.transport.tools())

    def test_a_list_of_unknown_shape_stops_before_anything_is_created(self) -> None:
        self.api.fail[("automations_list", "")] = {"message": "later"}
        self.failure(self.create)
        self.assertNotIn("automations_quick_setup", self.transport.tools())


class SafeBirthTests(Case):
    """B4."""

    def test_real_words_come_only_after_a_confirmed_pause(self) -> None:
        self.create()
        self.assertRegex(self.born_on(), r"^test[a-z0-9]+$")
        tools = self.transport.tools()
        pause = tools.index("automations_change_status")
        self.assertEqual(tools[pause + 1], "automations_get_detail")
        self.assertLess(pause, tools.index("automations_triggers_set"))
        self.assertEqual([a["startMessages"] for a in self.transport.args_of("automations_triggers_set")],
                         [["ГАЙД"], ["ГАЙД", "Гайд"], ["ГАЙД", "Гайд", "гайд"]])

    def test_unconfirmed_pause_keeps_the_real_words_out(self) -> None:
        self.api.fail[("automations_change_status", "paused")] = {"ok": True}  # accepted, not applied
        message = self.failure(self.create)
        self.assertNotIn("automations_triggers_set", self.transport.tools())
        self.assertIn(self.born_on(), message)
        self.assertIn("status auto-1 paused", message)
        self.assertIn("Active", message)  # what ChatPlace showed instead of the pause

    def test_a_funnel_is_never_born_on_any_message(self) -> None:
        # quick_setup switches the funnel on: an «any value» trigger would answer people before the pause
        for types in (["commentContains", "messageAnyValue"], ["messageAnyValue"], ["commentAnyValue"]):
            self.setUp()
            self.word.trigger_types = types
            self.create()
            born = self.transport.args_of("automations_quick_setup")[0]["triggerType"]
            self.assertTrue(born and all(t.endswith(("Contains", "Equals")) for t in born), born)
            self.assertEqual(self.transport.args_of("automations_triggers_set")[-1]["triggerTypes"], types)

    def test_the_name_gets_the_real_word(self) -> None:
        self.create()
        self.assertEqual(self.api.funnels[-1]["name"], "«ГАЙД» to Direct or Comment")

    def test_a_name_that_did_not_change_is_printed(self) -> None:
        for answer in (REJECTED, {"ok": True}):  # refused, or accepted and ignored
            self.setUp()
            self.api.fail[("automations_update", "")] = answer
            with self.assertLogs("codeword", "WARNING") as logs:
                self.create()
            self.assertIn(self.born_on().upper(), " ".join(logs.output))


class MayBeOnTests(Case):
    """B5."""

    def test_lost_quick_setup_answer_names_the_test_word(self) -> None:
        self.api.fail[("automations_quick_setup", "")] = ChatPlaceError("timeout")
        message = self.failure(self.create)
        self.assertIn(self.born_on(), message)
        self.assertIn("ВКЛЮЧЁН", message)

    def test_failed_pause_prints_the_id_and_the_command(self) -> None:
        self.api.fail[("automations_change_status", "paused")] = REJECTED
        self.assertIn("status auto-1 paused", self.failure(self.create))

    def test_lost_rule_answer_names_the_word_of_the_rule(self) -> None:
        self.api.fail[("comments_create", "")] = ChatPlaceError("timeout")
        message = self.failure(lambda: self.create(comment_rule=True))
        self.assertIn(self.born_on("comments_create"), message)
        self.assertIn("ВКЛЮЧЁН", message)

    def test_failed_rule_pause_prints_the_rule_command(self) -> None:
        self.api.fail[("comments_change_status", "paused")] = REJECTED
        self.assertIn("comment-status rule-1 paused", self.failure(lambda: self.create(comment_rule=True)))

    def test_failed_rule_activation_says_the_funnel_is_on(self) -> None:
        self.api.fail[("comments_change_status", "active")] = REJECTED
        message = self.failure(lambda: self.create(comment_rule=True, activate=True))
        self.assertIn("status auto-1 paused", message)
        self.assertIn("comment-status rule-1 paused", message)

    def test_gate_build_says_what_may_be_on(self) -> None:
        build = lambda: gate.build(self.client, self.gate, "BOT")  # noqa: E731
        self.api.fail[("automations_change_status", "paused")] = REJECTED
        message = self.failure(build)
        self.assertIn(self.born_on(), message)
        self.assertIn("status auto-1 paused", message)
        self.setUp()
        self.api.fail[("automations_quick_setup", "")] = ChatPlaceError("timeout")
        message = self.failure(lambda: gate.build(self.client, self.gate, "BOT"))
        self.assertIn(self.born_on(), message)

    def test_a_cut_off_answer_is_a_chatplace_error(self) -> None:
        with mock.patch.object(cp_client.urllib.request, "urlopen", side_effect=http.client.IncompleteRead(b"")), \
                self.assertRaises(ChatPlaceError):
            cp_client.default_transport("https://x", {}, b"{}", 5)


class StatusTests(Case):
    """A status is what ChatPlace reads back, never what the change call answered."""

    REFUSALS = ("Отказано", {"success": False})

    def test_refused_pause_is_not_success(self) -> None:
        for refusal in self.REFUSALS:
            self.setUp()
            self.api.fail[("automations_change_status", "paused")] = refusal
            message = self.failure(lambda: gate.build(self.client, self.gate, "BOT"))
            self.assertIn("status auto-1 paused", message)
            self.assertNotIn("automations_messages_update", self.transport.tools())

    def test_refused_activation_of_codeword_is_not_success(self) -> None:
        for refusal in self.REFUSALS:
            self.setUp()
            self.api.fail[("automations_change_status", "active")] = refusal
            self.assertIn("status auto-1 paused", self.failure(lambda: self.create(activate=True)))

    def test_refused_activation_of_gate_makes_no_ref_link(self) -> None:
        for refusal in self.REFUSALS:
            self.setUp()
            state = gate.build(self.client, self.gate, "BOT")
            self.api.fail[("automations_change_status", "active")] = refusal
            self.failure(lambda: gate.activate(self.client, self.gate, state))
            self.assertFalse(state.activated)
            self.assertNotIn("ref_links_create", self.transport.tools())

    def test_a_numeric_code_next_to_the_word_is_not_a_disagreement(self) -> None:
        self.assertEqual(cp_client.read_status({"status": 2, "statusName": "Paused"})[0], "paused")

    def test_disagreeing_status_fields_are_unknown(self) -> None:
        state = gate.build(self.client, self.gate, "BOT")

        def answer(tool: str, args: dict) -> object:
            result = self.api(tool, args)
            if tool == "automations_get_detail" and self.api.status == "Active":
                return {**result, "statusName": "Paused"}
            return result

        self.client, transport = make_client(answer)
        message = self.failure(lambda: gate.activate(self.client, self.gate, state))
        self.assertIn("status auto-1 paused", message)
        self.assertTrue(state.activated)
        self.assertNotIn("ref_links_create", transport.tools())


class CommentRulePauseTests(Case):
    """The rule answers people on its own: no real words unless its pause went through."""

    def refused(self) -> None:
        message = self.failure(lambda: self.create(comment_rule=True))
        self.assertIn("comment-status rule-1 paused", message)
        self.assertNotIn("comments_update", self.transport.tools())

    def test_refusal_in_the_answer(self) -> None:
        for refusal in ("Отказано", {"success": False}):
            self.setUp()
            self.api.fail[("comments_change_status", "paused")] = refusal
            self.refused()

    def test_status_read_back_is_not_paused(self) -> None:
        active = {"id": "rule-1", "status": "Active"}
        split = {"id": "rule-1", "status": "Paused", "statusName": "Active"}
        for listing in ([active], {"items": [active]}, [split]):
            self.setUp()
            self.api.fail[("comments_list", "")] = listing
            self.refused()

    def test_paused_rule_gets_the_words(self) -> None:
        self.api.fail[("comments_list", "")] = [{"id": "x", "status": "Active"}, {"id": "rule-1", "status": "Paused"}]
        self.create(comment_rule=True)
        self.assertIn("comments_update", self.transport.tools())


class ActivateTests(Case):
    """B6."""

    def setUp(self) -> None:
        super().setUp()
        self.state = gate.build(self.client, self.gate, "BOT")
        self.api.status = "Active"  # switched on by hand for the test
        self.built = len(self.transport.calls)

    def activate(self) -> None:
        gate.activate(self.client, self.gate, self.state)

    def test_paused_and_confirmed_before_the_word_changes(self) -> None:
        self.activate()
        ours = [t for t in self.transport.tools()[self.built:] if t.startswith("automations_")]
        self.assertEqual(ours, ["automations_change_status", "automations_get_detail", "automations_triggers_set",
                                "automations_change_status", "automations_get_detail"])

    def test_failed_ref_link_prints_a_working_switch_off_command(self) -> None:
        self.api.fail[("ref_links_create", "")] = REJECTED
        message = self.failure(lambda: gate.activate(self.client, self.gate, self.state, "CHATPLACE_TG_API_KEY"))
        self.assertIn("chatplace.py --key-env CHATPLACE_TG_API_KEY status auto-1 paused", message)

    def test_unconfirmed_pause_leaves_the_test_word(self) -> None:
        self.api.fail[("automations_change_status", "paused")] = {"ok": True}
        self.failure(self.activate)
        self.assertNotIn("automations_triggers_set", self.transport.tools()[self.built:])

    def test_failed_word_change_leaves_the_funnel_paused(self) -> None:
        self.api.fail[("automations_triggers_set", "")] = REJECTED
        self.assertIn("на паузе", self.failure(self.activate))
        self.assertEqual((self.api.status, self.state.activated), ("Paused", False))

    def test_unknown_status_after_a_failed_activation_counts_as_on(self) -> None:
        def answer(tool: str, args: dict) -> object:
            if tool == "automations_change_status" and args["status"] == "active":
                self.api.fail[("automations_get_detail", "")] = REJECTED
                return REJECTED
            return self.api(tool, args)

        self.client, _ = make_client(answer)
        self.assertIn("status auto-1 paused", self.failure(self.activate))
        self.assertTrue(self.state.activated)

    def test_confirmed_paused_after_a_failed_activation_can_be_repeated(self) -> None:
        self.api.fail[("automations_change_status", "active")] = REJECTED
        self.failure(self.activate)
        self.assertFalse(self.state.activated)
        self.assertNotIn("ref_links_create", self.transport.tools())

    def test_lost_answer_of_an_activation_that_worked(self) -> None:
        def answer(tool: str, args: dict) -> object:
            if tool == "automations_change_status" and args["status"] == "active":
                self.api(tool, args)
                return REJECTED
            return self.api(tool, args)

        self.client, transport = make_client(answer)
        self.activate()
        self.assertTrue(self.state.activated)
        self.assertIn("ref_links_create", transport.tools())


class PrintedCommandTests(Case):
    """B7 and N1."""

    def test_printed_activate_uses_the_state_folder_of_the_build(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as default, \
                mock.patch.object(gate.Client, "from_env", return_value=self.client), \
                mock.patch.object(gate, "STATE_DIR", Path(default)), \
                contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            state_dir = Path(tmp) / "my state"
            config = os.path.relpath(FUNNELS / "gate.example.json")
            self.assertEqual(gate.main(["--state-dir", str(state_dir), "build", config, "--bot-id", "BOT"]), 0)
            line = next(x for x in out.getvalue().splitlines() if " activate " in x)
            command = shlex.split(line.split("python3 ", 1)[1])
            self.assertTrue(Path(command[command.index("activate") + 1]).is_absolute())
            self.assertEqual(gate.main(command[1:]), 0)

    def test_chain_switch_command_survives_spaces_and_uses_the_client_of_build(self) -> None:
        chain = load("chain")
        chain.call = lambda tool, args, **kwargs: {"id": "A1"}
        chain.__file__ = "/tmp/my skills/telegram-broadcast/scripts/chain.py"
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(chain.main(["build", str(SKILL / "examples" / "chain.example.json"), "--bot-id", "B"]), 0)
        line = next(x for x in out.getvalue().splitlines() if x.startswith("python3 "))
        command = shlex.split(line)
        self.assertEqual(command[1:4], [str(Path(chain.__file__).resolve().parent / "broadcast_client.py"), "call",
                                        "automations_change_status"])
        self.assertEqual(json.loads(command[4]), {"automationId": "A1", "status": "active"})


class ChainKeyTests(unittest.TestCase):
    def test_commands_keep_the_telegram_key_the_build_was_given(self) -> None:
        chain = load("chain")
        chain.call = lambda tool, args, **kwargs: {"id": "A1"}
        keys = {"CHATPLACE_API_KEY": "test-tg-not-real", "CHATPLACE_TG_API_KEY": "test-tg-not-real"}
        with mock.patch.dict(os.environ, keys), contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(io.StringIO()):
            chain.main(["build", str(SKILL / "examples" / "chain.example.json"), "--bot-id", "B"])
        commands = [x for x in out.getvalue().splitlines() if "broadcast_client.py" in x]
        self.assertEqual(len(commands), 2)
        for line in commands:
            self.assertTrue(line.startswith('CHATPLACE_API_KEY="$CHATPLACE_TG_API_KEY" python3 '), line)
        self.assertNotIn("test-tg-not-real", out.getvalue())


class CurlTests(unittest.TestCase):
    """B8."""

    def test_key_goes_to_curl_on_stdin_only(self) -> None:
        seen: dict[str, Any] = {}

        def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
            seen.update(cmd=cmd, input=kwargs["input"])
            return subprocess.CompletedProcess(cmd, 0, b"OK", b"")

        with mock.patch.object(cp_client.shutil, "which", return_value="curl"), \
                mock.patch.object(cp_client.subprocess, "run", side_effect=run):
            out = cp_client._curl_transport("https://x", {"Authorization": "Bearer test-key-not-real"}, b"{}", 5)
        self.assertEqual(out, "OK")
        self.assertNotIn("test-key-not-real", " ".join(seen["cmd"]))
        self.assertIn(b"Bearer test-key-not-real", seen["input"])

    def test_a_failed_cleanup_does_not_hide_the_answer(self) -> None:
        seen: list[str] = []

        def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
            seen.append(cmd[-1].removeprefix("@"))
            return subprocess.CompletedProcess(cmd, 0, b"OK", b"")

        with mock.patch.object(cp_client.shutil, "which", return_value="curl"), \
                mock.patch.object(cp_client.subprocess, "run", side_effect=run), \
                mock.patch.object(cp_client.Path, "unlink", side_effect=PermissionError()), \
                self.assertLogs("chatplace", "WARNING"):
            self.assertEqual(cp_client._curl_transport("https://x", {}, b"{}", 5), "OK")
        Path(seen[0]).unlink()

    def test_curl_timeout_is_a_chatplace_error_without_the_arguments(self) -> None:
        with mock.patch.object(cp_client.shutil, "which", return_value="curl"), \
                mock.patch.object(cp_client.subprocess, "run",
                                  side_effect=subprocess.TimeoutExpired(["curl", "test-key-not-real"], 1)), \
                self.assertRaises(ChatPlaceError) as ctx:
            cp_client._curl_transport("https://x", {"Authorization": "Bearer test-key-not-real"}, b"{}", 5)
        self.assertNotIn("test-key-not-real", str(ctx.exception))
        self.assertIsNone(ctx.exception.__cause__)


class DocsTests(unittest.TestCase):
    def test_chain_section_says_how_to_switch_the_real_chain_on(self) -> None:
        """N2."""
        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        section = text.split("## Цепочка после материала", 1)[1].split("\n## ", 1)[0]
        self.assertIn("status <id настоящей цепочки> active", section)
        self.assertIn("--key-env CHATPLACE_TG_API_KEY status <id настоящей цепочки> active", section)

    def test_channels_is_shown_with_the_telegram_key(self) -> None:
        """N3."""
        for path in (helpers.ROOT / "README.md", helpers.ROOT / "skills" / "telegram-bot-setup" / "SKILL.md"):
            self.assertIn("--key-env CHATPLACE_TG_API_KEY channels", path.read_text(encoding="utf-8"), path.name)


class DryRunTests(unittest.TestCase):
    """N4."""

    def test_dry_run_with_activate_shows_both_switches(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            codeword.main(["create", str(FUNNELS / "codeword.example.json"), "--bot-id", "B", "--comment-rule",
                           "--activate", "--dry-run"])
        on = [x.split(" ", 1)[0] for x in out.getvalue().splitlines() if '"active"' in x]
        self.assertEqual(on, ["automations_change_status", "comments_change_status"])


if __name__ == "__main__":
    unittest.main()
