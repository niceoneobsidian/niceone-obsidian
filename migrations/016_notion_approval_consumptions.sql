-- Single-use, exact-payload approval consumption for governed Notion writes.
-- The approval row remains the source of truth; this table records consumption
-- without changing the shared autonomous_approvals decision vocabulary.

CREATE TABLE IF NOT EXISTS notion_approval_consumptions (
    approval_id UUID PRIMARY KEY
        REFERENCES autonomous_approvals (approval_id) ON DELETE CASCADE,
    tenant_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    capability_id TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    payload_sha256 CHAR(64) NOT NULL
        CHECK (payload_sha256 ~ '^[a-f0-9]{64}$'),
    consumed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS notion_approval_consumptions_scope_idx
    ON notion_approval_consumptions (tenant_id, workspace_id, consumed_at);
