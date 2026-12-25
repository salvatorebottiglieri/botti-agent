---
feature: admin-panel
repo: salvatorebottiglieri/botti-agent
branch: feat-admin-panel
tracker: #244
---

# Admin panel — system status, statistics and configuration editing

> Tracker: issue #244. Owner decisions of 2026-12-25 are in `## Design answers`.

## Problem Statement

Cortex exposes no single surface from which its owner can see the state of the whole system. `GET /health` reports only `database`, `mqtt` and `llm` (P2); sessions, goals, memory, rules, traces and the safety store are reachable only through separate endpoints or direct SQL, and the `/ui` page is chat-only with a health dot (P4). Configuration is read once at startup and cached for the life of the process (P1): there is no way to see where an effective value came from or to change a setting without editing a file on the host and restarting. Several initialized subsystems (`evidence_store`, `trace_recorder`, `pattern_detector`, `abduction`, `context_inference`, background tasks) are not even exposed to the API (P7).

## Solution

An owner-only admin surface inside the existing FastAPI app, reusing the existing Bearer API token and adding no new dependency, build step or database migration:

- `GET /admin` serves a self-contained `src/cortex/api/static/admin.html` page (same no-build pattern as `/ui`, same design tokens).
- `GET /admin/status` returns per-subsystem runtime status and detail: database (connectivity, latency, pool), event bus (running, subscriptions), MQTT/minion service, LLM (provider/model masked, per-module circuit breaker states), background tasks (running/stopped), trace sidecar, host-access sidecar reachability (enabled, socket, token file) — policy and audit stay host-only per ADR-0027 (P9).
- `GET /admin/stats` returns counts and recent summaries from Postgres (sessions, messages, goals, facts, concepts, evidence, rules, rule uses, feedback queue, minions, loop events, `bn_cpts` samples) and from the safety store on disk (backups, snapshots, journal entries).
- `GET /admin/config` returns the effective configuration per section with the source of each value (`env` > file > `.env` > default), secrets masked and never returned in clear.
- `PUT /admin/config` validates an allowlisted, non-secret key edit against the settings model, writes the configured YAML file atomically after keeping a backup in the safety store, and answers `restart_required: true` with the new value; keys whose effective source is the environment are reported read-only and cannot be edited.
- The writable YAML file is a host-owned config file whose directory is mounted read-write into the container (`~/.config/cortex/config/config.yaml`, seeded by a one-shot when missing and mounted at `/var/lib/cortex/config/config.yaml` with `CONFIG_FILE` pointing at it), because the container has no `config.yaml` and a read-only rootfs (P8). Mounting the directory, not the single file, lets the atomic write create its temp file beside the target. Precedence (ADR-0019) is unchanged: environment > file > `.env` > defaults.
- Read-only for everything except configuration edits: token and minion administration stay on their existing routes; no destructive actions, restarts or token issuance are added.

## User Stories

1. As the owner, I open `/admin` in a browser, enter my API token once, and see at a glance whether every subsystem is healthy, with status, latency and detail per subsystem.
2. As the owner, I see counts and recent activity for sessions, goals, memory, rules, minions, traces and the safety store without writing SQL.
3. As the owner, I see the effective configuration and, for every key, where its value comes from; env-locked keys are visibly read-only.
4. As the owner, I edit a non-secret allowlisted setting, get validation errors when the value is invalid, and when it is valid I am told clearly that a restart is required for the change to take effect.
5. As the owner, my secrets (LLM API key, database URL credentials, tokens) are never returned by the admin API or rendered in the page.
6. As the owner, a write to the config file is backed up and atomic: an invalid value or a failed write never corrupts the existing configuration.
7. As the developer, existing routes, auth semantics and the mobile client are untouched; the feature adds no database migration and no new dependency.
8. As the owner, the host-access policy and audit trail remain host-only and the panel only reports whether the sidecar is enabled and reachable.

## Premises

Measured on 2026-12-25 against `feat-admin-panel` (base `develop@3e17887`) by a fresh scout; every command is read-only.

| # | Premise | Command | Output | Verdict |
|---|---|---|---|---|
| P1 | Config is loaded once per process and there is no runtime write/reload path | `grep -n "lru_cache\|def get_settings" src/cortex/config/loader.py; grep -rnE "yaml\.(safe_)?dump\|cache_clear" src --include='*.py'` | `loader.py:9` import, `:176` `@lru_cache(maxsize=1)`, `:177` `def get_settings() -> Settings`; no dump/cache_clear match | Confirmed |
| P2 | `/health` reports only database, mqtt and llm | `grep -n 'components\[' src/cortex/api/routes/health.py` | lines 63 `components["database"]`, 77 `components["mqtt"]`, 100 `components["llm"]` | Confirmed |
| P3 | Admin routes already exist under `/admin` and authenticate with the same Bearer token | `grep -n 'APIRouter(prefix="/admin\|Depends(get_api_key)' src/cortex/api/routes/admin_auth.py src/cortex/api/routes/minions.py` | `admin_auth.py:22` router, `:70`/`:89` `Depends(get_api_key)`; `minions.py:26` router and 5 endpoints with `Depends(get_api_key)` | Confirmed |
| P4 | The only static web asset is the self-contained chat page mounted at `/ui`; there is no admin page | `ls src/cortex/api/static; grep -ci admin src/cortex/api/static/index.html` | `index.html`; `0` | Confirmed |
| P5 | Subsystem data lives in Postgres tables plus the safety store on disk | `grep -rhoiE "CREATE TABLE( IF NOT EXISTS)? [a-zA-Z_]+" migrations/*.sql \| awk '{print $NF}' \| sort -u` | `api_keys bn_cpts concepts evidence facts goals goal_steps loop_events messages minions queued_feedback rules rule_uses schema_migrations sessions` | Confirmed |
| P6 | There is no aggregated statistics/status endpoint beyond `/health` | `grep -rnE "(/stats\|/metrics\|dashboard)" src/cortex/api --include='*.py'` | no matches | Confirmed |
| P7 | The API state dict exposes only part of the initialized subsystems; there is no status registry | `sed -n '/state = {/,/}/p' src/cortex/main.py` | keys: `db_pool`, `event_bus`, `session_repository`, `execution_module`, `interaction_service`, `context_provider`, `fact_store`, `minion_service`, `llm_client`, `tool_registry`, `rule_service`, `feedback_queue`; `evidence_store`, `trace_recorder`, `pattern_detector`, `abduction`, `context_inference` and the tasks are absent | Confirmed |
| P8 | The container has no `config.yaml`, mounts none, and runs a read-only rootfs; compose env overrides the file | `grep -n "config.yaml\|COPY config" Dockerfile docker-compose.yml; grep -n "read_only: true" docker-compose.yml` | no match for the first grep; `docker-compose.yml:105` `read_only: true` | Confirmed |
| P9 | Host-access policy and audit trail are host-only, never visible from the container | `grep -n "policy is never mounted\|access-audit" docs/adr/0027-host-access-sidecar.md README.md` | ADR-0027 `:184` audit trail host-only, `:238` policy never mounted; README `:131`/`:146` | Confirmed |

## Phase plan

| Phase | Decision | Reason | Condition | Demo |
|---|---|---|---|---|
| 1 · Design & alignment | run | owner decisions and premises above; no design question left open | — | — |
| 2 · Product review | run | the feature is a new UI surface (page layout, navigation, copy) | — | — |
| 3 · System architecture | run | new admin module, status collectors wiring into app state, config-file write path and compose mount | — | — |
| 4 · Tickets | run | split into tracer-bullet tickets: status, stats, config read, config write | — | — |
| 5 · Program design | run | new signatures, module boundaries and the config write contract | — | — |
| 6 · Implement-loop | run | — | — | ui |

Approved: 2026-12-25, owner in chat — "Sì, approvo (Recommended)"

## Product review

Decision: **run** — the feature adds a new UI surface (a page with three views and forms).

Mockup: `.scratch/product-review/admin-panel/index.html` (self-contained HTML, palette from `src/cortex/api/static/index.html`).

The mockup shows the problem card, the success criteria — one criterion for each persona in the user stories (owner, developer) and one for each edge-case state (loading, error, empty, long content, small 375 px viewport) — and seven wireframe panels: Status with one unhealthy circuit breaker, Statistics with a scrollable journal, Configuration with source badges (env/file/default), a locked env key, a valid edit with the restart-required banner, an invalid edit (422) that leaves the file untouched, loading skeletons, the 401/network error and empty states, and the stacked small-viewport layout.

## System Architecture

Classification: new HTTP contracts + persisted config file; no new module, no new database table and no migration.

### Module map

No new `cortex.*` module: the admin surface lives in the API's orchestration layer, the config read/write logic in the config foundation module, and the status readouts next to the components they report.

| Home | What it holds | Layer |
|---|---|---|
| `cortex.api.routes.admin_panel` | `/admin` HTML route + `GET /admin/status`, `GET /admin/stats`, `GET /admin/config`, `PUT /admin/config` | orchestration (`api`) |
| `cortex.api.admin_status` | per-subsystem status collectors (pure/async reads over state and dependencies) | orchestration (`api`) |
| `cortex.api.admin_stats` | per-subsystem statistics collectors (SELECT-only queries + safety-store reads) | orchestration (`api`) |
| `cortex.config.readout` | effective settings with per-key source, editable/masked flags | foundation (`config`) |
| `cortex.config.writer` | allowlist check, validation, backup, line-preserving atomic write | foundation (`config`) |
| `cortex.config.loader` | `resolve_config_file()` (honours `CONFIG_FILE`), search order extended with `~/.config/cortex/config/config.yaml` | foundation (`config`) |
| `cortex.events.bus.EventBus.status()` | running flag, subscription counts, published count | primitives (`events`) |
| `cortex.llm.wrapper.CircuitBreakerLLMClient.breaker_status()` | module, state, retry_after for the LLM breaker | primitives (`llm`) |
| `cortex.main` | wiring: add `tool_executor_service`, `rule_llm_client`, `trace_recorder`, `evidence_store`, `pattern_detector`, `abduction`, `context_inference`, `background_tasks` to the app-state dict | integration |
| `docker/config-file.sh` + compose `config-file` one-shot | seed `~/.config/cortex/config/config.yaml` from `./config.yaml` when missing, chown to `UID_ARG:GID_ARG` | deploy |

Edges added (all downward, no cycle): `api → config` (readout/writer/loader), `api → events` (`EventBus.status`), `api → llm` (`breaker_status`), `api → safety` (`BackupService.list_backups`, `SafetyStore.entries`), `api → tools` (existing `read_token`/host-access probe, `get_meta_tools` names for `tools.allow` validation). `config.writer` imports nothing from `cortex.safety` (it computes the backup directory from `SafetySettings.store_dir`, already inside `config`), so the existing `config : logging : safety` sibling group does not gain a cycle. The protected-contract lists in `pyproject.toml` are unchanged; `api` and `config` have no protected submodules today.

### Endpoint contracts

```text
GET /admin
  Auth: none (static HTML shell, carries no data)
  Response: 200 text/html — src/cortex/api/static/admin.html
  Errors: 404 asset missing

GET /admin/status
  Auth: Bearer API token (get_api_key) → 401 missing/invalid
  Response 200:
  {
    "status": "healthy" | "unhealthy",
    "version": string,
    "timestamp": ISO-8601,
    "subsystems": {
      "database":         {"status": "healthy|unhealthy|unknown", "latency_ms": number|null, "detail": {...}},
      "event_bus":        {"status": ..., "detail": {"running": bool, "subscriptions": int, "published": int}},
      "mqtt":             {"status": ..., "detail": {"connected": bool}},
      "minions":          {"status": ..., "detail": {"total": int, "online": int, "offline": int}},
      "llm":              {"status": ..., "detail": {"provider": str, "model": str, "api_key_configured": bool}},
      "circuit_breakers": {"status": ..., "detail": {"llm": [{"module": str, "state": "closed|open|half_open", "retry_after_s": number|null}], "tools": {"state": ..., "failure_count": int, "metrics": {...}}}},
      "background_tasks": {"status": ..., "detail": {"evidence_sweep": "running|done|cancelled|failed", "feedback_drain": ..., "pattern_scan": ..., "abduction": ...}},
      "trace_sidecar":    {"status": ..., "detail": {"url": str}},
      "host_access":      {"status": ..., "detail": {"enabled": bool, "socket": bool, "token_file": bool}},
      "safety_store":     {"status": ..., "detail": {"readable": bool, "backups": int, "journal_entries": int}}
    }
  }
  Errors: 401; 500 only if the whole handler cannot run (each collector failure is
  isolated in its own subsystem entry)

GET /admin/stats
  Auth: Bearer API token → 401
  Response 200:
  {
    "generated_at": ISO-8601,
    "sessions": {"total": int, "active": int, "ended": int, "messages": int, "recent": [{"id": uuid, "state": str, "last_activity_at": ISO-8601}]},
    "goals": {"total": int, "by_status": {status: int}, "recent": [{"id": uuid, "status": str, "description": str}]},
    "memory": {"facts": int, "concepts": int, "evidence": int, "cpt_cells": int, "cpt_samples": int},
    "rules": {"total": int, "by_status": {status: int}, "uses": int, "queued_feedback": int},
    "minions": {"total": int, "online": int, "offline": int, "items": [{"minion_id": str, "state": str, "last_heartbeat_at": ISO-8601|null}]},
    "traces": {"loop_events": int, "oldest": ISO-8601|null, "newest": ISO-8601|null, "retention_days": int},
    "safety": {"backups": int, "latest_backup": str|null, "snapshots": int, "journal_entries": int, "recent_journal": [object], "latest_backups": [str]},
    "tokens": {"total": int, "active": int, "revoked": int}
  }
  Notes: lists are bounded (recent 10, journal 20, backups 10); a failing section
  answers {"unavailable": "<message>"} locally and the other sections stay 200.
  Errors: 401

GET /admin/config
  Auth: Bearer API token → 401
  Response 200:
  {
    "config_file": string,
    "restart_required": bool,
    "sections": {
      "<section>": {"<key>": {"value": JSON|null, "source": "env|file|dotenv|default", "editable": bool, "secret": bool}}
    }
  }
  Notes: secret fields answer value=null, secret=true; restart_required is true iff
  config_file mtime is newer than process start (or the last write set it).
  Errors: 401

PUT /admin/config
  Auth: Bearer API token → 401
  Request: {"changes": {"<section>.<key>": JSON-value, ...}}  (non-empty; dotted paths only)
  Response 200:
  {
    "changed": ["<section>.<key>", ...],
    "restart_required": true,
    "config_file": string,
    "backup": string,
    "values": {"<section>.<key>": JSON-value, ...}
  }
  Errors: 400 invalid_request/unknown or non-editable key
          409 env_locked (effective source is env)
          422 validation_error (pydantic rejects the candidate settings)
          500 write_failed (backup or atomic write failed; file untouched)
```

Editable allowlist (everything else is read-only and rejected with 400):

| Section | Editable keys |
|---|---|
| `llm` | `model`, `judge_model`, `base_url`, `timeout`, `embedding_model`, `embedding_dimensions`, `circuit_breaker_threshold`, `circuit_breaker_timeout`, `circuit_breaker_half_open_successes` |
| `trace` | `sidecar_url`, `sidecar_timeout_s`, `retention_days` |
| `mqtt` | `client_id_prefix`, `keepalive`, `reconnect_interval` |
| `logging` | `level`, `format`, `include_trace_id` |
| `learning` | `reservoir_size`, `spectral_radius`, `input_scale`, `leak_rate`, `ridge_lambda` |
| `tools` | `allow` (validated against the known meta-tool names: `file_read`, `file_write`, `grep`, `shell`, `ask_user`) |
| `safety` | `backup_retention`, `backup_on_migration`, `require_backup_before_migration`, `snapshot_enabled`, `shell_guard` |
| `access` | `base_url`, `timeout_seconds`, `consent_ttl_seconds` |

Never editable (read-only even when the source is the file): `database.*`, `app.*`, `version`, `llm.api_key` (secret), `llm.provider`, `llm.extra_headers`, `llm.pricing`, `mqtt.broker_url`, `mqtt.username`, `mqtt.password` (secret), `safety.store_dir`, `access.enabled`, `access.socket`, `access.token_file`, and any field whose pydantic type is `SecretStr`.

### Data model

No database table and no migration. Two filesystem artifacts:

```text
~/.config/cortex/config/config.yaml   # host config, seeded from ./config.yaml by the one-shot
                                      # mounted rw at /var/lib/cortex/config (directory)
                                      # CONFIG_FILE=/var/lib/cortex/config/config.yaml in compose
<safety store>/config-backups/<config-file-basename>-<YYYYmmddTHHMMSSZ>.yaml
                                      # backup of the previous content before every accepted write
```

The YAML schema is the existing `config.yaml` (sections `database`, `llm`, `trace`, `mqtt`, `app`, `logging`, `learning`, `tools`, `safety`, `access`). The reader resolves each effective value and source in this order (ADR-0019): `env` → `file` → `dotenv` → `default`; env aliases (the three legacy unprefixed circuit-breaker names) count as `env`. The writer edits only the targeted key in place (preserving the rest of the file and its comments), parses the result as YAML, validates the candidate through `load_settings(candidate)`, and only then backs up the previous bytes and atomically replaces the file (`tempfile` in the same directory + `os.replace`). If any step fails the original file is untouched.

### System invariants

| ID | Invariant (law) | Negation → test | Verified in | Scope |
|---|---|---|---|---|
| N-1 | Every `/admin` JSON route (`status`, `stats`, `config` GET and PUT) requires a valid Bearer token; missing/invalid answers 401 with no payload | a request without or with a bad token returns 2xx or leaks subsystem/config data | `tests/unit/api/test_admin_panel.py::test_admin_json_routes_require_bearer_token` | local |
| N-2 | No admin response ever carries a secret value (`llm.api_key`, `mqtt.password`, database URL credentials, tokens) | response JSON contains a configured secret string or a non-null secret value | `tests/unit/test_admin_config.py::test_secrets_are_masked` | local |
| N-3 | Only allowlisted, non-secret, non-env-locked, valid changes are written; a rejected request leaves the config file byte-identical | a request for an unknown/secret/env-locked/invalid key returns 2xx or changes the file | `tests/unit/test_admin_config.py::test_rejected_changes_leave_file_unchanged` | local |
| N-4 | A valid write is atomic and recoverable: the previous bytes are in `config-backups/` and the new file parses back to the requested value | no backup file, invalid YAML, or reloaded settings not showing the value | `tests/unit/test_admin_config.py::test_write_backs_up_and_parses_back` | local |
| N-5 | Config precedence remains env > file > `.env` > default after a panel write (ADR-0019) | an env-set key is overridden by the file, or the write bypasses validation | `tests/unit/test_admin_config.py::test_env_still_wins_after_write` | local |
| N-6 | `restart_required` is true iff the config file changed after process start (or a write just landed) | a fresh process with an unchanged file reports true, or a write reports false | `tests/unit/test_admin_config.py::test_restart_required_tracks_file_mtime` | local |
| N-7 | One failing collector degrades its own subsystem/section to `unhealthy`/`unavailable` and never fails the rest of the response | a raising collector turns the response into 500 or hides the other subsystems | `tests/unit/api/test_admin_panel.py::test_one_failing_collector_degrades_only_its_entry` | local |
| N-8 | Admin status/stats are read-only on Postgres: the queries they issue are SELECTs and no migration is added | any INSERT/UPDATE/DELETE issued on the admin read path, or a new migration file | `tests/unit/api/test_admin_panel.py::test_admin_read_paths_issue_only_selects` | local |
| N-9 | Host-access policy and access audit stay host-only: the admin API reports only `enabled`, `socket`, `token_file` (existence) and reachability | admin code opens the policy or access-audit file, or a response carries their content | `tests/unit/api/test_admin_panel.py::test_host_access_section_reports_only_enabled_and_reachable` | local |

### Architecture notes

- **Status readouts are small published methods, not private-field peeks.** `EventBus.status()` and `CircuitBreakerLLMClient.breaker_status()` are added to their modules (`events`, `llm` have no protected submodule contracts); the tool executor's existing `circuit_breaker` and `metrics` properties are reused. Status wires the missing subsystems into the app-state dict in `main.py` (P7) — no global singleton and no new status registry.
- **Host access probe.** When `access.enabled` is true the collector probes the sidecar's existing `GET /v1/health` over the configured socket/URL using the existing access client token; it never reads the host policy or audit file (ADR-0027). When disabled the subsystem is `unknown` with `{"enabled": false}`.
- **Safety store reads.** Backups come from the safety store's `backups/` directory, snapshots counted from `snapshots/`, journal entries from `journal.jsonl`; a missing/unreadable store is the subsystem's own `unhealthy`/error, never a 500 for the page.
- **Restart semantics.** `get_settings()` stays cached (P1); a write does not reload the running process. `/admin/config` reads effective values fresh from `load_settings` on the on-disk file (so the saved value is visible with `source: file` and `restart_required: true`), and the panel shows the restart banner until the file's mtime is <= the new process start.
- **Compose.** Add the `config-file` one-shot (busybox, root) that creates `~/.config/cortex/config/`, seeds `config.yaml` from the repo's `config.yaml` only when absent, chowns to `UID_ARG:GID_ARG`; mount `${HOME}/.config/cortex/config:/var/lib/cortex/config` rw on `cortex`; set `CONFIG_FILE=/var/lib/cortex/config/config.yaml`. Existing `access-paths` ordering is unchanged; `cortex` depends on `config-file` completed successfully.

## Tickets

- #245 — Admin status API and `/admin` page shell (Status view). Blocked by: none. Covers the status collector, app-state wiring, `EventBus.status()`, `CircuitBreakerLLMClient.breaker_status()`, the HTML shell and the Status view.
- #246 — Admin statistics API and Statistics view. Blocked by: #245. Covers `GET /admin/stats` (sessions, goals, memory, rules, minions, traces, safety, tokens, SELECT-only, bounded lists, per-section isolation) and the Statistics view.
- #247 — Admin config read/write API, Configuration view and host config mount. Blocked by: #245. Covers `resolve_config_file`, `config.readout`, `config.writer`, `GET/PUT /admin/config`, the compose `config-file` one-shot and mount, and the Configuration view.

## Traceability

| RF | Tests | NFR |
|---|---|---|
| AC-1 | `tests/unit/api/test_admin_panel.py::test_admin_json_routes_require_bearer_token` | N-1 |
| AC-2 | `tests/unit/api/test_admin_panel.py::test_one_failing_collector_degrades_only_its_entry` | N-7 |
| AC-3 | `tests/unit/test_events.py::TestEventBus::test_status_reports_running_subscriptions_and_published`, `tests/unit/test_factory_breaker.py::TestBreakerStatus::test_breaker_status_closed`, `tests/unit/test_factory_breaker.py::TestBreakerStatus::test_breaker_status_open_reports_retry_after`, `tests/unit/test_factory_breaker.py::TestBreakerStatus::test_breaker_status_half_open_has_no_retry_after` | — |
| AC-4 | `tests/unit/api/test_admin_panel.py::test_admin_page_serves_html_without_token`, `tests/unit/api/test_admin_panel.py::test_collect_status_reports_every_subsystem` | — |
| AC-5 | `tests/unit/api/test_admin_panel.py::test_host_access_section_reports_only_enabled_and_reachable`, `tests/unit/api/test_admin_panel.py::test_host_access_disabled_skips_probe` | N-9 |
| AC-6 | `tests/unit/api/test_admin_panel.py::test_collect_stats_reports_every_section`, `tests/unit/api/test_admin_panel.py::test_admin_stats_route_returns_stats` | N-1 |
| AC-7 | `tests/unit/api/test_admin_panel.py::test_collect_stats_one_failing_section_is_unavailable`, `tests/unit/api/test_admin_panel.py::test_collect_stats_failing_safety_section_is_unavailable`, `tests/unit/api/test_admin_panel.py::test_collect_stats_bounds_recent_lists` | N-7 |
| AC-8 | `tests/unit/api/test_admin_panel.py::test_admin_read_paths_issue_only_selects` | N-8 |
| AC-9 | `tests/unit/api/test_admin_panel.py::test_admin_page_includes_stats_view`, `tests/unit/api/test_admin_panel.py::test_collect_stats_reads_safety_store` | N-7 |
| AC-10 | `tests/unit/test_admin_config.py::test_snapshot_covers_every_section_and_key`, `tests/unit/test_admin_config.py::test_secrets_are_masked`, `tests/unit/test_admin_config.py::test_sources_follow_env_file_dotenv_default`, `tests/unit/test_admin_config.py::test_admin_config_get_route` | N-2 |
| AC-11 | `tests/unit/test_admin_config.py::test_write_backs_up_and_parses_back`, `tests/unit/test_admin_config.py::test_admin_config_put_route` | N-4 |
| AC-12 | `tests/unit/test_admin_config.py::test_rejected_changes_leave_file_unchanged`, `tests/unit/test_admin_config.py::test_admin_config_put_error_mapping` | N-3 |
| AC-13 | `tests/unit/test_admin_config.py::test_env_still_wins_after_write`, `tests/unit/test_admin_config.py::test_restart_required_tracks_file_mtime`, `tests/unit/test_admin_config.py::test_env_aliases_count_as_env` | N-5, N-6 |
| AC-14 | `tests/unit/test_docker_hygiene.py::test_the_config_file_is_seeded_before_the_app_starts`, `tests/unit/test_docker_hygiene.py::test_the_image_does_not_bake_a_config_file`, `tests/unit/test_config_file_init.py::test_the_init_seeds_a_missing_config_file`, `tests/unit/test_config_file_init.py::test_an_existing_config_is_never_overwritten` | — |
| AC-15 | `tests/unit/test_admin_config.py::test_admin_page_includes_config_view`, `tests/unit/test_admin_config.py::test_config_routes_require_bearer_token` | N-1 |

## Delivery

- #245 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/248 · Model: docs/models/admin-panel.md · Mutation: admin-panel-mutation
- #246 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/248 · Model: docs/models/admin-panel.md · Mutation: admin-panel-mutation
- #247 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/248 · Model: docs/models/admin-panel.md · Mutation: admin-panel-mutation

## Model

### Lifecycle inventory

| Entity | Moves in time? | Statechart |
|---|---|---|
| `HealthStatus` (per subsystem) | yes — derived per request, existing enum `healthy` / `unhealthy` / `unknown` | required |
| `ConfigEdit` | yes — proposed, rejected on validation, saved (restart required), applied after restart | required |
| `AdminPage` | no — stateless browser view, token kept in localStorage | — |

### Elements

| ID | Kind | Code | Source |
|---|---|---|---|
| `AdminPage` | route | `GET /admin` | `src/cortex/api/routes/admin_panel.py` (new) |
| `AdminAPI` | module | `cortex.admin` | `src/cortex/admin/` (new) |
| `ConfigLoader` | module | `cortex.config.loader` | `src/cortex/config/loader.py` |
| `SafetyStore` | module | `cortex.safety` | `src/cortex/safety/` |
| `EventBus` | module | `cortex.events.bus` | `src/cortex/events/bus.py` |
| `LLMClient` | module | `cortex.llm.wrapper` | `src/cortex/llm/wrapper.py` |
| `Postgres` | external | database | `docker-compose.yml` |
| `HostAccessSidecar` | external | `GET /v1/health` | `src/cortex/hostaccess/server.py` |

### Flow

```mermaid
flowchart LR
    B[Browser /admin] -->|Bearer token| API[FastAPI admin router]
    API -->|invalid token| E401[401 Unauthorized]
    API --> STATUS[Status collector]
    API --> STATS[Stats collector]
    API --> CFG[Config service]
    STATUS --> DB[(Postgres)]
    STATUS --> BUS[Event bus]
    STATUS --> MQTT[MQTT / minions]
    STATUS --> LLM[LLM clients / breakers]
    STATUS --> TASKS[Background tasks]
    STATUS --> STORE[(Safety store)]
    STATUS --> SIDECAR[Host access sidecar]
    STATS --> DB
    STATS --> STORE
    CFG --> LOADER[Settings loader + source]
    CFG -->|PUT allowlisted key| VALID{Valid?}
    VALID -->|no| E422[422 error, file untouched]
    VALID -->|yes| BACKUP[Backup in safety store]
    BACKUP --> WRITE[Atomic write config file]
    WRITE --> RJSON[200 restart_required=true]
```

### State machine — ConfigEdit

```mermaid
stateDiagram-v2
    %% ConfigEdit
    [*] --> Proposed
    Proposed --> Rejected : validate fails
    Proposed --> Saved : validate ok, backup + atomic write
    Saved --> Applied : process restart
    Rejected --> [*]
    Saved --> [*]
    Applied --> [*]
```

### State machine — HealthStatus

```mermaid
stateDiagram-v2
    %% HealthStatus (existing enum, read-only consumer)
    [*] --> Unknown : probe absent
    Unknown --> Healthy : probe ok
    Unknown --> Unhealthy : probe fails
    Healthy --> Unhealthy : probe fails
    Unhealthy --> Healthy : probe ok
    Healthy --> [*]
    Unhealthy --> [*]
    Unknown --> [*]
```

### Sequence — status read and configuration write

```mermaid
sequenceDiagram
    participant B as Browser (admin.html)
    participant R as admin_panel router
    participant A as get_api_key
    participant S as admin_status / admin_stats
    participant C as config.readout / config.writer
    participant P as Postgres
    participant F as Safety store
    participant Y as config.yaml (host-mounted)

    B->>R: GET /admin/status (Authorization: Bearer …)
    R->>A: validate token
    alt invalid or missing
        A-->>B: 401
    else valid
        R->>S: collect subsystems
        S->>P: SELECT 1, counts
        S->>F: backups / journal
        S-->>R: per-subsystem status
        R-->>B: 200 JSON
    end

    B->>R: PUT /admin/config {changes}
    R->>A: validate token
    R->>C: apply(changes)
    C->>C: allowlist + env-lock + validate candidate
    alt rejected (400 / 409 / 422)
        C-->>R: error, file untouched
        R-->>B: error JSON
    else valid
        C->>F: backup previous config
        C->>Y: temp file in same dir + atomic replace
        C-->>R: changed, backup, restart_required=true
        R-->>B: 200 JSON (restart banner)
    end
```

## Design answers

| # | Question | Answer |
|---|---|---|
| Q1 | Where does the admin panel live? | 2026-12-25, owner in chat — "Pagina web integrata (Recommended)" |
| Q2 | Which subsystems and statistics does it cover? | 2026-12-25, owner in chat — "Tutto con dettaglio (Recommended)" |
| Q3 | How do configuration edits work? | 2026-12-25, owner in chat — "config.yaml + avviso riavvio (Recommended)" |
| Q4 | Who can access it? | 2026-12-25, owner in chat — "Stesso token API (Recommended)" |
| Q5 | Where do edits persist given the Docker container has no config.yaml and a read-only rootfs? | 2026-12-25, owner in chat — "File config host montato (Recommended)" |
## Approvals

| Target | Approved | Digest | Signature |
|---|---|---|---|
| Design answers | 2026-12-25, owner in chat — "Sì, approvo (Recommended)" | sha256:404d789e26eac4e0de47ebba2feddb6747846acc9f80baac5899404b330d0775 | sig:AEZIk4hvq2ILmo0c4bDzUs6T2HyxfdbXi2l8AH+huTkXavHZUYsRAgoQzgetS0AGrfOLgqLCPhn9ZMD7seXEBg== |
