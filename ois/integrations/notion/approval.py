"""Exact, tenant-scoped, single-use approval verification for Notion mutations."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from threading import RLock
from typing import Any, Protocol
from uuid import UUID, uuid4

from ois.autonomy.approvals import ApprovalRequest
from ois.autonomy.events import EventEnvelope

from .contracts import NOTION_PROVIDER_ID, NOTION_SOURCE_ID, NotionOperationContract


@dataclass(frozen=True)
class NotionApprovalBinding:
    approval_id: str
    tenant_id: str
    workspace_id: str
    capability_id: str
    operation_version: str
    resource_id: str
    payload_sha256: str
    expires_at: datetime
    approved: bool = True


class NotionApprovalVerifier(Protocol):
    def verify_and_consume(
        self,
        *,
        approval_id: str,
        tenant_id: str,
        workspace_id: str,
        operation: NotionOperationContract,
        resource_id: str,
        payload_sha256: str,
    ) -> bool: ...


class InMemoryNotionApprovalVerifier:
    """Thread-safe, single-use approval verifier for offline tests and local harnesses."""

    def __init__(self) -> None:
        self._grants: dict[str, NotionApprovalBinding] = {}
        self._consumed: set[str] = set()
        self._lock = RLock()

    def add_grant(self, grant: NotionApprovalBinding) -> None:
        with self._lock:
            if grant.approval_id in self._grants:
                raise ValueError("Notion approval grant already exists")
            self._grants[grant.approval_id] = grant

    def verify_and_consume(
        self,
        *,
        approval_id: str,
        tenant_id: str,
        workspace_id: str,
        operation: NotionOperationContract,
        resource_id: str,
        payload_sha256: str,
    ) -> bool:
        with self._lock:
            grant = self._grants.get(approval_id)
            if grant is None or approval_id in self._consumed:
                return False
            if not grant.approved or datetime.now(UTC) >= grant.expires_at:
                return False
            expected = (
                tenant_id,
                workspace_id,
                operation.capability_id,
                operation.version,
                resource_id,
                payload_sha256,
            )
            actual = (
                grant.tenant_id,
                grant.workspace_id,
                grant.capability_id,
                grant.operation_version,
                grant.resource_id,
                grant.payload_sha256,
            )
            if actual != expected:
                return False
            self._consumed.add(approval_id)
            return True


class PostgresNotionApprovalVerifier:
    """Consume a durable approved request bound to exact Notion operation intent."""

    def __init__(self, connection_factory: Callable[[], Any]) -> None:
        self._connect = connection_factory

    def verify_and_consume(
        self,
        *,
        approval_id: str,
        tenant_id: str,
        workspace_id: str,
        operation: NotionOperationContract,
        resource_id: str,
        payload_sha256: str,
    ) -> bool:
        try:
            parsed_approval_id = UUID(approval_id)
        except (TypeError, ValueError):
            return False
        if not re.fullmatch(r"[a-f0-9]{64}", payload_sha256):
            return False

        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT tenant_id, workspace_id, workflow_id, decision, expires_at,
                       event_payload, event_type, source_id, decided_at, decided_by
                FROM autonomous_approvals
                WHERE approval_id = %s
                FOR UPDATE
                """,
                (parsed_approval_id,),
            )
            row = cursor.fetchone()
            if row is None:
                connection.rollback()
                return False
            (
                approved_tenant,
                approved_workspace,
                workflow_id,
                decision,
                expires_at,
                event_payload,
                event_type,
                source_id,
                decided_at,
                decided_by,
            ) = row
            payload = (
                event_payload
                if isinstance(event_payload, Mapping)
                else json.loads(event_payload or "{}")
            )
            now = datetime.now(UTC)
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=UTC)
            valid = (
                str(approved_tenant) == tenant_id
                and str(approved_workspace) == workspace_id
                and workflow_id == "notion.provider.write"
                and decision == "approved"
                and expires_at > now
                and event_type == "notion.write.approval.requested"
                and source_id == NOTION_SOURCE_ID
                and decided_at is not None
                and decided_by is not None
                and payload.get("provider") == NOTION_PROVIDER_ID
                and payload.get("workspace_id") == workspace_id
                and payload.get("capability_id") == operation.capability_id
                and payload.get("operation_version") == operation.version
                and payload.get("resource_id") == resource_id
                and payload.get("payload_sha256") == payload_sha256
            )
            if not valid:
                connection.rollback()
                return False
            cursor.execute(
                """
                INSERT INTO notion_approval_consumptions
                    (approval_id, tenant_id, workspace_id, capability_id,
                     resource_id, payload_sha256, consumed_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (approval_id) DO NOTHING
                RETURNING approval_id
                """,
                (
                    parsed_approval_id,
                    tenant_id,
                    workspace_id,
                    operation.capability_id,
                    resource_id,
                    payload_sha256,
                    now,
                ),
            )
            consumed = cursor.fetchone() is not None
            if not consumed:
                connection.rollback()
                return False
            connection.commit()
            return True


class ApprovalRequestStore(Protocol):
    def create(self, request: ApprovalRequest) -> ApprovalRequest: ...


def create_notion_write_approval(
    store: ApprovalRequestStore,
    *,
    tenant_id: str,
    workspace_id: str,
    operation: NotionOperationContract,
    resource_id: str,
    payload_sha256: str,
    reason: str,
    ttl_seconds: int = 1800,
) -> ApprovalRequest:
    """Persist a pending approval containing only the exact operation binding."""
    if not operation.requires_approval or not operation.read_back:
        raise ValueError("operation is not an approval-gated Notion mutation")
    if not resource_id:
        raise ValueError("resource_id is required for a Notion write approval")
    if not re.fullmatch(r"[a-f0-9]{64}", payload_sha256):
        raise ValueError("payload_sha256 must be a lowercase SHA-256 digest")
    if ttl_seconds <= 0:
        raise ValueError("ttl_seconds must be positive")

    now = datetime.now(UTC)
    event_id = str(uuid4())
    event = EventEnvelope(
        event_id=event_id,
        tenant_id=tenant_id,
        workspace_id=workspace_id,
        event_type="notion.write.approval.requested",
        aggregate_id=resource_id,
        source_id=NOTION_SOURCE_ID,
        payload={
            "provider": NOTION_PROVIDER_ID,
            "workspace_id": workspace_id,
            "capability_id": operation.capability_id,
            "operation_version": operation.version,
            "resource_id": resource_id,
            "payload_sha256": payload_sha256,
        },
    )
    request = ApprovalRequest(
        approval_id=str(uuid4()),
        tenant_id=tenant_id,
        workspace_id=workspace_id,
        workflow_id="notion.provider.write",
        event_id=event_id,
        reason=reason,
        created_at=now,
        expires_at=now + timedelta(seconds=ttl_seconds),
        event=event,
    )
    return store.create(request)
