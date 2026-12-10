-- 012_bn_cpts.sql
-- The learnable cells of the latent-context Bayesian network (#121, ADR-0026).
-- One row per (node, parent_state); `counts` holds the Dirichlet parameters — the
-- sufficient statistic of the online update — and the CPT distribution is
-- counts / sum(counts), computed at read time. `samples_seen` is that sum: it is
-- derived, never stored, so it cannot drift from the counts.
CREATE TABLE IF NOT EXISTS bn_cpts (
    node VARCHAR(40) NOT NULL,
    parent_state TEXT NOT NULL,
    counts JSONB NOT NULL CHECK (jsonb_typeof(counts) = 'object'),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (node, parent_state)
);
