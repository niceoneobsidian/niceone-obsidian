import pytest

from ois.infrastructure.source_gateway.credentials import CredentialRef
from ois.integrations.notion.adapter import NotionPublicApiAdapter, NotionVerificationError
from ois.integrations.notion.contracts import (
    NotionApiResponse,
    NotionOperationContext,
    NotionResourceRef,
)
from ois.integrations.notion.registry import NOTION_OPERATIONS


class FakeClient:
    def __init__(self, responses=None):
        self.calls = []
        default_response = NotionApiResponse(200, {"object": "page", "id": "page-1"})
        self.responses = list(responses or [default_response])

    def request(self, operation, **kwargs):
        self.calls.append((operation, kwargs))
        return self.responses.pop(0)


def _context():
    return NotionOperationContext(
        tenant_id="tenant-a",
        workspace_id="workspace-a",
        actor_id="test",
        credential_ref=CredentialRef(
            "notion-ref",
            "tenant-a",
            "notion",
            ("read_content",),
        ),
        correlation_id="corr-1",
        permission_scopes=("notion.pages.read",),
    )


def _operation(capability_id):
    return next(
        item.operation
        for item in NOTION_OPERATIONS
        if item.operation.capability_id == capability_id
    )


def test_public_api_adapter_maps_resource_reference_to_endpoint_parameter():
    client = FakeClient()
    adapter = NotionPublicApiAdapter(client)
    resource = NotionResourceRef("tenant-a", "workspace-a", "page", "page-1")

    result = adapter.execute(
        _operation("provider.notion.pages.retrieve"),
        context=_context(),
        resource=resource,
    )

    assert result.payload["id"] == "page-1"
    assert client.calls[0][1]["path_params"] == {"page_id": "page-1"}


def test_public_api_adapter_rejects_cross_workspace_resource_before_client_call():
    client = FakeClient()
    adapter = NotionPublicApiAdapter(client)
    resource = NotionResourceRef("tenant-a", "workspace-b", "page", "page-1")

    with pytest.raises(PermissionError, match="tenant/workspace scope"):
        adapter.execute(
            _operation("provider.notion.pages.retrieve"),
            context=_context(),
            resource=resource,
        )
    assert client.calls == []


def test_public_api_adapter_rejects_wrong_resource_type():
    client = FakeClient()
    adapter = NotionPublicApiAdapter(client)
    resource = NotionResourceRef("tenant-a", "workspace-a", "block", "block-1")

    with pytest.raises(ValueError, match="resource type"):
        adapter.execute(
            _operation("provider.notion.pages.retrieve"),
            context=_context(),
            resource=resource,
        )
    assert client.calls == []


def test_public_api_adapter_requires_explicit_path_parameters_without_resource():
    client = FakeClient()
    adapter = NotionPublicApiAdapter(client)
    with pytest.raises(PermissionError, match="workspace-bound NotionResourceRef"):
        adapter.execute(
            _operation("provider.notion.pages.retrieve"),
            context=_context(),
        )
    assert client.calls == []



def _write_context():
    return NotionOperationContext(
        tenant_id="tenant-a",
        workspace_id="workspace-a",
        actor_id="writer",
        credential_ref=CredentialRef(
            "notion-ref",
            "tenant-a",
            "notion",
            ("insert_content", "read_content"),
        ),
        correlation_id="write-corr",
        permission_scopes=("notion.pages.write", "notion.pages.read"),
        approval_ref="approval-1",
    )


def test_page_create_requires_successful_read_back():
    expected = {
        "parent": {"page_id": "parent-page"},
        "properties": {"Name": {"title": []}},
    }
    client = FakeClient(
        [
            NotionApiResponse(200, {"id": "page-new", "object": "page"}, request_id="write-1"),
            NotionApiResponse(
                200,
                {
                    "id": "page-new",
                    "parent": expected["parent"],
                    "properties": expected["properties"],
                },
                request_id="read-1",
            ),
        ]
    )
    adapter = NotionPublicApiAdapter(client)

    result = adapter.execute(
        _operation("provider.notion.pages.create"),
        context=_write_context(),
        payload=expected,
    )

    assert result.read_back_verified is True
    assert result.read_back_request_id == "read-1"
    assert len(client.calls) == 2
    assert client.calls[1][0].capability_id == "provider.notion.pages.retrieve"


def test_page_create_read_back_mismatch_is_not_reported_as_success():
    client = FakeClient(
        [
            NotionApiResponse(200, {"id": "page-new", "object": "page"}),
            NotionApiResponse(
                200,
                {"id": "page-new", "properties": {"Name": {"title": []}}},
            ),
        ]
    )
    adapter = NotionPublicApiAdapter(client)

    with pytest.raises(NotionVerificationError, match="read-back mismatch"):
        adapter.execute(
            _operation("provider.notion.pages.create"),
            context=_write_context(),
            payload={"parent": {"page_id": "parent-page"}},
        )
