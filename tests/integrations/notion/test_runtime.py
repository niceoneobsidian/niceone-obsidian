from ois.infrastructure.source_gateway.credentials import InMemoryCredentialResolver
from ois.infrastructure.source_gateway.manager import CredentialAuthManager
from ois.integrations.notion.approval import InMemoryNotionApprovalVerifier
from ois.integrations.notion.contracts import NotionProviderConfig
from ois.integrations.notion.runtime import build_notion_provider_runtime


class FakeTransport:
    def send(self, **kwargs):
        raise AssertionError("disabled provider must not issue network requests")


def test_runtime_composition_wires_client_adapter_skills_source_and_spine():
    config = NotionProviderConfig()
    runtime = build_notion_provider_runtime(
        config=config,
        auth_manager=CredentialAuthManager(InMemoryCredentialResolver({})),
        approval_verifier=InMemoryNotionApprovalVerifier(),
        transport=FakeTransport(),
    )
    assert runtime.config is config
    assert runtime.adapter.provider_id == "notion"
    assert runtime.source.source_id == "notion.api.workspace"
    assert runtime.source.spec().enabled is False
    assert runtime.spine._capabilities.has("provider.notion.pages.retrieve", "1.0.0")


def test_runtime_composition_rejects_ambiguous_authentication_sources():
    with __import__("pytest").raises(ValueError, match="exactly one"):
        build_notion_provider_runtime(
            config=NotionProviderConfig(),
            auth_manager=CredentialAuthManager(InMemoryCredentialResolver({})),
            gateway=object(),
        )
