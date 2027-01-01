---
name: funnel-links
description: >-
  Ссылки воронки: реф-ссылки бота с латинским кодом, пригласительные ссылки канала на каждый источник, UTM,
  необязательные короткие ссылки через собственный Shlink, проверка. Используй для «ссылка», «slug», «реф-ссылка»,
  «инвайт», «utm», «короткая ссылка», «переставь ссылку».
---

# Ссылки воронки

> Используете другой сервис, а не ChatPlace? Не отказывайтесь: набор адаптируется, см. `docs/ADAPTING.md` в корне репозитория.

Скрипты: `scripts/links.py` (строит и проверяет ссылки, без сети) и `scripts/shlink.sh` (необязательные короткие ссылки).

Команды ниже – из корня репозитория. Если скиллы установлены в `~/.claude/skills` и репозитория под рукой нет,
замените `skills/` на `~/.claude/skills/`, а файлы `examples/` берите из папки скилла.

## Какие ссылки есть в воронке

| Ссылка | Откуда | Пример |
|---|---|---|
| Реф-ссылка бота | `ref_links_create` в ChatPlace | `https://t.me/your_bot?start=gayd_ig` |
| Инвайт канала | `tg_api.py invite` (скилл `telegram-bot-setup`) | `https://t.me/+AbCdEfGh` |
| Страница материала | ваш сайт или гайд | `https://example.com/guide?utm_source=telegram&utm_medium=bot&utm_campaign=gayd` |
| Короткая ссылка | необязательно: свой Shlink | `https://go.example.com/gayd-ig` |

## Правила

1. **Латинский код в `start`.** После `start=` Telegram принимает только латиницу, цифры, `-` и `_`; кириллица не проходит.
   `links.py slug "Гайд"` даёт `gayd`.
2. **Имя реф-ссылки: `<слово>_<источник>`** (`gayd_ig`, `gayd_bio`). Под разные источники – разные ссылки на одну воронку, у каждой свой `utm`.
3. **Инвайт канала – по одному на источник, имя = источник, `member_limit` 99999** (ссылки без лимита иногда ломаются).
4. **Ссылки только в кнопках**, не в тексте сообщения: так нет превью. Ссылочные кнопки без обёртки ChatPlace (`trackClicks: false`).
5. **UTM:** `utm_source` – платформа (instagram, telegram), `utm_medium` – место (dm, bot, bio, channel), `utm_campaign` – слово
   или продукт, `utm_content` – пост или повод.
6. **Метка источника на каждой реф-ссылке:** кроме `utm`, повесьте метку `источник: <utm>` (`tagIds`), иначе в
   карточке человека не видно, откуда он. Команды – в `chatplace-funnels`, раздел «Реф-ссылки».
7. **Перед запуском пройдите всю цепочку** (раздел ниже), а не одну ссылку.

## Проверка ссылок перед запуском

Каждую новую или изменённую воронку проверяют до запуска. Частая ошибка: несколько слов ведут на одну страницу с одним
`utm_campaign`, и потом не понять, какое слово сработало. Идите по цепочке с чистого аккаунта:

- [ ] Кнопка в директе Instagram ведёт в бота со своей ссылкой слова: `t.me/your_bot?start=<слово>_<источник>`
  (если стоит короткая ссылка – `shlink.sh check <слаг>`: 302 и нужный адрес).
- [ ] `start` – латиница, цифры, `-`, `_`, не длиннее 64 знаков.
- [ ] Кнопка «Подписаться на канал» ведёт по пригласительной ссылке именно этого слова.
- [ ] Кнопки выдачи открывают нужный материал; у каждого слова свой `utm_campaign`; ссылки прямые (`trackClicks: false`).
- [ ] Следующий шаг со страницы (другой бот, оплата) сохраняет слово. Общая ссылка без слова – это ошибка.
- [ ] После пробного нажатия переход виден в статистике под этим словом, а в карточке стоит метка `источник: …`.
- [ ] Если есть оплата: пройдите платный шаг тестовым пользователем и убедитесь, что слово дошло до платежа.

Хоть один пункт не прошёл – не запускайте. Если воронка уже работает – исправьте или честно скажите владельцу, что сломано.

## Набор ссылок на событие: по одной на источник

Для эфира, вебинара или запуска сделайте отдельную регистрационную ссылку на каждый источник. Все ведут в одну воронку
события, но у каждой свой `start`, `utm` и метка источника:

| Откуда люди | `start` |
|---|---|
| Пост в своём Telegram-канале | `<событие>_channel` |
| Рассылка в другом боте или сообществе | `<событие>_community` |
| Письмо | `<событие>_email` |
| Instagram | `<событие>_ig` |

Порядок: создать реф-ссылки → открыть каждую → проверить, что в боте верные дата и время → отдать список тем, кто
отправляет, и записать его в план события.

## Ссылки из бота на свой сайт: первый источник и Telegram ID

Чтобы сайт и оплата знали, откуда человек пришёл впервые, в каждую ссылку **на свой сайт** (в кнопке, а если в рассылке
ссылка всё же стоит в тексте, то и там) добавляют
`utm_term={{acq_source}}&tg_id={{telegramUserId}}`. ChatPlace подставит значения каждому получателю сам.

```bash
python3 skills/funnel-links/scripts/links.py utm https://example.com/pay --source telegram --medium bot --campaign gayd --person
# https://example.com/pay?utm_source=telegram&utm_medium=bot&utm_campaign=gayd&utm_term={{acq_source}}&tg_id={{telegramUserId}}
```

- `telegramUserId` – системное поле ChatPlace, заводить не нужно.
- `acq_source` («первый источник») – ваша переменная: `variables_create {name: "acq_source"}`. Записывайте значение на входе
  в воронку, только если она пустая: условие `check_variable` с `is_not_set`, затем действие `set_variable` (поля – в
  [справочнике действий](../telegram-broadcast/references/actions-conditions.md)). У кого пусто, уйдёт `utm_term=` – это нормально.
- Только свои сайты: не добавляйте это в `t.me`, Zoom и чужие страницы. Telegram ID – персональные данные: скажите о его
  передаче в политике сайта.
- **Проверка:** перед отправкой в `automations_get_detail` у каждой такой ссылки видны оба плейсхолдера буквально и
  `trackClicks: false`; после тестовой отправки себе в открывшемся адресе вместо них стоят ваши значения.

## Команды

Команды – из корня репозитория. Если скиллы установлены в `~/.claude/skills`, замените `skills/` на `~/.claude/skills/`.

```bash
python3 skills/funnel-links/scripts/links.py slug "Новый Урок"                       # novyy-urok
python3 skills/funnel-links/scripts/links.py bot-link your_bot gayd_ig               # https://t.me/your_bot?start=gayd_ig
python3 skills/funnel-links/scripts/links.py utm https://example.com/guide --source telegram --medium bot --campaign gayd
python3 skills/funnel-links/scripts/links.py check "https://t.me/+AbCdEfGh"          # форма инвайта
python3 skills/funnel-links/scripts/links.py utm https://example.com/pay --source telegram --medium bot --campaign gayd --person  # свой сайт
```

## Короткие ссылки (необязательно)

Короткая ссылка нужна, если вы хотите менять адрес назначения, не трогая кнопки в уже запущенных воронках, и считать клики.
Для этого понадобится свой сервер Shlink (https://shlink.io, открытый проект) – в репозитории только клиент:

```bash
export SHLINK_BASE_URL=https://go.example.com   # ваш домен, не чужой
export SHLINK_API_KEY=...                        # ключ Shlink, в .env
skills/funnel-links/scripts/shlink.sh create  gayd-ig "https://t.me/your_bot?start=gayd_ig" "Гайд, Instagram"
skills/funnel-links/scripts/shlink.sh check   gayd-ig       # ожидается 302 и адрес назначения
skills/funnel-links/scripts/shlink.sh repoint gayd-ig "https://t.me/your_bot?start=gayd_bio"
skills/funnel-links/scripts/shlink.sh visits  gayd-ig 2026-01-31T12:00:00Z
```

Слаг – латиница, цифры, дефис. Не занимайте чужие слаги: сначала `get`. Эндпоинты REST v3 и формат запросов взяты
из рабочего скрипта авторов; сверьтесь с документацией вашей версии Shlink.

Без Shlink воронка работает: кнопка Instagram ведёт прямо на `https://t.me/your_bot?start=gayd_ig`.
