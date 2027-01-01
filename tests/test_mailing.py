"""Safety of sending: the only path to ``mailings_send`` is mailing.py after a verified test. Offline."""
from __future__ import annotations

import contextlib
import io
import json
import re
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import helpers
from test_broadcast import SKILL, load


class FakeApi:
    """A ChatPlace stand-in with one real mailing «M1» for ``audience`` people."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.audience = 7
        self.test_audience = 1
        self.text = "<b>Через час начинаем.</b>"
        self.chats: dict[str, list[dict[str, Any]]] = {"me": []}
        self.copy_tags: list[str] = []
        self.listing: list[dict[str, Any]] = [{"id": "M1", "automationId": "A1", "tags": ["event"]}]

    def say(self, chat: str, side: str, text: str) -> None:
        stamp = sum(len(m) for m in self.chats.values()) + 1
        self.chats.setdefault(chat, []).append({"side": side, "message": text, "createdAt": stamp})

    def __call__(self, tool: str, args: dict[str, Any], timeout: int = 120, **kwargs: Any) -> Any:
        self.calls.append((tool, args))
        if tool == "tags_create":
            return {"id": "tag-test"}
        if tool == "automations_create":
            return {"id": "auto-test"}
        if tool == "automations_get_detail":
            return {"steps": [{"id": "s", "messages": [{"id": "first", "text": self.text, "inlineButtons": []}]}]}
        if tool == "automations_messages_create":
            return {"id": "action"}
        if tool == "chats_list":
            return [{"id": c, "clientName": c} for c in self.chats]
        if tool == "chats_messages":
            return self.chats[args["chatId"]]
        if tool == "mailings_list":
            return [dict(m) for m in self.listing]
        if tool == "mailings_copy":
            return {"id": "COPY", "automationId": "A-copy"}
        if tool == "mailings_update":
            self.copy_tags = args.get("tags", [])
        if tool == "mailings_predict_clients":
            return {"count": self.test_audience if args["mailingId"] == "COPY" else self.audience}
        if tool == "mailings_send" and args["mailingId"] == "COPY":
            self.say("me", "bot", self.text)
        return {"ok": True}

    def sends(self) -> list[dict[str, Any]]:
        return [a for t, a in self.calls if t == "mailings_send"]


class MailingCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.api = FakeApi()
        client = load("broadcast_client")
        client.call = self.api  # type: ignore[attr-defined]
        self.mailing = load("mailing", client)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        self.output = ""

    def run_cmd(self, *argv: str) -> int:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                code = self.mailing.main(["--state-dir", str(self.state), *argv])
            except SystemExit as exc:
                code = int(exc.code or 0)
        self.output = out.getvalue()
        return code

    def setup_test_person(self) -> str:
        self.assertEqual(self.run_cmd("test-setup", "--bot-id", "B"), 0, self.output)
        word = [a for t, a in self.api.calls if t == "automations_triggers_set"][0]["startMessages"][0]
        self.assertIn(word, self.output)
        return word

    def passed_test(self) -> None:
        self.api.say("me", "client", self.setup_test_person())
        code = self.run_cmd("test", "--bot-id", "B", "--mailing-id", "M1", "--automation-id", "A1")
        self.assertEqual(code, 0, self.output)

    def test_send_without_a_test_is_refused(self) -> None:
        self.assertNotEqual(self.run_cmd("send", "--mailing-id", "M1", "--confirm", "7", "--now"), 0)
        self.assertEqual(self.api.sends(), [])

    def test_send_without_the_confirmation_flag_is_refused(self) -> None:
        self.passed_test()
        before = len(self.api.sends())
        self.assertNotEqual(self.run_cmd("send", "--mailing-id", "M1", "--now"), 0)
        self.assertEqual(len(self.api.sends()), before)

    def test_send_needs_now_or_a_time(self) -> None:
        self.passed_test()
        self.assertNotEqual(self.run_cmd("send", "--mailing-id", "M1", "--confirm", "7"), 0)
        self.assertEqual([a["mailingId"] for a in self.api.sends()], ["COPY"])

    def test_tested_and_confirmed_mailing_is_sent_once(self) -> None:
        self.passed_test()
        self.assertEqual(self.api.copy_tags, ["tag-test"])
        self.assertEqual(self.run_cmd("send", "--mailing-id", "M1", "--confirm", "7", "--now"), 0, self.output)
        self.assertEqual([a["mailingId"] for a in self.api.sends()], ["COPY", "M1"])
        self.assertNotEqual(self.run_cmd("send", "--mailing-id", "M1", "--confirm", "7", "--now"), 0)
        self.assertEqual(len(self.api.sends()), 2)

    def test_a_new_test_does_not_allow_a_second_send(self) -> None:
        self.passed_test()
        self.assertEqual(self.run_cmd("send", "--mailing-id", "M1", "--confirm", "7", "--now"), 0, self.output)
        self.assertNotEqual(self.run_cmd("test", "--bot-id", "B", "--mailing-id", "M1", "--automation-id", "A1"), 0)
        self.assertNotEqual(self.run_cmd("send", "--mailing-id", "M1", "--confirm", "7", "--now"), 0)
        self.assertEqual([a["mailingId"] for a in self.api.sends()], ["COPY", "M1"])

    def test_unverifiable_automation_id_is_refused(self) -> None:
        self.api.say("me", "client", self.setup_test_person())
        self.api.listing = []
        self.assertNotEqual(self.run_cmd("test", "--bot-id", "B", "--mailing-id", "M1", "--automation-id", "A1"), 0)
        self.assertEqual(self.api.sends(), [])

    def test_another_bot_message_is_not_the_test(self) -> None:
        self.passed_test()
        self.api.chats["me"] = [m for m in self.api.chats["me"] if m["side"] == "client"]
        self.api.say("me", "bot", "Меню бота")
        self.assertNotEqual(self.run_cmd("send", "--mailing-id", "M1", "--confirm", "7", "--now"), 0)
        self.assertEqual(len(self.api.sends()), 1)

    def test_audience_changed_after_the_test_is_refused(self) -> None:
        self.passed_test()
        self.api.listing[0]["tags"] = ["everybody"]
        self.assertNotEqual(self.run_cmd("send", "--mailing-id", "M1", "--confirm", "7", "--now"), 0)
        self.assertEqual(len(self.api.sends()), 1)

    def test_state_does_not_depend_on_the_current_folder(self) -> None:
        self.assertTrue(self.mailing.STATE_DIR.is_absolute())
        self.assertEqual(self.mailing.STATE_DIR, SKILL / "out")

    def test_scheduled_send_passes_an_integer_timestamp(self) -> None:
        self.passed_test()
        code = self.run_cmd("send", "--mailing-id", "M1", "--confirm", "7", "--at", "2099-01-31 11:00",
                            "--tz", "Europe/Moscow")
        self.assertEqual(code, 0, self.output)
        self.assertEqual(self.api.sends()[-1], {"mailingId": "M1", "sentAt": 4073529600,
                                                "sentTimezone": "Europe/Moscow"})

    def test_past_time_is_refused(self) -> None:
        self.passed_test()
        self.assertNotEqual(self.run_cmd("send", "--mailing-id", "M1", "--confirm", "7", "--at", "2001-01-01 10:00",
                                         "--tz", "Europe/Moscow"), 0)
        self.assertEqual(len(self.api.sends()), 1)

    def test_wrong_recipient_count_is_refused(self) -> None:
        self.passed_test()
        self.api.audience = 900
        self.assertNotEqual(self.run_cmd("send", "--mailing-id", "M1", "--confirm", "7", "--now"), 0)
        self.assertIn("900", self.output)
        self.assertEqual(len(self.api.sends()), 1)

    def test_text_changed_after_the_test_is_refused(self) -> None:
        self.passed_test()
        self.api.text = "другой текст"
        self.assertNotEqual(self.run_cmd("send", "--mailing-id", "M1", "--confirm", "7", "--now"), 0)
        self.assertEqual(len(self.api.sends()), 1)

    def test_test_that_never_arrived_does_not_count(self) -> None:
        self.passed_test()
        self.api.chats["me"] = [m for m in self.api.chats["me"] if m["side"] == "client"]
        self.assertNotEqual(self.run_cmd("send", "--mailing-id", "M1", "--confirm", "7", "--now"), 0)
        self.assertEqual(len(self.api.sends()), 1)

    def test_test_goes_to_nobody_until_the_owner_wrote_the_word(self) -> None:
        self.setup_test_person()
        self.api.say("stranger", "client", "/start")
        self.assertNotEqual(self.run_cmd("test", "--bot-id", "B", "--mailing-id", "M1", "--automation-id", "A1"), 0)
        self.assertEqual(self.api.sends(), [])

    def test_test_is_refused_unless_exactly_one_recipient(self) -> None:
        self.api.say("me", "client", self.setup_test_person())
        for count in (0, 2, 900):
            self.api.test_audience = count
            self.assertNotEqual(
                self.run_cmd("test", "--bot-id", "B", "--mailing-id", "M1", "--automation-id", "A1"), 0)
        self.assertEqual(self.api.sends(), [])

    def test_automation_of_another_mailing_is_refused(self) -> None:
        self.api.say("me", "client", self.setup_test_person())
        self.assertNotEqual(self.run_cmd("test", "--bot-id", "B", "--mailing-id", "M1", "--automation-id", "OTHER"), 0)
        self.assertEqual(self.api.sends(), [])


class DirectSendTests(unittest.TestCase):
    def test_broadcast_client_refuses_a_plain_mailings_send(self) -> None:
        client = load("broadcast_client")
        with mock.patch.object(client, "_post") as post:
            with self.assertRaises(client.ChatPlaceError):
                client.call("mailings_send", {"mailingId": "M1"})
            with mock.patch("sys.argv", ["broadcast_client.py", "call", "mailings_send", '{"mailingId": "M1"}']), \
                    self.assertLogs("broadcast_client", "ERROR"):
                self.assertEqual(client.main(), 1)
        post.assert_not_called()

    def test_funnel_client_refuses_mailings_send(self) -> None:
        client, transport = helpers.make_client(lambda tool, args: {"ok": True})
        with self.assertRaises(RuntimeError):
            client.call("mailings_send", {"mailingId": "M1"})
        self.assertEqual(transport.calls, [])


def texts() -> dict[str, str]:
    paths = [*(helpers.ROOT / "skills").rglob("*.md"), helpers.ROOT / "README.md"]
    return {str(p.relative_to(helpers.ROOT)): p.read_text(encoding="utf-8") for p in paths}


class AudienceExampleTests(unittest.TestCase):
    def test_no_example_calls_mailings_send_directly(self) -> None:
        bad = [name for name, text in texts().items()
               if re.search(r'call\(\s*"mailings_send"|call mailings_send', text)]
        self.assertEqual(bad, [])

    def test_every_audience_example_excludes_unsubscribed(self) -> None:
        bad: list[str] = []
        for name, text in texts().items():
            for match in re.finditer(r'(?<![A-Za-z])"?tags"?:\s*\[', text):
                tail = text[match.start():match.start() + 200].split("\n\n")[0]
                if "отписался" not in tail and "TAG_UNSUBSCRIBED" not in tail:
                    bad.append(f"{name}: {tail.splitlines()[0]}")
        self.assertEqual(bad, [])

    def test_reminders_go_to_the_registered_tag(self) -> None:
        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        event = text.split("## Событие: запись, напоминание, догон", 1)[1].split("\n## ", 1)[0]
        reminders = event.split("Напоминания «за день»", 1)[1]
        self.assertIn("tags: [зарегистрирован]", reminders)
        self.assertNotIn("tags: [записан]", text)
        self.assertNotIn("tags: [метка события]", text)


if __name__ == "__main__":
    unittest.main()
