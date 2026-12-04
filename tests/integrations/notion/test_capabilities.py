from ois.integrations.notion.capabilities import (
    build_notion_runtime_capability_registry,
    build_notion_spine,
    submit_notion_operation,
)
from ois.integrations.notion.contracts import NotionApiResponse, NotionOperationContext


class FakeAdapter:
    provider_id = "notion"
    source_id = "notion.api.workspace"

    def __init__(self, response=None):
        self.calls = []
        self.response = response or NotionApiResponse(200, {"id": "page-1", "object": "page"})

    def execute(self, operation, **kwargs):
        self.calls.append((operation, kwargs))
        return self.response


def _metadata(*, permissions=("notion.pages.read",), workspace="workspace-a"):
    return {
        "notion_workspace_id": workspace,
        "actor_id": "agent-1",
        "notion_permission_scopes": list(permissions),
        "notion_credential_ref": {
            "credential_id": "notion-token",
            "tenant_id": "tenant-a",
            "provider": "notion",
            "scopes": ["read_content"],
        },
    }


def test_runtime_registry_contains_executable_notion_capabilities():
    adapter = FakeAdapter()
    registry = build_notion_runtime_capability_registry(adapter)
    assert len(registry.list()) == 13
    assert registry.has("provider.notion.pages.retrieve", "1.0.0")


def test_notion_capability_executes_through_ois_spine_with_trusted_context():
    adapter = FakeAdapter()
    spine = build_notion_spine(adapter)
    result = submit_notion_operation(
        spine,
        capability_id="provider.notion.pages.retrieve",
        tenant_id="tenant-a",
        input={
            "path_params": {"page_id": "page-1"},
            "resource": {
                "tenant_id": "tenant-a",
                "workspace_id": "workspace-a",
                "resource_type": "page",
                "resource_id": "page-1",
            },
        },
        metadata=_metadata(),
        objective="Retrieve a Notion page",
        invocation_id="notion-read-1",
    )
    assert result.status == "succeeded"
    assert result.output["provider"] == "notion"
    assert result.output["payload"]["id"] == "page-1"
    assert adapter.calls[0][1]["context"].tenant_id == "tenant-a"
    assert adapter.calls[0][1]["context"].workspace_id == "workspace-a"


def test_notion_capability_fails_closed_without_trusted_credential_metadata():
    adapter = FakeAdapter()
    spine = build_notion_spine(adapter)
    result = submit_notion_operation(
        spine,
        capability_id="provider.notion.pages.retrieve",
        tenant_id="tenant-a",
        input={"path_params": {"page_id": "page-1"}},
        metadata={"notion_workspace_id": "workspace-a", "actor_id": "agent-1"},
        objective="Retrieve a Notion page",
        invocation_id="notion-read-2",
    )
    assert result.status == "failed"
    assert adapter.calls == []


def test_notion_capability_redacts_temporary_signed_urls_from_spine_output():
    adapter = FakeAdapter(
        NotionApiResponse(
            200,
            {
                "id": "plugin-1",
                "version_id": "a" * 64,
                "url": "https://s3.us-west-2.amazonaws.com/signed-secret",
            },
        )
    )
    spine = build_notion_spine(adapter)
    result = submit_notion_operation(
        spine,
        capability_id="provider.notion.agent_plugins.retrieve",
        tenant_id="tenant-a",
        input={
            "path_params": {"plugin_id": "plugin-1"},
            "resource": {
                "tenant_id": "tenant-a",
                "workspace_id": "workspace-a",
                "resource_type": "plugin",
                "resource_id": "plugin-1",
            },
        },
        metadata=_metadata(permissions=("notion.plugins.read",)),
        objective="Retrieve a plugin directory",
        invocation_id="notion-plugin-1",
    )
    assert result.status == "succeeded"
    assert result.output["payload"]["url"] == "[redacted temporary signed URL]"
