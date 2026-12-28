-- 013_push_subscriptions.sql
-- The push destinations of issue #249. Additive only; idempotent guards make re-runs safe.
CREATE TABLE IF NOT EXISTS push_subscriptions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    endpoint TEXT NOT NULL UNIQUE
        CHECK (length(endpoint) <= 2048 AND endpoint ~* '^https?://'),
    device_label TEXT CHECK (device_label IS NULL OR length(device_label) <= 120),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
