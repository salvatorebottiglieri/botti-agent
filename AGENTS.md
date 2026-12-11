# Agents

## Agent skills

### Issue tracker

Issues live in GitHub Issues. See `docs/agents/issue-tracker.md`.

### Triage labels

Canonical triage labels (needs-triage, needs-info, ready-for-agent, ready-for-human, wontfix). See `docs/agents/triage-labels.md`.

### Domain docs

Single-context layout: one CONTEXT.md at the repo root + docs/adr/. See `docs/agents/domain.md`.
### Evidence system

The evidence-based fact confidence system is specified in `docs/specs/evidence-system.md` — the
single source of truth for its data model, update rule, constants, and invariants. Update
that document whenever the evidence system changes (ADR-0013, issues #82/#83).

### Rule system

The learned-rule system is specified in `docs/specs/rule-system.md` — the single source of
truth for its data model, scoring rule, constants, and invariants. Update that document
whenever the rule system changes (ADR-0020, issue #130).

### Safety net

The backup/snapshot/journal safety net is specified in `docs/specs/safety-net.md` — the single
source of truth for its store layout, backup contract, pre-migration policy, and shell guard.
Update that document whenever the safety net changes (ADR-0021, issues #145–#148).

### Guards

The CI gate and the vendored guards are specified in `docs/specs/guards-ci.md` — the single
source of truth for the guard set, the vendored pin and the `guards` job. Update that document
whenever `guards/` or the `guards` job changes (ADR-0031, issue #229).
