import pytest

from ois.integrations.notion.contracts import NotionProviderConfig
from ois.integrations.notion.source import notion_provider_config_from_environment


def test_environment_cannot_enable_notion_while_certificate_is_disabled(monkeypatch):
    monkeypatch.setenv("NOTION_ENABLED", "true")
    monkeypatch.setenv("NOTION_READ_ENABLED", "true")
    monkeypatch.setenv("NOTION_WRITE_ENABLED", "false")

    with pytest.raises(PermissionError, match="certificate is not VERIFIED"):
        notion_provider_config_from_environment()


def test_verified_certificate_allows_explicit_test_configuration():
    config = NotionProviderConfig(
        enabled=True,
        certificate_status="VERIFIED",
        read_enabled=True,
    )
    assert config.enabled is True
    assert config.read_enabled is True
