"""Executable Notion capabilities for the canonical OIS Spine."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from ois.infrastructure.source_gateway.credentials import CredentialRef
from ois.integration.spine import OISSpine, SpineRequest
from ois.kernel.contracts import CapabilityContract, InvocationRequest, InvocationResult
from ois.kernel.policy import DefaultPolicyEngine
from ois.kernel.types import InvocationStatus, RiskLevel
from ois.registries.core import CapabilityRegistry

from .adapter import NotionPublicApiAdapter
from .agent_skills import NotionAgentSkillsClient, PreparedSkillUpload
from .contracts import NotionOperationContext, NotionResourceRef
from .registry import NOTION_OPERATIONS, NotionOperationDescriptor


class NotionOperationContextResolver(Protocol):
    def resolve(self, request: InvocationRequest) -> NotionOperationContext: ...


class ExecutionMetadataNotionContextResolver:
    """Resolve trusted workspace and credential context supplied by the OIS caller."""

    def resolve(self, request: InvocationRequest) -> NotionOperationContext:
        metadata = request.execution.metadata
        credential_value = metadata.get("notion_credential_ref")
        if isinstance(credential_value, CredentialRef):
            credential_ref = credential_value
        elif isinstance(credential_value, Mapping):
            credential_ref = CredentialRef(
                credential_id=str(credential_value.get("credential_id", "")),
                tenant_id=str(credential_value.get("tenant_id", "")),
                provider=str(credential_value.get("provider", "")),
                scopes=tuple(str(scope) for scope in credential_value.get("scopes", ())),
            )
        else:
            raise PermissionError("trusted Notion credential reference is missing")
        workspace_id = str(metadata.get("notion_workspace_id", ""))
        actor_id = str(metadata.get("actor_id", ""))
        permissions = metadata.get("notion_permission_scopes", ())
        if not isinstance(permissions, (tuple, list, set, frozenset)):
            raise PermissionError("trusted Notion permission scope context is invalid")
        approval_ref = request.input.get("approval_ref")
        return NotionOperationContext(
            tenant_id=request.execution.identity.tenant_id,
            workspace_id=workspace_id,
            actor_id=actor_id,
            credential_ref=credential_ref,
            correlation_id=request.invocation_id,
            permission_scopes=tuple(str(scope) for scope in permissions),
            approval_ref=str(approval_ref) if approval_ref else None,
        )


class NotionOperationCapability:
    """Kernel capability wrapper; all provider calls pass through the Notion adapter."""

    def __init__(
        self,
        descriptor: NotionOperationDescriptor,
        adapter: NotionPublicApiAdapter,
        context_resolver: NotionOperationContextResolver,
        skills_client: NotionAgentSkillsClient | None = None,
    ) -> None:
        self._descriptor = descriptor
        self._adapter = adapter
        self._context_resolver = context_resolver
        self._skills_client = skills_client

    @property
    def contract(self) -> CapabilityContract:
        return self._descriptor.capability

    def invoke(self, request: InvocationRequest) -> InvocationResult:
        operation = self._descriptor.operation
        if request.capability_id != operation.capability_id:
            return self._failed(request, "capability identity mismatch")
        try:
            context = self._context_resolver.resolve(request)
            raw_resource = request.input.get("resource")
            resource = self._resource_ref(raw_resource)
            payload = request.input.get("payload")
            query = request.input.get("query")
            path_params = request.input.get("path_params")
            if payload is not None and not isinstance(payload, Mapping):
                raise ValueError("Notion payload must be an object")
            if query is not None and not isinstance(query, Mapping):
                raise ValueError("Notion query must be an object")
            if path_params is not None and not isinstance(path_params, Mapping):
                raise ValueError("Notion path_params must be an object")
            if path_params is not None and not all(
                isinstance(key, str) and isinstance(value, str)
                for key, value in path_params.items()
            ):
                raise ValueError("Notion path_params keys and values must be strings")

            if operation.capability_id == "provider.notion.agent_skills.upload":
                if self._skills_client is None:
                    raise PermissionError("Notion Agent Skills upload client is not configured")
                prepared = request.input.get("prepared_upload")
                if not isinstance(prepared, PreparedSkillUpload):
                    raise ValueError("prepared_skill_upload is required for Agent Skills upload")
                response = self._skills_client.upload_skill(prepared, context=context)
            else:
                response = self._adapter.execute(
                    operation,
                    context=context,
                    resource=resource,
                    payload=payload,
                    query=query,
                    path_params=path_params,
                )
            if operation.read_back and not response.read_back_verified:
                raise RuntimeError("Notion mutation did not pass read-back verification")
            safe_payload = dict(response.payload)
            if "url" in safe_payload:
                safe_payload["url"] = "[redacted temporary signed URL]"
            return InvocationResult(
                invocation_id=request.invocation_id,
                capability_id=request.capability_id,
                status=InvocationStatus.SUCCEEDED,
                output={
                    "provider": "notion",
                    "payload": safe_payload,
                    "read_back_verified": response.read_back_verified,
                },
                metadata={
                    "provider_request_id": response.request_id,
                    "read_back_request_id": response.read_back_request_id,
                    "source_id": "notion.api.workspace",
                },
            )
        except Exception as exc:
            return InvocationResult(
                invocation_id=request.invocation_id,
                capability_id=request.capability_id,
                status=InvocationStatus.FAILED,
                error={
                    "type": type(exc).__name__,
                    "message": "Notion operation was denied or could not be verified",
                },
            )

    @staticmethod
    def _resource_ref(value: Any) -> NotionResourceRef | None:
        if value is None:
            return None
        if isinstance(value, NotionResourceRef):
            return value
        if isinstance(value, Mapping):
            return NotionResourceRef(
                tenant_id=str(value.get("tenant_id", "")),
                workspace_id=str(value.get("workspace_id", "")),
                resource_type=str(value.get("resource_type", "")),
                resource_id=str(value.get("resource_id", "")),
            )
        raise ValueError("Notion resource reference is invalid")

    @staticmethod
    def _failed(request: InvocationRequest, message: str) -> InvocationResult:
        return InvocationResult(
            invocation_id=request.invocation_id,
            capability_id=request.capability_id,
            status=InvocationStatus.FAILED,
            error={"type": "NotionCapabilityError", "message": message},
        )


def build_notion_runtime_capability_registry(
    adapter: NotionPublicApiAdapter,
    context_resolver: NotionOperationContextResolver | None = None,
    skills_client: NotionAgentSkillsClient | None = None,
) -> CapabilityRegistry:
    """Register executable Notion capabilities in the OIS kernel registry."""
    resolver = context_resolver or ExecutionMetadataNotionContextResolver()
    registry = CapabilityRegistry()
    for descriptor in NOTION_OPERATIONS:
        registry.register(
            NotionOperationCapability(
                descriptor,
                adapter,
                resolver,
                skills_client,
            )
        )
    return registry


def build_notion_spine(
    adapter: NotionPublicApiAdapter,
    context_resolver: NotionOperationContextResolver | None = None,
    skills_client: NotionAgentSkillsClient | None = None,
    policy: DefaultPolicyEngine | None = None,
) -> OISSpine:
    """Build an OIS Spine with the explicit Notion permission/risk boundary."""
    allowed_permissions = {
        permission
        for descriptor in NOTION_OPERATIONS
        for permission in descriptor.capability.permissions
    }
    return OISSpine(
        build_notion_runtime_capability_registry(
            adapter,
            context_resolver=context_resolver,
            skills_client=skills_client,
        ),
        policy=policy
        or DefaultPolicyEngine(
            allowed_permissions=allowed_permissions,
            maximum_risk=RiskLevel.HIGH,
        ),
    )


def submit_notion_operation(
    spine: OISSpine,
    *,
    capability_id: str,
    tenant_id: str,
    input: Mapping[str, Any],
    metadata: Mapping[str, Any],
    objective: str,
    invocation_id: str | None = None,
) -> Any:
    """Submit one canonical Notion operation through the OIS Spine."""
    return spine.submit(
        SpineRequest(
            objective=objective,
            capability_id=capability_id,
            capability_version="1.0.0",
            tenant_id=tenant_id,
            input=input,
            workflow_id="notion.provider",
            workflow_version="1.0",
            metadata=metadata,
        ),
        invocation_id=invocation_id,
    )
