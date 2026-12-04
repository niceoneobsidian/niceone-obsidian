from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from ois.autonomy.approvals import InMemoryApprovalStore
from ois.infrastructure.source_gateway.credentials import CredentialRef, InMemoryCredentialResolver
from ois.infrastructure.source_gateway.manager import CredentialAuthManager
from ois.integrations.notion.approval import (
    InMemoryNotionApprovalVerifier,
    NotionApprovalBinding,
    PostgresNotionApprovalVerifier,
    create_notion_write_approval,
)
from ois.integrations.notion.client import NotionApiClient, NotionApiError, NotionTransportResponse
from ois.integrations.notion.contracts import NotionOperationContext, NotionProviderConfig
from ois.integrations.notion.registry import NOTION_OPERATIONS


class FakeTransport:
    def __init__(self):
        self.calls = []

    def send(self, **kwargs):
        self.calls.append(kwargs)
        return NotionTransportResponse(
            200,
            {"x-request-id": "write-1"},
            b'{"id":"page-new","object":"page"}',
        )


def _operation():
    return next(
        item.operation
        for item in NOTION_OPERATIONS
        if item.operation.capability_id == "provider.notion.pages.create"
    )


def _context(approval_id):
    return NotionOperationContext(
        tenant_id="tenant-a",
        workspace_id="workspace-a",
        actor_id="writer-agent",
        credential_ref=CredentialRef(
            "notion-token",
            "tenant-a",
            "notion",
            ("insert_content", "read_content"),
        ),
        correlation_id="write-correlation",
        permission_scopes=("notion.pages.write", "notion.pages.read"),
        approval_ref=approval_id,
    )


def _client(verifier, transport):
    return NotionApiClient(
        config=NotionProviderConfig(
            enabled=True,
            certificate_status="VERIFIED",
            read_enabled=True,
            write_enabled=True,
        ),
        auth_manager=CredentialAuthManager(
            InMemoryCredentialResolver({"notion-token": "secret-token"})
        ),
        transport=transport,
        approval_verifier=verifier,
    )


def test_approval_request_binds_tenant_workspace_capability_resource_and_digest():
    store = InMemoryApprovalStore()
    operation = _operation()
    digest = "a" * 64
    request = create_notion_write_approval(
        store,
        tenant_id="tenant-a",
        workspace_id="workspace-a",
        operation=operation,
        resource_id="parent-page",
        payload_sha256=digest,
        reason="Create the approved Notion page.",
    )
    assert request.workflow_id == "notion.provider.write"
    assert request.event is not None
    assert request.event.payload["provider"] == "notion"
    assert request.event.payload["capability_id"] == operation.capability_id
    assert request.event.payload["resource_id"] == "parent-page"
    assert request.event.payload["payload_sha256"] == digest


def test_in_memory_approval_verifier_is_exact_and_single_use():
    verifier = InMemoryNotionApprovalVerifier()
    operation = _operation()
    approval_id = str(uuid4())
    digest = "b" * 64
    verifier.add_grant(
        NotionApprovalBinding(
            approval_id=approval_id,
            tenant_id="tenant-a",
            workspace_id="workspace-a",
            capability_id=operation.capability_id,
            operation_version=operation.version,
            resource_id="parent-page",
            payload_sha256=digest,
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )
    )
    args = {
        "approval_id": approval_id,
        "tenant_id": "tenant-a",
        "workspace_id": "workspace-a",
        "operation": operation,
        "resource_id": "parent-page",
        "payload_sha256": digest,
    }
    assert verifier.verify_and_consume(**args) is True
    assert verifier.verify_and_consume(**args) is False


def test_in_memory_approval_verifier_rejects_scope_capability_and_digest_mismatch():
    verifier = InMemoryNotionApprovalVerifier()
    operation = _operation()
    approval_id = str(uuid4())
    verifier.add_grant(
        NotionApprovalBinding(
            approval_id=approval_id,
            tenant_id="tenant-a",
            workspace_id="workspace-a",
            capability_id=operation.capability_id,
            operation_version=operation.version,
            resource_id="parent-page",
            payload_sha256="c" * 64,
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )
    )
    assert verifier.verify_and_consume(
        approval_id=approval_id,
        tenant_id="tenant-b",
        workspace_id="workspace-a",
        operation=operation,
        resource_id="parent-page",
        payload_sha256="c" * 64,
    ) is False
    assert verifier.verify_and_consume(
        approval_id=approval_id,
        tenant_id="tenant-a",
        workspace_id="workspace-a",
        operation=operation,
        resource_id="parent-page",
        payload_sha256="d" * 64,
    ) is False


def test_api_client_consumes_exact_approval_before_mutation_and_blocks_replay():
    operation = _operation()
    approval_id = str(uuid4())
    context = _context(approval_id)
    body = {"parent": {"page_id": "parent-page"}, "properties": {"Name": {"title": []}}}
    transport = FakeTransport()
    verifier = InMemoryNotionApprovalVerifier()
    client = _client(verifier, transport)
    digest = client.compute_approval_digest(
        operation=operation,
        context=context,
        target_resource_id="parent-page",
        path_params={},
        query={},
        body=body,
        raw_body=None,
    )
    verifier.add_grant(
        NotionApprovalBinding(
            approval_id=approval_id,
            tenant_id="tenant-a",
            workspace_id="workspace-a",
            capability_id=operation.capability_id,
            operation_version=operation.version,
            resource_id="parent-page",
            payload_sha256=digest,
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )
    )

    response = client.request(operation, context=context, body=body)
    assert response.status_code == 200
    assert len(transport.calls) == 1
    with pytest.raises(PermissionError, match="consumed"):
        client.request(operation, context=context, body=body)
    assert len(transport.calls) == 1


def test_api_client_rejects_wrong_payload_even_when_approval_exists():
    operation = _operation()
    approval_id = str(uuid4())
    context = _context(approval_id)
    transport = FakeTransport()
    verifier = InMemoryNotionApprovalVerifier()
    client = _client(verifier, transport)
    verifier.add_grant(
        NotionApprovalBinding(
            approval_id=approval_id,
            tenant_id="tenant-a",
            workspace_id="workspace-a",
            capability_id=operation.capability_id,
            operation_version=operation.version,
            resource_id="parent-page",
            payload_sha256="e" * 64,
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )
    )
    with pytest.raises(PermissionError, match="mismatched"):
        client.request(
            operation,
            context=context,
            body={
                "parent": {"page_id": "parent-page"},
                "properties": {
                    "Name": {"title": [{"text": {"content": "changed"}}]}
                },
            },
        )
    assert transport.calls == []



class FakeCursor:
    def __init__(self, connection):
        self.connection = connection
        self.result = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, query, params):
        if "SELECT tenant_id" in query:
            self.result = self.connection.row
        elif "INSERT INTO notion_approval_consumptions" in query:
            if self.connection.consumed:
                self.result = None
            else:
                self.connection.consumed = True
                self.result = (params[0],)

    def fetchone(self):
        return self.result


class FakeConnection:
    def __init__(self, row):
        self.row = row
        self.consumed = False
        self.commits = 0
        self.rollbacks = 0

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


def test_postgres_approval_verifier_atomically_consumes_exact_approved_record():
    operation = _operation()
    approval_id = str(uuid4())
    digest = "f" * 64
    row = (
        "tenant-a",
        "workspace-a",
        "notion.provider.write",
        "approved",
        datetime.now(UTC) + timedelta(minutes=5),
        {
            "provider": "notion",
            "workspace_id": "workspace-a",
            "capability_id": operation.capability_id,
            "operation_version": operation.version,
            "resource_id": "parent-page",
            "payload_sha256": digest,
        },
        "notion.write.approval.requested",
        "notion.api.workspace",
        datetime.now(UTC),
        "approver-1",
    )
    connection = FakeConnection(row)
    verifier = PostgresNotionApprovalVerifier(lambda: connection)
    args = {
        "approval_id": approval_id,
        "tenant_id": "tenant-a",
        "workspace_id": "workspace-a",
        "operation": operation,
        "resource_id": "parent-page",
        "payload_sha256": digest,
    }
    assert verifier.verify_and_consume(**args) is True
    assert verifier.verify_and_consume(**args) is False
    assert connection.commits == 1


def test_postgres_approval_verifier_rejects_wrong_workspace_before_consumption():
    operation = _operation()
    row = (
        "tenant-a",
        "workspace-b",
        "notion.provider.write",
        "approved",
        datetime.now(UTC) + timedelta(minutes=5),
        {
            "provider": "notion",
            "workspace_id": "workspace-b",
            "capability_id": operation.capability_id,
            "operation_version": operation.version,
            "resource_id": "parent-page",
            "payload_sha256": "a" * 64,
        },
        "notion.write.approval.requested",
        "notion.api.workspace",
        datetime.now(UTC),
        "approver-1",
    )
    connection = FakeConnection(row)
    verifier = PostgresNotionApprovalVerifier(lambda: connection)
    assert verifier.verify_and_consume(
        approval_id=str(uuid4()),
        tenant_id="tenant-a",
        workspace_id="workspace-a",
        operation=operation,
        resource_id="parent-page",
        payload_sha256="a" * 64,
    ) is False
    assert connection.consumed is False



def test_mutation_transport_failure_is_not_retried():
    operation = _operation()
    approval_id = str(uuid4())
    context = _context(approval_id)
    body = {"parent": {"page_id": "parent-page"}, "properties": {"Name": {"title": []}}}
    verifier = InMemoryNotionApprovalVerifier()

    class ErrorTransport:
        def __init__(self):
            self.calls = 0

        def send(self, **kwargs):
            self.calls += 1
            return NotionTransportResponse(
                503,
                {"x-request-id": "write-failed"},
                b'{"code":"internal_server_error"}',
            )

    transport = ErrorTransport()
    client = _client(verifier, transport)
    digest = client.compute_approval_digest(
        operation=operation,
        context=context,
        target_resource_id="parent-page",
        path_params={},
        query={},
        body=body,
        raw_body=None,
    )
    verifier.add_grant(
        NotionApprovalBinding(
            approval_id=approval_id,
            tenant_id="tenant-a",
            workspace_id="workspace-a",
            capability_id=operation.capability_id,
            operation_version=operation.version,
            resource_id="parent-page",
            payload_sha256=digest,
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )
    )
    with pytest.raises(NotionApiError):
        client.request(operation, context=context, body=body)
    assert transport.calls == 1
