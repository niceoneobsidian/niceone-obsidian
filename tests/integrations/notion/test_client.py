import json

import pytest

from ois.infrastructure.source_gateway.auth import AuthRequest, AuthScheme
from ois.infrastructure.source_gateway.credentials import (
    CredentialRef,
    InMemoryCredentialResolver,
    TenantScope,
)
from ois.infrastructure.source_gateway.gateway import SourceGateway
from ois.infrastructure.source_gateway.manager import CredentialAuthManager
from ois.integrations.notion.client import (
    NotionApiClient,
    NotionApiError,
    NotionTransportResponse,
)
from ois.integrations.notion.contracts import (
    NotionOperationContext,
    NotionProviderConfig,
    NotionResourceRef,
)
from ois.integrations.notion.registry import NOTION_OPERATIONS


class FakeTransport:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def send(self, **kwargs):
        self.requests.append(kwargs)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def _client(
    transport,
    *,
    enabled=True,
    read_enabled=True,
    write_enabled=False,
    sleep=None,
    workspace="workspace-a",
):
    config = NotionProviderConfig(
        enabled=enabled,
        certificate_status="VERIFIED",
        read_enabled=read_enabled,
        write_enabled=write_enabled,
        tenant_id="tenant-a",
        workspace_id=workspace,
    )
    manager = CredentialAuthManager(
        InMemoryCredentialResolver({"notion-token": "secret-token"})
    )
    return NotionApiClient(
        config=config,
        auth_manager=manager,
        transport=transport,
        sleep=sleep or (lambda _: None),
    )


def _context(
    *,
    permissions=("notion.pages.read",),
    credential_scopes=("read_content",),
    workspace="workspace-a",
):
    return NotionOperationContext(
        tenant_id="tenant-a",
        workspace_id=workspace,
        actor_id="test-agent",
        credential_ref=CredentialRef("notion-token", "tenant-a", "notion", credential_scopes),
        correlation_id="correlation-1",
        permission_scopes=permissions,
    )


def _resource(page_id="page-1", workspace="workspace-a"):
    return NotionResourceRef("tenant-a", workspace, "page", page_id)


def _page_read():
    return next(
        item.operation
        for item in NOTION_OPERATIONS
        if item.operation.capability_id == "provider.notion.pages.retrieve"
    )


def _response(status=200, payload=None, headers=None):
    return NotionTransportResponse(
        status_code=status,
        headers=headers or {},
        body=json.dumps(payload or {"object": "page", "id": "page-1"}).encode(),
    )


def test_public_api_client_supports_source_gateway_authentication():
    transport = FakeTransport([_response()])
    gateway = SourceGateway(
        credentials=InMemoryCredentialResolver({"notion-token": "secret-token"})
    )
    config = NotionProviderConfig(
        enabled=True,
        certificate_status="VERIFIED",
        read_enabled=True,
        tenant_id="tenant-a",
        workspace_id="workspace-a",
    )
    client = NotionApiClient(config=config, gateway=gateway, transport=transport)
    client.request(
        _page_read(),
        context=_context(),
        resource=_resource(),
        path_params={"page_id": "page-1"},
    )
    assert transport.requests[0]["headers"]["Authorization"] == "Bearer secret-token"


def test_public_api_client_pins_version_and_uses_scoped_bearer_credential():
    transport = FakeTransport([_response(headers={"x-request-id": "req-1"})])
    client = _client(transport)

    result = client.request(
        _page_read(),
        context=_context(),
        path_params={"page_id": "page-1"},
        resource=_resource(),
    )

    request = transport.requests[0]
    assert request["headers"]["Notion-Version"] == "2026-12-01"
    assert request["headers"]["Authorization"] == "Bearer secret-token"
    assert request["url"] == "https://api.notion.com/v1/pages/page-1"
    assert result.request_id == "req-1"
    assert result.payload["id"] == "page-1"


def test_public_api_client_encodes_query_values_and_keeps_cursor_opaque():
    transport = FakeTransport([
        _response(
            payload={
                "object": "list",
                "results": [],
                "next_cursor": "OpaqueCursor_123",
                "has_more": True,
            }
        )
    ])
    client = _client(transport)
    result = client.request(
        _page_read(),
        context=_context(),
        path_params={"page_id": "page-1"},
        query={"filter_properties": ["title", "Status"]},
        resource=_resource(),
    )
    assert "filter_properties=title" in transport.requests[0]["url"]
    assert "filter_properties=Status" in transport.requests[0]["url"]
    assert result.next_cursor == "OpaqueCursor_123"
    assert result.has_more is True


def test_disabled_provider_and_read_mode_fail_before_network():
    transport = FakeTransport([])
    disabled = _client(transport, enabled=False, read_enabled=False)
    with pytest.raises(PermissionError, match="disabled"):
        disabled.request(_page_read(), context=_context())
    with pytest.raises(ValueError, match="at least one operation mode"):
        _client(transport, read_enabled=False)
    assert transport.requests == []


def test_missing_ois_permission_and_provider_capability_fail_closed():
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(PermissionError, match="missing OIS permissions"):
        client.request(_page_read(), context=_context(permissions=()))
    with pytest.raises(PermissionError, match="missing Notion connection capabilities"):
        client.request(_page_read(), context=_context(credential_scopes=()))
    assert transport.requests == []


def test_cross_workspace_context_is_rejected_before_provider_io():
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(PermissionError, match="tenant/workspace scope"):
        client.request(_page_read(), context=_context(workspace="workspace-b"))
    assert transport.requests == []


def test_rate_limit_retries_only_idempotent_read_and_honors_retry_after():
    transport = FakeTransport([
        _response(429, {"code": "rate_limited"}, {"Retry-After": "3"}),
        _response(200, {"object": "page", "id": "page-1"}),
    ])
    sleeps = []
    client = _client(transport, sleep=sleeps.append)
    result = client.request(
        _page_read(),
        context=_context(),
        path_params={"page_id": "page-1"},
        resource=_resource(),
    )
    assert result.status_code == 200
    assert len(transport.requests) == 2
    assert sleeps == [3.0]


def test_authentication_and_provider_errors_are_sanitized():
    transport = FakeTransport([
        _response(401, {"code": "unauthorized", "message": "secret-token must not leak"})
    ])
    client = _client(transport)
    with pytest.raises(NotionApiError) as caught:
        client.request(
            _page_read(),
            context=_context(),
            path_params={"page_id": "page-1"},
            resource=_resource(),
        )
    assert caught.value.status_code == 401
    assert caught.value.code == "unauthorized"
    assert "secret-token" not in str(caught.value)


def test_mutations_are_rejected_until_approval_verifier_is_integrated():
    transport = FakeTransport([])
    client = _client(transport, write_enabled=True)
    create = next(
        item.operation
        for item in NOTION_OPERATIONS
        if item.operation.capability_id == "provider.notion.pages.create"
    )
    with pytest.raises(PermissionError, match="approval verifier"):
        client.request(
            create,
            context=_context(permissions=("notion.pages.write", "notion.pages.read")),
        )
    assert transport.requests == []


def test_oversized_and_invalid_json_responses_fail_closed():
    oversized = NotionTransportResponse(200, {}, b"x" * 10_000_001)
    client = _client(FakeTransport([oversized]))
    with pytest.raises(NotionApiError, match="response_too_large"):
        client.request(
            _page_read(),
            context=_context(),
            path_params={"page_id": "page-1"},
            resource=_resource(),
        )

    malformed = NotionTransportResponse(200, {}, b"{not-json")
    client = _client(FakeTransport([malformed]))
    with pytest.raises(NotionApiError, match="invalid_response_json"):
        client.request(
            _page_read(),
            context=_context(),
            resource=_resource(),
            path_params={"page_id": "page-1"},
        )


def test_path_parameters_cannot_escape_endpoint():
    client = _client(FakeTransport([]))
    with pytest.raises(ValueError, match="invalid Notion path parameter"):
        client.request(
        _page_read(),
        context=_context(),
        resource=_resource("../secret"),
    )



def test_source_gateway_rejects_wrong_provider_and_missing_connection_capability():
    gateway = SourceGateway(
        credentials=InMemoryCredentialResolver({"notion-token": "secret-token"})
    )
    request = AuthRequest(
        method="GET",
        url="https://api.notion.com/v1/pages/page-1",
        headers={},
    )
    credential = CredentialRef(
        "notion-token",
        "tenant-a",
        "notion",
        ("read_content",),
    )
    with pytest.raises(PermissionError, match="expected provider"):
        gateway.authenticate_request(
            request,
            credential,
            TenantScope("tenant-a", "workspace-a"),
            AuthScheme.BEARER,
            expected_provider="github",
        )
    with pytest.raises(PermissionError, match="missing required scopes"):
        gateway.authenticate_request(
            request,
            credential,
            TenantScope("tenant-a", "workspace-a"),
            AuthScheme.BEARER,
            required_scopes=("update_content",),
            expected_provider="notion",
        )
