#!/usr/bin/env python3
"""Create an Instagram code-word funnel in ChatPlace from a JSON config.

Flow (see skills/instagram-codewords/SKILL.md):
    comment or DM with the word -> public reply under the comment (rotating answers)
    -> DM 1 (hook + button) -> DM 2 (link button) -> optional reminder.

Steps performed by ``create``:
    1. ``automations_quick_setup`` on a random test word: it creates the automation switched on;
    2. find the new automation id (by response, or as the new one that carries the test word);
    3. PAUSE it and read the status back: no real word before the pause is confirmed;
    4. strip the ``<p>`` wrappers quick_setup puts around texts;
    5. put the spellings one by one via ``automations_triggers_set`` (cumulative; several Cyrillic spellings
       at once failed with «keyword is already used» in the source material);
    6. rename the automation from the test word to the real one;
    7. switch it on only if ``--activate`` is passed, and read the status back.

Usage:
    python3 codeword.py check  funnel.json
    python3 codeword.py variants ГАЙД
    python3 codeword.py create funnel.json --bot-id <ID> [--comment-rule] [--activate] [--dry-run]

Config example: examples/codeword.example.json
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import secrets
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cp_client import (ChatPlaceError, Client, automation_names, clean_p_wrappers, cli, iter_messages,  # noqa: E402
                       new_automation_id, read_status, set_status_confirmed)

LOG = logging.getLogger("codeword")

DM_LIMIT = 1000          # Instagram DM text limit from the source notes
MIN_ANSWERS = 3          # public rule: at least 3 rotating public replies
RECOMMENDED_ANSWERS = 15  # private practice: 15 variants against repeated-reply bans
DEFAULT_TRIGGERS = ["commentContains", "messageEquals"]
EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿]")
URL = re.compile(r"https?://|t\.me/|www\.", re.I)
WORD_OK = re.compile(r"^[A-Za-zА-Яа-яЁё0-9]+$")


@dataclass
class CodewordConfig:
    """Everything needed to build one code-word funnel (one word = one funnel)."""

    word: str
    slug: str
    welcome_message: str
    welcome_button: str
    link_message: str
    button_text: str
    button_link: str
    auto_answers: list[str]
    extra_words: list[str] = field(default_factory=list)
    reminder_message: str = ""
    photo_id: str = ""
    trigger_types: list[str] = field(default_factory=lambda: list(DEFAULT_TRIGGERS))


def load_config(path: Path) -> CodewordConfig:
    """Read a funnel config JSON file.

    Raises:
        ChatPlaceError: If the file is missing, not JSON or lacks a required field.
    """
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ChatPlaceError(f"конфиг не найден: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ChatPlaceError(f"конфиг не JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise ChatPlaceError("конфиг должен быть JSON-объектом")
    required = ("word", "slug", "welcome_message", "welcome_button", "link_message",
                "button_text", "button_link", "auto_answers")
    missing = [k for k in required if not raw.get(k)]
    if missing:
        raise ChatPlaceError(f"в конфиге нет полей: {', '.join(missing)}")
    return CodewordConfig(
        word=str(raw["word"]).strip(), slug=str(raw["slug"]).strip(),
        welcome_message=str(raw["welcome_message"]), welcome_button=str(raw["welcome_button"]),
        link_message=str(raw["link_message"]), button_text=str(raw["button_text"]),
        button_link=str(raw["button_link"]),
        auto_answers=[str(a).strip() for a in raw["auto_answers"]],
        extra_words=[str(w).strip() for w in raw.get("extra_words") or []],
        reminder_message=str(raw.get("reminder_message") or ""),
        photo_id=str(raw.get("photo_id") or ""),
        trigger_types=[str(t) for t in raw.get("trigger_types") or DEFAULT_TRIGGERS],
    )


def case_variants(word: str) -> list[str]:
    """Return the spellings of a word: UPPER, Capitalized, lower (deduplicated, in this order)."""
    seen: list[str] = []
    for variant in (word.upper(), word.capitalize(), word.lower()):
        if variant not in seen:
            seen.append(variant)
    return seen


def all_variants(cfg: CodewordConfig) -> list[str]:
    """Spellings of the main word and of every extra word (for example the English one)."""
    out: list[str] = []
    for base in [cfg.word, *cfg.extra_words]:
        for variant in case_variants(base):
            if variant not in out:
                out.append(variant)
    return out


def validate(cfg: CodewordConfig) -> list[str]:
    """Check a config against the funnel rules.

    Returns:
        Problems in Russian; an empty list means the config is ready.
    """
    problems: list[str] = []
    for base in [cfg.word, *cfg.extra_words]:
        if not WORD_OK.match(base):
            problems.append(f"слово «{base}»: одно слово без пробелов и знаков")
    if not re.fullmatch(r"[a-z0-9-]+", cfg.slug):
        problems.append(f"slug «{cfg.slug}»: только латиница в нижнем регистре, цифры и дефис")
    for name, text in (("welcome_message", cfg.welcome_message), ("link_message", cfg.link_message),
                       ("reminder_message", cfg.reminder_message)):
        if len(text) > DM_LIMIT:
            problems.append(f"{name}: {len(text)} знаков, лимит директа {DM_LIMIT}")
    if URL.search(cfg.welcome_message):
        problems.append("welcome_message: ссылка в первом сообщении – оставьте её только во втором, после клика")
    if not cfg.button_link.startswith("https://"):
        problems.append("button_link: нужна ссылка https://")
    if len(cfg.auto_answers) < MIN_ANSWERS:
        problems.append(f"auto_answers: минимум {MIN_ANSWERS} варианта, лучше {RECOMMENDED_ANSWERS}")
    if len(set(cfg.auto_answers)) != len(cfg.auto_answers):
        problems.append("auto_answers: есть повторы – одинаковые публичные ответы Instagram может счесть спамом")
    for answer in cfg.auto_answers:
        if EMOJI.search(answer) or URL.search(answer):
            problems.append(f"auto_answers «{answer}»: без эмодзи и ссылок")
        if not 1 <= len(answer.split()) <= 4:
            problems.append(f"auto_answers «{answer}»: держите ответ коротким, 2–4 слова")
    for name, text in (("welcome_message", cfg.welcome_message), ("link_message", cfg.link_message)):
        if "<p>" in text:
            problems.append(f"{name}: уберите <p>-обёртки")
    return problems


def test_word(cfg: CodewordConfig) -> str:
    """A word nobody can guess: what ChatPlace creates switched on listens to it until the pause."""
    return "test" + re.sub(r"[^a-z0-9]", "", cfg.slug) + secrets.token_hex(4)


def creation_triggers(cfg: CodewordConfig) -> list[str]:
    """Trigger types of quick_setup: only those that wait for a word, the funnel is born switched on.

    The configured types are set later, together with the real words, on the paused funnel.
    """
    return [t for t in cfg.trigger_types if t.endswith(("Contains", "Equals"))] or list(DEFAULT_TRIGGERS)


def quick_setup_args(cfg: CodewordConfig, bot_id: str, word: str, auto_answers: bool = True) -> dict[str, Any]:
    """Arguments of ``automations_quick_setup`` (template ``base``, the one ``word`` it starts on)."""
    args: dict[str, Any] = {
        "botId": bot_id,
        "templateType": "base",
        "triggerType": creation_triggers(cfg),
        "startMessages": [word],
        "welcomeMessage": cfg.welcome_message,
        "welcomeButton": cfg.welcome_button,
        "messageWithLink": cfg.link_message,
        "buttonText": cfg.button_text,
        "buttonLink": cfg.button_link,
    }
    if auto_answers:
        args["autoAnswers"] = cfg.auto_answers
    if cfg.photo_id:
        args["photoId"] = cfg.photo_id
    if cfg.reminder_message:
        args["reminderMessage"] = cfg.reminder_message
    return args


def triggers_args(cfg: CodewordConfig, automation_id: str, count: int) -> dict[str, Any]:
    """Arguments of ``automations_triggers_set`` with the first ``count`` spellings."""
    return {
        "automationId": automation_id,
        "triggerTypes": cfg.trigger_types,
        "startMessages": all_variants(cfg)[:count],
        "startFrequency": 0,
    }


def comment_rule_args(cfg: CodewordConfig, bot_id: str, words: list[str]) -> dict[str, Any]:
    """Arguments of ``comments_create``: a separate public-reply rule, matching the way the funnel does."""
    return {
        "botId": bot_id,
        "name": f"{cfg.word.upper()} comment reply",
        "type": "contains" if "commentContains" in cfg.trigger_types else "equals",
        "startMessages": words,
        "answers": cfg.auto_answers,
    }


def comment_update_args(cfg: CodewordConfig, bot_id: str, rule_id: str) -> dict[str, Any]:
    """Arguments of ``comments_update`` that give the paused rule its real words."""
    args = comment_rule_args(cfg, bot_id, all_variants(cfg))
    del args["botId"]
    return {"commentId": rule_id, **args}


def plan(cfg: CodewordConfig, bot_id: str, comment_rule: bool = False,
         activate: bool = False) -> list[tuple[str, dict[str, Any]]]:
    """List the MCP calls ``create`` would make (automation id shown as a placeholder)."""
    placeholder = "<AUTOMATION_ID>"
    calls: list[tuple[str, dict[str, Any]]] = [
        ("automations_quick_setup", quick_setup_args(cfg, bot_id, "<ТЕСТОВОЕ_СЛОВО>", not comment_rule)),
        ("automations_change_status", {"automationId": placeholder, "status": "paused"}),
        ("automations_get_detail", {"automationId": placeholder, "note": "confirm the pause"}),
    ]
    calls.append(("automations_get_detail + automations_messages_update", {"automationId": placeholder, "note": "strip <p>"}))
    for count in range(1, len(all_variants(cfg)) + 1):
        calls.append(("automations_triggers_set", triggers_args(cfg, placeholder, count)))
    calls.append(("automations_update", {"automationId": placeholder, "name": "<ИМЯ С НАСТОЯЩИМ СЛОВОМ>"}))
    if comment_rule:
        calls.append(("comments_create", comment_rule_args(cfg, bot_id, ["<ТЕСТОВОЕ_СЛОВО>"])))
        calls.append(("comments_change_status", {"commentId": "<RULE_ID>", "status": "paused"}))
        calls.append(("comments_list", {"botId": bot_id, "note": "confirm the pause if a status is shown"}))
        calls.append(("comments_update", comment_update_args(cfg, bot_id, "<RULE_ID>")))
    if activate:
        calls.append(("automations_change_status", {"automationId": placeholder, "status": "active"}))
        calls.append(("automations_get_detail", {"automationId": placeholder, "note": "confirm the activation"}))
        if comment_rule:
            calls.append(("comments_change_status", {"commentId": "<RULE_ID>", "status": "active"}))
    return calls


def pause_rule(client: Client, bot_id: str, rule_id: str) -> None:
    """Pause a comment rule; read the status back where ``comments_list`` shows one.

    Raises:
        ChatPlaceError: If the answer is a refusal (plain text, ``success: false``) or the listing shows a
            status other than paused.
    """
    answer = client.call_retry("comments_change_status", {"commentId": rule_id, "status": "paused"})
    if not isinstance(answer, dict) or answer.get("success") is False or answer.get("error"):
        raise ChatPlaceError(f"пауза правила отклонена: {str(answer)[:200]}")
    listing = client.call_retry("comments_list", {"botId": bot_id})
    items = listing.get("items") if isinstance(listing, dict) else listing
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict) and str(item.get("id")) == rule_id:
            shown, fields = read_status(item)
            if fields and shown != "paused":
                raise ChatPlaceError(f"пауза правила не подтверждена, ChatPlace показал: {fields}")


def create_comment_rule(client: Client, cfg: CodewordConfig, bot_id: str) -> str:
    """Create the public-reply rule PAUSED and return its id.

    The rule is separate from the funnel and answers even while the funnel is paused. It is therefore
    born on a word nobody can guess, paused, and only then given the real words.

    Raises:
        ChatPlaceError: If comments_create answers without an id or an API call fails; the text says what may
            be left switched on.
    """
    word = test_word(cfg)
    rule_id = ""
    try:
        created = client.call_retry("comments_create", comment_rule_args(cfg, bot_id, [word]), tries=1)
        rule_id = str(created.get("id") or "") if isinstance(created, dict) else ""
        if not rule_id:
            raise ChatPlaceError("comments_create ответил без id")
        pause_rule(client, bot_id, rule_id)
        client.call_retry("comments_update", comment_update_args(cfg, bot_id, rule_id))
    except ChatPlaceError as exc:
        off = (f"Выключить: {cli('comment-status', rule_id, 'paused')}" if rule_id
               else "Найдите в кабинете правило с этим словом и выключите или удалите")
        raise ChatPlaceError(f"{exc}. Правило ответов (тестовое слово «{word}») могло остаться ВКЛЮЧЁННЫМ. "
                             f"{off}") from exc
    return rule_id


def rename(client: Client, bot_id: str, automation_id: str, word: str, real_word: str) -> None:
    """Give the automation name the real word instead of the test one; only warn if that did not happen."""
    try:
        name = automation_names(client, bot_id)[automation_id]
        wanted = re.sub(re.escape(word), lambda _: real_word.upper(), name, flags=re.I)
        client.call_retry("automations_update", {"automationId": automation_id, "name": wanted}, tries=1)
        done = automation_names(client, bot_id).get(automation_id) == wanted
    except (ChatPlaceError, KeyError):
        done = False
    if not done:
        LOG.warning("имя воронки %s не переименовано: в нём тестовое слово «%s», слово «%s» впишите в кабинете",
                    automation_id, word.upper(), real_word.upper())


def verify(client: Client, automation_id: str) -> list[str]:
    """Summarise an automation (status, texts, buttons) for a manual check."""
    detail = client.call_retry("automations_get_detail", {"automationId": automation_id})
    if not isinstance(detail, dict):
        raise ChatPlaceError("automations_get_detail вернул не объект")
    lines = [f"status: {detail.get('status') or detail.get('statusName')}"]
    for message in iter_messages(detail):
        if message.get("text"):
            lines.append(f"MSG {str(message.get('id'))[-6:]} form={message.get('formTypeName')} "
                         f"{str(message['text'])[:60]!r}")
            for button in message.get("inlineButtons") or []:
                lines.append(f"    button {button.get('text')!r} url={button.get('url')}")
    return lines


def create(client: Client, cfg: CodewordConfig, bot_id: str, comment_rule: bool = False,
           activate: bool = False) -> str:
    """Build the funnel in ChatPlace and return the automation id.

    Args:
        client: ChatPlace client.
        cfg: Validated config.
        bot_id: Instagram bot id from ``bots_list``.
        comment_rule: Make the public replies a separate ``comments_create`` rule (readable through the API,
            created paused) instead of the ``autoAnswers`` of quick_setup.
        activate: Switch the automation to active (default: leave paused).

    Raises:
        ChatPlaceError: On validation or API problems.
    """
    problems = validate(cfg)
    if problems:
        raise ChatPlaceError("конфиг не прошёл проверку: " + "; ".join(problems))
    before = automation_names(client, bot_id)
    word = test_word(cfg)
    setup_args = quick_setup_args(cfg, bot_id, word, auto_answers=not comment_rule)
    try:
        response = client.call_retry("automations_quick_setup", setup_args, tries=1)
        if isinstance(response, dict) and response.get("success") is False:
            raise ChatPlaceError(f"quick_setup отклонён: {response}")
        aid = new_automation_id(client, bot_id, response, before, word)
    except ChatPlaceError as exc:
        raise ChatPlaceError(f"{exc}. Воронка на тестовом слове «{word}» могла остаться ВКЛЮЧЁННОЙ. "
                             "Проверьте список (chatplace.py automations) и поставьте её на паузу") from exc
    try:
        # The template is born active: pause it, and see the pause, before the first edit.
        set_status_confirmed(client, aid, "paused")
    except ChatPlaceError as exc:
        raise ChatPlaceError(f"{exc}. Воронка на тестовом слове «{word}» могла остаться ВКЛЮЧЁННОЙ") from exc
    LOG.info("automation %s created and paused", aid)
    rule_id = ""
    try:
        clean_p_wrappers(client, aid)
        for count in range(1, len(all_variants(cfg)) + 1):
            client.call_retry("automations_triggers_set", triggers_args(cfg, aid, count))
        rename(client, bot_id, aid, word, cfg.word)
        if comment_rule:
            rule_id = create_comment_rule(client, cfg, bot_id)
            LOG.info("comment rule %s created and paused", rule_id)
    except ChatPlaceError as exc:
        raise ChatPlaceError(f"{exc}\nВоронка {aid} стоит на паузе и собрана не до конца") from exc
    if activate:
        try:
            set_status_confirmed(client, aid, "active")
            if rule_id:
                client.call_retry("comments_change_status", {"commentId": rule_id, "status": "active"})
        except ChatPlaceError as exc:
            off = [cli("status", aid, "paused")] + ([cli("comment-status", rule_id, "paused")] if rule_id else [])
            raise ChatPlaceError(f"{exc}\nВоронка {aid} на слове «{cfg.word}» уже ВКЛЮЧЕНА или могла включиться, "
                                 "правило ответов проверьте тоже. Выключить:\n" + "\n".join(off)) from exc
    return aid


def main(argv: list[str] | None = None) -> int:
    """CLI entry point; returns the process exit code."""
    logging.basicConfig(level=logging.INFO, format="[codeword] %(message)s")
    ap = argparse.ArgumentParser(description="Instagram code-word funnel builder")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("variants", help="print the spellings of a word").add_argument("word")
    sub.add_parser("check", help="validate a funnel config").add_argument("config", type=Path)
    cr = sub.add_parser("create", help="create the funnel in ChatPlace (paused by default)")
    cr.add_argument("config", type=Path)
    cr.add_argument("--bot-id", default=os.environ.get("CHATPLACE_BOT_ID", ""))
    cr.add_argument("--comment-rule", action="store_true", help="public replies as a separate rule (created paused)")
    cr.add_argument("--activate", action="store_true", help="set status active (only after the word is approved)")
    cr.add_argument("--dry-run", action="store_true", help="print the planned calls, change nothing")
    args = ap.parse_args(argv)

    if args.cmd == "variants":
        print("\n".join(case_variants(args.word)))
        return 0
    try:
        cfg = load_config(args.config)
        problems = validate(cfg)
        if args.cmd == "check":
            for item in problems:
                print(f"- {item}", file=sys.stderr)
            print("конфиг готов" if not problems else f"проблем: {len(problems)}")
            return 1 if problems else 0
        if not args.bot_id:
            raise ChatPlaceError("нужен --bot-id или переменная CHATPLACE_BOT_ID (id из bots_list)")
        if args.dry_run:
            for tool, call_args in plan(cfg, args.bot_id, args.comment_rule, args.activate):
                print(tool, json.dumps(call_args, ensure_ascii=False))
            return 1 if problems else 0
        aid = create(Client.from_env(), cfg, args.bot_id, args.comment_rule, args.activate)
        print(f"automation {aid}")
        print("\n".join(verify(Client.from_env(), aid)))
        return 0
    except ChatPlaceError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
