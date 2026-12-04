import pytest

from ois.infrastructure.source_adapters.bootstrap import build_application_source_adapter_registry
from ois.infrastructure.source_gateway.gateway import SourceResponse
from ois.integrations.notion.contracts import NotionApiResponse, NotionProviderConfig
from ois.integrations.notion.source import (
    NotionWorkspaceSource,
    notion_provider_config_from_environment,
)


class FakeNotionClient:
    def __init__(self, *, config, gateway):
        self.config = config
        self.gateway = gateway
        self.calls = []
        self.responses = []

    def request(self, operation, *, context, body):
        self.calls.append((operation, context, body))
        return self.responses.pop(0)


class FakeGateway:
    def __init__(self):
        self.requests = []

    def ingest(self, request):
        self.requests.append(request)
        return SourceResponse(True, f"evidence-{len(self.requests)}", "event", "hash")


def test_notion_source_config_defaults_to_disabled(monkeypatch):
    for key in (
        "NOTION_ENABLED",
        "NOTION_READ_ENABLED",
        "NOTION_WRITE_ENABLED",
        "NOTION_API_BASE_URL",
        "NOTION_API_VERSION",
        "NOTION_CREDENTIAL_REF",
    ):
        monkeypatch.delenv(key, raising=False)
    config = notion_provider_config_from_environment()
    assert config.enabled is False
    assert config.read_enabled is False
    assert config.write_enabled is False
    assert config.api_version == "2026-12-01"


def test_workspace_source_ingests_all_search_pages(monkeypatch):
    import ois.integrations.notion.source as source_module

    fake_client = FakeNotionClient(
        config=NotionProviderConfig(enabled=True, certificate_status="VERIFIED", read_enabled=True),
        gateway=None,
    )
    fake_client.responses = [
        NotionApiResponse(
            200,
            {
                "results": [
                    {"id": "page-1", "object": "page", "properties": {}},
                    {"id": "page-2", "object": "page", "properties": {}},
                ],
                "has_more": True,
                "next_cursor": "opaque-cursor",
            },
            request_id="req-1",
            has_more=True,
            next_cursor="opaque-cursor",
        ),
        NotionApiResponse(
            200,
            {"results": [{"id": "page-3", "object": "page"}], "has_more": False},
            request_id="req-2",
        ),
    ]
    monkeypatch.setattr(source_module, "NotionApiClient", lambda **kwargs: fake_client)
    gateway = FakeGateway()
    adapter = NotionWorkspaceSource(
        config=NotionProviderConfig(enabled=True, certificate_status="VERIFIED", read_enabled=True),
        page_size=2,
        search_query="engineering",
    )

    result = adapter.ingest(
        tenant_id="tenant-a",
        workspace_id="workspace-a",
        gateway=gateway,
        credential_id="notion-credential",
    )

    assert result.records == 3
    assert [request.source_record_id for request in gateway.requests] == [
        "page-1",
        "page-2",
        "page-3",
    ]
    assert fake_client.calls[0][2] == {"page_size": 2, "query": "engineering"}
    assert fake_client.calls[1][2]["start_cursor"] == "opaque-cursor"
    assert gateway.requests[0].provenance.provider == "notion"


def test_workspace_source_requires_a_credential_reference(monkeypatch):
    monkeypatch.delenv("NOTION_CREDENTIAL_REF", raising=False)
    adapter = NotionWorkspaceSource(
        config=NotionProviderConfig(enabled=True, certificate_status="VERIFIED", read_enabled=True)
    )
    with pytest.raises(PermissionError, match="credential reference"):
        adapter.ingest(
            tenant_id="tenant-a",
            workspace_id="workspace-a",
            gateway=FakeGateway(),
        )


def test_workspace_source_rejects_repeated_pagination_cursor(monkeypatch):
    import ois.integrations.notion.source as source_module

    fake_client = FakeNotionClient(
        config=NotionProviderConfig(enabled=True, certificate_status="VERIFIED", read_enabled=True),
        gateway=None,
    )
    repeated = NotionApiResponse(
        200,
        {"results": [], "has_more": True, "next_cursor": "same-cursor"},
        has_more=True,
        next_cursor="same-cursor",
    )
    fake_client.responses = [repeated, repeated]
    monkeypatch.setattr(source_module, "NotionApiClient", lambda **kwargs: fake_client)
    adapter = NotionWorkspaceSource(
        config=NotionProviderConfig(enabled=True, certificate_status="VERIFIED", read_enabled=True)
    )
    with pytest.raises(RuntimeError, match="repeated cursor"):
        adapter.ingest(
            tenant_id="tenant-a",
            workspace_id="workspace-a",
            gateway=FakeGateway(),
            credential_id="notion-credential",
        )



def test_notion_source_is_registered_but_certificate_gated():
    registry = build_application_source_adapter_registry()
    assert "notion.api.workspace" in registry.list()
    assert registry.spec("notion.api.workspace").enabled is False
    metadata = registry.conformance("notion.api.workspace")
    assert metadata is not None
    assert metadata.claim("POLICY").status == "UNKNOWN"
    assert metadata.claim("PRODUCTION VERIFICATION").status == "UNKNOWN"
