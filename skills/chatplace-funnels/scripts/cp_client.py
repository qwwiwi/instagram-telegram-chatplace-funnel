#!/usr/bin/env python3
"""Minimal ChatPlace MCP client (JSON-RPC 2.0 over HTTPS), stdlib only.

The key is read ONLY from the environment (``CHATPLACE_API_KEY``). It is never
printed, never written to disk and is masked in error messages.

Transport notes (from the source material, проверьте в документации ChatPlace):
    * Header must be ``Authorization: Bearer <key>``; ``x-api-key`` gets a Cloudflare 403.
    * Plain urllib was reported to get a Cloudflare 403 even with a valid key, while
      curl worked. This client first tries urllib with an explicit User-Agent and, if
      the answer is HTTP 403 (or the connection fails), retries once through ``curl``.
    * Tool results come back as ``result.content[0].text`` holding a JSON string.

Usage:
    from cp_client import Client
    client = Client.from_env()
    bots = client.call("bots_list", {})
"""
from __future__ import annotations

import http.client
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

LOG = logging.getLogger("chatplace")

MCP_URL = "https://mcp.chatplace.io/mcp"
USER_AGENT = "instagram-telegram-chatplace-funnel/1.0"
KEY_ENV = "CHATPLACE_API_KEY"

# transport(url, headers, body, timeout) -> raw response text
Transport = Callable[[str, dict[str, str], bytes, int], str]


class ChatPlaceError(RuntimeError):
    """Raised when ChatPlace answers with an error or an unreadable payload."""


def mask(text: str, key: str) -> str:
    """Remove the API key from a string before it is logged or raised.

    Args:
        text: Any text that may contain the key.
        key: The secret to hide.

    Returns:
        Text with every occurrence of the key replaced by ``***``.
    """
    return text.replace(key, "***") if key else text


def _curl_transport(url: str, headers: dict[str, str], body: bytes, timeout: int) -> str:
    """POST through curl (fallback for Cloudflare blocks of urllib)."""
    curl = shutil.which("curl")
    if curl is None:
        raise ChatPlaceError("curl не найден, а urllib получил 403 от Cloudflare")
    # Headers (the key is in them) go through stdin, the body through a private temp file: argv is public.
    head = "".join(f"{name}: {value}\n" for name, value in headers.items()).encode("utf-8")
    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as fh:
        fh.write(body)
        body_path = Path(fh.name)
    cmd = [curl, "-sS", "--max-time", str(timeout), url, "-X", "POST", "-H", "@-", "--data-binary", f"@{body_path}"]
    try:
        proc = subprocess.run(cmd, input=head, capture_output=True, timeout=timeout + 20, check=False)
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise ChatPlaceError(f"связь с ChatPlace через curl оборвалась: {type(exc).__name__}") from None
    finally:
        # Raising here would replace the answer of a call that may already have changed something.
        try:
            body_path.unlink(missing_ok=True)
        except OSError as exc:
            LOG.warning("temporary request file was not removed: %s", type(exc).__name__)
    if proc.returncode != 0:
        raise ChatPlaceError(f"curl завершился с кодом {proc.returncode}")
    return proc.stdout.decode("utf-8", errors="replace")


def default_transport(url: str, headers: dict[str, str], body: bytes, timeout: int) -> str:
    """POST with urllib; on HTTP 403 or a connection failure retry once with curl."""
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed https URL
            return response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        if exc.code != 403:
            raise ChatPlaceError(f"HTTP {exc.code} от ChatPlace") from exc
        LOG.warning("urllib got 403, retrying through curl")
        return _curl_transport(url, headers, body, timeout)
    except urllib.error.URLError as exc:
        LOG.warning("urllib failed (%s), retrying through curl", exc.reason)
        return _curl_transport(url, headers, body, timeout)
    except (OSError, http.client.HTTPException) as exc:  # a read timeout or a dropped connection: no curl retry, the call may have worked
        raise ChatPlaceError(f"связь с ChatPlace оборвалась: {type(exc).__name__}") from exc


def parse_response(raw: str) -> Any:
    """Parse an MCP HTTP answer (plain JSON or an SSE ``data:`` line).

    Args:
        raw: Raw response text.

    Returns:
        The decoded tool result (JSON if the text payload is JSON, else the text),
        or the whole JSON-RPC object when there is no text content.

    Raises:
        ChatPlaceError: If the body is not JSON, JSON-RPC carries an ``error`` or the tool result ``isError``.
    """
    text = raw.strip()
    for line in text.splitlines():
        if line.startswith("data: "):
            text = line[6:]
            break
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ChatPlaceError(f"ответ не JSON: {raw[:200]!r}") from exc
    if not isinstance(data, dict):
        raise ChatPlaceError("неожиданная форма ответа (не объект)")
    if data.get("error"):
        raise ChatPlaceError(f"JSON-RPC error: {json.dumps(data['error'], ensure_ascii=False)[:300]}")
    result = data.get("result")
    content = result.get("content") if isinstance(result, dict) else None
    if isinstance(result, dict) and result.get("isError"):
        raise ChatPlaceError(f"ошибка инструмента: {json.dumps(content, ensure_ascii=False)[:300]}")
    if isinstance(content, list) and content and isinstance(content[0], dict) and content[0].get("type") == "text":
        payload = content[0].get("text", "")
        try:
            return json.loads(payload)
        except (json.JSONDecodeError, TypeError):
            return payload
    return data


class Client:
    """ChatPlace MCP client bound to one API key."""

    def __init__(self, key: str, transport: Transport | None = None, pause: float = 0.8,
                 url: str = MCP_URL) -> None:
        """Create a client.

        Args:
            key: ChatPlace API key (kept in memory only).
            transport: Function doing the HTTP POST; tests pass a fake.
            pause: Seconds to sleep after every call (ChatPlace may answer 500 on bursts).
            url: MCP endpoint.
        """
        if not key:
            raise ChatPlaceError(f"пустой ключ: задайте переменную окружения {KEY_ENV}")
        self._key = key
        self._transport = transport or default_transport
        self._pause = pause
        self._url = url

    @classmethod
    def from_env(cls, transport: Transport | None = None, pause: float = 0.8,
                 env_name: str = KEY_ENV) -> "Client":
        """Build a client from an environment variable (default ``CHATPLACE_API_KEY``).

        Raises:
            ChatPlaceError: If the variable is missing or empty.
        """
        key = os.environ.get(env_name, "").strip()
        if not key:
            raise ChatPlaceError(f"не задана переменная окружения {env_name} (см. .env.example)")
        return cls(key, transport=transport, pause=pause)

    def call(self, tool: str, args: dict[str, Any] | None = None, timeout: int = 120) -> Any:
        """Call one MCP tool.

        Args:
            tool: Tool name, e.g. ``automations_get_detail``.
            args: Tool arguments.
            timeout: Seconds.

        Returns:
            Decoded result (see ``parse_response``).

        Raises:
            ChatPlaceError: On transport, protocol or tool-level errors, and for ``mailings_send``.
        """
        if tool == "mailings_send":
            raise ChatPlaceError("mailings_send здесь запрещён: отправка только через скилл telegram-broadcast, "
                                 "scripts/mailing.py (тест и --confirm)")
        body = json.dumps({
            "jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": "tools/call",
            "params": {"name": tool, "arguments": args or {}},
        }, ensure_ascii=False).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self._key}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": USER_AGENT,
        }
        LOG.debug("call %s", tool)
        try:
            raw = self._transport(self._url, headers, body, timeout)
            result = parse_response(raw)
        except ChatPlaceError as exc:
            raise ChatPlaceError(mask(str(exc), self._key)) from None
        finally:
            if self._pause:
                time.sleep(self._pause)
        if isinstance(result, dict) and result.get("type") == "error":
            raise ChatPlaceError(f"{tool}: {json.dumps(result, ensure_ascii=False)[:300]}")
        return result

    def call_retry(self, tool: str, args: dict[str, Any] | None = None, tries: int = 4,
                   backoff: float = 2.0) -> Any:
        """Call a tool and retry on errors (ChatPlace sometimes answers 500 without text).

        Args:
            tool: Tool name.
            args: Tool arguments.
            tries: Maximum attempts.
            backoff: Seconds multiplied by the attempt number between attempts.

        Raises:
            ChatPlaceError: When every attempt failed.
        """
        last: ChatPlaceError | None = None
        for attempt in range(1, tries + 1):
            try:
                return self.call(tool, args)
            except ChatPlaceError as exc:
                last = exc
                LOG.warning("%s attempt %d/%d failed: %s", tool, attempt, tries, exc)
                if attempt < tries and backoff:
                    time.sleep(backoff * attempt)
        raise ChatPlaceError(f"{tool}: {tries} попыток подряд неудачно: {last}")


_P_WRAPPER = re.compile(r"^\s*<p>(.*)</p>\s*$", re.S)


def strip_p_wrapper(text: str) -> str:
    """Remove the ``<p>…</p>`` wrapper that ``automations_quick_setup`` adds to texts.

    Inner paragraph breaks become blank lines. Text without a wrapper is returned unchanged.
    """
    match = _P_WRAPPER.match(text)
    if not match:
        return text
    inner = match.group(1)
    return re.sub(r"</p>\s*<p>", "\n\n", inner).strip()


def iter_messages(detail: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten ``steps[].messages[]`` of an ``automations_get_detail`` answer."""
    out: list[dict[str, Any]] = []
    for step in detail.get("steps") or []:
        out.extend(m for m in step.get("messages") or [] if isinstance(m, dict))
    return out


def clean_p_wrappers(client: Client, automation_id: str) -> int:
    """Rewrite every text message of an automation without the ``<p>`` wrapper.

    Args:
        client: ChatPlace client.
        automation_id: Automation to clean.

    Returns:
        Number of messages updated.
    """
    detail = client.call_retry("automations_get_detail", {"automationId": automation_id})
    if not isinstance(detail, dict):
        raise ChatPlaceError("automations_get_detail вернул не объект")
    changed = 0
    for message in iter_messages(detail):
        text = message.get("text")
        if not isinstance(text, str):
            continue
        clean = strip_p_wrapper(text)
        if clean != text:
            client.call_retry("automations_messages_update", {"messageId": message["id"], "text": clean})
            changed += 1
    return changed


def automation_names(client: Client, bot_id: str) -> dict[str, str]:
    """Automation id -> name for one bot.

    Raises:
        ChatPlaceError: If the answer is not a list: an empty guess would make every funnel look new.
    """
    listing = client.call_retry("automations_list", {"botId": bot_id})
    items = listing.get("items") if isinstance(listing, dict) else listing
    if not isinstance(items, list):
        raise ChatPlaceError(f"automations_list: неожиданный ответ: {str(listing)[:200]}")
    return {str(a["id"]): str(a.get("name", "")) for a in items if isinstance(a, dict) and a.get("id")}


def new_automation_id(client: Client, bot_id: str, setup: Any, before: dict[str, str], word: str) -> str:
    """Return the id of the funnel quick_setup has just made, never of one that existed before.

    Args:
        client: ChatPlace client.
        bot_id: Bot the funnel was created in.
        setup: Answer of ``automations_quick_setup``.
        before: ``automation_names`` taken before quick_setup.
        word: The word quick_setup got; ChatPlace puts it, upper-cased, between «…» in the name.

    Raises:
        ChatPlaceError: If the new funnel cannot be told apart. Nothing is changed in that case.
    """
    answered = setup.get("automationId") or setup.get("id") if isinstance(setup, dict) else None
    if answered:
        candidates = [str(answered)] if str(answered) not in before else []
    else:
        new = {i: n for i, n in automation_names(client, bot_id).items() if i not in before}
        candidates = list(new)
        # Even a single new funnel must carry our word: it may be somebody else's, made at the same moment.
        candidates = [i for i in candidates
                      if word.casefold() in (quoted.casefold() for quoted in re.findall(r"«([^«»]*)»", new[i]))]
    if len(candidates) != 1:
        raise ChatPlaceError(
            f"не могу однозначно определить новую воронку (подходит: {len(candidates)}). Ничего не менял. "
            f"quick_setup создаёт воронку включённой: найдите в кабинете воронку со словом «{word}» "
            f"и поставьте на паузу или удалите")
    return candidates[0]


def cli(*args: str, key_env: str = KEY_ENV) -> str:
    """A ready to paste ``chatplace.py`` command, safe for paths with spaces."""
    key = [] if key_env == KEY_ENV else ["--key-env", key_env]
    return shlex.join(["python3", str(Path(__file__).resolve().parent / "chatplace.py"), *key, *args])


class StatusNotConfirmed(ChatPlaceError):
    """ChatPlace did not show the wanted status; ``status`` is what it showed: paused, active or empty."""

    def __init__(self, message: str, status: str) -> None:
        super().__init__(message)
        self.status = status


def read_status(item: Any) -> tuple[str, dict[str, str]]:
    """What a ChatPlace object says about its status.

    Returns:
        ``paused``, ``active`` or an empty string when unknown (no field, or the two disagree), and the fields.
    """
    fields = ({key: str(item[key]) for key in ("status", "statusName") if item.get(key)}
              if isinstance(item, dict) else {})
    # comments_list gives a numeric code next to the word: {"status": 2, "statusName": "Paused"}
    seen = {value.casefold() for value in fields.values() if not value.isdigit()}
    shown = seen.pop() if len(seen) == 1 else ""
    return (shown if shown in ("paused", "active") else ""), fields


def set_status_confirmed(client: Client, automation_id: str, status: str, key_env: str = KEY_ENV) -> None:
    """Change the status of an automation (``paused`` or ``active``) and read it back.

    Only the read counts: a refusal may come as plain text or ``{"success": false}`` without ``isError``,
    and the answer of a call that worked may be lost.

    Raises:
        StatusNotConfirmed: If ChatPlace shows another status, none, or two fields that disagree.
    """
    failure = ""
    try:
        client.call_retry("automations_change_status", {"automationId": automation_id, "status": status})
    except ChatPlaceError as exc:
        failure = f"{exc}. "
    detail: Any = None
    try:
        detail = client.call_retry("automations_get_detail", {"automationId": automation_id})
    except ChatPlaceError as exc:
        LOG.warning("status of %s was not read: %s", automation_id, exc)
    shown, fields = read_status(detail)
    if shown != status:
        raise StatusNotConfirmed(
            f"{failure}статус {status} воронки {automation_id} не подтверждён, ChatPlace показал: "
            f"{fields or 'статуса нет'}. Выключить: {cli('status', automation_id, 'paused', key_env=key_env)} "
            f"(посмотреть: {cli('detail', automation_id, key_env=key_env)})", shown)
