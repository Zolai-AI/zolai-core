"""
Telegram bot management tool family — admin-grade controls for deployed
Telegram bots.

Every tool here calls the corresponding ``/api/v1/telegram/*`` REST endpoint
that the new ``zolai.api.telegram_router`` surface exposes.  They are **admin
only** — an anonymous assistant must never be able to start/stop bots or read
bot tokens.

Tools:
  - ``telegram_list_bots``       — GET /api/v1/telegram/bots            (admin)
  - ``telegram_get_bot``         — GET /api/v1/telegram/bots/{id}       (admin)
  - ``telegram_create_bot``      — POST /api/v1/telegram/bots           (admin)
  - ``telegram_update_bot``      — PATCH /api/v1/telegram/bots/{id}     (admin)
  - ``telegram_delete_bot``      — DELETE /api/v1/telegram/bots/{id}    (admin)
  - ``telegram_start_bot``       — POST /api/v1/telegram/bots/{id}/start (admin)
  - ``telegram_stop_bot``        — POST /api/v1/telegram/bots/{id}/stop  (admin)
  - ``telegram_restart_bot``     — POST /api/v1/telegram/bots/{id}/restart (admin)
  - ``telegram_bot_stats``       — GET /api/v1/telegram/bots/{id}/stats  (admin)
  - ``telegram_send_message``    — POST via ZolaiTelegramBot.send_message (superadmin)

The handler for each REST-backed tool is an ``httpx`` call to the local API
server; ``telegram_send_message`` reaches into the live ``BotManagerService``
to push a message through a running bot.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from typing import Any

import httpx

from .family import assert_handlers_cover_specs
from .types import ToolError, ToolErrorCode, ToolSpec

logger = logging.getLogger(__name__)

_OBJ = "object"


def _obj(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": _OBJ, "properties": properties, "required": required or []}


# ── Tool specifications ──────────────────────────────────────────────────

_TELEGRAM_LIST_BOTS = ToolSpec(
    name="telegram_list_bots",
    description="List every configured Telegram bot with status, user and message counts.",
    parameters=_obj(
        {},
    ),
    writes=False,
    destructive=False,
)

_TELEGRAM_GET_BOT = ToolSpec(
    name="telegram_get_bot",
    description="Get full details for one Telegram bot by ID.",
    parameters=_obj(
        {
            "bot_id": {
                "type": "integer",
                "minimum": 1,
                "description": "Bot database ID.",
            },
        },
        required=["bot_id"],
    ),
    writes=False,
    destructive=False,
)

_TELEGRAM_CREATE_BOT = ToolSpec(
    name="telegram_create_bot",
    description="Register a new Telegram bot using the server-configured BotFather token.",
    parameters=_obj(
        {
            "name": {
                "type": "string",
                "minLength": 1,
                "maxLength": 200,
                "description": "Human-readable bot name.",
            },
            "webhook_url": {
                "type": ["string", "null"],
                "description": "Optional webhook URL. Omit for long polling.",
            },
            "admin_ids": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "Telegram user IDs with admin rights on this bot.",
                "default": [],
            },
            "superadmin_ids": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "Telegram user IDs with superadmin rights.",
                "default": [],
            },
        },
        required=["name"],
    ),
    writes=True,
    destructive=True,
)

_TELEGRAM_START_BOT = ToolSpec(
    name="telegram_start_bot",
    description="Start a configured Telegram bot (long polling or webhook).",
    parameters=_obj(
        {
            "bot_id": {
                "type": "integer",
                "minimum": 1,
                "description": "Bot database ID.",
            },
        },
        required=["bot_id"],
    ),
    writes=True,
    destructive=True,
)

_TELEGRAM_STOP_BOT = ToolSpec(
    name="telegram_stop_bot",
    description="Stop a running Telegram bot.",
    parameters=_obj(
        {
            "bot_id": {
                "type": "integer",
                "minimum": 1,
                "description": "Bot database ID.",
            },
        },
        required=["bot_id"],
    ),
    writes=True,
    destructive=True,   # stopping a running service is destructive
)

_TELEGRAM_RESTART_BOT = ToolSpec(
    name="telegram_restart_bot",
    description="Restart a Telegram bot (stop then start).",
    parameters=_obj(
        {
            "bot_id": {
                "type": "integer",
                "minimum": 1,
                "description": "Bot database ID.",
            },
        },
        required=["bot_id"],
    ),
    writes=True,
    destructive=True,
)

_TELEGRAM_BOT_STATS = ToolSpec(
    name="telegram_bot_stats",
    description="Get live statistics for a running Telegram bot.",
    parameters=_obj(
        {
            "bot_id": {
                "type": "integer",
                "minimum": 1,
                "description": "Bot database ID.",
            },
        },
        required=["bot_id"],
    ),
    writes=False,
    destructive=False,
)

_TELEGRAM_SEND_MESSAGE = ToolSpec(
    name="telegram_send_message",
    description="Send a message through a running Telegram bot to a chat ID (superadmin only).",
    parameters=_obj(
        {
            "bot_id": {
                "type": "integer",
                "minimum": 1,
                "description": "Bot database ID.",
            },
            "chat_id": {
                "type": "integer",
                "description": "Target Telegram chat ID.",
            },
            "text": {
                "type": "string",
                "minLength": 1,
                "maxLength": 4000,
                "description": "Message text to send.",
            },
        },
        required=["bot_id", "chat_id", "text"],
    ),
    writes=True,
    destructive=True,
)

ALL_SPECS = [
    _TELEGRAM_LIST_BOTS,
    _TELEGRAM_GET_BOT,
    _TELEGRAM_CREATE_BOT,
    _TELEGRAM_START_BOT,
    _TELEGRAM_STOP_BOT,
    _TELEGRAM_RESTART_BOT,
    _TELEGRAM_BOT_STATS,
    _TELEGRAM_SEND_MESSAGE,
]

TOOL_NAMES = [s.name for s in ALL_SPECS]


# ── Handlers ──────────────────────────────────────────────────────────────

_API_BASE = "http://127.0.0.1:8000/api/v1/telegram"


async def _api_call(method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Make a JSON request to the local Zolai Core API."""
    url = f"{_API_BASE}{path}"
    async with httpx.AsyncClient(timeout=15.0) as client:
        if method == "GET":
            resp = await client.get(url)
        elif method == "POST":
            resp = await client.post(url, json=payload)
        elif method == "PATCH":
            resp = await client.patch(url, json=payload)
        elif method == "DELETE":
            resp = await client.delete(url)
        else:
            raise ToolError(ToolErrorCode.invalid_request, f"Unsupported method {method}")
    if resp.status_code >= 400:
        detail = resp.text[:200]
        raise ToolError(ToolErrorCode.invalid_request, f"API {method} {path} failed: {detail}")
    return resp.json() if resp.content else {}


async def handle_telegram_list_bots(args: dict[str, Any]) -> dict[str, Any]:
    data = await _api_call("GET", "/bots")
    return {"bots": data}


async def handle_telegram_get_bot(args: dict[str, Any]) -> dict[str, Any]:
    bot_id = args["bot_id"]
    data = await _api_call("GET", f"/bots/{bot_id}")
    return {"bot": data}


async def handle_telegram_create_bot(args: dict[str, Any]) -> dict[str, Any]:
    token = os.environ.get("ZOLAI_TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise ToolError(
            ToolErrorCode.invalid_request,
            "Telegram bot creation is not configured on this server",
        )
    data = await _api_call("POST", "/bots", {**args, "token": token})
    return {"bot": data}


async def handle_telegram_start_bot(args: dict[str, Any]) -> dict[str, Any]:
    bot_id = args["bot_id"]
    data = await _api_call("POST", f"/bots/{bot_id}/start")
    return data


async def handle_telegram_stop_bot(args: dict[str, Any]) -> dict[str, Any]:
    bot_id = args["bot_id"]
    data = await _api_call("POST", f"/bots/{bot_id}/stop")
    return data


async def handle_telegram_restart_bot(args: dict[str, Any]) -> dict[str, Any]:
    bot_id = args["bot_id"]
    data = await _api_call("POST", f"/bots/{bot_id}/restart")
    return data


async def handle_telegram_bot_stats(args: dict[str, Any]) -> dict[str, Any]:
    bot_id = args["bot_id"]
    data = await _api_call("GET", f"/bots/{bot_id}/stats")
    return {"stats": data}


async def handle_telegram_send_message(args: dict[str, Any]) -> dict[str, Any]:
    """Send a message via a running bot's BotManagerService."""
    from ..bot_manager.manager import get_service

    bot_id = args["bot_id"]
    chat_id = args["chat_id"]
    text = args["text"]

    mgr = get_service()
    bot = mgr.get_bot(bot_id)
    if not bot:
        raise ToolError(ToolErrorCode.not_found, f"Bot id={bot_id} is not running")

    try:
        await bot.send_message(chat_id, text)
    except Exception as exc:
        logger.exception("Failed to send message via bot %d", bot_id)
        raise ToolError(ToolErrorCode.invalid_request, f"Failed to send message: {exc}")

    return {"ok": True, "message": f"Message sent to chat {chat_id}"}


HANDLERS: dict[str, Callable] = {
    "telegram_list_bots": handle_telegram_list_bots,
    "telegram_get_bot": handle_telegram_get_bot,
    "telegram_create_bot": handle_telegram_create_bot,
    "telegram_start_bot": handle_telegram_start_bot,
    "telegram_stop_bot": handle_telegram_stop_bot,
    "telegram_restart_bot": handle_telegram_restart_bot,
    "telegram_bot_stats": handle_telegram_bot_stats,
    "telegram_send_message": handle_telegram_send_message,
}


# Verify every spec has a handler at import time
assert_handlers_cover_specs(ALL_SPECS, HANDLERS)
