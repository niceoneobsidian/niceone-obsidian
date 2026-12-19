"""Canonical Notion operation descriptors and deterministic contract registries."""

from __future__ import annotations

from dataclasses import dataclass

from ois.kernel.contracts import CapabilityContract, ToolContract
from ois.kernel.types import RiskLevel, SideEffectLevel
from ois.registries.core import CapabilityRegistry, ToolRegistry

from .contracts import NOTION_SOURCE_ID, NotionOperationContract

_READ_OPERATIONS = (
    ("workspace.search", "POST", "/v1/search", "notion.workspace.read"),
    ("pages.retrieve", "GET", "/v1/pages/{page_id}", "notion.pages.read"),
    ("blocks.children.list", "GET", "/v1/blocks/{block_id}/children", "notion.blocks.read"),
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
    ("agent_plugins.list", "GET", "/v1/ai/plugins", "notion.plugins.read"),
    (
        "agent_plugins.retrieve",
        "GET",
        "/v1/ai/plugins/{plugin_id}",
        "notion.plugins.read",
    ),
    (
        "agent_skills.retrieve",
        "GET",
        "/v1/ai/skills/{skill_id}",
        "notion.skills.read",
    ),
)

_WRITE_OPERATIONS = (
    ("pages.create", "POST", "/v1/pages", "notion.pages.write"),
    ("pages.update", "PATCH", "/v1/pages/{page_id}", "notion.pages.write"),
    ("blocks.append", "PATCH", "/v1/blocks/{block_id}/children", "notion.blocks.write"),
    (
        "data_sources.update",
        "PATCH",
        "/v1/data_sources/{data_source_id}",
        "notion.data_sources.write",
    ),
    (
        "agent_skills.upload",
        "POST",
        "/v1/ai/skills/{skill_id}/upload",
        "notion.skills.write",
    ),
)


@dataclass(frozen=True)
class NotionToolContract(ToolContract):
    """OIS tool contract carrying the canonical Notion source binding."""

    source_id: str = NOTION_SOURCE_ID

    @property
    def contract(self) -> ToolContract:
        """Expose the contract through the executable registry binding interface."""
        return self


@dataclass(frozen=True)
class NotionOperationDescriptor:
    operation: NotionOperationContract
    capability: CapabilityContract
    tool: NotionToolContract


@dataclass(frozen=True)
class _CapabilityBinding:
    """CapabilityRegistry binding for a contract-only capability declaration."""

    contract: CapabilityContract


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
    effects = SideEffectLevel.REVERSIBLE if write else SideEffectLevel.NONE
    retries = 0 if write else 2
    credential_scopes = ("read_content",)
    if write:
        credential_scopes = {
            "pages.create": ("insert_content", "read_content"),
            "pages.update": ("update_content", "read_content"),
            "blocks.append": ("insert_content", "read_content"),
            "data_sources.update": ("update_content", "read_content"),
            "agent_skills.upload": ("read_content", "insert_content", "update_content"),
        }[suffix]
    permissions = (permission,)
    if write:
        read_permission = {
            "pages.create": "notion.pages.read",
            "pages.update": "notion.pages.read",
            "blocks.append": "notion.blocks.read",
            "data_sources.update": "notion.data_sources.read",
            "agent_skills.upload": "notion.skills.read",
        }[suffix]
        permissions = (permission, read_permission)
    operation = NotionOperationContract(
        capability_id=capability_id,
        version="1.0.0",
        method=method,
        endpoint=endpoint,
        permissions=permissions,
        risk_level=risk,
        side_effects=effects,
        idempotent=not write,
        max_retries=retries,
        credential_scopes=credential_scopes,
        requires_approval=write,
        read_back=write,
    )
    capability = CapabilityContract(
        capability_id=capability_id,
        version="1.0.0",
        description=f"Governed Notion {'write' if write else 'read'} operation: {suffix}.",
        risk_level=risk,
        permissions=permissions,
        allowed_domains=("integration",),
        timeout_seconds=20.0,
        max_retries=retries,
        side_effects=effects,
        idempotent=not write,
    )
    tool = NotionToolContract(
        capability_id=capability_id,
        version="1.0.0",
        description=capability.description,
        risk_level=risk,
        permissions=permissions,
        allowed_domains=("integration",),
        timeout_seconds=20.0,
        max_retries=retries,
        side_effects=effects,
        idempotent=not write,
        network_policy={"allowlist": ["api.notion.com"]},
        secrets_required=("NOTION_CREDENTIAL_REF",),
        requires_approval=write,
    )
    return NotionOperationDescriptor(operation=operation, capability=capability, tool=tool)


NOTION_OPERATIONS = tuple(_descriptor(*item, write=False) for item in _READ_OPERATIONS) + tuple(
    _descriptor(*item, write=True) for item in _WRITE_OPERATIONS
)


def build_notion_capability_registry() -> CapabilityRegistry:
    """Build the canonical contract registry; it does not register executable handlers."""
    registry = CapabilityRegistry()
    for descriptor in NOTION_OPERATIONS:
        registry.register(_CapabilityBinding(descriptor.capability))
    return registry


def build_notion_tool_registry() -> ToolRegistry:
    """Build the canonical tool-contract registry; no network calls are performed."""
    registry = ToolRegistry()
    for descriptor in NOTION_OPERATIONS:
        registry.register(descriptor.tool)
    return registry
