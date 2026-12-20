"""
Alert Manager for Zolai
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    import httpx

logger = logging.getLogger(__name__)


class AlertSeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class AlertStatus(str, Enum):
    FIRING = "firing"
    ACKNOWLEDGED = "acknowledged"
    RESOLVED = "resolved"


@dataclass
class AlertRule:
    """Alert rule definition"""
    name: str
    condition: str  # PromQL-like condition
    severity: AlertSeverity
    message: str
    labels: dict = field(default_factory=dict)
    annotations: dict = field(default_factory=dict)
    for_duration: str = "1m"  # How long condition must be true


@dataclass
class Alert:
    """Alert instance"""
    rule_name: str
    severity: AlertSeverity
    message: str
    status: AlertStatus = AlertStatus.FIRING
    started_at: datetime = field(default_factory=datetime.utcnow)
    acknowledged_at: Optional[datetime] = None
    resolved_at: Optional[datetime] = None
    labels: dict = field(default_factory=dict)
    annotations: dict = field(default_factory=dict)
    fingerprint: str = ""


class AlertManager:
    """Manages alerts and notifications"""

    def __init__(self, notification_webhook: Optional[str] = None):
        self.rules: list[AlertRule] = []
        self.active_alerts: dict[str, Alert] = {}
        self.notification_webhook = notification_webhook
        self._client: Optional[httpx.AsyncClient] = None

    async def initialize(self) -> None:
        import httpx
        self._client = httpx.AsyncClient(timeout=10.0)
        self._load_default_rules()

    def _load_default_rules(self) -> None:
        """Load default alert rules"""
        self.rules = [
            AlertRule(
                name="service_down",
                condition='zolai_service_health{service=~".+"} == 0',
                severity=AlertSeverity.CRITICAL,
                message="Service {{ service }} is down",
                for_duration="1m"
            ),
            AlertRule(
                name="high_latency",
                condition='zolai_service_latency_seconds > 5',
                severity=AlertSeverity.WARNING,
                message="High latency for {{ service }} {{ endpoint }}",
                for_duration="5m"
            ),
            AlertRule(
                name="high_error_rate",
                condition='rate(zolai_errors_total[5m]) > 0.1',
                severity=AlertSeverity.WARNING,
                message="High error rate for {{ service }}",
                for_duration="5m"
            ),
        ]

    def add_rule(self, rule: AlertRule) -> None:
        self.rules.append(rule)

    async def evaluate(self, metrics: dict) -> list[Alert]:
        """Evaluate rules against metrics (simplified)"""
        new_alerts = []
        # In real implementation, evaluate PromQL conditions
        return new_alerts

    async def fire_alert(self, alert: Alert) -> None:
        """Fire an alert"""
        self.active_alerts[alert.fingerprint] = alert
        await self._send_notification(alert)
        logger.warning(f"ALERT FIRED: {alert.rule_name} - {alert.message}")

    async def resolve_alert(self, fingerprint: str) -> None:
        """Resolve an alert"""
        if fingerprint in self.active_alerts:
            alert = self.active_alerts[fingerprint]
            alert.status = AlertStatus.RESOLVED
            alert.resolved_at = datetime.utcnow()
            del self.active_alerts[fingerprint]
            await self._send_notification(alert, resolved=True)
            logger.info(f"ALERT RESOLVED: {alert.rule_name}")

    async def _send_notification(self, alert: Alert, resolved: bool = False) -> None:
        if not self.notification_webhook or not self._client:
            return
        try:
            await self._client.post(self.notification_webhook, json={
                "alert": alert.rule_name,
                "severity": alert.severity.value,
                "message": alert.message,
                "status": "resolved" if resolved else "firing",
                "timestamp": datetime.utcnow().isoformat()
            })
        except Exception as e:
            logger.error(f"Failed to send notification: {e}")

    def get_active_alerts(self) -> list[Alert]:
        return list(self.active_alerts.values())
