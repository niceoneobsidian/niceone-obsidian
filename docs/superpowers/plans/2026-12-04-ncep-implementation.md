# NCEP Notion Capability Extension Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement a governed Notion provider in OIS with a Notion Public API adapter, Agent Skills/Plugin API support, ChatGPT MCP runtime compatibility manifest, scoped authorization and evidence-backed tests.

**Architecture:** Public API operations execute through OIS capability contracts, policy, approval, credential resolution and evidence. ChatGPT-hosted MCP operations remain host-side and are represented by a dated schema/availability manifest. Source ingestion uses SourceAdapterRegistry; provider CRUD and skill operations use kernel capabilities rather than weakening the read-only ProviderExecutionPath.

**Tech Stack:** Python 3.12+, standard-library HTTP transport unless an existing shared transport is verified, pytest, Pydantic where existing schemas require it, OIS Kernel/registries/source gateway, Notion API version 2026-12-01.

**Spec:** `docs/superpowers/specs/2026-12-04-ncep-design.md`

## Implementation Status — 2026-12-04

**Tracking:** [Issue #270](https://github.com/niceoneobsidian/niceone-obsidian/issues/270) · [Draft PR #271](https://github.com/niceoneobsidian/niceone-obsidian/pull/271)

- **WP1 contracts/registries:** implemented in `ois/integrations/notion/contracts.py` and `registry.py`; provider source/tool/capability registration is wired through OIS registries. Offline tests are present.
- **WP2 Public API/source:** implemented in `client.py`, `adapter.py`, and `source.py`; request version is pinned to 2026-12-01, credentials are provider/tenant/workspace scoped, and resource IDs require `NotionResourceRef`.
- **WP3 Agent Skills/Plugins:** read/list/download routes and safe archive handling are implemented. Skill upload uses a deterministic prepared archive, exact approval digest, and version_id read-back.
- **WP4 ChatGPT MCP:** dated 79-schema manifest and two 72-entry workspace access snapshots are committed. Twelve schema names are unlisted in the access map; five access-map entries have no matching schema and are preserved separately.
- **WP5 authorization/verification:** exact single-use approval verifier, Postgres consumption ledger migration, OIS Spine runtime capabilities, certificate gate and mutation read-back are implemented.
- **WP6 offline tests:** tests are present for contracts, registry, client, adapter, source, Agent Skills, approvals, OIS Spine and runtime composition. CI results are pending/being reconciled; do not mark the package complete until green checks are confirmed.
- **WP7 disposable workspace tests:** not implemented; no live Notion workspace was accessed.
- **WP8 certificate/release:** no certificate status transition or provider activation has occurred. Notion remains `DISABLED_GATED`.

The draft PR is intentionally not merge-ready. Do not merge or enable provider flags until all offline, security, CI and disposable-workspace gates pass.

## Global Constraints

- Keep `NOTION_ENABLED=false`, `NOTION_READ_ENABLED=false`, and `NOTION_WRITE_ENABLED=false` in `.env.example`.
- Use `Notion-Version: 2026-12-01` by default; endpoint-specific overrides require documented official API evidence and tests.
- Provider ID is `notion`; canonical source ID is `notion.api.workspace`.
- Never weaken `ProviderExecutionPath`'s read-only invariant.
- Use `OISSpine`, `CapabilityRegistry`, `ToolRegistry`, `SourceAdapterRegistry`, `CredentialAuthManager`, policy, approval and evidence boundaries.
- Every mutation requires exact approval binding to tenant, workspace, capability, target resource and canonical payload digest.
- Mutations have zero automatic transport retries; ambiguous outcomes require read-back reconciliation.
- ChatGPT-hosted MCP schemas are host-only and must not be treated as backend-callable.
- No live credentials or workspace writes in default CI.
- Do not promote the provider certificate to `VERIFIED` without live, security, CI and review evidence.
- Preserve OIS/OSIS independence and GitHub as source of truth for engineering state.
- Map controls CORE-AUTH-001, CORE-SCOPE-001, CORE-SEC-001, CORE-TEST-001, CORE-EVID-001, CORE-REC-001 and CORE-REV-001 from NUEGS.

## Review Focus

- Wrong tenant/workspace or a resource ID from another workspace must be denied before provider I/O.
- A Notion 504 after a mutation is ambiguous and must not trigger blind retry or duplicate creation.
- API-version drift or an endpoint that rejects 2026-12-01 must fail explicitly rather than silently falling back.
- A signed skill/plugin archive URL may expire and must never be logged or persisted as durable state.
- MCP schema exposure does not imply entitlement; plan-required/full-version-required/limited states must survive manifest generation.

---

### Task 1: Canonical provider, source, capability and tool contracts

**Files:**
- Create: `ois/integrations/notion/__init__.py`
- Create: `ois/integrations/notion/contracts.py`
- Create: `ois/integrations/notion/registry.py`
- Modify: `ois/infrastructure/source_adapters/bootstrap.py`
- Modify: `ois/integrations/provider_tools.py`
- Test: `tests/integrations/notion/test_contracts.py`
- Test: `tests/integrations/notion/test_registry.py`

**Interfaces:**
- Produces: `NotionProviderConfig`, `NotionResourceRef`, `NotionOperationContext`, `NotionOperationContract`, `NotionApiResponse`, `NotionProviderAdapter`.
- Produces: `NOTION_PROVIDER_ID = "notion"`, `NOTION_SOURCE_ID = "notion.api.workspace"`, `build_notion_capability_registry(...) -> CapabilityRegistry`, `build_notion_tool_registry() -> ToolRegistry`.
- Consumes: `CapabilityContract`, `ToolContract`, `SourceSpec`, `SourceAdapterRegistry`, `ProviderConformanceMetadata`.

- [ ] Step 1: Write failing tests for provider/source IDs, config validation, immutable resource/context contracts, duplicate registration and tool/capability contract parity.
- [ ] Step 2: Run `pytest tests/integrations/notion/test_contracts.py tests/integrations/notion/test_registry.py -q`; expected: FAIL because the Notion package/contracts are absent.
- [ ] Step 3: Implement the typed contracts and registry builder. Keep source ingestion separate from capability operations.
- [ ] Step 4: Run the same test command; expected: PASS.
- [ ] Step 5: Commit `feat(notion): define canonical provider and capability contracts`.

### Task 2: Public API client and read operations

**Files:**
- Create: `ois/integrations/notion/client.py`
- Create: `ois/integrations/notion/source.py`
- Create: `ois/integrations/notion/capabilities.py`
- Modify: `ois/infrastructure/source_gateway/manager.py` only if required to thread `required_scopes` and `expected_provider` through `authenticate`.
- Test: `tests/integrations/notion/test_client.py`
- Test: `tests/integrations/notion/test_source.py`

**Interfaces:**
- `NotionApiClient.request(method: str, path: str, *, query: Mapping[str, object] | None, body: Mapping[str, object] | None, credential_ref: CredentialRef, scope: TenantScope, required_scopes: tuple[str, ...], operation: NotionOperationContract) -> NotionApiResponse`.
- `NotionWorkspaceSource.source_id == NOTION_SOURCE_ID`; `ingest(*, tenant_id: str, workspace_id: str, gateway: SourceGateway, credential_id: str | None = None) -> AdapterResult`.
- Read capabilities implement `Capability.invoke(InvocationRequest) -> InvocationResult` and use the shared NotionApiClient.
- Consumes Task 1 contracts.

- [ ] Step 1: Write failing tests for version/header/base URL, auth injection, scope/provider/tenant rejection, timeout, opaque pagination, safe retries, 429 Retry-After and redacted errors.
- [ ] Step 2: Run `pytest tests/integrations/notion/test_client.py tests/integrations/notion/test_source.py -q`; expected: FAIL before implementation.
- [ ] Step 3: Implement an injectable standard-library transport, typed response/error handling, safe retry policy and Notion source ingestion. Only retry operations marked safe/idempotent.
- [ ] Step 4: Run the same test command; expected: PASS.
- [ ] Step 5: Commit `feat(notion): add versioned REST client and read source`.

### Task 3: Agent Skills and Agent Plugins API

**Files:**
- Create: `ois/integrations/notion/agent_skills.py`
- Create: `ois/integrations/notion/plugins.py`
- Test: `tests/integrations/notion/test_agent_skills.py`
- Test: `tests/integrations/notion/test_plugins.py`

**Interfaces:**
- `NotionAgentSkillsClient.list_plugins(...)` (`GET /v1/ai/plugins`), `get_plugin_directory(plugin_id, ...)` (`GET /v1/ai/plugins/{id}`), `get_skill_directory(skill_id, ...)` (`GET /v1/ai/skills/{id}`), and `upload_skill(skill_id, archive, ...)` (`POST /v1/ai/skills/{id}/upload`). No plugin upload route is documented; uploads replace an existing Skills page and must be approval-gated.
- `NotionPluginClient.list_plugins(...)`, `download_plugin(plugin_id, ...)`.
- Consumes Task 1 and Task 2 client contracts.

- [ ] Step 1: Write failing tests for plugin/skill response parsing, version IDs, signed URL expiry handling, archive size/type checks (20 MiB upload maximum), safe extraction, path traversal rejection, required SKILL.md `name`/`description` frontmatter, exact approval gating for replacement, and version_id read-back verification.
- [ ] Step 2: Run `pytest tests/integrations/notion/test_agent_skills.py tests/integrations/notion/test_plugins.py -q`; expected: FAIL.
- [ ] Step 3: Implement the official Agent Skills API routes, archive handling and explicit version contract. Do not infer upload success from HTTP 200 alone.
- [ ] Step 4: Run the same test command; expected: PASS.
- [ ] Step 5: Commit `feat(notion): integrate agent skills and plugin directories`.

### Task 4: ChatGPT MCP runtime compatibility manifest

**Files:**
- Create: `manifests/notion/chatgpt-runtime-mcp-2026-12-04.json`
- Create: `scripts/validate_notion_mcp_manifest.py`
- Test: `tests/integrations/notion/test_mcp_manifest.py`

**Interfaces:**
- Manifest contains exactly 79 observed tool definitions, TypeScript schema declarations, observed date, host-only execution boundary, and separate access maps for both workspaces.
- Validator checks uniqueness, non-empty schema, count, required provenance, valid access statuses and entitlement preservation.

- [ ] Step 1: Write failing tests for 79 unique tool entries, schema declaration presence, two workspace access maps, and preservation of available/limited/plan-required/full-version-required statuses.
- [ ] Step 2: Run `pytest tests/integrations/notion/test_mcp_manifest.py -q`; expected: FAIL.
- [ ] Step 3: Implement the schema manifest and deterministic validator. Redact connection identifiers and signed URLs; retain tool schema semantics and access restrictions.
- [ ] Step 4: Run the same test command; expected: PASS.
- [ ] Step 5: Commit `docs(notion): snapshot ChatGPT MCP schemas and entitlements`.

### Task 5: Provider-specific authorization and write capabilities

**Files:**
- Create: `ois/integrations/notion/approval.py`
- Modify: `ois/integrations/notion/capabilities.py`
- Modify: `ois/integrations/notion/registry.py`
- Modify: `ois/infrastructure/source_gateway/manager.py` if Task 2 did not already extend scope-aware authentication.
- Test: `tests/integrations/notion/test_authorization.py`
- Test: `tests/integrations/notion/test_write_capabilities.py`

**Interfaces:**
- `NotionApprovalVerifier.verify(*, request: InvocationRequest, operation: NotionOperationContract, payload_digest: str) -> bool`.
- Protected write capability requires an injected verifier; missing verifier fails closed.
- Write result includes provider request ID, OIS execution/invocation IDs, payload digest, approval reference and read-back verification outcome.

- [ ] Step 1: Write failing tests for missing/expired/replayed approval, wrong tenant/workspace, wrong capability/resource/digest, missing OIS scopes, provider mismatch and denied policy.
- [ ] Step 2: Run `pytest tests/integrations/notion/test_authorization.py tests/integrations/notion/test_write_capabilities.py -q`; expected: FAIL.
- [ ] Step 3: Implement exact approval binding and write capabilities for page create/update, block append, data-source update and skill upload. Require read-back comparison. Set mutation retries to zero.
- [ ] Step 4: Run the same test command; expected: PASS.
- [ ] Step 5: Commit `feat(notion): enforce scoped approval and verified writes`.

### Task 6: Offline contract, certificate and NUEGS conformance tests

**Files:**
- Modify: `config/integration-provider-certificate.json` only when concrete adapter/registry/test paths exist; keep status `DISABLED_GATED`.
- Modify: `manifests/provider_registration_backlog.json` when the source is registered; never use a placeholder adapter.
- Create: `docs/integrations/notion/nuegs-control-map.md`
- Create: `tests/integrations/notion/test_certificate.py`
- Modify: `.github/workflows/p0-conformance.yml` if required to run the new offline gates.

**Interfaces:**
- Control map records target revision, control ID, implementation path, test path, result and evidence limitations.
- Certificate references actual code and tests, not planned paths.

- [ ] Step 1: Write failing tests for provider inventory/backlog/registry consistency, disabled flags, certificate status rules and control-map references.
- [ ] Step 2: Run `pytest tests/integrations/notion/test_certificate.py -q`; expected: FAIL.
- [ ] Step 3: Implement certificate/backlog/control-map changes only where actual code and test evidence exists. Keep all environment flags false.
- [ ] Step 4: Run `pytest tests/integrations/notion/test_certificate.py -q` and `python scripts/verify_integration_certificate.py --strict`; expected: PASS.
- [ ] Step 5: Commit `test(notion): add provider evidence and governance conformance`.

### Task 7: Disposable-workspace integration tests

**Files:**
- Create: `tests/integrations/notion/test_live_disposable_workspace.py`
- Create: `docs/integrations/notion/disposable-workspace-runbook.md`
- Modify: `pyproject.toml` test markers only if required.

**Interfaces:**
- Live tests are marked `live` and skipped unless explicit `NOTION_LIVE_TEST_ENABLED=true`, a dedicated disposable workspace ID, and a dedicated credential reference are present.
- Read-only suite runs before any mutation suite. Mutation suite creates and verifies only test-owned resources.

- [ ] Step 1: Write failing/skipped-by-default tests for missing opt-in, missing credential, wrong workspace, read-only search/retrieve, page create/update/read-back, block append/read-back, and skill upload/version verification.
- [ ] Step 2: Run `pytest -m live tests/integrations/notion/test_live_disposable_workspace.py -q`; expected: SKIPPED without explicit live profile and credentials.
- [ ] Step 3: Implement test fixture/resource tagging, bounded cleanup of only test-owned resources, and runbook instructions.
- [ ] Step 4: Run offline tests and, only with a disposable workspace profile, the live test suite; record exact output and environment.
- [ ] Step 5: Commit `test(notion): add opt-in disposable workspace conformance`.

### Task 8: Final verification and certificate transition decision

**Files:**
- Review all Task 1–7 files and evidence.
- Modify: `config/integration-provider-certificate.json` only if the evidence supports a justified descriptive/status transition.
- Modify: `manifests/provider_registration_backlog.json` only to reflect actual registry membership.
- Create/update: `docs/integrations/notion/release-evidence.md`.

**Interfaces:**
- No provider activation is performed by this task.
- `DISABLED_GATED` remains the required status until live, security, CI and independent review gates are satisfied.
- Any later promotion requires a separate approved release decision.

- [ ] Step 1: Run full offline suite: `pytest -q`.
- [ ] Step 2: Run `ruff check .`, `mypy ois/integrations/notion`, `python scripts/verify_integration_certificate.py --strict` and the relevant P0 conformance workflow.
- [ ] Step 3: Run disposable-workspace read-only and protected-write suites under the dedicated opt-in profile.
- [ ] Step 4: Reconcile evidence against all seven NUEGS controls and review focus cases.
- [ ] Step 5: Obtain independent code review; fix critical/important findings using failing tests first.
- [ ] Step 6: Create a draft PR linked to issue #270. Do not merge or activate the provider without the separate review/release decision.

