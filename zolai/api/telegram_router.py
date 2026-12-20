"""
Telegram Bot Management API (P2)

REST endpoints for configuring, starting, stopping, and monitoring Telegram
bots. Data is persisted in ``zolai.data.models`` (telegram_bots, etc.) and the
running bots are managed by ``zolai.bot_manager.manager.BotManagerService``.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..bot_manager.manager import BotManagerService, get_service
from ..data.database import get_manager
from ..data.models import (
    BotRecord,
    BotUserRecord,
)
from . import auth
from .errors import api_error, internal_http_error

READ_DEP = Depends(auth.require_scope("telegram:read", strict=True))
WRITE_DEP = Depends(auth.require_scope("telegram:write", strict=True))

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/telegram", tags=["telegram"])

# ---------------------------------------------------------------------------
# Pydantic schemas
# ---------------------------------------------------------------------------


class BotBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    token: str = Field(..., min_length=1, description="BotFather API token")
    webhook_url: Optional[str] = None
    webhook_port: int = Field(default=8443, ge=1, le=65535)
    webhook_path: str = Field(default="/webhook/telegram", max_length=200)
    enable_webhook: bool = False
    rate_limit_per_minute: int = Field(default=30, ge=1, le=1000)
    admin_ids: list[int] = Field(default_factory=list)
    superadmin_ids: list[int] = Field(default_factory=list)
    allowed_groups: list[int] = Field(default_factory=list)


class BotCreate(BotBase):
    pass


class BotUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    token: Optional[str] = Field(default=None, min_length=1)
    webhook_url: Optional[str] = None
    webhook_port: Optional[int] = Field(default=None, ge=1, le=65535)
    webhook_path: Optional[str] = Field(default=None, max_length=200)
    enable_webhook: Optional[bool] = None
    rate_limit_per_minute: Optional[int] = Field(default=None, ge=1, le=1000)
    admin_ids: Optional[list[int]] = None
    superadmin_ids: Optional[list[int]] = None
    allowed_groups: Optional[list[int]] = None


class BotResponse(BaseModel):
    id: int
    name: str
    webhook_url: Optional[str] = None
    webhook_port: int
    webhook_path: str
    enable_webhook: bool
    rate_limit_per_minute: int
    status: str
    admin_ids: list[int]
    superadmin_ids: list[int]
    allowed_groups: list[int]
    stats_total_users: int
    stats_active_24h: int
    stats_total_messages: int
    stats_messages_24h: int
    stats_errors_24h: int
    uptime_seconds: float
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class BotListItem(BaseModel):
    id: int
    name: str
    status: str
    stats_total_users: int
    stats_total_messages: int
    uptime_seconds: float
    updated_at: datetime

    model_config = {"from_attributes": True}


class BotActionResponse(BaseModel):
    ok: bool
    message: str
    status: str


class BotStatsResponse(BaseModel):
    status: str
    uptime_seconds: float
    total_users: int
    active_users_24h: int
    total_messages: int
    messages_24h: int
    errors_24h: int


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _to_response(bot: BotRecord) -> BotResponse:
    return BotResponse(
        id=bot.id,
        name=bot.name,
        webhook_url=bot.webhook_url,
        webhook_port=bot.webhook_port,
        webhook_path=bot.webhook_path,
        enable_webhook=bool(bot.enable_webhook),
        rate_limit_per_minute=bot.rate_limit_per_minute,
        status=bot.status,
        admin_ids=json.loads(bot.admin_ids or "[]"),
        superadmin_ids=json.loads(bot.superadmin_ids or "[]"),
        allowed_groups=json.loads(bot.allowed_groups or "[]"),
        stats_total_users=bot.stats_total_users,
        stats_active_24h=bot.stats_active_24h,
        stats_total_messages=bot.stats_total_messages,
        stats_messages_24h=bot.stats_messages_24h,
        stats_errors_24h=bot.stats_errors_24h,
        uptime_seconds=bot.uptime_seconds,
        created_at=bot.created_at,
        updated_at=bot.updated_at,
    )


def _get_manager_service() -> BotManagerService:
    """Get the singleton bot manager service."""
    return get_service()


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@router.get("/bots", response_model=list[BotListItem])
def list_bots(
    current_user: dict = READ_DEP,
    db: Session = Depends(get_manager().get_session),
) -> list[BotListItem]:
    """List all configured Telegram bots."""
    bots = db.execute(select(BotRecord)).scalars().all()
    return [
        BotListItem(
            id=b.id,
            name=b.name,
            status=b.status,
            stats_total_users=b.stats_total_users,
            stats_total_messages=b.stats_total_messages,
            uptime_seconds=b.uptime_seconds,
            updated_at=b.updated_at,
        )
        for b in bots
    ]


@router.post("/bots", response_model=BotResponse, status_code=201)
def create_bot(
    payload: BotCreate,
    current_user: dict = WRITE_DEP,
    db: Session = Depends(get_manager().get_session),
) -> BotResponse:
    """Create a new Telegram bot configuration."""
    existing = db.execute(
        select(BotRecord).where(BotRecord.name == payload.name)
    ).scalar_one_or_none()
    if existing:
        raise HTTPException(
            status_code=409,
            detail=api_error("BOT_EXISTS", f"Bot '{payload.name}' already exists"),
        )

    bot = BotRecord(
        name=payload.name,
        token=payload.token,
        webhook_url=payload.webhook_url,
        webhook_port=payload.webhook_port,
        webhook_path=payload.webhook_path,
        enable_webhook=int(bool(payload.enable_webhook)),
        rate_limit_per_minute=payload.rate_limit_per_minute,
        admin_ids=json.dumps(payload.admin_ids),
        superadmin_ids=json.dumps(payload.superadmin_ids),
        allowed_groups=json.dumps(payload.allowed_groups),
        status="stopped",
    )
    db.add(bot)
    db.commit()
    db.refresh(bot)
    logger.info("Created Telegram bot %s (id=%d)", payload.name, bot.id)
    return _to_response(bot)


@router.get("/bots/{bot_id}", response_model=BotResponse)
def get_bot(
    bot_id: int = Path(..., ge=1),
    current_user: dict = READ_DEP,
    db: Session = Depends(get_manager().get_session),
) -> BotResponse:
    """Get a single bot by ID."""
    bot = db.get(BotRecord, bot_id)
    if not bot:
        raise HTTPException(
            status_code=404,
            detail=api_error("BOT_NOT_FOUND", f"Bot id={bot_id} not found"),
        )
    return _to_response(bot)


@router.patch("/bots/{bot_id}", response_model=BotResponse)
def update_bot(
    bot_id: int = Path(..., ge=1),
    payload: BotUpdate = ...,
    current_user: dict = WRITE_DEP,
    db: Session = Depends(get_manager().get_session),
) -> BotResponse:
    """Update a bot configuration."""
    bot = db.get(BotRecord, bot_id)
    if not bot:
        raise HTTPException(
            status_code=404,
            detail=api_error("BOT_NOT_FOUND", f"Bot id={bot_id} not found"),
        )

    data = payload.model_dump(exclude_unset=True)
    for field, value in data.items():
        if field in ("admin_ids", "superadmin_ids", "allowed_groups") and value is not None:
            setattr(bot, field, json.dumps(value))
        elif value is not None:
            setattr(bot, field, value)

    db.add(bot)
    db.commit()
    db.refresh(bot)
    logger.info("Updated Telegram bot id=%d", bot_id)
    return _to_response(bot)


@router.delete("/bots/{bot_id}", response_model=dict)
def delete_bot(
    bot_id: int = Path(..., ge=1),
    current_user: dict = WRITE_DEP,
    db: Session = Depends(get_manager().get_session),
) -> dict:
    """Delete a bot configuration (and stop it if running)."""
    bot = db.get(BotRecord, bot_id)
    if not bot:
        raise HTTPException(
            status_code=404,
            detail=api_error("BOT_NOT_FOUND", f"Bot id={bot_id} not found"),
        )

    mgr = _get_manager_service()
    if bot.status == "running":
        mgr.stop_bot(bot_id)

    db.execute(delete(BotRecord).where(BotRecord.id == bot_id))
    db.commit()
    logger.info("Deleted Telegram bot id=%d", bot_id)
    return {"ok": True, "message": f"Bot {bot_id} deleted"}


@router.post("/bots/{bot_id}/start", response_model=BotActionResponse)
def start_bot(
    bot_id: int = Path(..., ge=1),
    current_user: dict = WRITE_DEP,
    db: Session = Depends(get_manager().get_session),
) -> BotActionResponse:
    """Start a Telegram bot."""
    bot = db.get(BotRecord, bot_id)
    if not bot:
        raise HTTPException(
            status_code=404,
            detail=api_error("BOT_NOT_FOUND", f"Bot id={bot_id} not found"),
        )

    mgr = _get_manager_service()
    try:
        mgr.start_bot(bot_id)
        return BotActionResponse(ok=True, message="Bot started", status="running")
    except Exception as exc:
        logger.exception("Failed to start bot %d", bot_id)
        raise internal_http_error(
            exc,
            logger=logger,
            status_code=500,
            operation="telegram.start_bot",
            code="BOT_START_FAILED",
            message="Failed to start bot.",
        )


@router.post("/bots/{bot_id}/stop", response_model=BotActionResponse)
def stop_bot(
    bot_id: int = Path(..., ge=1),
    current_user: dict = WRITE_DEP,
    db: Session = Depends(get_manager().get_session),
) -> BotActionResponse:
    """Stop a running Telegram bot."""
    bot = db.get(BotRecord, bot_id)
    if not bot:
        raise HTTPException(
            status_code=404,
            detail=api_error("BOT_NOT_FOUND", f"Bot id={bot_id} not found"),
        )

    mgr = _get_manager_service()
    try:
        mgr.stop_bot(bot_id)
        return BotActionResponse(ok=True, message="Bot stopped", status="stopped")
    except Exception as exc:
        logger.exception("Failed to stop bot %d", bot_id)
        raise internal_http_error(
            exc,
            logger=logger,
            status_code=500,
            operation="telegram.stop_bot",
            code="BOT_STOP_FAILED",
            message="Failed to stop bot.",
        )


@router.post("/bots/{bot_id}/restart", response_model=BotActionResponse)
def restart_bot(
    bot_id: int = Path(..., ge=1),
    current_user: dict = WRITE_DEP,
    db: Session = Depends(get_manager().get_session),
) -> BotActionResponse:
    """Restart a Telegram bot."""
    bot = db.get(BotRecord, bot_id)
    if not bot:
        raise HTTPException(
            status_code=404,
            detail=api_error("BOT_NOT_FOUND", f"Bot id={bot_id} not found"),
        )

    mgr = _get_manager_service()
    try:
        mgr.restart_bot(bot_id)
        return BotActionResponse(ok=True, message="Bot restarted", status="running")
    except Exception as exc:
        logger.exception("Failed to restart bot %d", bot_id)
        raise internal_http_error(
            exc,
            logger=logger,
            status_code=500,
            operation="telegram.restart_bot",
            code="BOT_RESTART_FAILED",
            message="Failed to restart bot.",
        )


@router.get("/bots/{bot_id}/stats", response_model=BotStatsResponse)
def get_bot_stats(
    bot_id: int = Path(..., ge=1),
    current_user: dict = WRITE_DEP,
    db: Session = Depends(get_manager().get_session),
) -> BotStatsResponse:
    """Get live statistics for a bot."""
    bot = db.get(BotRecord, bot_id)
    if not bot:
        raise HTTPException(
            status_code=404,
            detail=api_error("BOT_NOT_FOUND", f"Bot id={bot_id} not found"),
        )

    mgr = _get_manager_service()
    live_stats = mgr.get_stats(bot_id) or {}

    return BotStatsResponse(
        status=live_stats.get("status", bot.status),
        uptime_seconds=live_stats.get("uptime_seconds", bot.uptime_seconds),
        total_users=live_stats.get("total_users", bot.stats_total_users),
        active_users_24h=live_stats.get("active_users_24h", bot.stats_active_24h),
        total_messages=live_stats.get("total_messages", bot.stats_total_messages),
        messages_24h=live_stats.get("messages_24h", bot.stats_messages_24h),
        errors_24h=live_stats.get("errors_24h", bot.stats_errors_24h),
    )


@router.get("/bots/{bot_id}/users", response_model=list[dict])
def list_bot_users(
    bot_id: int = Path(..., ge=1),
    current_user: dict = WRITE_DEP,
    db: Session = Depends(get_manager().get_session),
) -> list[dict]:
    """List users who have interacted with a bot."""
    bot = db.get(BotRecord, bot_id)
    if not bot:
        raise HTTPException(
            status_code=404,
            detail=api_error("BOT_NOT_FOUND", f"Bot id={bot_id} not found"),
        )

    rows = db.execute(
        select(BotUserRecord).where(BotUserRecord.bot_id == str(bot_id)).order_by(
            BotUserRecord.message_count.desc()
        )
    ).scalars().all()
    return [
        {
            "telegram_id": u.telegram_id,
            "username": u.username,
            "first_name": u.first_name,
            "last_name": u.last_name,
            "language_code": u.language_code,
            "role": u.role,
            "is_blocked": bool(u.is_blocked),
            "message_count": u.message_count,
        }
        for u in rows
    ]


@router.get("/health")
def telegram_health() -> dict:
    """Health check for the Telegram subsystem (no auth required)."""
    mgr = _get_manager_service()
    return {
        "ok": True,
        "service": "telegram",
        "bots_running": mgr.running_count(),
        "bots_total": mgr.total_count(),
    }
