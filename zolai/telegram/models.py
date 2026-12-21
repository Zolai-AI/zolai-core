"""
Telegram Bot Data Models
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class BotRole(str, Enum):
    """User roles in the bot"""
    USER = "user"
    MODERATOR = "moderator"
    ADMIN = "admin"
    SUPERADMIN = "superadmin"


class BotStatus(str, Enum):
    """Bot operational status"""
    STARTING = "starting"
    RUNNING = "running"
    PAUSED = "paused"
    STOPPING = "stopping"
    STOPPED = "stopped"
    ERROR = "error"


@dataclass
class BotConfig:
    """Telegram bot configuration"""
    token: str
    webhook_url: Optional[str] = None
    admin_ids: list[int] = field(default_factory=list)
    superadmin_ids: list[int] = field(default_factory=list)
    allowed_groups: list[int] = field(default_factory=list)
    rate_limit_per_minute: int = 30
    enable_webhook: bool = False
    webhook_port: int = 8443
    webhook_path: str = "/webhook/telegram"


class BotUser(BaseModel):
    """Telegram user model"""
    id: int
    username: Optional[str] = None
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    language_code: Optional[str] = None
    role: BotRole = BotRole.USER
    is_blocked: bool = False
    created_at: datetime = Field(default_factory=datetime.utcnow)
    last_active: datetime = Field(default_factory=datetime.utcnow)
    metadata: dict = Field(default_factory=dict)


class BotSession(BaseModel):
    """Active bot session"""
    user_id: int
    chat_id: int
    state: str = "idle"
    context: dict = Field(default_factory=dict)
    started_at: datetime = Field(default_factory=datetime.utcnow)
    last_message_at: datetime = Field(default_factory=datetime.utcnow)
    message_count: int = 0


class BotStats(BaseModel):
    """Bot statistics"""
    total_users: int = 0
    active_users_24h: int = 0
    total_messages: int = 0
    messages_24h: int = 0
    errors_24h: int = 0
    uptime_seconds: float = 0
    status: BotStatus = BotStatus.STOPPED
