import pytest

from ois.integrations.notion.registry import (
    NOTION_OPERATIONS,
    build_notion_capability_registry,
    build_notion_tool_registry,
)
from ois.kernel.types import SideEffectLevel
from ois.registries.core import DuplicateCapabilityError


def test_notion_registries_expose_thirteen_unique_contracts() -> None:
    capabilities = build_notion_capability_registry()
    tools = build_notion_tool_registry()

    assert len(NOTION_OPERATIONS) == 13
    assert len(capabilities.list()) == 14
    assert len(tools.list()) == 14
    assert len({item.operation.capability_id for item in NOTION_OPERATIONS}) == 14


def test_capability_and_tool_contracts_have_matching_security_semantics() -> None:
    for descriptor in NOTION_OPERATIONS:
        operation = descriptor.operation
        capability = descriptor.capability
        tool = descriptor.tool
        assert capability.capability_id == tool.capability_id == operation.capability_id
        assert capability.version == tool.version == operation.version
        assert capability.permissions == tool.permissions == operation.permissions
        assert capability.risk_level == tool.risk_level == operation.risk_level
        assert capability.side_effects == tool.side_effects == operation.side_effects
        assert capability.idempotent == tool.idempotent == operation.idempotent
        assert capability.max_retries == tool.max_retries == operation.max_retries
        assert tool.requires_approval == operation.requires_approval
        assert tool.source_id == "notion.api.workspace"


def test_mutation_contracts_are_approval_gated_verified_and_not_retried() -> None:
    writes = [
        item for item in NOTION_OPERATIONS
        if item.operation.side_effects is not SideEffectLevel.NONE
    ]
    assert len(writes) == 5
    assert all(item.operation.requires_approval for item in writes)
    assert all(item.operation.read_back for item in writes)
    assert all(item.operation.max_retries == 0 for item in writes)


def test_tool_registry_rejects_duplicate_registration() -> None:
    descriptor = NOTION_OPERATIONS[0]
    registry = build_notion_tool_registry()
    with pytest.raises(DuplicateCapabilityError, match="already registered"):
        registry.register(descriptor.tool)
