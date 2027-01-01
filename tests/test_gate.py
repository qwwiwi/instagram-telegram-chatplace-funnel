"""Tests for gate.py: config validation and the build flow on a fake ChatPlace API."""
from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers
import gate
from cp_client import ChatPlaceError
from helpers import make_client

EXAMPLE = helpers.ROOT / "skills" / "chatplace-funnels" / "examples" / "gate.example.json"

DETAIL = {"steps": [{"messages": [
    {"id": "w", "isFirstMessage": True, "actionTypeName": "Message", "text": "W",
     "inlineButtons": [{"id": "wb", "nextMessageId": "c"}]},
    {"id": "c", "actionTypeName": "Condition", "conditionButtons": [
        {"isNoMatchButton": False, "nextMessageId": "yes"}, {"isNoMatchButton": True, "nextMessageId": "no"}]},
    {"id": "no", "actionTypeName": "Message", "text": "N", "inlineButtons": [{"id": "nb"}]},
    {"id": "yes", "actionTypeName": "Message", "text": "A", "inlineButtons": [{"id": "ab", "nextMessageId": "fin"}]},
]}]}


def chain(override: helpers.Handler) -> helpers.Handler:
    """Answer the funnel list from ``Api`` and everything else from ``override``."""
    api = Api()

    def answer(tool: str, args: dict) -> object:
        if tool in ("automations_quick_setup", "automations_list", "automations_change_status",
                    "chats_list", "chats_messages"):
            return api(tool, args)
        return override(tool, args)

    return answer


class Api:
    """ChatPlace stand-in: quick_setup adds a funnel named after its word; old funnels may share the word."""

    def __init__(self, old: tuple[str, ...] = ()) -> None:
        self.funnels = [{"id": i, "name": "Проверка подписки «ГАЙД»"} for i in old]
        self.client_words: list[str] = []
        self.status = "Active"

    def __call__(self, tool: str, args: dict) -> object:
        if tool == "automations_quick_setup":
            self.funnels.append({"id": "g1", "name": f"Проверка подписки «{args['startMessages'][0]}»"})
            return {"success": True}
        if tool == "automations_list":
            return list(self.funnels)
        if tool == "chats_list":
            return [{"id": "me"}]
        if tool == "chats_messages":
            return [{"side": "client", "message": word} for word in self.client_words]
        if tool == "automations_change_status":
            self.status = args["status"].capitalize()
        if tool == "automations_get_detail":
            return {"status": self.status, **DETAIL}
        return handler(tool, args)


def handler(tool: str, args: dict) -> object:
    if tool == "automations_get_detail":
        return {"status": "Paused", **DETAIL}
    if tool == "tags_list":
        return []
    if tool.endswith("_create"):
        return {"id": f"new-{tool}", "link": "https://t.me/your_bot?start=gayd_ig"}
    return {"ok": True}


class ConfigTests(unittest.TestCase):
    def test_example_loads_and_validates(self) -> None:
        cfg = gate.load_config(EXAMPLE, env={})
        self.assertEqual(gate.validate(cfg), [])
        self.assertEqual(cfg.channel_id, -1001234567890)

    def test_channel_from_env_when_not_in_config(self) -> None:
        raw = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        del raw["channel_id"]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "g.json"
            path.write_text(json.dumps(raw), encoding="utf-8")
            self.assertEqual(gate.load_config(path, env={"TELEGRAM_CHANNEL_ID": "-1009999999999"}).channel_id,
                             -1009999999999)
            with self.assertRaises(ChatPlaceError):
                gate.load_config(path, env={})

    def problems(self, **changes: object) -> str:
        cfg = dataclasses.replace(gate.load_config(EXAMPLE, env={}), **changes)
        return " | ".join(gate.validate(cfg))

    def test_rules(self) -> None:
        self.assertIn("кнопка", self.problems(get_label="я" * 31))
        self.assertIn("invite", self.problems(invite="https://example.com/x"))
        self.assertIn("ссылки только в кнопках", self.problems(welcome="см. https://example.com"))
        self.assertIn("channel_id", self.problems(channel_id=123))
        self.assertIn("slug", self.problems(slug="гайд"))
        self.assertIn("https", self.problems(after_buttons=[("Открыть", "http://example.com")]))
        # one funnel has one invite button, so two sources would merge in the channel statistics
        self.assertIn("один источник", self.problems(ref_sources=[("ig", "instagram"), ("yt", "youtube")]))


def statuses(transport: helpers.FakeTransport, automation_id: str = "g1") -> list[str]:
    return [a["status"] for a in transport.args_of("automations_change_status") if a["automationId"] == automation_id]


class CheckCommandTests(unittest.TestCase):
    def test_check_command_runs_on_the_example(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(gate.main(["check", str(EXAMPLE)]), 0)
        self.assertIn("конфиг готов", out.getvalue())


class BuildTests(unittest.TestCase):
    def test_build_flow(self) -> None:
        cfg = dataclasses.replace(gate.load_config(EXAMPLE, env={}), welcome_media="media-1", after_media="media-2")
        client, transport = make_client(Api())
        self.assertEqual(gate.build(client, cfg, "TG-BOT").automation_id, "g1")

        setup = transport.args_of("automations_quick_setup")[0]
        self.assertEqual(setup["templateType"], "checkSubscription")
        self.assertEqual(setup["telegramChannels"], [-1001234567890])
        # old buttons removed, then url buttons made direct (trackClicks false)
        self.assertEqual({a["buttonId"] for a in transport.args_of("automations_inline_buttons_delete")},
                         {"wb", "nb", "ab"})
        setups = [a for a in transport.args_of("automations_inline_buttons_setup") if a["subtype"] == "url"]
        self.assertTrue(setups and all(a["trackClicks"] is False for a in setups))
        # the «get» button of both gate messages is connected to the condition block
        connected = [a for a in transport.args_of("automations_buttons_connect") if a["nextMessageId"] == "c"]
        self.assertEqual(len(connected), 2)
        # banners
        self.assertEqual({a["mediaFileId"] for a in transport.args_of("automations_messages_attach_media")},
                         {"media-1", "media-2"})

    def test_subscribe_button_label_comes_from_the_config(self) -> None:
        cfg = dataclasses.replace(gate.load_config(EXAMPLE, env={}), subscribe_label="Подписаться")
        client, transport = make_client(Api())
        gate.build(client, cfg, "TG-BOT")
        created = [a["text"] for a in transport.args_of("automations_inline_buttons_create")]
        self.assertEqual(created.count("Подписаться"), 2)
        self.assertNotIn("Подписаться на канал", created)

    def test_new_funnel_is_found_by_its_upper_cased_name(self) -> None:
        # ChatPlace upper-cases the word in the name; somebody else's funnel appears at the same moment
        api = Api()

        def answer(tool: str, args: dict) -> object:
            if tool != "automations_quick_setup":
                return api(tool, args)
            api.funnels += [{"id": "x", "name": "Чужая"},
                            {"id": "g1", "name": f"«{args['startMessages'][0].upper()}» to Message"}]
            return {"success": True}

        client, _ = make_client(answer)
        self.assertEqual(gate.build(client, gate.load_config(EXAMPLE, env={}), "TG-BOT").automation_id, "g1")

    def test_activate_does_not_read_chats_silent_since_the_build(self) -> None:
        # a scan of 200 old chats took minutes when the test word had not been written yet
        api = Api()

        def answer(tool: str, args: dict) -> object:
            if tool == "chats_list":
                return [{"id": "old", "lastMessageAt": 1}, {"id": "new", "lastMessageAt": 4_000_000_000}]
            return api(tool, args)

        cfg = gate.load_config(EXAMPLE, env={})
        client, transport = make_client(answer)
        state = gate.build(client, cfg, "TG-BOT")
        with self.assertRaises(ChatPlaceError):
            gate.activate(client, cfg, state)
        self.assertEqual([a["chatId"] for a in transport.args_of("chats_messages")], ["new"])

    def test_build_leaves_the_funnel_paused_and_unreachable(self) -> None:
        cfg = gate.load_config(EXAMPLE, env={})
        client, transport = make_client(Api())
        state = gate.build(client, cfg, "TG-BOT")

        word = transport.args_of("automations_quick_setup")[0]["startMessages"]
        self.assertEqual(word, [state.test_word])
        self.assertNotIn("ГАЙД", state.test_word)
        self.assertEqual(statuses(transport), ["paused"])
        self.assertNotIn("ref_links_create", transport.tools())
        self.assertNotIn("automations_triggers_set", transport.tools())
        # paused before the first edit
        tools = transport.tools()
        self.assertLess(tools.index("automations_change_status"), tools.index("automations_messages_update"))

    def test_old_funnels_with_the_same_word_are_never_touched(self) -> None:
        client, transport = make_client(Api(old=("old-1", "old-2")))
        self.assertEqual(gate.build(client, gate.load_config(EXAMPLE, env={}), "TG-BOT").automation_id, "g1")
        touched = {a.get("automationId") for t, a in transport.calls if t != "automations_list"}
        self.assertFalse(touched & {"old-1", "old-2"})

    def test_two_new_funnels_stop_the_build(self) -> None:
        api = Api()

        def twice(tool: str, args: dict) -> object:
            if tool == "automations_quick_setup":
                api(tool, args)
                api.funnels.append({**api.funnels[-1], "id": "g2"})
                return {"success": True}
            return api(tool, args)

        client, transport = make_client(twice)
        with self.assertRaises(ChatPlaceError):
            gate.build(client, gate.load_config(EXAMPLE, env={}), "TG-BOT")
        self.assertNotIn("automations_messages_update", transport.tools())

    def test_id_from_the_answer_must_not_be_an_old_funnel(self) -> None:
        api = Api(old=("old-1",))

        def answered(tool: str, args: dict) -> object:
            return {"success": True, "automationId": "old-1"} if tool == "automations_quick_setup" else api(tool, args)

        client, transport = make_client(answered)
        with self.assertRaises(ChatPlaceError):
            gate.build(client, gate.load_config(EXAMPLE, env={}), "TG-BOT")
        self.assertNotIn("automations_change_status", transport.tools())

    def test_get_button_is_reusable_in_both_gate_messages(self) -> None:
        cfg = gate.load_config(EXAMPLE, env={})
        ids = iter(range(100))

        def numbered(tool: str, args: dict) -> object:
            if tool == "automations_inline_buttons_create":
                return {"id": f"btn{next(ids)}-{'url' if 'url' in args else 'get'}"}
            return handler(tool, args)

        client, transport = make_client(chain(numbered))
        gate.build(client, cfg, "TG-BOT")

        get_ids = [a["buttonId"] for a in transport.args_of("automations_buttons_connect") if a["nextMessageId"] == "c"]
        self.assertEqual(len(get_ids), 2)
        reusable = [a for a in transport.args_of("automations_inline_buttons_setup") if a["subtype"] == "normal"]
        self.assertEqual(reusable, [{"buttonId": b, "subtype": "normal", "multipleClick": True} for b in get_ids])
        # order per button: connect to the condition first, then make it reusable (as in the working script)
        for button_id in get_ids:
            steps = [t for t, a in transport.calls if a.get("buttonId") == button_id]
            self.assertEqual(steps, ["automations_buttons_connect", "automations_inline_buttons_setup"])

    def test_source_tag_is_found_or_created(self) -> None:
        def known(tool: str, args: dict) -> object:
            return [{"id": "tag-old", "name": "источник: instagram"}] if tool == "tags_list" else handler(tool, args)

        client, transport = make_client(chain(known))
        state = gate.build(client, gate.load_config(EXAMPLE, env={}), "TG-BOT")
        self.assertEqual((state.source_tags, transport.args_of("tags_create")), ({"instagram": "tag-old"}, []))

        client, transport = make_client(chain(handler))
        state = gate.build(client, gate.load_config(EXAMPLE, env={}), "TG-BOT")
        self.assertEqual([a["name"] for a in transport.args_of("tags_create")], ["источник: instagram"])
        self.assertEqual(state.source_tags, {"instagram": "new-tags_create"})

    def test_tag_failure_stops_before_anything_is_built(self) -> None:
        def broken(tool: str, args: dict) -> object:
            return {} if tool == "tags_create" else handler(tool, args)

        client, transport = make_client(chain(broken))
        with self.assertRaises(ChatPlaceError):
            gate.build(client, gate.load_config(EXAMPLE, env={}), "TG-BOT")
        self.assertNotIn("automations_quick_setup", transport.tools())

    def test_missing_automation_raises(self) -> None:
        def no_list(tool: str, args: dict) -> object:
            if tool == "automations_list":
                return []
            return {"success": True} if tool == "automations_quick_setup" else handler(tool, args)

        client, _ = make_client(no_list)
        with self.assertRaises(ChatPlaceError):
            gate.build(client, gate.load_config(EXAMPLE, env={}), "TG-BOT")

    def test_create_without_id_raises(self) -> None:
        def broken(tool: str, args: dict) -> object:
            return {} if tool == "automations_inline_buttons_create" else handler(tool, args)

        client, _ = make_client(chain(broken))
        with self.assertRaises(ChatPlaceError):
            gate.build(client, gate.load_config(EXAMPLE, env={}), "TG-BOT")

    def test_invalid_config_makes_no_calls(self) -> None:
        client, transport = make_client(handler)
        bad = dataclasses.replace(gate.load_config(EXAMPLE, env={}), invite="nope")
        with self.assertRaises(ChatPlaceError):
            gate.build(client, bad, "TG-BOT")
        self.assertEqual(transport.calls, [])


class ActivateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = gate.load_config(EXAMPLE, env={})
        self.api = Api()
        self.client, self.transport = make_client(self.api)
        self.state = gate.build(self.client, self.cfg, "TG-BOT")
        self.built = len(self.transport.calls)

    def test_needs_the_test_word_to_have_been_sent(self) -> None:
        with self.assertRaises(ChatPlaceError):
            gate.activate(self.client, self.cfg, self.state)
        after = self.transport.tools()[self.built:]
        self.assertFalse({"automations_triggers_set", "automations_change_status", "ref_links_create"} & set(after))

    def test_turns_on_the_real_word_and_the_ref_link(self) -> None:
        self.api.client_words = [self.state.test_word]
        gate.activate(self.client, self.cfg, self.state)
        self.assertEqual(self.transport.args_of("automations_triggers_set")[0]["startMessages"], ["ГАЙД"])
        self.assertEqual(statuses(self.transport), ["paused", "paused", "active"])
        ref = self.transport.args_of("ref_links_create")[0]
        self.assertEqual((ref["slug"], ref["utm"], ref["automationId"]), ("gayd_ig", "instagram", "g1"))
        with self.assertRaises(ChatPlaceError):
            gate.activate(self.client, self.cfg, self.state)
        self.assertEqual(len(self.transport.args_of("ref_links_create")), 1)

    def test_config_changed_after_build_stops_before_any_call(self) -> None:
        self.api.client_words = [self.state.test_word]
        for changes in ({"ref_sources": [("yt", "youtube")]}, {"ref_sources": []}, {"word": "ДРУГОЕ"}):
            with self.assertRaises(ChatPlaceError):
                gate.activate(self.client, dataclasses.replace(self.cfg, **changes), self.state)
        self.assertEqual(len(self.transport.calls), self.built)

    def test_failed_ref_link_is_reported_as_funnel_already_on(self) -> None:
        self.api.client_words = [self.state.test_word]

        def no_link(tool: str, args: dict) -> object:
            return {"type": "error"} if tool == "ref_links_create" else self.api(tool, args)

        client, _ = make_client(no_link)
        with mock.patch("cp_client.time.sleep"), self.assertRaisesRegex(ChatPlaceError, "ВКЛЮЧЕНА"), \
                self.assertLogs("chatplace", "WARNING"):
            gate.activate(client, self.cfg, self.state)
        self.assertTrue(self.state.activated)

    def test_build_is_refused_over_a_funnel_that_is_already_on(self) -> None:
        self.api = Api()
        client, transport = make_client(self.api)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(gate.Client, "from_env", return_value=client), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            build = ["--state-dir", tmp, "build", str(EXAMPLE), "--bot-id", "TG-BOT"]
            self.assertEqual(gate.main(build), 0)
            self.api.client_words = [transport.args_of("automations_quick_setup")[0]["startMessages"][0]]
            self.assertEqual(gate.main(["--state-dir", tmp, "activate", str(EXAMPLE), "--tested"]), 0)
            self.assertEqual(gate.main(build), 1)
        self.assertEqual(len(transport.args_of("automations_quick_setup")), 1)
        self.assertEqual(gate.STATE_DIR, helpers.ROOT / "skills" / "chatplace-funnels" / "out")

    def test_command_needs_the_confirmation_flag(self) -> None:
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            gate.main(["activate", str(EXAMPLE)])

    def test_build_then_activate_through_the_cli_state_file(self) -> None:
        self.api = Api()
        client, transport = make_client(self.api)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(gate.Client, "from_env", return_value=client), \
                contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(gate.main(["--state-dir", tmp, "build", str(EXAMPLE), "--bot-id", "TG-BOT"]), 0)
            self.assertEqual(gate.main(["--state-dir", tmp, "activate", str(EXAMPLE), "--tested"]), 1)
            self.api.client_words = [transport.args_of("automations_quick_setup")[0]["startMessages"][0]]
            self.assertEqual(gate.main(["--state-dir", tmp, "activate", str(EXAMPLE), "--tested"]), 0)
        self.assertIn("status g1 active", out.getvalue())


if __name__ == "__main__":
    unittest.main()
