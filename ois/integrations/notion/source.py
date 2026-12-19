"""Notion workspace ingestion adapter backed by the governed Public API client."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from ois.infrastructure.source_adapters.base import AdapterResult, SourceAdapterRegistry
from ois.infrastructure.source_gateway.contracts import SourceProvenance, SourceSpec
from ois.infrastructure.source_gateway.credentials import CredentialRef
from ois.infrastructure.source_gateway.gateway import SourceGateway, SourceRequest

from .client import NotionApiClient
from .contracts import (
    NOTION_API_VERSION,
    NOTION_PROVIDER_ID,
    NOTION_SOURCE_ID,
    NotionOperationContext,
    NotionProviderConfig,
    NotionResourceRef,
)
from .registry import NOTION_OPERATIONS


def notion_provider_config_from_environment() -> NotionProviderConfig:
    """Load non-secret settings and the authoritative provider certificate state."""

    def enabled(name: str) -> bool:
        return os.getenv(name, "false").strip().lower() in {"1", "true", "yes", "on"}

    certificate_status = "DISABLED_GATED"
    certificate_path = (
        Path(__file__).resolve().parents[3]
        / "config"
        / "integration-provider-certificate.json"
    )
    try:
        certificate = json.loads(certificate_path.read_text(encoding="utf-8"))
        provider = next(
            item
            for item in certificate.get("providers", [])
            if item.get("id") == NOTION_PROVIDER_ID
        )
        certificate_status = str(provider.get("status", "DISABLED_GATED"))
    except (OSError, ValueError, StopIteration, TypeError):
        certificate_status = "DISABLED_GATED"

    return NotionProviderConfig(
        api_base_url=os.getenv("NOTION_API_BASE_URL", "https://api.notion.com"),
        api_version=os.getenv("NOTION_API_VERSION", NOTION_API_VERSION),
        enabled=enabled("NOTION_ENABLED"),
        certificate_status=certificate_status,
        read_enabled=enabled("NOTION_READ_ENABLED"),
        write_enabled=enabled("NOTION_WRITE_ENABLED"),
    )


class NotionWorkspaceSource:
    """Search and ingest Notion workspace objects into OIS raw evidence."""

    source_id = NOTION_SOURCE_ID

    def __init__(
        self,
        *,
        config: NotionProviderConfig | None = None,
        page_size: int = 100,
        search_query: str | None = None,
    ) -> None:
        if not 1 <= page_size <= 100:
            raise ValueError("Notion search page_size must be between 1 and 100")
        self._config = config or notion_provider_config_from_environment()
        self._page_size = page_size
        self._search_query = search_query

    def spec(self) -> SourceSpec:
        from .contracts import NOTION_SOURCE_SPEC

        return replace(
            NOTION_SOURCE_SPEC,
            enabled=(
                self._config.enabled
                and self._config.read_enabled
                and self._config.certificate_status == "VERIFIED"
            ),
        )

    def ingest(
        self,
        *,
        tenant_id: str,
        workspace_id: str,
        gateway: SourceGateway,
        credential_id: str | None = None,
    ) -> AdapterResult:
        credential_id = credential_id or os.getenv("NOTION_CREDENTIAL_REF")
        if not self.spec().enabled:
            raise PermissionError("Notion workspace source is gated by its provider certificate")
        if not credential_id:
            raise PermissionError("Notion credential reference is required")
        client = NotionApiClient(config=self._config, gateway=gateway)
        operation = next(
            item.operation
            for item in NOTION_OPERATIONS
            if item.operation.capability_id == "provider.notion.workspace.search"
        )
        credential = CredentialRef(
            credential_id=credential_id,
            tenant_id=tenant_id,
            provider=NOTION_PROVIDER_ID,
            scopes=("read_content",),
        )
        context = NotionOperationContext(
            tenant_id=tenant_id,
            workspace_id=workspace_id,
            actor_id="ois-source-ingestion",
            credential_ref=credential,
            correlation_id=f"notion-ingest:{tenant_id}:{workspace_id}",
            permission_scopes=("notion.workspace.read",),
        )

        responses = []
        cursor: str | None = None
        seen_cursors: set[str] = set()
        while True:
            request_body: dict[str, Any] = {"page_size": self._page_size}
            if self._search_query:
                request_body["query"] = self._search_query
            if cursor is not None:
                request_body["start_cursor"] = cursor
            result = client.request(operation, context=context, body=request_body)
            records = result.payload.get("results", [])
            if not isinstance(records, list):
                raise ValueError("Notion search response results must be a list")
            for record in records:
                if not isinstance(record, Mapping):
                    raise ValueError("Notion search response contains a non-object result")
                resource_id = str(record.get("id", ""))
                if not resource_id:
                    raise ValueError("Notion search result is missing its resource ID")
                resource_type = str(record.get("object", "unknown"))
                resource = NotionResourceRef(
                    tenant_id=tenant_id,
                    workspace_id=workspace_id,
                    resource_type=resource_type,
                    resource_id=resource_id,
                )
                resource.assert_scope(context.scope)
                responses.append(
                    gateway.ingest(
                        SourceRequest(
                            tenant_id=tenant_id,
                            workspace_id=workspace_id,
                            source_type=NOTION_PROVIDER_ID,
                            source_id=self.source_id,
                            source_record_id=resource_id,
                            payload=dict(record),
                            credential=credential,
                            connector_version=f"notion-api-{self._config.api_version}",
                            schema_version="notion.search-result.v1",
                            provenance=SourceProvenance(
                                provider=NOTION_PROVIDER_ID,
                                endpoint="/v1/search",
                                operation="workspace.search",
                                request_id=result.request_id or "",
                                resource_id=resource_id,
                                cursor=cursor,
                                metadata={
                                    "api_version": self._config.api_version,
                                    "resource_type": resource_type,
                                },
                            ),
                        )
                    )
                )
            next_cursor = result.next_cursor
            if not result.has_more or next_cursor is None:
                break
            if next_cursor in seen_cursors:
                raise RuntimeError("Notion pagination returned a repeated cursor")
            seen_cursors.add(next_cursor)
            cursor = next_cursor

        return SourceAdapterRegistry.response(self.source_id, responses)
