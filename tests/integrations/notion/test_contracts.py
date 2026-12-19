from dataclasses import FrozenInstanceError

import pytest

from ois.infrastructure.source_gateway.credentials import CredentialRef
from ois.integrations.notion.contracts import (
    NOTION_API_VERSION,
    NOTION_PROVIDER_ID,
    NOTION_SOURCE_ID,
    NOTION_SOURCE_SPEC,
    NotionOperationContext,
    NotionOperationContract,
    NotionProviderConfig,
    NotionResourceRef,
)
from ois.integrations.notion.registry import (
    build_notion_capability_registry,
    build_notion_tool_registry,
)
from ois.kernel.types import RiskLevel, SideEffectLevel


def test_notion_provider_config_defaults_to_versioned_https_and_disabled() -> None:
    config = NotionProviderConfig()

    assert config.provider_id == "notion"
    assert config.api_base_url == "https://api.notion.com"
    assert config.api_version == "2026-12-01"
    assert config.enabled is False
    assert config.read_enabled is False
    assert config.write_enabled is False
    assert config.certificate_status == "DISABLED_GATED"

    with pytest.raises(PermissionError, match="certificate is not VERIFIED"):
        NotionProviderConfig(
            enabled=True,
            read_enabled=True,
            certificate_status="DISABLED_GATED",
        )
    with pytest.raises(ValueError, match="operation flags require"):
        NotionProviderConfig(read_enabled=True)


def test_notion_provider_config_rejects_insecure_or_invalid_endpoint() -> None:
    with pytest.raises(ValueError, match="HTTPS"):
        NotionProviderConfig(api_base_url="http://api.notion.com")

    with pytest.raises(ValueError, match="timeout"):
        NotionProviderConfig(timeout_seconds=0)


def test_resource_reference_requires_complete_workspace_identity() -> None:
    ref = NotionResourceRef(
        tenant_id="tenant-a",
        workspace_id="workspace-a",
        resource_type="page",
        resource_id="page-a",
    )
    assert ref.resource_id == "page-a"

    with pytest.raises(ValueError, match="workspace_id"):
        NotionResourceRef(
            tenant_id="tenant-a",
            workspace_id="",
            resource_type="page",
            resource_id="page-a",
        )


def test_operation_contract_rejects_retryable_mutations_without_idempotency() -> None:
    with pytest.raises(ValueError, match="mutation"):
        NotionOperationContract(
            capability_id="provider.notion.pages.create",
            method="POST",
            endpoint="/v1/pages",
            permissions=("notion.pages.write",),
            risk_level=RiskLevel.HIGH,
            side_effects=SideEffectLevel.REVERSIBLE,
            idempotent=False,
            max_retries=1,
            requires_approval=True,
            read_back=True,
        )


def test_operation_context_is_workspace_bound_and_immutable() -> None:
    context = NotionOperationContext(
        tenant_id="tenant-a",
        workspace_id="workspace-a",
        actor_id="actor-a",
        credential_ref=CredentialRef(
            "notion-credential-a",
            "tenant-a",
            "notion",
            ("read_content",),
        ),
        correlation_id="correlation-a",
    )
    assert context.workspace_id == "workspace-a"
    with pytest.raises(FrozenInstanceError):
        context.workspace_id = "workspace-b"


def test_operation_context_rejects_cross_tenant_or_wrong_provider_credentials() -> None:
    with pytest.raises(PermissionError, match="another tenant"):
        NotionOperationContext(
            tenant_id="tenant-a",
            workspace_id="workspace-a",
            actor_id="actor-a",
            credential_ref=CredentialRef("notion-credential-a", "tenant-b", "notion"),
            correlation_id="correlation-a",
        )
    with pytest.raises(PermissionError, match="Notion provider"):
        NotionOperationContext(
            tenant_id="tenant-a",
            workspace_id="workspace-a",
            actor_id="actor-a",
            credential_ref=CredentialRef("notion-credential-a", "tenant-a", "github"),
            correlation_id="correlation-a",
        )


def test_notion_registry_exposes_read_contracts_without_enabling_provider() -> None:
    capabilities = build_notion_capability_registry()
    tools = build_notion_tool_registry()

    expected = (
        "provider.notion.workspace.search",
        "provider.notion.pages.retrieve",
        "provider.notion.blocks.children.list",
        "provider.notion.data_sources.retrieve",
        "provider.notion.data_sources.query",
        "provider.notion.agent_plugins.list",
        "provider.notion.agent_plugins.retrieve",
        "provider.notion.agent_skills.retrieve",
    )
    for capability_id in expected:
        assert capabilities.has(capability_id, "1.0.0")
        assert tools.has(capability_id, "1.0.0")

    for capability_id in expected:
        entry = capabilities.get(capability_id, "1.0.0")
        assert entry.contract.permissions
        assert entry.contract.side_effects is SideEffectLevel.NONE

    assert NOTION_PROVIDER_ID == "notion"
    assert NOTION_SOURCE_ID == "notion.api.workspace"
    assert NOTION_SOURCE_SPEC.provider == NOTION_PROVIDER_ID
    assert NOTION_SOURCE_SPEC.source_id == NOTION_SOURCE_ID
    assert NOTION_SOURCE_SPEC.enabled is False
    assert NOTION_API_VERSION == "2026-12-01"



def test_provider_config_rejects_untrusted_api_origin_and_legacy_version() -> None:
    with pytest.raises(ValueError, match="official HTTPS api.notion.com"):
        NotionProviderConfig(api_base_url="https://example.com")
    with pytest.raises(ValueError, match="pinned to 2026-12-01"):
        NotionProviderConfig(api_version="2022-06-28")
