"""
Health Checker for Zolai Services
"""

from __future__ import annotations
import asyncio
import logging
from dataclasses import dataclass
from typing import Optional

import httpx

logger = logging.getLogger(__name__)


@dataclass
class HealthCheckResult:
    """Result of a health check"""
    service: str
    healthy: bool
    latency_ms: float
    status_code: Optional[int] = None
    error: Optional[str] = None
    details: dict = None


class HealthChecker:
    """Performs health checks on services"""
    
    def __init__(self, timeout: int = 10):
        self.timeout = timeout
        self._client: Optional[httpx.AsyncClient] = None
    
    async def initialize(self) -> None:
        self._client = httpx.AsyncClient(timeout=self.timeout)
    
    async def check(self, service: str, url: str, endpoint: str = "/health") -> HealthCheckResult:
        """Check a single service"""
        if not self._client:
            await self.initialize()
        
        import time
        start = time.perf_counter()
        try:
            response = await self._client.get(f"{url}{endpoint}")
            latency = (time.perf_counter() - start) * 1000
            
            healthy = response.status_code == 200
            details = {}
            if healthy:
                try:
                    details = response.json()
                except Exception:
                    pass
            
            return HealthCheckResult(
                service=service,
                healthy=healthy,
                latency_ms=latency,
                status_code=response.status_code,
                details=details
            )
        except Exception as e:
            latency = (time.perf_counter() - start) * 1000
            return HealthCheckResult(
                service=service,
                healthy=False,
                latency_ms=latency,
                error=str(e)
            )
    
    async def check_all(self, services: dict[str, str]) -> dict[str, HealthCheckResult]:
        """Check all services"""
        results = {}
        tasks = [
            self.check(name, url) 
            for name, url in services.items()
        ]
        completed = await asyncio.gather(*tasks, return_exceptions=True)
        
        for (name, _), result in zip(services.items(), completed):
            if isinstance(result, Exception):
                results[name] = HealthCheckResult(
                    service=name,
                    healthy=False,
                    latency_ms=0,
                    error=str(result)
                )
            else:
                results[name] = result
        
        return results
    
    async def close(self) -> None:
        if self._client:
            await self._client.aclose()
