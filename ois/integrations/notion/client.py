"""Version-pinned Notion REST client with governed credentials and safe retries."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from time import sleep as default_sleep
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ois.infrastructure.source_gateway.auth import AuthRequest, AuthScheme, BearerAuth
from ois.infrastructure.source_gateway.gateway import SourceGateway
from ois.infrastructure.source_gateway.manager import CredentialAuthManager
from ois.kernel.types import SideEffectLevel

from .approval import NotionApprovalVerifier
from .contracts import (
    NOTION_PROVIDER_ID,
    NotionApiResponse,
    NotionOperationContext,
    NotionOperationContract,
    NotionProviderConfig,
    NotionResourceRef,
)


@dataclass(frozen=True)
class NotionTransportResponse:
    status_code: int
    headers: Mapping[str, str]
    body: bytes


class NotionTransport(Protocol):
    def send(
        self,
        *,
        url: str,
        method: str,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout_seconds: float,
        max_response_bytes: int,
    ) -> NotionTransportResponse: ...


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(
        self,
        req: Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> None:
        return None


class UrllibNotionTransport:
    """urllib transport that refuses redirects and bounds response reads."""

    def __init__(self) -> None:
        self._opener = build_opener(_NoRedirect())

    def send(
        self,
        *,
        url: str,
        method: str,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout_seconds: float,
        max_response_bytes: int,
    ) -> NotionTransportResponse:
        request = Request(url, data=body, headers=dict(headers), method=method)
        try:
            response = self._opener.open(request, timeout=timeout_seconds)
        except HTTPError as exc:
            response = exc
        except (URLError, TimeoutError, OSError):
            raise
        with response:
            raw = response.read(max_response_bytes + 1)
            return NotionTransportResponse(
                status_code=int(getattr(response, "status", response.code)),
                headers=dict(response.headers.items()),
                body=raw,
            )


class NotionApiError(RuntimeError):
    """Sanitized Notion API failure; never stores request credentials or raw bodies."""

    def __init__(
        self,
        status_code: int,
        code: str,
        request_id: str | None = None,
    ) -> None:
        self.status_code = status_code
        self.code = code
        self.request_id = request_id
        super().__init__(f"Notion API request failed: HTTP {status_code} ({code})")


class NotionApiClient:
    """Governed read client for Notion API operations.

    Mutation transport remains deliberately disabled until the exact approval
    verifier is injected by the OIS capability execution layer.
    """

    def __init__(
        self,
        *,
        config: NotionProviderConfig,
        auth_manager: CredentialAuthManager | None = None,
        gateway: SourceGateway | None = None,
        transport: NotionTransport | None = None,
        approval_verifier: NotionApprovalVerifier | None = None,
        sleep: Callable[[float], None] = default_sleep,
    ) -> None:
        parsed = urlsplit(config.api_base_url)
        if parsed.scheme != "https" or parsed.hostname != "api.notion.com":
            raise ValueError("Notion API base URL host must be api.notion.com over HTTPS")
        if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
            raise ValueError("Notion API base URL must not include a path, query or fragment")
        if (auth_manager is None) == (gateway is None):
            raise ValueError("provide exactly one of auth_manager or gateway")
        self._config = config
        self._auth_manager = auth_manager
        self._gateway = gateway
        self._approval_verifier = approval_verifier
        self._transport = transport or UrllibNotionTransport()
        self._sleep = sleep

    def request(
        self,
        operation: NotionOperationContract,
        *,
        context: NotionOperationContext,
        path_params: Mapping[str, str] | None = None,
        query: Mapping[str, object] | None = None,
        body: Mapping[str, Any] | None = None,
        raw_body: bytes | None = None,
        content_type: str = "application/json",
        resource: NotionResourceRef | None = None,
    ) -> NotionApiResponse:
        if not self._config.enabled:
            raise PermissionError("Notion provider is disabled")
        is_mutation = operation.side_effects is not SideEffectLevel.NONE
        if is_mutation:
            if not self._config.write_enabled:
                raise PermissionError("Notion write access is disabled")
            if not operation.requires_approval or not operation.read_back:
                raise PermissionError(
                    "Notion mutation contract is missing approval/read-back gates"
                )
            if not context.approval_ref:
                raise PermissionError("Notion mutation requires an approval reference")
            if self._approval_verifier is None:
                raise PermissionError("Notion approval verifier is not configured")
        elif not self._config.read_enabled:
            raise PermissionError("Notion read access is disabled")
        if self._config.scope is not None:
            self._config.scope.assert_matches(context.tenant_id, context.workspace_id)
        if resource is not None:
            resource.assert_scope(context.scope)
        missing_permissions = set(operation.permissions) - set(context.permission_scopes)
        if missing_permissions:
            raise PermissionError(
                "missing OIS permissions: " + ", ".join(sorted(missing_permissions))
            )
        missing_provider_scopes = set(operation.credential_scopes) - set(
            context.credential_ref.scopes
        )
        if missing_provider_scopes:
            raise PermissionError(
                "missing Notion connection capabilities: "
                + ", ".join(sorted(missing_provider_scopes))
            )

        resolved_path_params = dict(path_params or {})
        placeholders = re.findall(r"{([a-zA-Z0-9_]+)}", operation.endpoint)
        if placeholders and resource is None:
            raise PermissionError(
                "a tenant/workspace-bound NotionResourceRef is required for resource endpoints"
            )
        if resource is not None:
            if len(placeholders) != 1:
                raise ValueError("resource reference requires one endpoint path parameter")
            parameter = placeholders[0]
            expected_resource_types = {
                "page_id": {"page"},
                "block_id": {"block"},
                "data_source_id": {"data_source"},
                "plugin_id": {"plugin"},
                "skill_id": {"page", "skill"},
            }.get(parameter)
            if (
                expected_resource_types is not None
                and resource.resource_type not in expected_resource_types
            ):
                raise PermissionError("Notion resource type does not match endpoint")
            existing = resolved_path_params.get(parameter)
            if existing is not None and existing != resource.resource_id:
                raise PermissionError("Notion resource conflicts with the requested path")
            resolved_path_params[parameter] = resource.resource_id
        endpoint = self._format_endpoint(operation.endpoint, resolved_path_params)
        url = self._build_url(endpoint, query or {})
        if body is not None and raw_body is not None:
            raise ValueError("provide either JSON body or raw_body, not both")
        if raw_body is not None and not content_type.startswith("multipart/form-data; boundary="):
            raise ValueError("raw Notion uploads require multipart/form-data with a boundary")
        request_body_bytes = (
            raw_body
            if raw_body is not None
            else json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            if body is not None
            else b""
        )
        if is_mutation:
            target_resource_id = self._target_resource_id(
                resource=resource,
                path_params=path_params or {},
                body=body,
            )
            if not target_resource_id:
                raise PermissionError("Notion mutation approval must bind a target resource")
            payload_sha256 = self.compute_approval_digest(
                operation=operation,
                context=context,
                target_resource_id=target_resource_id,
                path_params=path_params or {},
                query=query or {},
                body=body,
                raw_body=raw_body,
            )
        auth_request = AuthRequest(
            method=operation.method,
            url=url,
            headers={
                "Accept": "application/json",
                "Content-Type": content_type,
                "Notion-Version": self._config.api_version,
                "User-Agent": "OIS-NCEP/0.1",
                "X-OIS-Correlation-ID": context.correlation_id,
            },
            body=request_body_bytes,
        )
        if self._auth_manager is not None:
            material = self._auth_manager.resolve(
                context.credential_ref,
                context.scope,
                required_scopes=operation.credential_scopes,
                expected_provider=NOTION_PROVIDER_ID,
            )
            authenticated = BearerAuth().apply(auth_request, material)
        else:
            assert self._gateway is not None
            authenticated = self._gateway.authenticate_request(
                auth_request,
                context.credential_ref,
                context.scope,
                AuthScheme.BEARER,
                required_scopes=operation.credential_scopes,
                expected_provider=NOTION_PROVIDER_ID,
            )
        if is_mutation:
            assert self._approval_verifier is not None
            approved = self._approval_verifier.verify_and_consume(
                approval_id=context.approval_ref or "",
                tenant_id=context.tenant_id,
                workspace_id=context.workspace_id,
                operation=operation,
                resource_id=target_resource_id,
                payload_sha256=payload_sha256,
            )
            if approved is not True:
                raise PermissionError(
                    "Notion mutation approval is invalid, stale, mismatched or consumed"
                )
        request_body = authenticated.body or None
        retryable_operation = (
            operation.idempotent and operation.side_effects is SideEffectLevel.NONE
        )
        last_response: NotionTransportResponse | None = None

        for attempt in range(operation.max_retries + 1):
            try:
                response = self._transport.send(
                    url=url,
                    method=operation.method,
                    headers=authenticated.headers,
                    body=request_body,
                    timeout_seconds=self._config.timeout_seconds,
                    max_response_bytes=self._config.max_response_bytes,
                )
            except (URLError, TimeoutError, OSError):
                if not retryable_operation or attempt >= operation.max_retries:
                    raise
                self._sleep(min(2**attempt, 10))
                continue

            if len(response.body) > self._config.max_response_bytes:
                raise NotionApiError(response.status_code, "response_too_large")
            last_response = response
            retry_after = self._retry_after(self._header(response.headers, "Retry-After"))
            if (
                response.status_code in {429, 500, 502, 503, 504, 529}
                and retryable_operation
                and attempt < operation.max_retries
            ):
                self._sleep(retry_after if retry_after is not None else min(2**attempt, 10))
                continue
            return self._normalize_response(response)

        if last_response is not None:
            return self._normalize_response(last_response)
        raise RuntimeError("Notion request ended without a response")

    @staticmethod
    def _target_resource_id(
        *,
        resource: NotionResourceRef | None,
        path_params: Mapping[str, str],
        body: Mapping[str, Any] | None,
    ) -> str | None:
        if resource is not None:
            return resource.resource_id
        if path_params:
            return next(iter(path_params.values()))
        parent = body.get("parent") if isinstance(body, Mapping) else None
        if isinstance(parent, Mapping):
            for key in ("page_id", "data_source_id", "database_id", "block_id"):
                if parent.get(key):
                    return str(parent[key])
        return None

    @staticmethod
    def compute_approval_digest(
        *,
        operation: NotionOperationContract,
        context: NotionOperationContext,
        target_resource_id: str,
        path_params: Mapping[str, str],
        query: Mapping[str, object],
        body: Mapping[str, Any] | None,
        raw_body: bytes | None,
    ) -> str:
        body_digest = hashlib.sha256(raw_body).hexdigest() if raw_body is not None else None
        canonical = {
            "provider": NOTION_PROVIDER_ID,
            "tenant_id": context.tenant_id,
            "workspace_id": context.workspace_id,
            "capability_id": operation.capability_id,
            "operation_version": operation.version,
            "method": operation.method,
            "endpoint": operation.endpoint,
            "target_resource_id": target_resource_id,
            "path_params": dict(sorted(path_params.items())),
            "query": query,
            "body": body,
            "raw_body_sha256": body_digest,
        }
        encoded = json.dumps(
            canonical,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    @staticmethod
    def _format_endpoint(endpoint: str, path_params: Mapping[str, str]) -> str:
        if not endpoint.startswith("/v1/") or "://" in endpoint:
            raise ValueError("Notion endpoint must be a relative /v1 path")
        formatted = endpoint
        for key, value in path_params.items():
            if not value or "/" in value:
                raise ValueError(f"invalid Notion path parameter: {key}")
            formatted = formatted.replace("{" + key + "}", quote(value, safe=""))
        if "{" in formatted or "}" in formatted or ".." in formatted:
            raise ValueError("Notion endpoint contains unresolved or unsafe path segments")
        return formatted

    def _build_url(self, endpoint: str, query: Mapping[str, object]) -> str:
        parsed = urlsplit(self._config.api_base_url)
        query_pairs: list[tuple[str, object]] = []
        for key, value in query.items():
            if isinstance(value, Sequence) and not isinstance(value, str | bytes):
                query_pairs.extend((key, item) for item in value)
            else:
                query_pairs.append((key, value))
        encoded_query = urlencode(query_pairs, doseq=True)
        return urlunsplit((parsed.scheme, parsed.netloc, endpoint, encoded_query, ""))

    @staticmethod
    def _header(headers: Mapping[str, str], name: str) -> str | None:
        target = name.lower()
        for key, value in headers.items():
            if key.lower() == target:
                return value
        return None

    @staticmethod
    def _retry_after(value: str | None) -> float | None:
        if not value:
            return None
        try:
            return max(0.0, float(value))
        except ValueError:
            try:
                date = parsedate_to_datetime(value)
                if date.tzinfo is None:
                    date = date.replace(tzinfo=UTC)
                return max(0.0, (date - datetime.now(UTC)).total_seconds())
            except (TypeError, ValueError, OverflowError):
                return None

    def _normalize_response(self, response: NotionTransportResponse) -> NotionApiResponse:
        request_id = self._header(response.headers, "x-request-id")
        payload: Mapping[str, Any] = {}
        if response.body:
            try:
                parsed = json.loads(response.body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise NotionApiError(
                    response.status_code,
                    "invalid_response_json",
                    request_id,
                ) from exc
            if not isinstance(parsed, Mapping):
                raise NotionApiError(response.status_code, "invalid_response_shape", request_id)
            payload = parsed
            request_id = request_id or (
                str(payload["request_id"]) if payload.get("request_id") else None
            )
        if not 200 <= response.status_code < 300:
            error_code = str(payload.get("code", "http_error"))
            raise NotionApiError(response.status_code, error_code, request_id)
        remaining = self._header(response.headers, "x-ratelimit-remaining")
        retry_after = self._retry_after(self._header(response.headers, "Retry-After"))
        return NotionApiResponse(
            status_code=response.status_code,
            payload=payload,
            request_id=request_id,
            next_cursor=(
                str(payload["next_cursor"])
                if payload.get("next_cursor") is not None
                else None
            ),
            has_more=bool(payload.get("has_more", False)),
            rate_limit_remaining=int(remaining) if remaining and remaining.isdigit() else None,
            retry_after_seconds=retry_after,
        )
