"""Composition root for the governed Notion provider runtime."""

from __future__ import annotations

from dataclasses import dataclass

from ois.infrastructure.source_gateway.gateway import SourceGateway
from ois.infrastructure.source_gateway.manager import CredentialAuthManager
from ois.integration.spine import OISSpine

from .adapter import NotionPublicApiAdapter
from .agent_skills import NotionAgentSkillsClient
from .approval import NotionApprovalVerifier
from .capabilities import NotionOperationContextResolver, build_notion_spine
from .client import NotionApiClient, NotionTransport
from .contracts import NotionProviderConfig
from .source import NotionWorkspaceSource


@dataclass(frozen=True)
class NotionProviderRuntime:
    config: NotionProviderConfig
    client: NotionApiClient
    adapter: NotionPublicApiAdapter
    skills: NotionAgentSkillsClient
    source: NotionWorkspaceSource
    spine: OISSpine


def build_notion_provider_runtime(
    *,
    config: NotionProviderConfig,
    auth_manager: CredentialAuthManager | None = None,
    gateway: SourceGateway | None = None,
    approval_verifier: NotionApprovalVerifier | None = None,
    transport: NotionTransport | None = None,
    context_resolver: NotionOperationContextResolver | None = None,
) -> NotionProviderRuntime:
    """Compose the Public API, Agent Skills, source ingestion and OIS Spine."""
    client = NotionApiClient(
        config=config,
        auth_manager=auth_manager,
        gateway=gateway,
        approval_verifier=approval_verifier,
        transport=transport,
    )
    adapter = NotionPublicApiAdapter(client)
    skills = NotionAgentSkillsClient(client)
    source = NotionWorkspaceSource(config=config)
    spine = build_notion_spine(
        adapter,
        context_resolver=context_resolver,
        skills_client=skills,
    )
    return NotionProviderRuntime(
        config=config,
        client=client,
        adapter=adapter,
        skills=skills,
        source=source,
        spine=spine,
    )
