"""Zolai Knowledge Ingestion & Teaching Pipeline.

Public surface:
    from zolai.teaching.ingestor import ZolaiIngestor
    from zolai.teaching.analyzer import ZolaiAnalyzer
    from zolai.teaching.provider_exporter import ProviderExporter
    from zolai.teaching.mcp_bridge import TeachingToolSpecs
    from zolai.teaching.orchestra_hook import OrchestraHook
"""

from __future__ import annotations

from .analyzer import ZolaiAnalyzer
from .ingestor import ZolaiIngestor
from .mcp_bridge import TeachingToolSpecs
from .orchestra_hook import OrchestraHook
from .provider_exporter import ProviderExporter

__all__ = [
    "ZolaiAnalyzer",
    "ZolaiIngestor",
    "OrchestraHook",
    "ProviderExporter",
    "TeachingToolSpecs",
]
