# NCEP — NUEGS Control Mapping

**Date:** 2026-12-04  
**Implementation repository:** OIS  
**Governance repository:** [NUEGS](https://github.com/niceoneobsidian/niceone-engineering-governance)  
**Workstream:** [Issue #270](https://github.com/niceoneobsidian/niceone-obsidian/issues/270)  
**Review:** Pending independent review and CI evidence

This document maps NCEP implementation controls to the current NUEGS control registry. The NUEGS v1.0 release and Niceone Obsidian profile are still proposed; this mapping is not a claim of formal adoption, audit completion or certification.

| NUEGS control | NCEP implementation evidence | Offline test evidence | Current status / limitation |
|---|---|---|---|
| `CORE-AUTH-001` | `ois/integrations/notion/client.py`; `ois/integrations/notion/approval.py`; `migrations/016_notion_approval_consumptions.sql` | `tests/integrations/notion/test_approval.py`; `test_client.py` | Provider/tenant scope and exact single-use approval implemented; CI confirmation pending |
| `CORE-SCOPE-001` | `ois/integrations/notion/contracts.py`; `ois/integrations/notion/capabilities.py`; `ois/integrations/notion/adapter.py` | `tests/integrations/notion/test_contracts.py`; `test_adapter.py`; `test_capabilities.py` | Typed credential and resource references bind tenant/workspace; live workspace isolation test pending |
| `CORE-SEC-001` | `ois/integrations/notion/client.py`; `ois/integrations/notion/agent_skills.py`; `.env.example` | `tests/integrations/notion/test_agent_skills.py`; `test_client.py` | Raw token example removed; signed URLs redacted; archive traversal/size checks implemented |
| `CORE-TEST-001` | `tests/integrations/notion/` | All offline Notion contract tests | Offline coverage present; disposable-workspace tests and green final CI still outstanding |
| `CORE-EVID-001` | `ois/integrations/notion/source.py`; `ois/infrastructure/source_gateway/gateway.py`; `ois/integrations/notion/adapter.py` | `tests/integrations/notion/test_source.py`; `test_adapter.py` | Source provenance and mutation read-back request IDs recorded; durable provider activation evidence pending |
| `CORE-REC-001` | `ois/integrations/notion/client.py`; `ois/integrations/notion/approval.py` | `tests/integrations/notion/test_client.py`; `test_approval.py` | Bounded safe read retries; mutation retries disabled; approval consumption and read-back mismatch fail closed |
| `CORE-REV-001` | [Draft PR #271](https://github.com/niceoneobsidian/niceone-obsidian/pull/271); [Issue #270](https://github.com/niceoneobsidian/niceone-obsidian/issues/270) | Required checks on PR #271 | Draft PR created; independent review and merge are pending |

## Release evidence still required

1. Green offline CI across Ruff, Mypy, tests, OIS P0, integration conformance, secret detection and dependency/security scans.
2. Disposable Notion workspace read-only integration tests.
3. Explicitly opted-in protected write tests with approval consumption and read-back verification.
4. Negative tests against real Notion permission, rate-limit, conflict and ambiguous-outcome behavior.
5. Independent review of the control mapping and provider certificate.
6. A separate release decision before any provider certificate transition or activation flag change.

**No Notion production workspace was accessed and no provider activation was performed during this implementation phase.**
