#!/usr/bin/env python3
"""Build the chain of messages that follows a free material, PAUSED, from a JSON config.

    python3 skills/telegram-broadcast/scripts/chain.py check chain.json
    python3 skills/telegram-broadcast/scripts/chain.py build chain.json --bot-id <ID> [--fast-test]

One call of ``automations_create_from_schema`` creates the whole flow:

    has an exit tag? yes: stop. no: message 1 -> wait -> has the buyer or an exit tag? yes: stop.
    no: message 2 -> wait -> ... -> last message

The flow starts on a random secret word, so nobody can get into it by accident. Nothing is sent and nothing
is switched on here. ``--fast-test`` makes every wait one minute: switch that copy on, write the word to the
bot and you get the whole chain in a few minutes.

The buyer tag is put by you (or your payment integration) after a payment: this kit does not do it.

Config example: ../examples/chain.example.json
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import secrets
import shlex
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from broadcast_client import ChatPlaceError, call  # noqa: E402

BUTTON_LIMIT = 20        # automations_create_from_schema: button name max 20 characters, no dots
TEXT_LIMIT = 4000        # Telegram message
MINUTES, HOURS = "2", "3"  # delay types of ChatPlace
MISSING_FACT = "нужен факт"


@dataclass
class Message:
    """One message of the chain; ``after_hours`` is counted from the start of the chain."""

    after_hours: int
    text: str
    button: str
    url: str


@dataclass
class ChainConfig:
    """The whole chain."""

    name: str
    buyer_tag: str
    messages: list[Message]
    exit_tags: list[str] = field(default_factory=list)  # more tags that stop the chain, e.g. «отписался»


def load_config(path: Path) -> ChainConfig:
    """Read a chain config.

    Raises:
        ChatPlaceError: If the file is missing, not JSON or lacks a field.
    """
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        messages = [Message(int(m["after_hours"]), str(m["text"]), str(m["button"]), str(m["url"]))
                    for m in raw["messages"]]
        return ChainConfig(str(raw["name"]).strip(), str(raw["buyer_tag"]).strip(), messages,
                           [str(t) for t in raw.get("exit_tags") or []])
    except FileNotFoundError as exc:
        raise ChatPlaceError(f"конфиг не найден: {path}") from exc
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        raise ChatPlaceError(f"конфиг не читается: {exc!r}") from exc


def validate(cfg: ChainConfig) -> list[str]:
    """Check a chain config; returns Russian problems, empty means ready."""
    problems: list[str] = []
    if not cfg.name:
        problems.append("name: пустое имя цепочки")
    if not cfg.buyer_tag:
        problems.append("buyer_tag: без метки купивший не выйдет из цепочки")
    if not cfg.messages:
        return [*problems, "messages: нужно хотя бы одно сообщение"]
    hours = [m.after_hours for m in cfg.messages]
    if hours[0] != 0 or any(b <= a for a, b in zip(hours, hours[1:])):
        problems.append("after_hours: первое сообщение – 0, дальше строго по возрастанию (часы от старта)")
    for number, message in enumerate(cfg.messages, 1):
        if not message.text.strip() or len(message.text) > TEXT_LIMIT:
            problems.append(f"сообщение {number}: текст пустой или длиннее {TEXT_LIMIT} знаков")
        if re.search(r"https?://", message.text) or "<p>" in message.text:
            problems.append(f"сообщение {number}: без <p> и без ссылок в тексте – ссылка только в кнопке")
        if not message.button or len(message.button) > BUTTON_LIMIT or "." in message.button:
            problems.append(f"сообщение {number}: кнопка «{message.button}» – от 1 до {BUTTON_LIMIT} знаков, без точек")
        if not message.url.startswith("https://"):
            problems.append(f"сообщение {number}: ссылка кнопки должна начинаться с https://")
    return problems


def warnings(cfg: ChainConfig) -> list[str]:
    """Things that do not stop a paused draft but must be fixed before it is switched on."""
    return [f"сообщение {n}: «{MISSING_FACT}» – не включайте, пока не впишете настоящий факт"
            for n, m in enumerate(cfg.messages, 1) if MISSING_FACT in m.text.lower()]


def schema(cfg: ChainConfig, fast: bool = False) -> list[dict[str, Any]]:
    """Steps of ``automations_create_from_schema``: exit-tag check, message, then (wait, tag check, message)."""
    steps: list[dict[str, Any]] = []

    def block(kind: str, **body: Any) -> dict[str, Any]:
        number = len(steps) + 1
        steps.append({"stepId": number, "type": kind, "coordinateX": 100 + 460 * (number - 1),
                      "coordinateY": 100, "nextStepId": None, **body})
        return steps[-1]

    def stop_if_tagged(tags: list[str]) -> dict[str, Any]:
        check = block("condition", condition={"type": "has_tags", "tagNames": tags, "fulfilledType": "one_or_more",
                                              "nextStepId": None, "failedStepId": None})
        check["condition"]["failedStepId"] = check["stepId"] + 1
        return check

    if cfg.exit_tags:  # somebody who unsubscribed must not get even the first message
        stop_if_tagged(cfg.exit_tags)
    previous: dict[str, Any] | None = None
    sent_at = 0
    for message in cfg.messages:
        if previous is not None:
            value = {"type": MINUTES, "delay": "1"} if fast else {"type": HOURS, "delay": str(message.after_hours - sent_at)}
            wait = block("action", action={"type": "delay", "value": value, "nextStepId": None})
            previous["nextStepId"] = wait["stepId"]
            check = stop_if_tagged([cfg.buyer_tag, *cfg.exit_tags])
            wait["nextStepId"] = wait["action"]["nextStepId"] = check["stepId"]
        previous = block("message", content=message.text, callToAction=[{
            "name": message.button, "url": message.url, "type": "multiple", "nextStepId": None,
            "trackClicks": False}])
        sent_at = message.after_hours
    return steps


def build(cfg: ChainConfig, bot_id: str, fast: bool = False) -> tuple[str, str]:
    """Create the chain paused.

    Returns:
        Automation id and the secret word that starts it.

    Raises:
        ChatPlaceError: On validation or API problems (the API creates all or nothing).
    """
    problems = validate(cfg)
    if problems:
        raise ChatPlaceError("конфиг не прошёл проверку: " + "; ".join(problems))
    word = "chain" + secrets.token_hex(5)
    answer = call("automations_create_from_schema", {
        "botId": bot_id,
        "name": f"{cfg.name} (быстрый тест)" if fast else cfg.name,
        "steps": schema(cfg, fast),
        "triggers": {"triggerTypes": ["messageEquals"], "startMessages": [word], "startFrequency": 0},
        "status": "paused",
    })
    automation_id = str(answer.get("id") or "") if isinstance(answer, dict) else ""
    if not automation_id:
        raise ChatPlaceError(f"automations_create_from_schema ответил без id: {str(answer)[:200]}")
    return automation_id, word


def main(argv: list[str] | None = None) -> int:
    """CLI entry point; returns the process exit code."""
    logging.basicConfig(level=logging.INFO, format="[chain] %(message)s")
    ap = argparse.ArgumentParser(description="Paused message chain after a free material")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="validate a chain config").add_argument("config", type=Path)
    bd = sub.add_parser("build", help="create the chain, paused")
    bd.add_argument("config", type=Path)
    bd.add_argument("--bot-id", required=True)
    bd.add_argument("--fast-test", action="store_true", help="every wait is one minute (to test on yourself)")
    ns = ap.parse_args(argv)
    try:
        cfg = load_config(ns.config)
        for line in warnings(cfg):
            print(f"! {line}", file=sys.stderr)
        if ns.cmd == "check":
            problems = validate(cfg)
            for line in problems:
                print(f"- {line}", file=sys.stderr)
            print("конфиг готов" if not problems else f"проблем: {len(problems)}")
            return 1 if problems else 0
        automation_id, word = build(cfg, ns.bot_id, ns.fast_test)
    except ChatPlaceError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    # The same client as build: it also reads the key from CHATPLACE_ENV_FILE.
    client = str(Path(__file__).resolve().parent / "broadcast_client.py")
    # build may have been given the Telegram key for one command only: repeat that, never the key itself.
    tg_key = os.environ.get("CHATPLACE_TG_API_KEY", "")
    prefix = 'CHATPLACE_API_KEY="$CHATPLACE_TG_API_KEY" ' if tg_key and os.environ.get("CHATPLACE_API_KEY") == tg_key else ""
    on, off = (prefix + shlex.join(["python3", client, "call", "automations_change_status",
                           json.dumps({"automationId": automation_id, "status": status})])
               for status in ("active", "paused"))
    print(f"automation {automation_id} создана на паузе. Тест только себе, включите:\n{on}\n"
          f"напишите боту «{word}», затем поставьте на паузу:\n{off}\n"
          f"Метку «{cfg.buyer_tag}» после оплаты ставите вы: этот набор её не ставит.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
