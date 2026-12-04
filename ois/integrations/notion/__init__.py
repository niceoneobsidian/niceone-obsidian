"""Governed Notion provider integration for OIS."""

from .contracts import (
    NOTION_API_VERSION,
    NOTION_PROVIDER_ID,
    NOTION_SOURCE_ID,
    NOTION_SOURCE_SPEC,
    NotionApiResponse,
    NotionOperationContext,
    NotionOperationContract,
    NotionProviderAdapter,
    NotionProviderConfig,
    NotionResourceRef,
    NotionWorkspaceSourceAdapter,
)
from .registry import (
    NOTION_OPERATIONS,
    build_notion_capability_registry,
    build_notion_tool_registry,
)

__all__ = [
    "NOTION_API_VERSION",
    "NOTION_PROVIDER_ID",
    "NOTION_SOURCE_ID",
    "NOTION_SOURCE_SPEC",
    "NOTION_OPERATIONS",
    "NotionApiResponse",
    "NotionOperationContext",
    "NotionOperationContract",
    "NotionProviderConfig",
    "NotionProviderAdapter",
    "NotionWorkspaceSourceAdapter",
    "NotionResourceRef",
    "build_notion_capability_registry",
    "build_notion_tool_registry",
]
