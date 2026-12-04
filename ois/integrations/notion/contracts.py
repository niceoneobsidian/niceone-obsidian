"""Canonical provider, adapter and operation contracts for Notion.

These contracts describe intent and boundaries. They do not implement transport,
authorize a request, or imply that a host-provided MCP tool is backend-callable.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Protocol
from urllib.parse import urlsplit

from ois.infrastructure.source_adapters.base import SourceAdapter
from ois.infrastructure.source_gateway.contracts import SourceSpec
from ois.infrastructure.source_gateway.credentials import CredentialRef, TenantScope
from ois.kernel.types import RiskLevel, SideEffectLevel

NOTION_PROVIDER_ID = "notion"
NOTION_SOURCE_ID = "notion.api.workspace"
NOTION_API_VERSION = "2026-12-01"
NOTION_API_BASE_URL = "https://api.notion.com"

NOTION_SOURCE_SPEC = SourceSpec(
    source_id=NOTION_SOURCE_ID,
    provider=NOTION_PROVIDER_ID,
    protocol="rest",
    version=NOTION_API_VERSION,
    capabilities=("notion.workspace.search",),
    enabled=False,
)


@dataclass(frozen=True)
class NotionProviderConfig:
    """Non-secret provider configuration; disabled unless explicitly enabled."""

    provider_id: str = NOTION_PROVIDER_ID
    api_base_url: str = NOTION_API_BASE_URL
    api_version: str = NOTION_API_VERSION
    enabled: bool = False
    certificate_status: str = "DISABLED_GATED"
    read_enabled: bool = False
    write_enabled: bool = False
    timeout_seconds: float = 20.0
    max_response_bytes: int = 10_000_000
    tenant_id: str | None = None
    workspace_id: str | None = None

    def __post_init__(self) -> None:
        if self.provider_id != NOTION_PROVIDER_ID:
            raise ValueError("provider_id must be 'notion'")
        parsed_base_url = urlsplit(self.api_base_url)
        if (
            parsed_base_url.scheme != "https"
            or parsed_base_url.hostname != "api.notion.com"
            or parsed_base_url.port not in {None, 443}
            or parsed_base_url.username is not None
            or parsed_base_url.password is not None
            or parsed_base_url.path not in {"", "/"}
            or parsed_base_url.query
            or parsed_base_url.fragment
        ):
            raise ValueError("Notion API base URL must be the official HTTPS api.notion.com origin")
        if self.api_version != NOTION_API_VERSION:
            raise ValueError(f"Notion API version is pinned to {NOTION_API_VERSION}")
        if self.certificate_status not in {"VERIFIED", "DISABLED_GATED", "INTERNAL_GATED"}:
            raise ValueError("invalid Notion provider certificate status")
        if self.timeout_seconds <= 0:
            raise ValueError("timeout must be positive")
        if self.max_response_bytes <= 0:
            raise ValueError("max_response_bytes must be positive")
        if self.write_enabled and not self.read_enabled:
            raise ValueError("write_enabled requires read_enabled")
        if (self.read_enabled or self.write_enabled) and not self.enabled:
            raise ValueError("Notion operation flags require the provider to be enabled")
        if self.enabled and not (self.read_enabled or self.write_enabled):
            raise ValueError("enabled provider requires at least one operation mode")
        if self.enabled and self.certificate_status != "VERIFIED":
            raise PermissionError("Notion provider certificate is not VERIFIED")
        if (self.tenant_id is None) != (self.workspace_id is None):
            raise ValueError("tenant_id and workspace_id must be provided together")

    @property
    def scope(self) -> TenantScope | None:
        if self.tenant_id is None or self.workspace_id is None:
            return None
        return TenantScope(tenant_id=self.tenant_id, workspace_id=self.workspace_id)


@dataclass(frozen=True)
class NotionResourceRef:
    """A Notion resource identity bound to an OIS tenant and workspace."""

    tenant_id: str
    workspace_id: str
    resource_type: str
    resource_id: str

    def __post_init__(self) -> None:
        if not self.tenant_id:
            raise ValueError("tenant_id is required")
        if not self.workspace_id:
            raise ValueError("workspace_id is required")
        if not self.resource_type or not self.resource_id:
            raise ValueError("resource_type and resource_id are required")

    def assert_scope(self, scope: TenantScope) -> None:
        scope.assert_matches(self.tenant_id, self.workspace_id)


@dataclass(frozen=True)
class NotionOperationContext:
    """Workspace-bound request context; credential_ref is an opaque secret reference."""

    tenant_id: str
    workspace_id: str
    actor_id: str
    credential_ref: CredentialRef
    correlation_id: str
    invocation_id: str = ""
    permission_scopes: tuple[str, ...] = ()
    idempotency_key: str | None = None
    approval_ref: str | None = None

    def __post_init__(self) -> None:
        if not all((self.tenant_id, self.workspace_id, self.actor_id, self.correlation_id)):
            raise ValueError("tenant, workspace, actor and correlation identity are required")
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
    method: str
    endpoint: str
    permissions: tuple[str, ...]
    risk_level: RiskLevel
    side_effects: SideEffectLevel
    idempotent: bool
    version: str = "1.0.0"
    max_retries: int = 0
    credential_scopes: tuple[str, ...] = ("read_content",)
    requires_approval: bool = False
    read_back: bool = False

    def __post_init__(self) -> None:
        if not self.capability_id or not self.version or not self.endpoint:
            raise ValueError("capability_id, version and endpoint are required")
        method = self.method.upper()
        if method not in {"GET", "POST", "PATCH", "PUT", "DELETE"}:
            raise ValueError(f"unsupported HTTP method: {self.method}")
        object.__setattr__(self, "method", method)
        object.__setattr__(self, "permissions", tuple(self.permissions))
        object.__setattr__(self, "credential_scopes", tuple(sorted(set(self.credential_scopes))))
        if self.max_retries < 0:
            raise ValueError("max_retries cannot be negative")
        if self.side_effects is SideEffectLevel.NONE:
            if self.requires_approval or self.read_back:
                raise ValueError("read-only operations cannot require mutation approval/read-back")
        else:
            if self.max_retries != 0:
                raise ValueError("mutation operations must not be automatically retried")
            if not self.requires_approval or not self.read_back:
                raise ValueError("mutation operations require approval and read-back verification")

    @property
    def endpoint_template(self) -> str:
        return self.endpoint

    @property
    def required_permissions(self) -> tuple[str, ...]:
        return self.permissions

    @property
    def read_back_required(self) -> bool:
        return self.read_back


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
    read_back_verified: bool = False
    read_back_request_id: str | None = None

    def __post_init__(self) -> None:
        if not 100 <= self.status_code <= 599:
            raise ValueError("status_code must be a valid HTTP status")
        if self.rate_limit_remaining is not None and self.rate_limit_remaining < 0:
            raise ValueError("rate_limit_remaining cannot be negative")
        if self.retry_after_seconds is not None and self.retry_after_seconds < 0:
            raise ValueError("retry_after_seconds cannot be negative")
        object.__setattr__(self, "payload", MappingProxyType(dict(self.payload)))


class NotionWorkspaceSourceAdapter(SourceAdapter, Protocol):
    """OIS evidence-ingestion adapter contract for a Notion workspace source."""

    source_id: str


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
        query: Mapping[str, object] | None = None,
        path_params: Mapping[str, str] | None = None,
    ) -> NotionApiResponse: ...
