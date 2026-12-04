"""Canonical Notion Public API adapter with mandatory mutation read-back."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import replace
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
from .registry import NOTION_OPERATIONS


_RESOURCE_TYPES = {
    "page_id": {"page"},
    "block_id": {"block"},
    "data_source_id": {"data_source"},
    "plugin_id": {"plugin"},
    "skill_id": {"page", "skill"},
}


class NotionVerificationError(RuntimeError):
    """A Notion mutation was accepted but its persisted state could not be verified."""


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
        if placeholders and resource is None:
            raise PermissionError(
                "a tenant/workspace-bound NotionResourceRef is required for resource endpoints"
            )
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

        response = self._client.request(
            operation,
            context=context,
            path_params=resolved_params,
            query=query,
            body=payload,
            resource=resource,
        )
        if not operation.read_back:
            return response
        return self._verify_read_back(
            operation=operation,
            response=response,
            context=context,
            resource=resource,
            payload=payload,
            path_params=resolved_params,
        )

    def _verify_read_back(
        self,
        *,
        operation: NotionOperationContract,
        response: NotionApiResponse,
        context: NotionOperationContext,
        resource: NotionResourceRef | None,
        payload: Mapping[str, Any] | None,
        path_params: Mapping[str, str],
    ) -> NotionApiResponse:
        capability_id = operation.capability_id
        if capability_id == "provider.notion.pages.create":
            resource_id = str(response.payload.get("id", ""))
            read_operation = self._operation("provider.notion.pages.retrieve")
            read_params = {"page_id": resource_id}
        elif capability_id == "provider.notion.pages.update":
            resource_id = self._resource_id(resource, path_params)
            read_operation = self._operation("provider.notion.pages.retrieve")
            read_params = {"page_id": resource_id}
        elif capability_id == "provider.notion.blocks.append":
            resource_id = self._resource_id(resource, path_params)
            read_operation = self._operation("provider.notion.blocks.children.list")
            read_params = {"block_id": resource_id}
        elif capability_id == "provider.notion.data_sources.update":
            resource_id = self._resource_id(resource, path_params)
            read_operation = self._operation("provider.notion.data_sources.retrieve")
            read_params = {"data_source_id": resource_id}
        elif capability_id == "provider.notion.agent_skills.upload":
            resource_id = self._resource_id(resource, path_params)
            read_operation = self._operation("provider.notion.agent_skills.retrieve")
            read_params = {"skill_id": resource_id}
        else:
            raise NotionVerificationError("No read-back strategy is registered for this mutation")

        if not resource_id:
            raise NotionVerificationError("Mutation response did not identify the target resource")
        read_resource_type = {
            "provider.notion.pages.create": "page",
            "provider.notion.pages.update": "page",
            "provider.notion.blocks.append": "block",
            "provider.notion.data_sources.update": "data_source",
            "provider.notion.agent_skills.upload": "page",
        }[capability_id]
        read_resource = NotionResourceRef(
            tenant_id=context.tenant_id,
            workspace_id=context.workspace_id,
            resource_type=read_resource_type,
            resource_id=resource_id,
        )
        read_back = self._client.request(
            read_operation,
            context=context,
            path_params=read_params,
            resource=read_resource,
        )
        if capability_id in {
            "provider.notion.pages.create",
            "provider.notion.pages.update",
        }:
            expected = {
                key: value
                for key, value in (payload or {}).items()
                if key
                in {"parent", "properties", "icon", "cover", "archived", "in_trash", "is_locked"}
            }
            verified = (
                read_back.payload.get("id") == resource_id
                and self._subset_matches(expected, read_back.payload)
            )
        elif capability_id == "provider.notion.blocks.append":
            written_ids = {
                str(item.get("id"))
                for item in response.payload.get("results", [])
                if isinstance(item, Mapping) and item.get("id")
            }
            observed_ids = {
                str(item.get("id"))
                for item in read_back.payload.get("results", [])
                if isinstance(item, Mapping) and item.get("id")
            }
            verified = bool(written_ids) and written_ids.issubset(observed_ids)
        elif capability_id == "provider.notion.data_sources.update":
            expected = {
                key: value
                for key, value in (payload or {}).items()
                if key in {"title", "description", "properties", "is_inline"}
            }
            verified = (
                read_back.payload.get("id") == resource_id
                and self._subset_matches(expected, read_back.payload)
            )
        else:
            expected_version = response.payload.get("version_id")
            verified = (
                bool(expected_version)
                and read_back.payload.get("id") == resource_id
                and read_back.payload.get("version_id") == expected_version
            )
        if not verified:
            raise NotionVerificationError(
                f"Notion mutation read-back mismatch for {capability_id}"
            )
        return replace(
            response,
            read_back_verified=True,
            read_back_request_id=read_back.request_id,
        )

    @staticmethod
    def _resource_id(
        resource: NotionResourceRef | None,
        path_params: Mapping[str, str],
    ) -> str:
        if resource is not None:
            return resource.resource_id
        if path_params:
            return next(iter(path_params.values()))
        return ""

    @staticmethod
    def _subset_matches(expected: Any, actual: Any) -> bool:
        if isinstance(expected, Mapping):
            if not isinstance(actual, Mapping):
                return False
            return all(
                key in actual and NotionPublicApiAdapter._subset_matches(value, actual[key])
                for key, value in expected.items()
            )
        if isinstance(expected, list):
            if not isinstance(actual, list) or len(expected) > len(actual):
                return False
            return all(
                any(NotionPublicApiAdapter._subset_matches(item, candidate) for candidate in actual)
                for item in expected
            )
        return expected == actual

    @staticmethod
    def _operation(capability_id: str) -> NotionOperationContract:
        return next(
            item.operation
            for item in NOTION_OPERATIONS
            if item.operation.capability_id == capability_id
        )
