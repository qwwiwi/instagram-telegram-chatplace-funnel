<p align="center">
  <img src="assets/banner.png" alt="Воронка Instagram → Telegram через ChatPlace. Кодовое слово → бот → подписка → материал. Скилл для Claude Code и Codex" width="100%">
</p>

[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Claude Code | Codex](https://img.shields.io/badge/skills-Claude%20Code%20%7C%20Codex-blue.svg)](#установка-в-claude-code-и-codex)

# instagram-telegram-chatplace-funnel

Набор скиллов для Claude Code и Codex: воронка «кодовое слово в Instagram → автоответ и директ через ChatPlace →
Telegram-бот → подписка на канал → лид-магнит». Для студентов курса по AI-агентам: поставили, вызвали агента,
собрали свою воронку и проверили её до публикации поста.

ChatPlace здесь эталонная реализация. Если вы работаете с другим сервисом (ManyChat, SaleBot, SendPulse, Puzzlebot,
Leadteh, BotHelp, чистый Telegram Bot API), набор можно адаптировать: см. [«Адаптация под другие сервисы»](#адаптация-под-другие-сервисы).

## Место в системе

Это часть общей схемы: как вести контент, воронку и продажи с помощью агентов. Блок схемы: **воронка**.

- **Задача:** довести человека от кодового слова до подписки на канал и материала.
- **На что влияет:** на то, сколько зрителей станут подписчиками и заявками.
- **Чем помогает:** ответ уходит сразу, а путь человека проверен до публикации.
- **Что до него:** [Монтаж рилсов](https://github.com/qwwiwi/reels-montage-skill).
- **Что после:** [Рассылки и цепочки в боте](skills/telegram-broadcast/README.md), [CRM: карта людей](https://github.com/qwwiwi/agentic-crm-telegram).

Вся схема и список репозиториев: [карта системы](https://github.com/qwwiwi/content-strategy/blob/main/SYSTEM.md).

## Схема воронки

```mermaid
flowchart TD
    A["Пост или рилс: «Напиши ГАЙД в комментариях»"] --> B["Комментарий «гайд» (Instagram)"]
    B --> C["Публичный ответ под комментарием (ChatPlace, ротация коротких фраз)"]
    C --> D1["Директ 1: баннер + крючок + «Хочу гайд» (ChatPlace)"]
    D1 --> D2["Директ 2: «Лови гайд» + кнопка-ссылка (ChatPlace)"]
    D2 --> E["Telegram-бот: t.me/your_bot?start=gayd_ig"]
    E --> F["Бот: баннер + «Подписаться на канал» + «Получить гайд»"]
    F --> G{"Подписан на канал?"}
    G -- нет --> H["«Пока не вижу подписки» + те же кнопки"]
    H --> G
    G -- да --> I["Баннер выдачи + кнопка на материал (лид-магнит)"]
```

Одно кодовое слово = одна воронка, у каждой своя реф-ссылка бота и своя пригласительная ссылка канала: так видно,
сколько людей пришло и подписалось по каждому слову.

## Что внутри

| Папка | Что делает |
|---|---|
| `skills/instagram-codewords` | слово под постом: правила, написания, тексты директа, публичные ответы, проверка слова до публикации |
| `skills/chatplace-funnels` | API ChatPlace: воронки, шаги, кнопки, метки, реф-ссылки; воронка в боте с проверкой подписки; аналитика |
| `skills/telegram-bot-setup` | бот в @BotFather, подключение к ChatPlace, админ канала, проверка подписки, инвайты с именем и лимитом 99999 |
| `skills/funnel-banners` | баннеры: бриф, `codex-image`, HTML-шаблоны (в том числе квадрат для директа Instagram), правила текста, загрузка в ChatPlace |
| `skills/funnel-links` | реф-ссылки, UTM, инвайты, проверка ссылок перед запуском, необязательные короткие ссылки |
| `skills/telegram-broadcast` | рассылки в боте по меткам: тест себе, отправка, запись на эфир, напоминания, кто на каком шаге; цепочка после материала на паузе (`chain.py`) |
| `skills/selling-copy` | продающие тексты без «нейрослопа»: директ, цепочка в боте, письмо, рассылка, оформление по площадкам |
| `skills/codex-image` | картинки через подписку Codex, без платного API |

Остальное: `docs/ADAPTING.md` – адаптация под другие сервисы, `scripts/` – установка и локальные проверки, `tests/` – офлайн-тесты.

## Быстрый старт

1. Клонируйте репозиторий и создайте `.env` из шаблона: `cp .env.example .env` (файл в `.gitignore`).
2. Установите скиллы: `scripts/install.sh` (подробнее – [ниже](#установка-в-claude-code-и-codex)) и перезапустите сессию агента.
3. Создайте бота в @BotFather, сделайте его администратором канала и впишите токен и id канала в `.env`.
4. Попросите агента: «Собери воронку с кодовым словом ГАЙД по скиллам instagram-codewords и chatplace-funnels».
5. Проверьте воронку со второго аккаунта до публикации поста и только потом включайте её.

Что делает каждый шаг по порядку и какие команды запускать – в [пошаговом примере](#пошаговый-пример-воронка-со-словом-гайд).

## Что понадобится

| Что | Зачем |
|---|---|
| Instagram-аккаунт (бизнес или автор) | на нём работают комментарии и директ |
| Аккаунт ChatPlace с подключённым Instagram, платный тариф и API-ключ | автоответы и воронки; про тариф и ключ – [ниже](#тариф-chatplace-и-доступ-к-api) |
| Telegram-бот от @BotFather | вторая половина воронки |
| Telegram-канал, где бот администратор | подписка на канал перед выдачей |
| Python 3.10+ и `curl` | все скрипты на стандартной библиотеке; `curl` – запасной путь, если Cloudflare режет `urllib` |
| Подписка ChatGPT/Codex (по желанию) | генерация баннеров в скилле `codex-image` без платного API |
| Второй Instagram-аккаунт для тестов | аккаунт не отвечает сам себе, слово проверяют с другого |

### Тариф ChatPlace и доступ к API

По нашему опыту, API ChatPlace работает только при действующем тарифе Pro или Premium: без него приходит отказ 403
`Active Pro or Premium subscription required`. Условия могли измениться, поэтому до начала проверьте в кабинете
ChatPlace, даёт ли ваш тариф доступ к API и где выдаётся ключ. Часть действий внутри воронок (помечены PRO в
[справочнике действий](skills/telegram-broadcast/references/actions-conditions.md)) тоже требует платного тарифа.

Сторонние пакеты не нужны. Единственное исключение: скилл `codex-image` при первом запуске `run.sh` ставит пакет `openai`
в собственное окружение `.venv` (нужен, чтобы читать поток ответа Codex-бэкенда).

## Установка в Claude Code и Codex

```bash
git clone https://github.com/<ваш-аккаунт>/instagram-telegram-chatplace-funnel.git
cd instagram-telegram-chatplace-funnel
cp .env.example .env            # впишите свои значения, файл в .gitignore
```

**Claude Code** (скиллы доступны во всех проектах):

```bash
scripts/install.sh                     # копирует skills/* в ~/.claude/skills
scripts/install.sh --link              # или симлинки, чтобы обновляться через git pull
scripts/install.sh --target ./.claude/skills   # только для текущего проекта
```

**Codex:** `scripts/install.sh --target <папка со скиллами Codex>`. Какую папку читает ваша версия Codex –
проверьте в документации Codex. Скрипты внутри скиллов обычные Python-файлы, их можно запускать и вручную.

После установки перезапустите сессию агента и попросите, например: «Собери воронку с кодовым словом ГАЙД по скиллам
instagram-codewords и chatplace-funnels». Агент сам откроет нужный SKILL.md.

Переменные окружения загружаются так: `set -a; . ./.env; set +a`.

## Пошаговый пример: воронка со словом ГАЙД

Порядок важен: сначала Telegram-часть (чтобы существовала реф-ссылка бота), потом Instagram-часть.

### Шаг 1. Бот

1. @BotFather → `/newbot` → имя и username (например `your_bot`) → токен в `.env` как `TELEGRAM_BOT_TOKEN`.
2. `python3 skills/telegram-bot-setup/scripts/tg_api.py me` – должен вывести `@your_bot id=…`.
3. Подключите бота к ChatPlace в кабинете (место в интерфейсе – по документации ChatPlace) и узнайте его id:
   `python3 skills/chatplace-funnels/scripts/chatplace.py bots` → `CHATPLACE_TG_BOT_ID` в `.env`.

### Шаг 2. Канал и права

1. Сделайте бота администратором канала с правом «Добавление подписчиков».
2. Id канала (`-100XXXXXXXXXX`) – в `.env` как `TELEGRAM_CHANNEL_ID`. Его покажет
   `python3 skills/chatplace-funnels/scripts/chatplace.py channels --bot-id <ID Telegram-бота>`. Если у Telegram-части
   свой ключ: `chatplace.py --key-env CHATPLACE_TG_API_KEY channels --bot-id <ID>`.
3. `python3 skills/telegram-bot-setup/scripts/tg_api.py check-admin` – должно быть `OK`.

### Шаг 3. Пригласительная ссылка слова

```bash
python3 skills/telegram-bot-setup/scripts/tg_api.py invite --name gayd-ig --registry invites.json
```

Имя ссылки = источник, `member_limit` = 99999 (ссылки без лимита иногда ломаются). Ссылка вида `https://t.me/+…` пойдёт в кнопку «Подписаться на канал».

### Шаг 4. Баннеры

Опишите баннер брифом (`skills/funnel-banners`), сделайте баннер 1 (приветствие) и баннер 2 (выдача) – они должны заметно
отличаться. Выложите готовые jpg на публичный URL и получите id медиа:

```bash
python3 skills/chatplace-funnels/scripts/chatplace.py media-upload https://example.com/banner1.jpg --platform telegram
```

Id запишите в `welcome_media` и `after_media` конфига бота, а id картинки для директа Instagram (`--platform instagram`) – в `photo_id`.
Картинка для директа Instagram – только квадрат 1080x1080 (16:9 обрезается): её делает
`python3 skills/funnel-banners/scripts/render_banner.py out-ig/ --square --cover cover.jpg --png`.

### Шаг 5. Воронка в боте

```bash
cp skills/chatplace-funnels/examples/gate.example.json gate.json     # отредактируйте тексты, ссылку на материал, invite, channel_id
python3 skills/chatplace-funnels/scripts/gate.py check gate.json
python3 skills/chatplace-funnels/scripts/gate.py build gate.json
```

`build` создаёт воронку на случайном тестовом слове, ставит её на паузу, переписывает тексты, пересобирает кнопки без
обёртки ChatPlace и прикрепляет баннеры. Реф-ссылки ещё нет, настоящее слово не работает – посторонние в неё не попадут.

Включите воронку для теста и напишите боту тестовое слово, которое напечатал `build`:

```bash
python3 skills/chatplace-funnels/scripts/chatplace.py status <ID воронки> active
```

Проверка с чистого Telegram-аккаунта: тестовое слово → «Получить гайд» без подписки (ожидаем «Пока не вижу
подписки») → подпишитесь по кнопке → «Получить гайд» (ожидаем выдачу). Всё так – открывайте воронку людям:

```bash
python3 skills/chatplace-funnels/scripts/gate.py activate gate.json --tested
```

Команда ставит воронку на паузу, вписывает настоящее слово, включает её и создаёт реф-ссылку `gayd_ig` →
`https://t.me/your_bot?start=gayd_ig`. Откройте реф-ссылку и пройдите путь ещё раз. Если раньше уже была воронка с этим
словом, поставьте её на паузу сами.

### Шаг 6. Воронка в Instagram

```bash
cp skills/chatplace-funnels/examples/codeword.example.json funnel.json   # слово, тексты, ссылка на бота, 15 публичных ответов
python3 skills/chatplace-funnels/scripts/codeword.py check funnel.json
python3 skills/chatplace-funnels/scripts/codeword.py create funnel.json --bot-id <ID Instagram-бота> --comment-rule --dry-run
python3 skills/chatplace-funnels/scripts/codeword.py create funnel.json --bot-id <ID Instagram-бота> --comment-rule
```

Воронка остаётся **на паузе**. ChatPlace создаёт её включённой, поэтому скрипт заводит её на случайном слове,
ставит паузу и только потом вписывает настоящее. В `button_link` стоит реф-ссылка бота из шага 5.
`--comment-rule` делает 15 публичных ответов отдельным правилом, тоже на паузе: для теста включите и его
(`chatplace.py comment-status <ID правила> active`).

### Шаг 7. Тест слова до публикации

Подробная процедура – в `skills/instagram-codewords/SKILL.md`. Коротко: включить воронку, написать слово со второго аккаунта
комментарием и сообщением, проверить публичный ответ, оба директа и кнопку, пройти бота до выдачи, проверить все написания.
Перед правкой живой воронки делайте бэкап: `chatplace.py backup <id> backups/gayd.json`.

### Шаг 8. Публикация и аналитика

1. Поставьте слово в подпись поста или рилса текстом: «Напиши ГАЙД в комментариях».
2. Включите воронку и правило ответов: `chatplace.py status <id> active` и
   `chatplace.py comment-status <ID правила> active` (если не включали при тесте). Выключаются тоже оба.
3. Смотрите `chatplace.py health --bot-id <ID>` и `chatplace.py analytics <id> --from … --to …`; число вступивших по имени
   ссылки видно в Telegram (Управление каналом → Пригласительные ссылки).

## Адаптация под другие сервисы

Набор не привязан к ChatPlace. ChatPlace – эталонная реализация, а схема воронки (слово в комментарии → директ → бот →
проверка подписки → выдача) одинакова у любого сервиса автоворонок. Если вы используете не ChatPlace, а ManyChat, SaleBot,
SendPulse, Puzzlebot, Leadteh, BotHelp или чистый Telegram Bot API, адаптируйте набор, а не отказывайтесь от него.

Что делать:

1. Откройте [`docs/ADAPTING.md`](docs/ADAPTING.md): там таблица сервисов со ссылками на официальную документацию и
   соответствие шагов воронки понятиям другого сервиса.
2. Прочитайте официальную документацию вашего сервиса (ссылки в таблице) и сопоставьте каждый шаг воронки.
3. Перепишите клиент ChatPlace (`skills/chatplace-funnels/scripts/`) под API вашего сервиса. Настройку бота, пригласительные
   ссылки, баннеры и правила кодового слова менять не нужно.
4. Сохраните правила: ключи только в окружении, слово проверяется до публикации, инвайты с `member_limit` 99999.

Агентам в репозитории это же описано в `AGENTS.md` и `CLAUDE.md`: любой агент, открывший репозиторий, должен
понимать, что набор адаптируется под любой сервис.

## Безопасность

- Секреты только в переменных окружения и `.env` (он в `.gitignore`). Скрипты не печатают ключ и токен и маскируют их в ошибках.
- `invites.json` и папка `backups/` в `.gitignore`: в них реальные ссылки и содержимое воронок.
- Скрипты, которые создают воронки, оставляют их на паузе и не включают без вашей команды. `gate.py` открывает
  воронку людям только командой `activate` после теста. Вызовов в Instagram скрипты не делают.
- Рассылка уходит только командой `skills/telegram-broadcast/scripts/mailing.py send`: она требует пройденный тест
  на вас и `--confirm` с числом получателей. Клиенты набора отклоняют прямой `mailings_send`. Эта защита не действует,
  если подключить ChatPlace агенту напрямую как MCP или слать запросы в обход скриптов.
- Идентификаторы в примерах – заглушки (`your_bot`, `-100XXXXXXXXXX`, `cp_FAKE…`).

### Проверки

```bash
python3 -m unittest discover -s tests     # офлайн, сеть не нужна (HTTP подменён)
scripts/check.sh                          # синтаксис, тесты, поиск секретов и личных путей
```

### Что не подтверждено

Описание API ChatPlace собрано из рабочих заметок авторов, а не из официальной документации. Не проверено: нынешние условия
тарифов и место выдачи API-ключа, точный ответ `automations_quick_setup` (id воронки, имя в списке), регистр у `commentContains`,
подключение Telegram-бота в кабинете, задержка напоминания, лимит кнопки в Instagram, работа `urllib` без запасного `curl`
в вашей сети, папка скиллов Codex, условия использования входа по подписке Codex. Такие места помечены в SKILL.md фразой
«проверьте в документации ChatPlace» (или Codex).

## Лицензия

MIT, см. [`LICENSE`](LICENSE).
