# Регистрация на событие: готовый рецепт

Воронка: анонс с кнопкой → телефон → почта → метка «зарегистрирован» → подтверждение с кнопкой на канал.

```
[анонс + кнопка «Записаться»]
        ↓ тап
[action: add_tag «записан» + request_phone]                 ← ждёт номер
        ↓ номер
[сообщение «Телефон есть, теперь почта»]
        ↓
[action: add_tag «оставил телефон» + user_response(почта)]  ← ждёт почту
        ↓ почта
[action: add_tag «оставил почту», «зарегистрирован»]        ← после последнего обязательного шага
        ↓
[подтверждение + кнопка на канал]
```

Оба блока – обычные файлы Python. Сохраните их у себя, замените тексты и ссылку в начале и запускайте из корня
репозитория (нужны `CHATPLACE_API_KEY` телеграм-пространства и `CHATPLACE_TG_BOT_ID`). Картинку к анонсу прикрепляют
отдельно – раздел «Картинки в сообщениях» в SKILL.md.

Рецепт не проверен на живом ChatPlace. В частности, не подтверждено, что `variables_list` отдаёт `name` и `id` так же,
как `tags_list`: если блок 1 упал на переменной, посмотрите ответ `variables_list` и поправьте `ensure`.

## Блок 1. Сборка

Воронка открывается только на случайное тестовое слово, реф-ссылки ещё нет – посторонние в неё не попадут.

```python
import json
import os
import secrets
import sys
from pathlib import Path

sys.path.insert(0, "skills/telegram-broadcast/scripts")
from broadcast_client import call

BOT_ID = os.environ["CHATPLACE_TG_BOT_ID"]
CHANNEL_URL = "https://t.me/your_channel"  # ваш канал
ANNOUNCE = "<b>Открыта запись на эфир.</b>\nНажми «Записаться»."
CONFIRM = "<b>Ты записан!</b> Напомню перед эфиром."


def items(answer):
    return answer if isinstance(answer, list) else answer["items"]


def ensure(list_tool, create_tool, args):
    """Id of the tag or variable with this name; create it if there is none."""
    for item in items(call(list_tool, {})):
        if item.get("name") == args["name"]:
            return item["id"]
    return call(create_tool, args)["id"]


def tag_id(name):
    return ensure("tags_list", "tags_create", {"name": name, "color": "#FF5733"})


TAG_EVENT = tag_id("записан")
TAG_PHONE = tag_id("оставил телефон")
TAG_MAIL = tag_id("оставил почту")
TAG_REGISTERED = tag_id("зарегистрирован")
EMAIL_VAR = ensure("variables_list", "variables_create",
                   {"name": "event_email", "description": "Почта для эфира"})

AID = call("automations_create", {"botId": BOT_ID, "name": "Эфир – запись"})["id"]
step = call("automations_get_detail", {"automationId": AID})["steps"][0]
ANNOUNCE_ID = step["messages"][0]["id"]
call("automations_messages_update", {"messageId": ANNOUNCE_ID, "text": ANNOUNCE})


def block(kind, x, text=None):
    args = {"stepId": step["id"], "actionType": kind, "coordinatesX": x, "coordinatesY": 100}
    if text:
        args["text"] = text
    return call("automations_messages_create", args)["id"]


def link(source, target):  # exactly once for every pair
    call("automations_messages_connect", {"triggerMessageId": source, "sendMessageId": target})


def actions(message_id, *subactions):
    call("automations_actions_setup", {"messageId": message_id, "subActions": list(subactions)})


def add_tag(*ids):
    return {"actionLabel": "add_tag", "tagIds": list(ids), "fields": {}}


ask_phone = block("action", 440)
actions(ask_phone, add_tag(TAG_EVENT), {"actionLabel": "request_phone", "fields": {
    "requestPhoneText": "Оставь телефон – печатать не нужно.",
    "requestPhoneButtonName": "Оставить телефон"}})
button = call("automations_inline_buttons_create", {"messageId": ANNOUNCE_ID, "text": "Записаться"})
call("automations_buttons_connect", {"buttonId": button["id"], "nextMessageId": ask_phone})

phone_ok = block("message", 880, "<b>Телефон есть.</b> Теперь пришли почту.")
link(ask_phone, phone_ok)

ask_mail = block("action", 1320)
actions(ask_mail, add_tag(TAG_PHONE), {"actionLabel": "user_response", "fields": {
    "typeId": 2, "isSave": True, "saveToVariable": EMAIL_VAR, "responseRetryType": 1,
    "validationMessage": "Похоже, в адресе опечатка – пришли почту ещё раз"}})
link(phone_ok, ask_mail)

registered = block("action", 1760)
actions(registered, add_tag(TAG_MAIL, TAG_REGISTERED))
link(ask_mail, registered)

confirm = block("message", 2200, CONFIRM)
link(registered, confirm)
call("automations_inline_buttons_create", {"messageId": confirm, "text": "Наш канал", "url": CHANNEL_URL})

TEST_WORD = "testevent" + secrets.token_hex(4)
call("automations_triggers_set", {"automationId": AID, "triggerTypes": ["messageEquals"],
                                  "startMessages": [TEST_WORD], "startFrequency": 0})
call("automations_change_status", {"automationId": AID, "status": "active"})

Path("out").mkdir(exist_ok=True)
Path("out/registration.json").write_text(
    json.dumps({"automation_id": AID, "test_word": TEST_WORD, "tag_event": TAG_EVENT}), encoding="utf-8")
print(f"Воронка {AID} собрана. Напишите боту «{TEST_WORD}» и пройдите анкету до подтверждения.")
```

Пройдите анкету со своего Telegram. Проверьте по `chats_messages`, что между сообщениями бот ждал ваших ответов.

## Блок 2. Открыть людям

Только после теста. Блок откажет, если тестовое слово боту никто не писал. Что анкета пройдена до конца, он не
проверяет – это ваша часть.

```python
import json
import sys
from pathlib import Path

sys.path.insert(0, "skills/telegram-broadcast/scripts")
from broadcast_client import ChatPlaceError, call

WORD = "webinar"  # настоящее слово и слаг реф-ссылки: латиница, цифры, - и _
state = json.loads(Path("out/registration.json").read_text(encoding="utf-8"))


def items(answer):
    return answer if isinstance(answer, list) else answer["items"]




def wrote_test_word(chat_id):
    try:
        msgs = items(call("chats_messages", {"chatId": chat_id, "limit": 100}))
    except ChatPlaceError:
        return False  # one unreadable chat must not stop the check
    return any(m.get("side") == "client" and str(m.get("message") or "").strip().casefold() == state["test_word"]
               for m in msgs)


if not any(wrote_test_word(chat["id"]) for chat in items(call("chats_list", {"limit": 200}))):
    raise SystemExit(f"теста не было: напишите боту «{state['test_word']}» и пройдите анкету")

SOURCE = "источник: channel-post"
source_id = next((t["id"] for t in items(call("tags_list", {})) if t.get("name") == SOURCE), None)
source_id = source_id or call("tags_create", {"name": SOURCE, "color": "#FF5733"})["id"]

call("automations_triggers_set", {"automationId": state["automation_id"], "triggerTypes": ["messageEquals"],
                                  "startMessages": [WORD], "startFrequency": 0})
print(call("ref_links_create", {
    "name": "Эфир – из канала", "automationId": state["automation_id"], "status": "active",
    "keepPriority": True, "slug": WORD, "utm": "channel-post", "tagIds": [state["tag_event"], source_id]}))
```
