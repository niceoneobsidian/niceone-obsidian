"""Canonical provider, adapter and operation contracts for Notion.

These contracts describe intent and boundaries. They do not implement transport,
authorize a request, or imply that a host-provided MCP tool is backend-callable.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Protocol

from ois.infrastructure.source_gateway.credentials import CredentialRef, TenantScope
from ois.kernel.types import RiskLevel, SideEffectLevel

NOTION_PROVIDER_ID = "notion"
NOTION_SOURCE_ID = "notion.api.workspace"
NOTION_API_VERSION = "2026-12-01"
NOTION_API_BASE_URL = "https://api.notion.com"


@dataclass(frozen=True)
class NotionProviderConfig:
    """Non-secret provider configuration for one OIS tenant/workspace."""

    tenant_id: str
    workspace_id: str
    api_base_url: str = NOTION_API_BASE_URL
    api_version: str = NOTION_API_VERSION
    timeout_seconds: float = 20.0
    connect_timeout_seconds: float = 5.0
    max_response_bytes: int = 10_000_000
    read_enabled: bool = False
    write_enabled: bool = False

    def __post_init__(self) -> None:
        if not self.tenant_id or not self.workspace_id:
            raise ValueError("tenant_id and workspace_id are required")
        if not self.api_base_url.startswith("https://"):
            raise ValueError("Notion API base URL must use HTTPS")
        if not self.api_version:
            raise ValueError("api_version is required")
        if self.timeout_seconds <= 0 or self.connect_timeout_seconds <= 0:
            raise ValueError("timeouts must be positive")
        if self.max_response_bytes <= 0:
            raise ValueError("max_response_bytes must be positive")

    @property
    def scope(self) -> TenantScope:
        return TenantScope(tenant_id=self.tenant_id, workspace_id=self.workspace_id)


@dataclass(frozen=True)
class NotionResourceRef:
    """A Notion resource identity bound to an OIS tenant and workspace."""

    tenant_id: str
    workspace_id: str
    resource_type: str
    resource_id: str

    def __post_init__(self) -> None:
        if not all((self.tenant_id, self.workspace_id, self.resource_type, self.resource_id)):
            raise ValueError("tenant, workspace, resource type and resource ID are required")

    def assert_scope(self, scope: TenantScope) -> None:
        scope.assert_matches(self.tenant_id, self.workspace_id)


@dataclass(frozen=True)
class NotionOperationContext:
    """Request context; contains a credential reference, never credential material."""

    tenant_id: str
    workspace_id: str
    actor_id: str
    credential_ref: CredentialRef
    permission_scopes: tuple[str, ...]
    correlation_id: str
    invocation_id: str
    idempotency_key: str | None = None
    approval_ref: str | None = None

    def __post_init__(self) -> None:
        if not all(
            (
                self.tenant_id,
                self.workspace_id,
                self.actor_id,
                self.correlation_id,
                self.invocation_id,
            )
        ):
            raise ValueError("operation context identity fields are required")
        if self.credential_ref.tenant_id != self.tenant_id:
            raise PermissionError("Notion credential reference belongs to another tenant")
        if self.credential_ref.provider != NOTION_PROVIDER_ID:
            raise PermissionError("credential reference is not owned by the Notion provider")
        object.__setattr__(self, "permission_scopes", tuple(sorted(set(self.permission_scopes))))

    @property
    def scope(self) -> TenantScope:
        return TenantScope(tenant_id=self.tenant_id, workspace_id=self.workspace_id)


@dataclass(frozen=True)
class NotionOperationContract:
    """Canonical semantics for one provider operation."""

    capability_id: str
    version: str
    method: str
    endpoint_template: str
    required_permissions: tuple[str, ...]
    risk_level: RiskLevel
    side_effects: SideEffectLevel
    idempotent: bool
    max_retries: int = 0
    requires_approval: bool = False
    read_back_required: bool = False

    def __post_init__(self) -> None:
        if not self.capability_id or not self.version or not self.endpoint_template:
            raise ValueError("capability_id, version and endpoint_template are required")
        method = self.method.upper()
        if method not in {"GET", "POST", "PATCH", "PUT", "DELETE"}:
            raise ValueError(f"unsupported HTTP method: {self.method}")
        object.__setattr__(self, "method", method)
        object.__setattr__(self, "required_permissions", tuple(self.required_permissions))
        if self.max_retries < 0:
            raise ValueError("max_retries cannot be negative")
        if self.side_effects is SideEffectLevel.NONE:
            if self.requires_approval or self.read_back_required:
                raise ValueError("read-only operations cannot require mutation approval/read-back")
        else:
            if self.max_retries != 0:
                raise ValueError("mutating operations must not be automatically retried")
            if not self.requires_approval or not self.read_back_required:
                raise ValueError("mutating operations require approval and read-back verification")


@dataclass(frozen=True)
class NotionApiResponse:
    """Normalized provider response with safe metadata and opaque pagination."""

    status_code: int
    payload: Mapping[str, Any] = field(default_factory=dict)
    request_id: str | None = None
    next_cursor: str | None = None
    has_more: bool = False
    rate_limit_remaining: int | None = None
    retry_after_seconds: float | None = None

    def __post_init__(self) -> None:
        if not 100 <= self.status_code <= 599:
            raise ValueError("status_code must be a valid HTTP status")
        if self.rate_limit_remaining is not None and self.rate_limit_remaining < 0:
            raise ValueError("rate_limit_remaining cannot be negative")
        if self.retry_after_seconds is not None and self.retry_after_seconds < 0:
            raise ValueError("retry_after_seconds cannot be negative")
        object.__setattr__(self, "payload", MappingProxyType(dict(self.payload)))


class NotionProviderAdapter(Protocol):
    """Provider adapter boundary; transport/auth implementation is separate."""

    provider_id: str
    source_id: str

    def execute(
        self,
        operation: NotionOperationContract,
        *,
        context: NotionOperationContext,
        resource: NotionResourceRef | None = None,
        payload: Mapping[str, Any] | None = None,
    ) -> NotionApiResponse: ...
