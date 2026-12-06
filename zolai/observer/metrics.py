"""
Metrics Collector for Zolai Services
"""

from __future__ import annotations
import asyncio
import logging
from dataclasses import dataclass
from typing import Optional

import httpx
from prometheus_client import Counter, Gauge, Histogram, Summary

logger = logging.getLogger(__name__)

# API metrics
API_REQUESTS = Counter("zolai_api_requests_total", "Total API requests", ["service", "method", "endpoint", "status"])
API_LATENCY = Histogram("zolai_api_latency_seconds", "API request latency", ["service", "endpoint"])
API_IN_FLIGHT = Gauge("zolai_api_in_flight", "In-flight requests", ["service"])

# Business metrics
TRANSLATION_REQUESTS = Counter("zolai_translations_total", "Translation requests", ["source_lang", "target_lang", "status"])
DICTIONARY_LOOKUPS = Counter("zolai_dictionary_lookups_total", "Dictionary lookups", ["status"])
LEARNING_SESSIONS = Counter("zolai_learning_sessions_total", "Learning sessions", ["status"])

# System metrics
DB_CONNECTIONS = Gauge("zolai_db_connections", "Database connections", ["pool"])
CACHE_HITS = Counter("zolai_cache_hits_total", "Cache hits", ["cache"])
CACHE_MISSES = Counter("zolai_cache_misses_total", "Cache misses", ["cache"])


@dataclass
class MetricsCollector:
    """Collects and exports metrics from services"""
    
    services: list[str]
    client: Optional[httpx.AsyncClient] = None
    _running: bool = False
    _task: Optional[asyncio.Task] = None
    
    async def initialize(self) -> None:
        self.client = httpx.AsyncClient(timeout=10.0)
    
    async def start(self) -> None:
        if not self.client:
            await self.initialize()
        self._running = True
        self._task = asyncio.create_task(self._collect_loop())
        logger.info("Metrics collector started")
    
    async def _collect_loop(self) -> None:
        while self._running:
            for service in self.services:
                await self._collect_service_metrics(service)
            await asyncio.sleep(60)
    
    async def _collect_service_metrics(self, service: str) -> None:
        try:
            if not self.client:
                return
            response = await self.client.get(f"http://localhost:8000/api/v1/monitor/metrics?service={service}")
            if response.status_code == 200:
                data = response.json()
                # Update Prometheus metrics from service data
                self._update_metrics(service, data)
        except Exception as e:
            logger.debug(f"Failed to collect metrics from {service}: {e}")
    
    def _update_metrics(self, service: str, data: dict) -> None:
        # Update gauges from service data
        pass
    
    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        if self.client:
            await self.client.aclose()
        logger.info("Metrics collector stopped")


def record_api_request(service: str, method: str, endpoint: str, status: int, latency: float) -> None:
    """Record API request metrics"""
    API_REQUESTS.labels(service=service, method=method, endpoint=endpoint, status=status).inc()
    API_LATENCY.labels(service=service, endpoint=endpoint).observe(latency)


def record_translation(source_lang: str, target_lang: str, success: bool) -> None:
    """Record translation request"""
    TRANSLATION_REQUESTS.labels(
        source_lang=source_lang, 
        target_lang=target_lang, 
        status="success" if success else "error"
    ).inc()


def record_dictionary_lookup(success: bool) -> None:
    """Record dictionary lookup"""
    DICTIONARY_LOOKUPS.labels(status="success" if success else "error").inc()
