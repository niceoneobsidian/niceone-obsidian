"""Canonical Notion Public API adapter over the versioned HTTP client."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from .client import NotionApiClient
from .contracts import (
    NOTION_PROVIDER_ID,
    NOTION_SOURCE_ID,
    NotionApiResponse,
    NotionOperationContext,
    NotionOperationContract,
    NotionResourceRef,
)


_RESOURCE_TYPES = {
    "page_id": {"page"},
    "block_id": {"block"},
    "data_source_id": {"data_source"},
    "plugin_id": {"plugin"},
    "skill_id": {"page", "skill"},
}


class NotionPublicApiAdapter:
    """Provider adapter mapping canonical operations to Notion REST requests."""

    provider_id = NOTION_PROVIDER_ID
    source_id = NOTION_SOURCE_ID

    def __init__(self, client: NotionApiClient) -> None:
        self._client = client

    def execute(
        self,
        operation: NotionOperationContract,
        *,
        context: NotionOperationContext,
        resource: NotionResourceRef | None = None,
        payload: Mapping[str, Any] | None = None,
        query: Mapping[str, object] | None = None,
        path_params: Mapping[str, str] | None = None,
    ) -> NotionApiResponse:
        resolved_params = dict(path_params or {})
        placeholders = re.findall(r"{([a-zA-Z0-9_]+)}", operation.endpoint)
        if resource is not None:
            resource.assert_scope(context.scope)
            if len(placeholders) != 1:
                raise ValueError(
                    "a resource reference requires exactly one endpoint path parameter"
                )
            parameter = placeholders[0]
            expected_types = _RESOURCE_TYPES.get(parameter)
            if expected_types is not None and resource.resource_type not in expected_types:
                raise ValueError(f"resource type does not match endpoint parameter: {parameter}")
            existing = resolved_params.get(parameter)
            if existing is not None and existing != resource.resource_id:
                raise ValueError("resource reference conflicts with explicit path parameter")
            resolved_params[parameter] = resource.resource_id
        missing = set(placeholders) - set(resolved_params)
        if missing:
            raise ValueError("missing Notion path parameters: " + ", ".join(sorted(missing)))
        return self._client.request(
            operation,
            context=context,
            path_params=resolved_params,
            query=query,
            body=payload,
            resource=resource,
        )
