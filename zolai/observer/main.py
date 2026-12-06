"""
Zolai Observer - Main Service
"""

from __future__ import annotations
import asyncio
import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Optional

import httpx
from prometheus_client import Counter, Gauge, Histogram, start_http_server

logger = logging.getLogger(__name__)

# Prometheus metrics
SERVICE_HEALTH = Gauge("zolai_service_health", "Service health status", ["service"])
SERVICE_LATENCY = Histogram("zolai_service_latency_seconds", "Service response latency", ["service", "endpoint"])
ERROR_COUNTER = Counter("zolai_errors_total", "Total errors", ["service", "error_type"])
ACTIVE_ALERTS = Gauge("zolai_active_alerts", "Active alerts count", ["severity"])


@dataclass
class ServiceConfig:
    """Service configuration for monitoring"""
    name: str
    url: str
    health_endpoint: str = "/health"
    check_interval: int = 30
    timeout: int = 10
    critical: bool = True


@dataclass
class Alert:
    """Alert representation"""
    service: str
    severity: str  # critical, warning, info
    message: str
    timestamp: float
    resolved: bool = False


class Observer:
    """Main observer service for monitoring Zolai services"""
    
    def __init__(self, services: list[ServiceConfig], alert_webhook: Optional[str] = None):
        self.services = services
        self.alert_webhook = alert_webhook
        self._running = False
        self._tasks: list[asyncio.Task] = []
        self._alerts: list[Alert] = []
        self._client: Optional[httpx.AsyncClient] = None
    
    async def initialize(self) -> None:
        """Initialize HTTP client"""
        self._client = httpx.AsyncClient(timeout=10.0)
        logger.info("Observer initialized")
    
    async def start(self) -> None:
        """Start observer"""
        if not self._client:
            await self.initialize()
        
        self._running = True
        # Start Prometheus metrics server
        start_http_server(9090)
        
        # Start monitoring tasks
        for service in self.services:
            task = asyncio.create_task(self._monitor_service(service))
            self._tasks.append(task)
        
        # Start alert processor
        alert_task = asyncio.create_task(self._process_alerts())
        self._tasks.append(alert_task)
        
        logger.info(f"Observer started monitoring {len(self.services)} services")
    
    async def _monitor_service(self, service: ServiceConfig) -> None:
        """Monitor a single service"""
        while self._running:
            try:
                start = asyncio.get_event_loop().time()
                response = await self._client.get(
                    f"{service.url}{service.health_endpoint}",
                    timeout=service.timeout
                )
                latency = asyncio.get_event_loop().time() - start
                
                if response.status_code == 200:
                    SERVICE_HEALTH.labels(service=service.name).set(1)
                    SERVICE_LATENCY.labels(service=service.name, endpoint=service.health_endpoint).observe(latency)
                else:
                    SERVICE_HEALTH.labels(service=service.name).set(0)
                    await self._trigger_alert(service, "warning", f"Health check returned {response.status_code}")
                
            except Exception as e:
                SERVICE_HEALTH.labels(service=service.name).set(0)
                ERROR_COUNTER.labels(service=service.name, error_type=type(e).__name__).inc()
                await self._trigger_alert(service, "critical" if service.critical else "warning", f"Health check failed: {e}")
            
            await asyncio.sleep(service.check_interval)
    
    async def _trigger_alert(self, service: ServiceConfig, severity: str, message: str) -> None:
        """Trigger an alert"""
        alert = Alert(
            service=service.name,
            severity=severity,
            message=message,
            timestamp=asyncio.get_event_loop().time()
        )
        self._alerts.append(alert)
        ACTIVE_ALERTS.labels(severity=severity).inc()
        
        # Send to webhook if configured
        if self.alert_webhook and self._client:
            try:
                await self._client.post(self.alert_webhook, json={
                    "service": service.name,
                    "severity": severity,
                    "message": message,
                    "timestamp": alert.timestamp
                })
            except Exception as e:
                logger.error(f"Failed to send alert webhook: {e}")
        
        logger.warning(f"ALERT [{severity.upper()}] {service.name}: {message}")
    
    async def _process_alerts(self) -> None:
        """Process and resolve alerts"""
        while self._running:
            await asyncio.sleep(60)
            # Auto-resolve alerts for healthy services
            for alert in self._alerts:
                if not alert.resolved:
                    service = next((s for s in self.services if s.name == alert.service), None)
                    if service and SERVICE_HEALTH.labels(service=service.name)._value.get() == 1:
                        alert.resolved = True
                        ACTIVE_ALERTS.labels(severity=alert.severity).dec()
    
    async def stop(self) -> None:
        """Stop observer"""
        self._running = False
        for task in self._tasks:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        if self._client:
            await self._client.aclose()
        logger.info("Observer stopped")
    
    def get_alerts(self, unresolved_only: bool = False) -> list[Alert]:
        """Get current alerts"""
        alerts = self._alerts
        if unresolved_only:
            alerts = [a for a in alerts if not a.resolved]
        return alerts
    
    def get_service_status(self) -> dict:
        """Get status of all monitored services"""
        return {
            service.name: {
                "healthy": SERVICE_HEALTH.labels(service=service.name)._value.get() == 1,
                "url": service.url,
                "critical": service.critical
            }
            for service in self.services
        }


async def create_observer(config: dict) -> Observer:
    """Factory function to create observer from config"""
    services = [
        ServiceConfig(
            name=s["name"],
            url=s["url"],
            health_endpoint=s.get("health_endpoint", "/health"),
            check_interval=s.get("check_interval", 30),
            critical=s.get("critical", True)
        )
        for s in config.get("services", [])
    ]
    observer = Observer(services, alert_webhook=config.get("alert_webhook"))
    await observer.initialize()
    return observer
