#!/usr/bin/env python3
"""Build a channel-gated funnel in a Telegram bot connected to ChatPlace.

Flow:
    /start <ref> or the word  ->  WELCOME (banner) [Subscribe to channel] [Get material]
    -> CONDITION: subscribed to the channel?
         no  -> «not subscribed yet» + the same two buttons
         yes -> DELIVERY (banner 2 + direct url buttons)

Usage:
    python3 gate.py check funnel-gate.json
    python3 gate.py build funnel-gate.json [--bot-id <ID>] [--key-env CHATPLACE_API_KEY] [--dry-run]
    python3 chatplace.py status <automation id> active      # for the test only
    python3 gate.py activate funnel-gate.json --tested [--key-env CHATPLACE_API_KEY]

``build`` leaves the funnel paused, on a random test word and without ref links, so that no real person can
get into it. ``activate`` pauses the funnel and reads the status back, puts the real word, switches the funnel on
and creates the ref links. It refuses until the test word was written to the bot. State between the two is kept in ``out/`` of the skill folder.

Config example: examples/gate.example.json. The channel id (-100XXXXXXXXXX) is taken from
the config or from TELEGRAM_CHANNEL_ID; the bot must be an admin of that channel.

Facts used (from the source material, проверьте в документации ChatPlace):
    * quick_setup with templateType ``checkSubscription`` creates welcome / no-subscription /
      after messages and the condition, and activates the funnel at once (no way to create it
      inactive is described), so it gets a random word and is paused before the first edit;
    * button order is creation order, so old buttons are deleted and recreated;
    * ``inline_buttons_create`` defaults to click tracking; url buttons are switched to
      trackClicks=false so that the link opens directly (no ChatPlace wrapper);
    * buttons are one-time by default: the «get» button is set up with multipleClick=true,
      otherwise a person who pressed it before subscribing gets no answer on the second press;
    * the ``utm`` of a ref link is not shown on the person's profile, so every link also gets the tag
      «источник: <utm>» (``tagIds``);
    * Telegram bots have no comment triggers: only messageContains / messageEquals / messageAnyValue.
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
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cp_client import (ChatPlaceError, Client, automation_names, cli, iter_messages, new_automation_id,  # noqa: E402
                       pause_confirmed, status_of)

LOG = logging.getLogger("gate")

BUTTON_LIMIT = 30  # Telegram cuts longer button captions on narrow screens (source note)
CHANNEL_ID = re.compile(r"^-100\d{6,}$")
# Next to the skill, not in the current folder: a rebuild must see that the funnel is already on.
STATE_DIR = Path(__file__).resolve().parent.parent / "out"
SUBSCRIBE_LABEL = "Подписаться на канал"
CLOCK_SKEW = 600  # seconds the local clock may run ahead of ChatPlace


@dataclass
class GateConfig:
    """Config of one gated funnel."""

    word: str
    slug: str
    invite: str
    get_label: str
    welcome: str
    nosub: str
    after: str
    after_buttons: list[tuple[str, str]]
    channel_id: int
    welcome_media: str = ""
    after_media: str = ""
    ref_sources: list[tuple[str, str]] = field(default_factory=lambda: [("ig", "instagram")])
    subscribe_label: str = SUBSCRIBE_LABEL


@dataclass
class GateState:
    """What ``build`` leaves for ``activate``."""

    automation_id: str
    word: str
    test_word: str
    source_tags: dict[str, str]
    activated: bool = False
    built_at: int = 0  # unix time of build: the test word cannot be in a chat silent since before it


def load_config(path: Path, env: dict[str, str] | None = None) -> GateConfig:
    """Read the gate config JSON.

    Args:
        path: Config file.
        env: Environment mapping (defaults to ``os.environ``); used for TELEGRAM_CHANNEL_ID.

    Raises:
        ChatPlaceError: If the file or a required field is missing.
    """
    env = os.environ if env is None else env
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ChatPlaceError(f"конфиг не найден: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ChatPlaceError(f"конфиг не JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise ChatPlaceError("конфиг должен быть JSON-объектом")
    required = ("word", "slug", "invite", "get_label", "welcome", "nosub", "after", "after_buttons")
    missing = [k for k in required if not raw.get(k)]
    if missing:
        raise ChatPlaceError(f"в конфиге нет полей: {', '.join(missing)}")
    channel = str(raw.get("channel_id") or env.get("TELEGRAM_CHANNEL_ID", "")).strip()
    try:
        channel_id = int(channel)
    except ValueError as exc:
        raise ChatPlaceError("нужен channel_id в конфиге или TELEGRAM_CHANNEL_ID (формат -100XXXXXXXXXX)") from exc
    sources = raw.get("ref_sources") or [["ig", "instagram"]]
    return GateConfig(
        word=str(raw["word"]).strip(), slug=str(raw["slug"]).strip(), invite=str(raw["invite"]).strip(),
        get_label=str(raw["get_label"]), welcome=str(raw["welcome"]), nosub=str(raw["nosub"]),
        after=str(raw["after"]),
        after_buttons=[(str(b[0]), str(b[1])) for b in raw["after_buttons"]],
        channel_id=channel_id,
        welcome_media=str(raw.get("welcome_media") or ""), after_media=str(raw.get("after_media") or ""),
        ref_sources=[(str(s[0]), str(s[1])) for s in sources],
        subscribe_label=str(raw.get("subscribe_label") or SUBSCRIBE_LABEL),
    )


def validate(cfg: GateConfig) -> list[str]:
    """Check a gate config against the funnel rules; returns Russian problems."""
    problems: list[str] = []
    if not CHANNEL_ID.match(str(cfg.channel_id)):
        problems.append(f"channel_id {cfg.channel_id}: ожидается формат -100XXXXXXXXXX")
    if not re.fullmatch(r"[a-z0-9_-]+", cfg.slug):
        problems.append(f"slug «{cfg.slug}»: латиница, цифры, дефис, подчёркивание (Telegram не пропускает кириллицу в start)")
    if not re.fullmatch(r"https://t\.me/\+?[A-Za-z0-9_-]+", cfg.invite):
        problems.append("invite: ожидается ссылка https://t.me/+XXXX (своя на каждое слово, member_limit 99999)")
    labels = [cfg.get_label, cfg.subscribe_label, *[b[0] for b in cfg.after_buttons]]
    for label in labels:
        if len(label) > BUTTON_LIMIT:
            problems.append(f"кнопка «{label}»: {len(label)} знаков, держите до {BUTTON_LIMIT}")
    for text, url in cfg.after_buttons:
        if not url.startswith("https://"):
            problems.append(f"кнопка «{text}»: ссылка должна начинаться с https://")
    if not cfg.after_buttons:
        problems.append("after_buttons: нужна хотя бы одна кнопка выдачи")
    if len(cfg.ref_sources) != 1:
        problems.append("ref_sources: один источник на воронку. Кнопка «Подписаться» одна, и вступления из разных "
                        "источников слились бы в одной пригласительной ссылке")
    for name, text in (("welcome", cfg.welcome), ("nosub", cfg.nosub), ("after", cfg.after)):
        if re.search(r"https?://", text):
            problems.append(f"{name}: ссылки только в кнопках, не в тексте (иначе появится превью)")
        if "<p>" in text:
            problems.append(f"{name}: уберите <p>-обёртки")
    return problems


def quick_setup_args(cfg: GateConfig, bot_id: str, word: str) -> dict[str, Any]:
    """Arguments of ``automations_quick_setup`` for the checkSubscription template."""
    first_text, first_url = cfg.after_buttons[0]
    return {
        "botId": bot_id, "templateType": "checkSubscription", "triggerType": "messageEquals",
        "startMessages": [word], "telegramChannels": [cfg.channel_id],
        "checkSubscriptionWelcomeMessage": "W", "checkSubscriptionWelcomeButton": cfg.get_label,
        "checkSubscriptionNoSubscriptionMessage": "N", "checkSubscriptionNoSubscriptionButton": cfg.get_label,
        "checkSubscriptionAfterMessage": "A", "checkSubscriptionAfterButtonText": first_text,
        "checkSubscriptionAfterButtonUrl": first_url,
    }


def _created(result: Any, tool: str) -> dict[str, Any]:
    """Ensure a *_create call returned an object with an id."""
    if not (isinstance(result, dict) and (result.get("id") or result.get("link"))):
        raise ChatPlaceError(f"{tool}: ответ без id: {str(result)[:200]}")
    return result


def _source_tags(client: Client, cfg: GateConfig) -> dict[str, str]:
    """Find or create the tag «источник: <utm>» of every ref source.

    The ``utm`` of a ref link is seen only in the link counter, not on the person's profile, so each
    link also gets a tag. Runs before the funnel is built: a failure leaves nothing half-done.

    Returns:
        Mapping utm -> tag id.

    Raises:
        ChatPlaceError: If the tag list is unreadable or a tag is created without an id.
    """
    listing = client.call_retry("tags_list", {})
    items = listing.get("items") if isinstance(listing, dict) else listing
    if not isinstance(items, list):
        raise ChatPlaceError(f"tags_list: неожиданный ответ: {str(listing)[:200]}")
    known = {str(t.get("name")): str(t["id"]) for t in items if isinstance(t, dict) and t.get("id")}
    result: dict[str, str] = {}
    for _, utm in cfg.ref_sources:
        name = f"источник: {utm}"
        if name not in known:
            tag = _created(client.call_retry("tags_create", {"name": name, "color": "#FF5733"}), "tags_create")
            known[name] = str(tag["id"])
        result[utm] = known[name]
    return result


def _url_button(client: Client, message_id: str, text: str, url: str, next_id: str | None) -> None:
    """Create a direct url button (no ChatPlace click wrapper)."""
    button = _created(client.call_retry("automations_inline_buttons_create",
                                        {"messageId": message_id, "text": text, "url": url, "position": 0}),
                      "inline_buttons_create")
    client.call_retry("automations_inline_buttons_setup",
                      {"buttonId": button["id"], "subtype": "url", "url": url, "trackClicks": False})
    if next_id:
        client.call_retry("automations_buttons_connect", {"buttonId": button["id"], "nextMessageId": next_id})


def _items(result: Any) -> list[dict[str, Any]]:
    """Normalise a list answer (plain list or object with ``items``)."""
    raw = result if isinstance(result, list) else (result or {}).get("items", [])
    return [x for x in raw if isinstance(x, dict)]


def build(client: Client, cfg: GateConfig, bot_id: str, key_env: str = "CHATPLACE_API_KEY") -> GateState:
    """Create one gated funnel: paused, on a random test word, without ref links.

    Returns:
        The state ``activate`` needs.

    Raises:
        ChatPlaceError: On validation or API problems.
    """
    problems = validate(cfg)
    if problems:
        raise ChatPlaceError("конфиг не прошёл проверку: " + "; ".join(problems))
    built_at = int(time.time()) - CLOCK_SKEW
    source_tags = _source_tags(client, cfg)
    test_word = "test" + re.sub(r"[^a-z0-9]", "", cfg.slug) + secrets.token_hex(4)
    before = automation_names(client, bot_id)
    aid = ""
    try:
        setup = client.call_retry("automations_quick_setup", quick_setup_args(cfg, bot_id, test_word), tries=1)
        if not (isinstance(setup, dict) and setup.get("success")):
            raise ChatPlaceError(f"quick_setup не удался: {setup}")
        aid = new_automation_id(client, bot_id, setup, before, test_word)
        # The template is born active: pause it before the first edit.
        client.call_retry("automations_change_status", {"automationId": aid, "status": "paused"})
    except ChatPlaceError as exc:
        off = (f"Выключить: {cli('status', aid, 'paused', key_env=key_env)}" if aid
               else "Проверьте список (chatplace.py automations) и поставьте её на паузу")
        raise ChatPlaceError(f"{exc}. Воронка на тестовом слове «{test_word}» могла остаться ВКЛЮЧЁННОЙ. "
                             f"{off}") from exc

    detail = client.call_retry("automations_get_detail", {"automationId": aid})
    messages = iter_messages(detail)
    cond = next((m for m in messages if m.get("actionTypeName") == "Condition"), None)
    welcome = next((m for m in messages if m.get("isFirstMessage")), None)
    if cond is None or welcome is None:
        raise ChatPlaceError("в шаблоне нет блока Condition или первого сообщения: структура ответа изменилась")
    buttons = cond.get("conditionButtons") or []
    yes = next(c for c in buttons if not c.get("isNoMatchButton"))["nextMessageId"]
    no = next(c for c in buttons if c.get("isNoMatchButton"))["nextMessageId"]
    by_id = {m["id"]: m for m in messages}

    plan = [(welcome, cfg.welcome, "gate"), (by_id[no], cfg.nosub, "gate"), (by_id[yes], cfg.after, "after")]
    for message, text, kind in plan:
        client.call_retry("automations_messages_update", {"messageId": message["id"], "text": text})
        old = message.get("inlineButtons") or []
        next_id = old[0].get("nextMessageId") if old else None
        for button in old:
            client.call_retry("automations_inline_buttons_delete", {"buttonId": button["id"]})
        if kind == "gate":
            _url_button(client, message["id"], cfg.subscribe_label, cfg.invite, None)
            get_button = _created(client.call_retry(
                "automations_inline_buttons_create",
                {"messageId": message["id"], "text": cfg.get_label, "position": 0}), "inline_buttons_create")
            client.call_retry("automations_buttons_connect",
                              {"buttonId": get_button["id"], "nextMessageId": cond["id"]})
            # Buttons are one-time by default: after one press the person is stuck on «not subscribed yet».
            client.call_retry("automations_inline_buttons_setup",
                              {"buttonId": get_button["id"], "subtype": "normal", "multipleClick": True})
        else:
            for text_, url in cfg.after_buttons:
                _url_button(client, message["id"], text_, url, next_id)

    if cfg.welcome_media:
        client.call_retry("automations_messages_attach_media",
                          {"messageId": welcome["id"], "mediaFileId": cfg.welcome_media})
    if cfg.after_media:
        client.call_retry("automations_messages_attach_media", {"messageId": yes, "mediaFileId": cfg.after_media})

    return GateState(aid, cfg.word, test_word, source_tags, built_at=built_at)


def _word_was_sent(client: Client, word: str, since: int) -> bool:
    """True if somebody wrote this word to the bot (the owner's test) after ``since``."""
    for chat in _items(client.call_retry("chats_list", {"limit": 200})):
        last = chat.get("lastMessageAt")
        if isinstance(last, int) and last < since:
            continue  # reading a chat takes seconds; 200 of them took minutes
        try:
            msgs = _items(client.call_retry("chats_messages", {"chatId": chat["id"], "limit": 100}))
        except (ChatPlaceError, KeyError):
            continue  # one broken chat must not hide the others
        if any(m.get("side") == "client" and str(m.get("message") or "").strip().casefold() == word for m in msgs):
            return True
    return False


def activate(client: Client, cfg: GateConfig, state: GateState, key_env: str = "CHATPLACE_API_KEY") -> None:
    """Open the tested funnel to people: the real word, status active, ref links.

    Raises:
        ChatPlaceError: If the test did not happen, the config changed its word, it is already on or a call
            failed; the text says whether the funnel may be on.
    """
    if state.activated:
        raise ChatPlaceError("эта воронка уже включена")
    if cfg.word != state.word:
        raise ChatPlaceError(f"в конфиге слово «{cfg.word}», а собрана воронка «{state.word}»")
    # Checked before anything is switched on: the config may have been edited since build.
    problems = validate(cfg)
    if problems:
        raise ChatPlaceError("конфиг не прошёл проверку: " + "; ".join(problems))
    if any(utm not in state.source_tags for _, utm in cfg.ref_sources):
        raise ChatPlaceError("источник в ref_sources изменился после build: верните прежний или соберите заново")
    aid = state.automation_id
    off = cli("status", aid, "paused", key_env=key_env)
    if not _word_was_sent(client, state.test_word, state.built_at):
        raise ChatPlaceError(f"теста не было: включите воронку ({cli('status', aid, 'active', key_env=key_env)}), "
                             f"напишите боту «{state.test_word}», пройдите её до выдачи и повторите")
    # The funnel is still on after the test: the real word must not land on a switched on funnel.
    try:
        pause_confirmed(client, aid)
    except ChatPlaceError as exc:
        raise ChatPlaceError(f"{exc}. Настоящее слово не ставил, но воронка могла остаться включённой на тестовом. "
                             f"Выключить: {off}") from exc
    try:
        client.call_retry("automations_triggers_set", {
            "automationId": aid, "triggerTypes": ["messageEquals"],
            "startMessages": [cfg.word], "startFrequency": 0})
    except ChatPlaceError as exc:
        raise ChatPlaceError(f"{exc}. Воронка {aid} стоит на паузе, слово «{cfg.word}» могло не встать: "
                             "повторите activate") from exc
    state.activated = True  # from here on people may get in, unless ChatPlace shows the pause
    try:
        client.call_retry("automations_change_status", {"automationId": aid, "status": "active"})
    except ChatPlaceError as exc:
        status = status_of(client, aid)
        if status == "paused":
            state.activated = False
            raise ChatPlaceError(f"{exc}. Воронка {aid} осталась на паузе: повторите activate") from exc
        if status != "active":
            raise ChatPlaceError(f"{exc}. Воронка {aid} могла ВКЛЮЧИТЬСЯ на слово «{cfg.word}», реф-ссылка не "
                                 f"создана (chatplace.py ref-create). Выключить: {off}") from exc
    for suffix, utm in cfg.ref_sources:
        slug = f"{cfg.slug}_{suffix}"
        try:
            result = client.call_retry("ref_links_create", {
                "name": slug, "automationId": state.automation_id, "status": "active", "keepPriority": False,
                "slug": slug, "utm": utm, "tagIds": [state.source_tags[utm]]})
        except ChatPlaceError as exc:
            raise ChatPlaceError(
                f"воронка {state.automation_id} уже ВКЛЮЧЕНА на слово «{cfg.word}», а реф-ссылка «{slug}» не "
                f"создана: {exc}. Проверьте ref-list; нет ссылки – chatplace.py ref-create. Выключить воронку: "
                f"chatplace.py status {state.automation_id} paused") from exc
        LOG.info("ref link: %s", result.get("link") if isinstance(result, dict) else result)


def _state_path(state_dir: Path, cfg: GateConfig) -> Path:
    return state_dir / f"gate-{cfg.slug}.json"


def _save_state(path: Path, state: GateState) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(state), ensure_ascii=False, indent=2), encoding="utf-8")


def _load_state(path: Path) -> GateState:
    if not path.is_file():
        raise ChatPlaceError(f"нет файла {path}: сначала build (из той же папки)")
    return GateState(**json.loads(path.read_text(encoding="utf-8")))


def main(argv: list[str] | None = None) -> int:
    """CLI entry point; returns the process exit code."""
    logging.basicConfig(level=logging.INFO, format="[gate] %(message)s")
    ap = argparse.ArgumentParser(description="Telegram channel-gate funnel builder")
    ap.add_argument("--state-dir", type=Path, default=STATE_DIR)
    sub = ap.add_subparsers(dest="cmd", required=True)
    chk = sub.add_parser("check", help="validate a gate config")
    chk.add_argument("config", type=Path)
    chk.set_defaults(dry_run=False)
    bd = sub.add_parser("build", help="build the funnel in ChatPlace")
    bd.add_argument("config", type=Path)
    bd.add_argument("--bot-id", default=os.environ.get("CHATPLACE_TG_BOT_ID", ""))
    bd.add_argument("--key-env", default="CHATPLACE_API_KEY", help="env var holding the key of the Telegram workspace")
    bd.add_argument("--dry-run", action="store_true")
    on = sub.add_parser("activate", help="open the tested funnel to people")
    on.add_argument("config", type=Path)
    on.add_argument("--tested", action="store_true", required=True,
                    help="I walked through the funnel on the test word up to the delivery")
    on.add_argument("--key-env", default="CHATPLACE_API_KEY")
    args = ap.parse_args(argv)
    try:
        cfg = load_config(args.config)
        problems = validate(cfg)
        if args.cmd != "activate" and (args.cmd == "check" or args.dry_run):
            for item in problems:
                print(f"- {item}", file=sys.stderr)
            if args.dry_run and not problems:
                print(json.dumps(quick_setup_args(cfg, args.bot_id or "<BOT_ID>", "<ТЕСТОВОЕ_СЛОВО>"),
                                 ensure_ascii=False, indent=2))
            print("конфиг готов" if not problems else f"проблем: {len(problems)}")
            return 1 if problems else 0
        if args.cmd == "activate":
            path = _state_path(args.state_dir, cfg)
            state = _load_state(path)
            try:
                activate(Client.from_env(env_name=args.key_env), cfg, state, args.key_env)
            finally:
                _save_state(path, state)
            print(f"automation {state.automation_id} включена на слово «{cfg.word}»")
            return 0
        if not args.bot_id:
            raise ChatPlaceError("нужен --bot-id или CHATPLACE_TG_BOT_ID (id Telegram-бота из bots_list)")
        path = _state_path(args.state_dir, cfg)
        if path.is_file() and _load_state(path).activated:
            raise ChatPlaceError(f"по этому слагу воронка уже включена ({_load_state(path).automation_id}). Вторая "
                                 f"с тем же словом отвечала бы вместе с ней. Сначала поставьте старую на паузу, "
                                 f"затем удалите файл {path}")
        state = build(Client.from_env(env_name=args.key_env), cfg, args.bot_id, args.key_env)
        _save_state(path, state)
        scripts = Path(__file__).resolve().parent  # full paths: the commands work from any folder
        # activate must read the state this build wrote, not the one in the default folder
        folder = [] if args.state_dir == STATE_DIR else ["--state-dir", str(args.state_dir.resolve())]
        key = [] if args.key_env == "CHATPLACE_API_KEY" else ["--key-env", args.key_env]
        on = shlex.join(["python3", str(scripts / "gate.py"), *folder, "activate", str(args.config), "--tested", *key])
        print(f"automation {state.automation_id} собрана и стоит на паузе. Дальше:\n"
              f"1. {cli('status', state.automation_id, 'active', key_env=args.key_env)}\n"
              f"2. напишите боту «{state.test_word}» и пройдите воронку до выдачи\n"
              f"3. {on}")
        return 0
    except ChatPlaceError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
