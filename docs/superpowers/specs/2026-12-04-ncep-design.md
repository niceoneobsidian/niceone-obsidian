# NCEP — Notion Capability Extension Platform
## Architecture and implementation design

**Status:** Proposed design for review; implementation branch and tracking issue created  
**Date:** 2026-12-04  
**Owner:** OIS  
**Governance:** NUEGS Niceone Obsidian profile (currently proposed; adoption is not asserted)  
**Tracking:** https://github.com/niceoneobsidian/niceone-obsidian/issues/270  
**Branch:** `feat/ncep-notion-capability-extension`

## 1. Intent

Implement Notion as a governed provider in OIS, with two independent execution adapters: the Notion Public API adapter for OIS backend execution, and a ChatGPT-hosted MCP runtime compatibility contract for operations performed by the connected ChatGPT host. Both adapters map to canonical OIS capability intent, but they do not share credentials, process boundaries, availability, or assumed feature parity.

The integration must remain fail-closed. The current provider certificate declares Notion `DISABLED_GATED`; `.env.example` sets `NOTION_ENABLED=false`, `NOTION_READ_ENABLED=false`, `NOTION_WRITE_ENABLED=false`, and currently pins `2022-06-28`. Implementation does not itself authorize activation.

## 2. Goals

1. Define versioned provider, source, adapter, capability, tool, operation-context and result contracts.
2. Implement the Notion REST client with `Notion-Version: 2026-12-01`, explicit timeouts, bounded safe retries, pagination, rate-limit handling, redacted errors and tenant/workspace-bound credentials.
3. Implement page/content/data-source operations needed for the first supported OIS vertical slice.
4. Implement Notion Agent Skills and Agent Plugins directory operations: list, retrieve/download and upload where the official API supports the operation.
5. Preserve the 79 ChatGPT-hosted Notion MCP tool schemas as a dated compatibility manifest, including account-specific access-map statuses for both connected workspaces.
6. Route executable operations through OIS capability registration, policy, explicit approvals for writes, credential resolution, idempotency and evidence.
7. Verify writes by reading back the affected resource and comparing expected state.
8. Add deterministic offline tests and opt-in tests against a disposable Notion workspace.
9. Keep provider activation and certificate promotion evidence-gated.

## 3. Non-goals and anti-goals

- Do not make the ChatGPT-hosted Notion connector callable from arbitrary OIS processes.
- Do not silently add a third remote-MCP client adapter; that is a separate future capability.
- Do not make Notion a credential store or an authority for GitHub code, issues, PRs, CI or releases.
- Do not merge OIS and OSIS ownership or move OSIS social-domain records into OIS.
- Do not grant cross-workspace access merely because both workspace connections are visible in one ChatGPT session.
- Do not retry non-idempotent mutations after an ambiguous network failure.
- Do not set any `NOTION_*_ENABLED` flag to true as part of the default implementation.
- Do not promote the provider certificate to `VERIFIED` based on source files or offline tests alone.

## 4. Approaches considered

### A. Public API only
A direct REST adapter is callable from OIS services and can be tested/deployed independently. It cannot represent the existing ChatGPT-hosted connector's tool definitions, connection-specific entitlements or host-only operations. It does not satisfy the requested runtime compatibility surface.

### B. ChatGPT-hosted MCP only
This reuses the existing connected tools but is not an executable backend dependency available to arbitrary OIS processes. It also ties OIS execution to a host session and its plan/connection entitlements. It cannot replace the OIS Public API adapter.

### C. Dual adapter with canonical OIS contracts — selected
Use the Public API adapter for OIS-owned execution and a versioned, host-scoped manifest for ChatGPT MCP compatibility. Both map to canonical capability IDs where semantics match. Each adapter keeps its own auth, scope, feature-availability and error model. A future standalone Notion remote-MCP client, if required, is a third adapter with its own certification.

This is the selected approach because the user explicitly requested both the runtime-exposed Notion MCP tools and the Notion Public API.

## 5. Architecture and boundaries

### 5.1 Provider identity

- Provider ID: `notion`
- Canonical source ID: `notion.api.workspace`
- REST base URL: `https://api.notion.com`
- Default API version: `2026-12-01`
- Required request header: `Notion-Version: 2026-12-01`
- Environment controls: existing `NOTION_ENABLED`, `NOTION_READ_ENABLED`, `NOTION_WRITE_ENABLED`, `NOTION_API_BASE_URL`, `NOTION_CREDENTIAL_REF`; update version default only after migration tests.
- Default flags remain false in `.env.example`.

### 5.2 Execution paths

**Public API path**

`OIS Kernel → Capability Registry → Policy/Approval → CredentialAuthManager → NotionApiClient → Notion REST API → Read-back verification → OIS evidence`

**ChatGPT-hosted MCP path**

`Agent/Skill → ChatGPT host → connected Notion MCP tool → authorized workspace`

The second path is host-executed. OIS records schema and availability compatibility; it does not claim that its backend can invoke those tools.

### 5.3 Canonical contracts

The implementation will add typed, immutable contracts in `ois/integrations/notion/contracts.py`:

- `NotionProviderConfig`: provider ID, base URL, API version, timeout, retry policy and read/write enablement.
- `NotionResourceRef`: tenant ID, workspace ID, resource kind and provider resource ID.
- `NotionOperationContext`: tenant/workspace identity, actor, credential reference, OIS permission scopes, correlation ID, invocation/idempotency key and approval reference.
- `NotionOperationContract`: canonical capability ID/version, HTTP method, endpoint template, required OIS scopes, risk, side-effect level, retry/idempotency classification, approval requirement and read-back strategy.
- `NotionApiResponse`: HTTP status, provider request ID, parsed payload, pagination cursor and safe response metadata.
- `NotionProviderAdapter`: typed operation boundary over the client; no secrets in domain objects or result metadata.

OIS permission scopes are local authorization grants (for example `notion.pages.read`, `notion.pages.write`, `notion.data_sources.read`, `notion.skills.read`, `notion.skills.write`). They are not asserted to be Notion-native OAuth scopes. Provider-side integration capabilities are independently enforced by Notion and surfaced as 403/404 failures.

### 5.4 Canonical capability IDs

Initial read capabilities:
- `provider.notion.workspace.search`
- `provider.notion.pages.retrieve`
- `provider.notion.blocks.children.list`
- `provider.notion.data_sources.retrieve`
- `provider.notion.data_sources.query`
- `provider.notion.agent_skills.list`
- `provider.notion.agent_skills.download`
- `provider.notion.plugins.list`
- `provider.notion.plugins.download`

Initial protected write capabilities:
- `provider.notion.pages.create`
- `provider.notion.pages.update`
- `provider.notion.blocks.append`
- `provider.notion.data_sources.update`
- `provider.notion.agent_skills.upload`

Each registered tool contract and capability contract must agree on permissions, risk, side effects, idempotency and allowed domains.

### 5.5 Existing OIS boundary constraints

- `SourceAdapter.ingest` is an ingestion/evidence contract; it is not a generic page CRUD interface.
- `ProviderExecutionPath` is explicitly read-only and rejects side effects. Do not weaken it to support Notion writes.
- Use `CapabilityRegistry` and `OISSpine` for executable operations. Use `SourceAdapterRegistry` only for Notion workspace ingestion into OIS evidence.
- Reuse `CredentialAuthManager`, `CredentialResolver`, `TenantScope`, `ToolRegistry`, `CapabilityRegistry`, OIS policy, idempotency and evidence primitives. Do not add parallel credential or registry authorities.
- Existing `DefaultPolicyEngine` decisions expose `requires_approval`; a Notion write capability must independently require an exact, current, single-use approval record bound to tenant, workspace, capability, target resource and canonical payload digest. Missing verifier or approval means deny.
- Existing `OISSpine` is the execution/evidence boundary. A successful kernel receipt is not by itself proof that Notion accepted or persisted the intended state; read-back is mandatory.

## 6. Public API client contract

`NotionApiClient.request(method, path, *, query, body, credential_ref, scope, required_scopes, operation, idempotency_key)` will:

1. Reject non-HTTPS production endpoints and non-allowlisted hosts.
2. Resolve credentials through `CredentialAuthManager` with `expected_provider="notion"`, exact tenant/workspace scope and required OIS scopes.
3. Set `Authorization`, `Notion-Version`, `Content-Type`, `Accept`, `User-Agent` and request correlation headers.
4. Apply configured connect/read/total timeouts and response-size limits.
5. Treat cursors as opaque; use provider pagination fields without constructing cursor values.
6. Retry only operations explicitly marked safe/idempotent; honor `Retry-After` for 429. Mutations default to zero transport retries.
7. Normalize provider errors without logging credentials, authorization headers, raw secret-bearing payloads or signed download URLs.
8. Preserve provider request IDs and rate-limit metadata in redacted evidence.

The implementation uses the repository's standard-library HTTP transport with redirect refusal, response-size bounds, opaque cursors, and redacted error contracts. Raw `NOTION_TOKEN` configuration was removed; the source adapter resolves only a tenant-bound `NOTION_CREDENTIAL_REF` through OIS. API version 2026-12-01 introduces title-only page properties in Search/data-source Query unless `filter_properties` is supplied; Markdown defaults to v2; page Markdown edits use `update_content`; status group filters use `group_equals`/ `group_does_not_equal`; unknown response fields and cursor formats must remain forward-compatible. It does not add a new HTTP dependency without a measured requirement.

## 7. Agent Skills and Agent Plugins

Implement a dedicated `NotionAgentSkillsClient` and `NotionPluginClient` against the official Agent Skills API (all requests use `Notion-Version: 2026-12-01`):

- `GET /v1/ai/plugins`: list plugin groups visible to the connection; the result includes tagged skill groups and untagged skills.
- `GET /v1/ai/plugins/{id}`: retrieve a plugin directory as a temporary signed archive URL.
- `GET /v1/ai/skills/{id}`: retrieve an individual skill directory as a temporary signed archive URL.
- `POST /v1/ai/skills/{id}/upload`: upload a gzip-compressed tar archive into an existing Skills database page.

There is no documented plugin-upload endpoint in this API. Plugin directory retrieval is read-only; upload operates on an individual existing skill page. The upload archive is limited to 20 MiB and must contain `SKILL.md` with `name` and `description` frontmatter at the root or one skill-named directory. Upload replaces the target page's title, Description, content and Files; treat it as a protected content replacement, not an append operation. The response includes `page_id` and `version_id`; retrieve the skill again and compare the version before reporting success.

Plugin/skill downloads are signed archive URLs: fetch promptly, validate size and archive structure, and never persist signed URLs in logs.

- Verify `version_id` and content hashes to avoid redundant downloads.
- Validate `plugin.json`, `SKILL.md` frontmatter, directory layout and archive path traversal.
- Enforce archive size limits and safe extraction.
- Upload is a protected mutation: exact approval, no automatic retry on 504/ambiguous outcomes, then retrieve the skill and compare the returned `version_id`/content hash before reporting success.
- The Agent Skills API explicitly requires version 2026-12-01. Treat that as the canonical API version; do not silently downgrade.

The ChatGPT MCP `notion_upload_skill` tool is a host-side operation and is not the Public API adapter.

## 8. ChatGPT MCP runtime manifest

Store a dated snapshot at `manifests/notion/chatgpt-runtime-mcp-2026-12-04.json`.

The snapshot must include:
- All 79 Notion tool names and their observed TypeScript input/output schema declarations.
- Observation timestamp and host identifier.
- Per-workspace access-map status for Obsidian Architect's Space and Niceone Obsidian's Space.
- Restricted parameter notes and plan/feature entitlements.
- A host-boundary marker: `chatgpt_hosted_only`.
- A clear distinction between schema-exposed, available, limited, plan-required, full-version-required and unverified operations.

Initial access inspection shows the two workspace access maps are materially aligned, but several schema-exposed tools are not available under the current connection entitlement. Specifically, suggested-edit operations and some discussion operations are `plan_required`; multi-data-source query is `full_version_required`; single data-source query is `available_with_limit`. These statuses must be preserved, not flattened into a generic supported flag.

The manifest is a dated observation, not a permanent promise. Refresh it when host schemas or access maps change.

### 8.1 Implemented OIS composition and execution boundary

The OIS implementation now has a provider composition root at `ois/integrations/notion/runtime.py`:

- `NotionProviderRuntime` composes `NotionApiClient`, `NotionPublicApiAdapter`, `NotionAgentSkillsClient`, `NotionWorkspaceSource` and an OIS Spine.
- The read-only workspace ingestion capability is registered in the canonical provider tool/capability registries and `SourceAdapterRegistry`; its source spec remains disabled until the provider certificate is `VERIFIED`.
- Provider CRUD and protected Agent Skills upload operations are executable OIS Spine capabilities. They do not weaken or reuse the read-only `ProviderExecutionPath`.
- `ExecutionMetadataNotionContextResolver` accepts only trusted OIS metadata for workspace, actor, permission scopes and a typed/serializable credential reference. Tenant identity is taken from the OIS execution identity.
- Resource endpoints require a `NotionResourceRef` bound to the current tenant and workspace. A bare resource ID is insufficient.
- Temporary signed archive URLs are redacted from OIS Spine outputs and evidence metadata.

### 8.2 Approval consumption and verification

The implementation adds `ois/integrations/notion/approval.py` and migration `016_notion_approval_consumptions.sql`. The durable verifier locks the approved request, checks tenant/workspace, approver identity, workflow, source, capability/version, target resource, digest and expiry, then atomically inserts a single-use consumption record. A unique approval ID prevents replay.

The request payload stores only the exact operation binding and SHA-256 digest, never the page content or credential. The client resolves and validates the provider credential before consuming the approval, and performs no automatic retry for mutations.

Mutation read-back strategies are operation-specific:
- Page create/update: retrieve the page and compare the approved subset of parent/properties/state.
- Block append: list children and verify every returned appended block ID is present.
- Data-source update: retrieve the data source and compare the updated schema projection.
- Agent Skill upload: retrieve the skill and require the returned `version_id` to match.

A mismatch is a failed/uncertain verification result, not a successful write.

## 9. Authorization and evidence

- Read operations require an active tenant/workspace context, `notion.*.read` permission, a provider credential with matching tenant/provider, and provider-side access to the shared Notion resources.
- Write operations require `NOTION_ENABLED=true`, `NOTION_WRITE_ENABLED=true`, `OIS_EXTERNAL_WRITE_ENABLED=true`, exact OIS policy permission and an explicit approval verified against the current operation digest.
- Schema/admin operations (data-source schema, workspace-wide skill enablement) require a distinct high-risk permission and explicit approval.
- Destructive operations are out of initial scope.
- Credentials are resolved only at request time and never stored in Notion or returned in tool output.
- OIS execution IDs, invocation IDs, provider request IDs, workspace/resource IDs, operation/capability version, policy decision, approval ID, payload hash and read-back result are linked in evidence. Sensitive content is minimized and redacted.
- After every write, retrieve the resource and compare the expected state. If verification fails or the response is ambiguous, return an explicit uncertain/failed verification result; do not retry blindly or claim success.

## 10. Test strategy

Offline tests:
- Schema and dataclass validation.
- Provider and source registry registration, duplicate rejection and disabled gating.
- API version/header/base URL contract.
- Authentication, tenant/workspace isolation and missing-scope denial.
- Pagination and opaque cursor behavior.
- 429/Retry-After, bounded retries, 401/403/404/409/5xx, malformed JSON and response-size limits.
- No secret leakage in errors/logs/evidence.
- Agent Skills archive validation, plugin manifest parsing, hash/version comparison and traversal rejection.
- MCP manifest count, schema integrity, host-boundary and per-workspace entitlement preservation.
- Approval binding, expiry, replay and read-back mismatch denial.
- Certificate and provider-registration backlog consistency.

Disposable workspace tests:
- Opt-in only, explicit environment profile and disposable Notion integration/workspace.
- Begin with read-only search/retrieve/data-source/skill-list operations.
- Mutations require separate opt-in and create only disposable resources.
- Verify create/update/append/upload by read-back.
- Clean up only resources created by the test run; no broad workspace deletion.
- CI default never uses live credentials or writes.

## 11. NUEGS governance mapping

Apply the proposed `niceone-obsidian` profile and map at minimum:
- `CORE-AUTH-001`: explicit authorization for protected actions.
- `CORE-SCOPE-001`: approved task scope and tenant/workspace boundary.
- `CORE-SEC-001`: secret protection.
- `CORE-TEST-001`: risk-based verification.
- `CORE-EVID-001`: evidence-backed completion.
- `CORE-REC-001`: safe failure and recovery.
- `CORE-REV-001`: review material changes and required checks.

NUEGS v1.0 is not released and the Niceone Obsidian profile is currently marked proposed. This workstream maps to the current specification; it must not claim formal adoption or certification until the target revision and evidence are independently reviewed.

## 12. Certificate and activation policy

The provider certificate remains `DISABLED_GATED` throughout implementation and offline testing. Runtime configuration reads the authoritative certificate file and refuses to enable the Notion client or source adapter unless the status is `VERIFIED`; the existing `NOTION_ENABLED`, `NOTION_READ_ENABLED`, and `NOTION_WRITE_ENABLED` flags also remain independently required. It may be updated with actual adapter/source/tool/capability/auth/test references once those artifacts exist and the certificate validator passes, but it must not be promoted to `VERIFIED` until the required live integration, security, negative, CI and operational evidence is reviewed. Keep all canonical environment activation flags false by default.

## 13. Release gates

1. Design and plan reviewed.
2. Offline tests pass on the feature branch.
3. NUEGS control mapping reviewed.
4. Public API read-only integration passes against a disposable workspace.
5. Protected write tests pass against disposable resources with approval and read-back verification.
6. Provider certificate and registration backlog validate consistently.
7. Independent code review closes critical/important findings.
8. PR CI is green and the branch is reviewed before merge.
9. Live provider activation is a separate explicit release decision.

## 14. References

- OIS repository: https://github.com/niceoneobsidian/niceone-obsidian
- NUEGS repository: https://github.com/niceoneobsidian/niceone-engineering-governance
- OIS provider certificate: https://github.com/niceoneobsidian/niceone-obsidian/blob/main/config/integration-provider-certificate.json
- OIS provider execution path: https://github.com/niceoneobsidian/niceone-obsidian/blob/main/ois/integration/provider_execution_path.py
- OIS source adapter contract: https://github.com/niceoneobsidian/niceone-obsidian/blob/main/ois/infrastructure/source_adapters/base.py
- OIS capability contract: https://github.com/niceoneobsidian/niceone-obsidian/blob/main/ois/kernel/contracts.py
- NUEGS control registry: https://github.com/niceoneobsidian/niceone-engineering-governance/blob/main/controls/control-registry.yaml
- Notion API versioning: https://developers.notion.com/reference/versioning
- Notion Agent Skills API: https://developers.notion.com/reference/agent-skills
- Notion MCP: https://developers.notion.com/docs/mcp
