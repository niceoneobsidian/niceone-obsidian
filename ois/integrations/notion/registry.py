"""Canonical Notion operation descriptors and deterministic contract registries."""

from __future__ import annotations

from dataclasses import dataclass

from ois.kernel.contracts import CapabilityContract, ToolContract
from ois.kernel.types import RiskLevel, SideEffectLevel
from ois.registries.core import Registry, ToolRegistry

from .contracts import NotionOperationContract

_READ_OPERATIONS = (
    ("workspace.search", "POST", "/v1/search", "notion.workspace.read"),
    ("pages.retrieve", "GET", "/v1/pages/{page_id}", "notion.pages.read"),
    (
        "blocks.children.list",
        "GET",
        "/v1/blocks/{block_id}/children",
        "notion.blocks.read",
    ),
    (
        "data_sources.retrieve",
        "GET",
        "/v1/data_sources/{data_source_id}",
        "notion.data_sources.read",
    ),
    (
        "data_sources.query",
        "POST",
        "/v1/data_sources/{data_source_id}/query",
        "notion.data_sources.read",
    ),
    ("agent_skills.list", "GET", "/v1/agent-skills", "notion.skills.read"),
    (
        "agent_skills.download",
        "GET",
        "/v1/agent-skills/{skill_id}",
        "notion.skills.read",
    ),
    ("plugins.list", "GET", "/v1/agent-plugins", "notion.plugins.read"),
    (
        "plugins.download",
        "GET",
        "/v1/agent-plugins/{plugin_id}",
        "notion.plugins.read",
    ),
)

_WRITE_OPERATIONS = (
    ("pages.create", "POST", "/v1/pages", "notion.pages.write"),
    ("pages.update", "PATCH", "/v1/pages/{page_id}", "notion.pages.write"),
    (
        "blocks.append",
        "PATCH",
        "/v1/blocks/{block_id}/children",
        "notion.blocks.write",
    ),
    (
        "data_sources.update",
        "PATCH",
        "/v1/data_sources/{data_source_id}",
        "notion.data_sources.write",
    ),
    ("agent_skills.upload", "POST", "/v1/agent-skills", "notion.skills.write"),
)


@dataclass(frozen=True)
class NotionOperationDescriptor:
    operation: NotionOperationContract
    capability: CapabilityContract
    tool: ToolContract


def _descriptor(
    suffix: str,
    method: str,
    endpoint: str,
    permission: str,
    *,
    write: bool,
) -> NotionOperationDescriptor:
    capability_id = f"provider.notion.{suffix}"
    risk = RiskLevel.HIGH if write else RiskLevel.LOW
    side_effects = SideEffectLevel.REVERSIBLE if write else SideEffectLevel.NONE
    operation = NotionOperationContract(
        capability_id=capability_id,
        version="1.0.0",
        method=method,
        endpoint_template=endpoint,
        required_permissions=(permission,),
        risk_level=risk,
        side_effects=side_effects,
        idempotent=not write,
        max_retries=0 if write else 2,
        requires_approval=write,
        read_back_required=write,
    )
    capability = CapabilityContract(
        capability_id=capability_id,
        version="1.0.0",
        description=f"Governed Notion {'write' if write else 'read'} operation: {suffix}.",
        risk_level=risk,
        permissions=(permission,),
        allowed_domains=("integration",),
        timeout_seconds=20.0,
        max_retries=operation.max_retries,
        side_effects=side_effects,
        idempotent=not write,
    )
    tool = ToolContract(
        capability_id=capability_id,
        version="1.0.0",
        description=capability.description,
        risk_level=risk,
        permissions=(permission,),
        allowed_domains=("integration",),
        timeout_seconds=20.0,
        max_retries=operation.max_retries,
        side_effects=side_effects,
        idempotent=not write,
        network_policy={"allowlist": ["api.notion.com"]},
        secrets_required=("NOTION_CREDENTIAL_REF",),
        requires_approval=write,
    )
    return NotionOperationDescriptor(operation=operation, capability=capability, tool=tool)


NOTION_OPERATIONS = tuple(
    _descriptor(*item, write=False) for item in _READ_OPERATIONS
) + tuple(_descriptor(*item, write=True) for item in _WRITE_OPERATIONS)


def build_notion_capability_registry() -> Registry[CapabilityContract]:
    """Build a registry of canonical capability contracts (not executable handlers)."""
    registry: Registry[CapabilityContract] = Registry()
    for descriptor in NOTION_OPERATIONS:
        registry.register(
            descriptor.capability.capability_id,
            descriptor.capability.version,
            descriptor.capability,
            metadata={
                "provider": "notion",
                "source_id": "notion.api.workspace",
                "operation": descriptor.operation.endpoint_template,
            },
        )
    return registry


def build_notion_tool_registry() -> ToolRegistry:
    """Build the canonical tool-contract registry; no network calls are performed."""
    registry = ToolRegistry()
    for descriptor in NOTION_OPERATIONS:
        registry.register(descriptor.tool)
    return registry
