-- 014_sessionless_conversation.sql
-- Sessionless conversation (#285): one default Conversation, sessions extended
-- as hidden threads, runs and debug_events tables, and messages.run_id.
-- Additive and idempotent: no existing table is renamed or dropped, no existing
-- row is deleted or rewritten, and every statement is guarded for re-runs.

-- One fixed default Conversation per installation.
CREATE TABLE IF NOT EXISTS conversations (
    id UUID PRIMARY KEY,
    title TEXT NOT NULL DEFAULT 'Cortex',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    metadata JSONB NOT NULL DEFAULT '{}'
);

INSERT INTO conversations (id, title)
VALUES ('00000000-0000-0000-0000-000000000001', 'Cortex')
ON CONFLICT (id) DO NOTHING;

-- Existing sessions become hidden threads. conversation_id carries a DB default
-- so pre-existing INSERT INTO sessions (state, trace_enabled) keeps working
-- without new bind parameters, and new legacy sessions link automatically.
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS conversation_id UUID DEFAULT '00000000-0000-0000-0000-000000000001' REFERENCES conversations(id) ON DELETE CASCADE;
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS kind VARCHAR(20) NOT NULL DEFAULT 'legacy';
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS title TEXT NOT NULL DEFAULT '';
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS summary TEXT;
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS summary_through_message_id UUID REFERENCES messages(id) ON DELETE SET NULL;

-- Link only rows without a conversation; existing non-null links are preserved.
UPDATE sessions SET conversation_id = '00000000-0000-0000-0000-000000000001'
WHERE conversation_id IS NULL;
ALTER TABLE sessions ALTER COLUMN conversation_id SET NOT NULL;

-- One main thread per conversation, plus the read/search indexes.
CREATE UNIQUE INDEX IF NOT EXISTS uq_sessions_one_main
    ON sessions(conversation_id) WHERE kind = 'main';
CREATE INDEX IF NOT EXISTS idx_sessions_conversation_activity
    ON sessions(conversation_id, last_activity_at DESC);
CREATE INDEX IF NOT EXISTS idx_sessions_conversation_kind
    ON sessions(conversation_id, kind);
CREATE INDEX IF NOT EXISTS idx_sessions_search
    ON sessions USING GIN (to_tsvector('simple', coalesce(title, '') || ' ' || coalesce(summary, '')));

-- Constraint: only the five base thread kinds are valid.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'sessions_kind_check'
          AND conrelid = 'sessions'::regclass
    ) THEN
        ALTER TABLE sessions
            ADD CONSTRAINT sessions_kind_check
            CHECK (kind IN ('main', 'topic', 'goal', 'background', 'legacy'));
    END IF;
END $$;

-- Backfill main: the most recently active non-ended legacy session becomes main;
-- if none exists, insert a fresh active main. Guarded so re-runs leave one main.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM sessions
        WHERE conversation_id = '00000000-0000-0000-0000-000000000001'
          AND kind = 'main') THEN
        UPDATE sessions SET kind = 'main' WHERE id = (
            SELECT id FROM sessions WHERE conversation_id = '00000000-0000-0000-0000-000000000001'
              AND kind = 'legacy' AND state <> 'ended'
            ORDER BY last_activity_at DESC, created_at DESC, id
            LIMIT 1
        );
        IF NOT FOUND THEN
            INSERT INTO sessions (state, kind) VALUES ('active', 'main');
        END IF;
    END IF;
END $$;

-- Runs: owned by observability (#286/#288); conversation/thread/goal are bare
-- UUID references, never cross-module foreign keys.
CREATE TABLE IF NOT EXISTS runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id UUID NOT NULL,
    thread_id UUID NOT NULL,
    kind VARCHAR(20) NOT NULL CHECK (kind IN ('chat', 'goal', 'background')),
    status VARCHAR(20) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'running', 'completed', 'failed', 'cancelled')),
    stop_reason VARCHAR(40),
    goal_id UUID,
    started_at TIMESTAMPTZ,
    ended_at TIMESTAMPTZ,
    latency_ms INTEGER,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    metadata JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_runs_thread ON runs(thread_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_runs_conversation ON runs(conversation_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_runs_status ON runs(status);

-- Debug events: append-only, per-run monotonic seq, FK to its own module's runs.
CREATE TABLE IF NOT EXISTS debug_events (
    id BIGSERIAL PRIMARY KEY,
    run_id UUID NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    conversation_id UUID NOT NULL,
    thread_id UUID NOT NULL,
    seq BIGINT NOT NULL,
    event_type TEXT NOT NULL,
    payload JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (run_id, seq)
);

CREATE INDEX IF NOT EXISTS idx_debug_events_run ON debug_events(run_id, seq);
CREATE INDEX IF NOT EXISTS idx_debug_events_thread ON debug_events(thread_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_debug_events_created ON debug_events(created_at);

-- Which run produced a message; nullable so legacy rows stay intact.
ALTER TABLE messages ADD COLUMN IF NOT EXISTS run_id UUID;
CREATE INDEX IF NOT EXISTS idx_messages_run ON messages(run_id) WHERE run_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_messages_content_search
    ON messages USING GIN (to_tsvector('simple', content));
