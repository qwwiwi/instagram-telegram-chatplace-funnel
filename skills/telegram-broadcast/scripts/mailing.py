#!/usr/bin/env python3
"""The only way this kit sends a mailing: a test to yourself first, then an explicit confirmation.

    python3 skills/telegram-broadcast/scripts/mailing.py test-setup --bot-id <ID>
    python3 skills/telegram-broadcast/scripts/mailing.py test --bot-id <ID> --mailing-id <M> --automation-id <A>
    python3 skills/telegram-broadcast/scripts/mailing.py send --mailing-id <M> --confirm <N> --now
    python3 skills/telegram-broadcast/scripts/mailing.py send --mailing-id <M> --confirm <N> \\
        --at "2030-01-31 11:00" --tz Europe/Moscow

``test-setup`` makes a brand new tag and a funnel on a random secret word that puts this tag. Only the
person who writes that word to the bot gets the tag, so the test can go to nobody else.

``test`` sends a copy of the mailing to that one person. ``send`` refuses unless the same text passed the
test and ``--confirm`` equals the current number of recipients. State is kept in ``out/`` inside the skill
folder (ignored by git).
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html
import json
import logging
import re
import secrets
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

sys.path.insert(0, str(Path(__file__).resolve().parent))
from broadcast_client import ChatPlaceError, call  # noqa: E402

log = logging.getLogger("mailing")

PERSON_FILE = "mailing-test-person.json"
# Next to the skill, not in the current folder: «already sent» must be remembered wherever the command is run from.
STATE_DIR = Path(__file__).resolve().parent.parent / "out"
TAG_RE = re.compile(r"<[^>]+>")
VARIABLE_RE = re.compile(r"\{\{.*?\}\}")


@dataclass
class TestPerson:
    """The tag and the funnel that mark the one person who receives tests."""

    bot_id: str
    tag_id: str
    automation_id: str
    word: str


@dataclass
class Tested:
    """One mailing whose test copy was sent."""

    mailing_id: str
    automation_id: str
    fingerprint: str
    chat_id: str
    seen_before: int
    snippet: str
    audience: dict[str, Any]
    send_started: bool = False


def items(answer: Any) -> list[dict[str, Any]]:
    """Normalize a list answer that may come bare or wrapped in {"items": [...]}."""
    raw = answer if isinstance(answer, list) else (answer or {}).get("items", [])
    return [x for x in raw if isinstance(x, dict)]


def new_id(answer: Any, tool: str) -> str:
    """Return the id of a created object; refuse to go on without it."""
    if isinstance(answer, dict) and answer.get("id"):
        return str(answer["id"])
    raise ChatPlaceError(f"{tool}: в ответе нет id: {str(answer)[:200]}")


def save(state_dir: Path, name: str, data: TestPerson | Tested) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / name).write_text(json.dumps(asdict(data), ensure_ascii=False, indent=2), encoding="utf-8")


def read(state_dir: Path, name: str, hint: str) -> dict[str, Any]:
    """Read a state file; ``hint`` tells the user which step is missing."""
    path = state_dir / name
    if not path.is_file():
        raise ChatPlaceError(f"{hint} (нет файла {path})")
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def tested_file(mailing_id: str) -> str:
    return f"mailing-{mailing_id}.json"


def messages(chat_id: str) -> list[dict[str, Any]]:
    return items(call("chats_messages", {"chatId": chat_id, "limit": 100}))


def last_stamp(msgs: list[dict[str, Any]]) -> int:
    return max((int(m.get("createdAt") or 0) for m in msgs), default=0)


def find_chat(word: str) -> str:
    """Return the chat of the person who wrote the secret word to the bot.

    Raises:
        ChatPlaceError: If nobody did.
    """
    for chat in items(call("chats_list", {"limit": 200})):
        try:
            msgs = messages(str(chat["id"]))
        except (ChatPlaceError, KeyError):
            continue  # one broken chat must not hide the others
        if any(m.get("side") == "client" and str(m.get("message") or "").strip().casefold() == word for m in msgs):
            log.info("тест получит: %s", chat.get("clientName") or chat["id"])
            return str(chat["id"])
    raise ChatPlaceError(f"не вижу в чатах сообщения «{word}»: напишите это слово боту со своего Telegram")


def automation(automation_id: str) -> dict[str, Any]:
    detail: dict[str, Any] = call("automations_get_detail", {"automationId": automation_id})
    return detail


def blocks_of(detail: dict[str, Any]) -> list[dict[str, Any]]:
    return [m for step in detail.get("steps") or [] for m in step.get("messages") or []]


def fingerprint(detail: dict[str, Any]) -> str:
    """Hash of what people will see: texts, presence of a picture, buttons."""
    blocks = sorted(
        json.dumps([m.get("text"), m.get("hasMedia"),
                    [[b.get("text"), b.get("url")] for b in m.get("inlineButtons") or []]], ensure_ascii=False)
        for m in blocks_of(detail))
    if not blocks:
        raise ChatPlaceError("automations_get_detail: в рассылке не найдено ни одного блока")
    return hashlib.sha256("\n".join(blocks).encode("utf-8")).hexdigest()


def plain(text: str) -> str:
    """Text as a person reads it: no markup, single spaces."""
    return " ".join(html.unescape(TAG_RE.sub(" ", text)).split())


def snippet_of(detail: dict[str, Any]) -> str:
    """The longest piece of the first text that is the same for every recipient."""
    text = next((str(m["text"]) for m in blocks_of(detail) if m.get("text")), "")
    return max((part.strip() for part in VARIABLE_RE.split(plain(text))), key=len)


def listed(mailing_id: str) -> dict[str, Any]:
    """The mailing as mailings_list shows it, or an empty dict."""
    return next((m for m in items(call("mailings_list", {})) if m.get("id") == mailing_id), {})


def audience_of(mailing: dict[str, Any]) -> dict[str, Any]:
    return {key: sorted(mailing[key] or [], key=str) for key in ("tags", "withoutTags") if key in mailing}


def recipients(mailing_id: str) -> int:
    """How many people the mailing would reach now."""
    try:
        answer = call("mailings_predict_clients", {"mailingId": mailing_id})
    except ChatPlaceError as exc:
        if "did not find any clients" in str(exc):
            return 0
        raise
    count = answer.get("count") if isinstance(answer, dict) else None
    if not isinstance(count, int):
        raise ChatPlaceError(f"mailings_predict_clients: неожиданный ответ: {str(answer)[:200]}")
    return count


def test_setup(state_dir: Path, bot_id: str) -> None:
    """Make the new tag and the funnel on a secret word that puts it."""
    word = f"testme{secrets.token_hex(6)}"
    tag_id = new_id(call("tags_create", {"name": f"тест {word}", "color": "#FF5733"}), "tags_create")
    automation_id = new_id(call("automations_create", {"botId": bot_id, "name": f"Метка теста {word[-4:]}"}),
                           "automations_create")
    step = call("automations_get_detail", {"automationId": automation_id})["steps"][0]
    first = step["messages"][0]["id"]
    call("automations_messages_update", {"messageId": first, "text": "Метка теста стоит."})
    action = new_id(call("automations_messages_create", {
        "stepId": step["id"], "actionType": "action", "coordinatesX": 440, "coordinatesY": 100}),
        "automations_messages_create")
    call("automations_actions_setup", {"messageId": action, "subActions": [
        {"actionLabel": "add_tag", "tagIds": [tag_id], "fields": {}}]})
    call("automations_messages_connect", {"triggerMessageId": first, "sendMessageId": action})
    call("automations_triggers_set", {"automationId": automation_id, "triggerTypes": ["messageEquals"],
                                      "startMessages": [word], "startFrequency": 0})
    call("automations_change_status", {"automationId": automation_id, "status": "active"})
    save(state_dir, PERSON_FILE, TestPerson(bot_id, tag_id, automation_id, word))
    print(f"Напишите боту со своего Telegram слово: {word}\n"
          "Никому его не передавайте. Когда бот ответит «Метка теста стоит», запустите команду test.")


def test(state_dir: Path, bot_id: str, mailing_id: str, automation_id: str) -> None:
    """Send a copy of the mailing to the one verified person."""
    person = TestPerson(**read(state_dir, PERSON_FILE, "сначала выполните test-setup"))
    if person.bot_id != bot_id:
        raise ChatPlaceError("test-setup делали для другого бота: выполните его заново")
    earlier = state_dir / tested_file(mailing_id)
    if earlier.is_file() and Tested(**read(state_dir, earlier.name, "")).send_started:
        raise ChatPlaceError("эту рассылку уже отправляли. Нужна новая: сделайте копию (mailings_copy) или создайте")
    chat_id = find_chat(person.word)
    mailing, detail = listed(mailing_id), automation(automation_id)
    # Either side may name the other; at least one must, and none may disagree.
    links = [found == wanted for found, wanted in ((mailing.get("automationId"), automation_id),
                                                   (detail.get("mailingId"), mailing_id)) if found]
    if not links or not all(links):
        raise ChatPlaceError("не могу подтвердить, что --automation-id принадлежит этой рассылке. Тест не отправлен")
    digest, snippet = fingerprint(detail), snippet_of(detail)
    copy_id = new_id(call("mailings_copy", {"mailingId": mailing_id, "botId": bot_id,
                                            "name": f"ТЕСТ {secrets.token_hex(3)}"}), "mailings_copy")
    if copy_id == mailing_id:
        raise ChatPlaceError("mailings_copy вернул id самой рассылки: тест не отправлен")
    call("mailings_update", {"mailingId": copy_id, "tags": [person.tag_id], "withoutTags": []})
    # Nobody can get the tag while the funnel is paused, so the count below stays true until the send.
    call("automations_change_status", {"automationId": person.automation_id, "status": "paused"})
    count = recipients(copy_id)
    if count != 1:
        raise ChatPlaceError(f"получателей теста: {count}, а должен быть ровно один. Тест не отправлен, "
                             "выполните test-setup заново")
    seen_before = last_stamp(messages(chat_id))
    call("mailings_send", {"mailingId": copy_id}, send_checked=True)
    save(state_dir, tested_file(mailing_id),
         Tested(mailing_id, automation_id, digest, chat_id, seen_before, snippet, audience_of(mailing)))
    print("Тест отправлен вам. Проверьте на телефоне картинку, жирный текст и каждую кнопку.\n"
          f"Получателей боевой рассылки сейчас: {recipients(mailing_id)}")


def send(state_dir: Path, mailing_id: str, confirm: int, at: str | None, tz: str | None) -> None:
    """Send the real mailing once, after the test and the confirmation."""
    state = Tested(**read(state_dir, tested_file(mailing_id), "эта рассылка не прошла тест: сначала команда test"))
    if state.send_started:
        raise ChatPlaceError("эту рассылку уже отправляли. Повтор запрещён: проверьте статус в mailings_list")
    args: dict[str, Any] = {"mailingId": mailing_id}
    if at is not None:
        if not tz:
            raise ChatPlaceError("вместе с --at нужен --tz, например Europe/Moscow")
        try:
            zone = ZoneInfo(tz)
            when = dt.datetime.strptime(at, "%Y-%m-%d %H:%M").replace(tzinfo=zone)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ChatPlaceError(f"не понял время или пояс: {exc}") from exc
        if when <= dt.datetime.now(zone):
            raise ChatPlaceError("это время уже прошло")
        args.update(sentAt=int(when.timestamp()), sentTimezone=tz)
    if fingerprint(automation(state.automation_id)) != state.fingerprint:
        raise ChatPlaceError("текст, картинка или кнопки изменились после теста: повторите test")
    if audience_of(listed(mailing_id)) != state.audience:
        raise ChatPlaceError("метки получателей изменились после теста: повторите test")
    if not any(m.get("side") == "bot" and int(m.get("createdAt") or 0) > state.seen_before
               and state.snippet in plain(str(m.get("message") or "")) for m in messages(state.chat_id)):
        raise ChatPlaceError("тестовое сообщение не видно в вашем чате с ботом: тест не пройден")
    count = recipients(mailing_id)
    if count != confirm or count < 1:
        raise ChatPlaceError(f"получателей сейчас {count}, а в --confirm указано {confirm}. "
                             "Покажите пользователю новое число и получите «отправляй»")
    state.send_started = True  # written first: after a broken connection a repeat would send twice
    save(state_dir, tested_file(mailing_id), state)
    call("mailings_send", args, send_checked=True)
    print(f"{'Запланировано' if at else 'Отправлено'}: получателей {count}. Проверьте статус в mailings_list.")


def main(argv: list[str] | None = None) -> int:
    """CLI entry point; returns the process exit code."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    ap = argparse.ArgumentParser(description="Send a mailing safely")
    ap.add_argument("--state-dir", type=Path, default=STATE_DIR)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("test-setup", help="mark yourself as the test recipient").add_argument("--bot-id", required=True)
    t = sub.add_parser("test", help="send a copy of the mailing to yourself")
    for flag in ("--bot-id", "--mailing-id", "--automation-id"):
        t.add_argument(flag, required=True)
    s = sub.add_parser("send", help="send the real mailing")
    s.add_argument("--mailing-id", required=True)
    s.add_argument("--confirm", type=int, required=True,
                   help="number of recipients the user said «отправляй» to")
    when = s.add_mutually_exclusive_group(required=True)
    when.add_argument("--now", action="store_true")
    when.add_argument("--at", help='"YYYY-MM-DD HH:MM" in the zone of --tz')
    s.add_argument("--tz")
    ns = ap.parse_args(argv)
    try:
        if ns.cmd == "test-setup":
            test_setup(ns.state_dir, ns.bot_id)
        elif ns.cmd == "test":
            test(ns.state_dir, ns.bot_id, ns.mailing_id, ns.automation_id)
        else:
            send(ns.state_dir, ns.mailing_id, ns.confirm, ns.at, ns.tz)
    except ChatPlaceError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
