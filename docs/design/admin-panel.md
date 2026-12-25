# Program design — admin panel

> Not a source of truth: the behaviour is specified by issue #244, `docs/specs/admin-panel.md`
> and the ADRs it cites (0019 config precedence, 0022/0023 module layers and doors, 0027 host
> access). This file owns only the shapes for the change and expires when the implementation lands.

Feature: `admin-panel` · Tracker: #244 · Branch: `feat-admin-panel`

## Why

Cortex exposes only `/health` (database, mqtt, llm). The owner cannot see the state of sessions,
goals, memory, rules, minions, traces, the safety store or background tasks in one place, cannot
see where an effective configuration value comes from, and cannot change a setting without
editing a file on the host and restarting. Three tickets deliver it: #245 status + `/admin` shell,
#246 statistics, #247 configuration read/write + host config mount.

## Shape

- **HTTP surface in `cortex.api`**: `src/cortex/api/routes/admin_panel.py` (router with `/admin`,
  `/admin/status`, `/admin/stats`, `/admin/config` GET/PUT), with collectors in
  `src/cortex/api/admin_status.py` and `src/cortex/api/admin_stats.py`. The existing
  `admin_auth` and `minions` routers are untouched; all JSON routes depend on `get_api_key`.
- **Config lives in its own module**: `cortex.config.loader.resolve_config_file()` honours
  `CONFIG_FILE`; `cortex.config.readout.config_snapshot()` resolves effective values and sources
  (env > file > dotenv > default, ADR-0019), masks secrets and reports `restart_required`;
  `cortex.config.writer.apply_config_changes()` checks the allowlist and env-lock, validates the
  candidate via `load_settings`, backs up to `<safety store>/config-backups/` and writes the
  target file atomically (temp file in the same directory + `os.replace`).
- **Small readouts next to the components**: `EventBus.status()` returns running/subscriptions/
  published (publish increments the counter); `CircuitBreakerLLMClient.breaker_status()` returns
  module, state and `retry_after_s`. The tool executor's existing `circuit_breaker` and `metrics`
  properties are reused.
- **Wiring in `main.py`**: the app-state dict gains `tool_executor_service`, `rule_llm_client`,
  `trace_recorder`, `evidence_store`, `pattern_detector`, `abduction`, `context_inference` and
  `background_tasks`. No new module, no new dependency, no migration.
- **Static page**: `src/cortex/api/static/admin.html` is served by `GET /admin` (no token on the
  shell, no data in it) and calls the JSON endpoints with the Bearer token kept in localStorage,
  like `/ui`.
- **Deploy**: `docker/config-file.sh` one-shot seeds `${HOME}/.config/cortex/config/config.yaml`
  from the repo's `config.yaml` only when absent, chowned to `UID_ARG:GID_ARG`; compose mounts
  `${HOME}/.config/cortex/config:/var/lib/cortex/config` rw and sets
  `CONFIG_FILE=/var/lib/cortex/config/config.yaml`.

## Call stack

```diff
 GET /admin/status
+  admin_status_route(key = Depends(get_api_key), state = Depends(get_app_state))
+    collect_status(state, settings, process_started_at)
+      database: db_pool.acquire() + SELECT 1
+      event_bus: EventBus.status()
+      mqtt: minion_service.is_connected()
+      llm: configured provider/model (api_key_configured bool)
+      circuit_breakers: CircuitBreakerLLMClient.breaker_status() + ToolExecutorService.circuit_breaker
+      background_tasks: Task.done()/cancelled()
+      trace_sidecar: GET {sidecar_url}/health (short timeout)
+      host_access: GET /v1/health over socket/base_url; enabled/socket/token_file only
+      safety_store: backups/ + journal entries
 GET /admin/stats
+  admin_stats_route(key = Depends(get_api_key), db_pool = Depends(get_db_pool))
+    collect_stats(db_pool, settings)
+      SELECT counts + bounded recent lists (sessions, goals, memory, rules, minions, traces, tokens)
+      safety store: backups/, snapshots/, journal.jsonl
 GET /admin/config
+  admin_config_get(key = Depends(get_api_key))
+    config_snapshot()
+      resolve_config_file()
+      env > file > dotenv > default per key; secrets value=null; restart_required by mtime
 PUT /admin/config
+  admin_config_put(request: ConfigUpdateRequest, key = Depends(get_api_key))
+    apply_config_changes(changes, config_path, safety_store_dir)
+      allowlist + env-lock + candidate validation (load_settings)
+      backup previous bytes -> <safety store>/config-backups/
+      line-preserving edit + temp file + os.replace
```

## File tree

```diff
 docs
~  └── specs/admin-panel.md            # MODIFIED — this feature's spec
+  ├── design/admin-panel.md            # NEW — this program design
~  └── models/admin-panel.md            # NEW (phase 6) — as-built feature model
 src/cortex/api
~  ├── main.py                          # MODIFIED — include admin_panel router, GET /admin route
+  ├── admin_status.py                  # NEW — status collectors
+  ├── admin_stats.py                   # NEW — stats collectors (SELECT-only)
~  ├── schemas.py                       # MODIFIED — ConfigUpdateRequest
~  ├── routes/__init__.py               # MODIFIED — export admin_panel_router
+  ├── routes/admin_panel.py            # NEW — /admin, /admin/status, /admin/stats, /admin/config
~  └── static/admin.html                # NEW — self-contained admin page
 src/cortex/config
~  ├── loader.py                        # MODIFIED — resolve_config_file(), CONFIG_FILE, new search path
+  ├── readout.py                        # NEW — effective values, sources, masking, restart_required
+  ├── writer.py                         # NEW — allowlist, validation, backup, atomic write
~  └── __init__.py                      # MODIFIED — publish readout/writer names
 src/cortex/events/bus.py               # MODIFIED — status(), published counter
 src/cortex/llm/wrapper.py              # MODIFIED — breaker_status()
 src/cortex/main.py                     # MODIFIED — app-state wiring + CortexApp fields
 docker/config-file.sh                  # NEW — seed host config dir + file, chown
 docker-compose.yml                     # MODIFIED — config-file one-shot, rw config mount, CONFIG_FILE
 tests/unit/api/test_admin_panel.py     # NEW — status/stats route contracts
 tests/unit/test_admin_config.py        # NEW — readout/writer contracts
 tests/unit/test_events_bus.py          # MODIFIED — EventBus.status()
 tests/unit/test_llm_wrapper.py         # MODIFIED — breaker_status()
 tests/unit/test_docker_hygiene.py      # MODIFIED — config-file one-shot/mount
```

## Type signatures

```json design
{
  "feature": "admin-panel",
  "signatures": [
    {
      "module": "src/cortex/events/bus.py",
      "language": "python",
      "code": "def status(self) -> dict[str, Any]:\n    ..."
    },
    {
      "module": "src/cortex/events/bus.py",
      "language": "python",
      "code": "async def publish(self, event: BaseEvent) -> None:\n    ..."
    },
    {
      "module": "src/cortex/llm/wrapper.py",
      "language": "python",
      "code": "def breaker_status(self) -> dict[str, Any]:\n    ..."
    },
    {
      "module": "src/cortex/config/loader.py",
      "language": "python",
      "code": "def resolve_config_file() -> Path | None:\n    ..."
    },
    {
      "module": "src/cortex/config/readout.py",
      "language": "python",
      "code": "def config_snapshot(config_path: Path | None = None, process_started_at: float | None = None) -> dict[str, Any]:\n    ..."
    },
    {
      "module": "src/cortex/config/writer.py",
      "language": "python",
      "code": "def apply_config_changes(changes: dict[str, Any], *, config_path: Path, safety_store_dir: Path) -> dict[str, Any]:\n    ..."
    },
    {
      "module": "src/cortex/api/admin_status.py",
      "language": "python",
      "code": "async def collect_status(state: Mapping[str, Any], settings: Settings, *, process_started_at: float) -> dict[str, Any]:\n    ..."
    },
    {
      "module": "src/cortex/api/admin_stats.py",
      "language": "python",
      "code": "async def collect_stats(db_pool: asyncpg.Pool, settings: Settings) -> dict[str, Any]:\n    ..."
    },
    {
      "module": "src/cortex/api/routes/admin_panel.py",
      "language": "python",
      "code": "async def admin_page() -> FileResponse:\n    ..."
    },
    {
      "module": "src/cortex/api/routes/admin_panel.py",
      "language": "python",
      "code": "async def admin_status_route(key: str = Depends(get_api_key), state: dict[str, Any] = Depends(get_app_state)) -> dict[str, Any]:\n    ..."
    },
    {
      "module": "src/cortex/api/routes/admin_panel.py",
      "language": "python",
      "code": "async def admin_stats_route(key: str = Depends(get_api_key), db_pool: asyncpg.Pool = Depends(get_db_pool)) -> dict[str, Any]:\n    ..."
    },
    {
      "module": "src/cortex/api/routes/admin_panel.py",
      "language": "python",
      "code": "async def admin_config_get(key: str = Depends(get_api_key)) -> dict[str, Any]:\n    ..."
    },
    {
      "module": "src/cortex/api/routes/admin_panel.py",
      "language": "python",
      "code": "async def admin_config_put(request: ConfigUpdateRequest, key: str = Depends(get_api_key)) -> dict[str, Any]:\n    ..."
    },
    {
      "module": "src/cortex/main.py",
      "language": "python",
      "code": "async def initialize_app() -> CortexApp:\n    ..."
    }
  ],
  "data_flow": {
    "nodes": [
      {
        "id": "admin_status_route",
        "kind": "add",
        "module": "src/cortex/api/routes/admin_panel.py"
      },
      {
        "id": "collect_status",
        "kind": "add",
        "module": "src/cortex/api/admin_status.py"
      },
      {
        "id": "EventBus.status",
        "kind": "add",
        "module": "src/cortex/events/bus.py"
      },
      {
        "id": "CircuitBreakerLLMClient.breaker_status",
        "kind": "add",
        "module": "src/cortex/llm/wrapper.py"
      },
      {
        "id": "admin_stats_route",
        "kind": "add",
        "module": "src/cortex/api/routes/admin_panel.py"
      },
      {
        "id": "collect_stats",
        "kind": "add",
        "module": "src/cortex/api/admin_stats.py"
      },
      {
        "id": "admin_config_get",
        "kind": "add",
        "module": "src/cortex/api/routes/admin_panel.py"
      },
      {
        "id": "admin_config_put",
        "kind": "add",
        "module": "src/cortex/api/routes/admin_panel.py"
      },
      {
        "id": "config_snapshot",
        "kind": "add",
        "module": "src/cortex/config/readout.py"
      },
      {
        "id": "resolve_config_file",
        "kind": "add",
        "module": "src/cortex/config/loader.py"
      },
      {
        "id": "apply_config_changes",
        "kind": "add",
        "module": "src/cortex/config/writer.py"
      }
    ],
    "edges": [
      {"from": "admin_status_route", "to": "collect_status"},
      {"from": "collect_status", "to": "EventBus.status"},
      {"from": "collect_status", "to": "CircuitBreakerLLMClient.breaker_status"},
      {"from": "admin_stats_route", "to": "collect_stats"},
      {"from": "admin_config_get", "to": "config_snapshot"},
      {"from": "config_snapshot", "to": "resolve_config_file"},
      {"from": "admin_config_put", "to": "apply_config_changes"}
    ]
  },
  "contracts": [
    {
      "site": "admin_status_route",
      "callee": "collect_status",
      "exits": [
        {
          "kind": "returns",
          "type": "dict[str, Any] — {status, version, timestamp, subsystems}",
          "handled_at": "src/cortex/api/routes/admin_panel.py: admin_status_route returns the dict as the JSON body of GET /admin/status"
        },
        {
          "kind": "absent",
          "type": "never None — collect_status always builds a subsystems dict, even when every collector fails",
          "handled_at": "src/cortex/api/admin_status.py: collect_status seeds each subsystem with an unknown/unhealthy entry before probing"
        },
        {
          "kind": "raises",
          "type": "collector exceptions are absorbed per subsystem; only an unexpected top-level failure escapes (500)",
          "handled_at": "src/cortex/api/admin_status.py: each probe is wrapped in try/except and recorded in its subsystem entry; src/cortex/api/main.py: global exception handler answers 500"
        },
        {
          "kind": "effect",
          "type": "reads DB/state/sidecars; no writes",
          "handled_at": null
        }
      ]
    },
    {
      "site": "collect_status",
      "callee": "EventBus.status",
      "exits": [
        {
          "kind": "returns",
          "type": "dict with running, subscriptions, published",
          "handled_at": "src/cortex/api/admin_status.py: merged into subsystems['event_bus'].detail"
        },
        {
          "kind": "absent",
          "type": "event_bus absent from app state (standalone/test) -> subsystem unknown with detail error",
          "handled_at": "src/cortex/api/admin_status.py: missing service is caught as AttributeError/KeyError and the entry is marked unknown"
        },
        {
          "kind": "raises",
          "type": "no ordinary exception — status() only reads internal counters",
          "handled_at": "src/cortex/api/admin_status.py: the probe's try/except records unhealthy on any exception"
        },
        {
          "kind": "effect",
          "type": "none",
          "handled_at": null
        }
      ]
    },
    {
      "site": "collect_status",
      "callee": "CircuitBreakerLLMClient.breaker_status",
      "exits": [
        {
          "kind": "returns",
          "type": "dict with module, state ('closed'|'open'|'half_open'), retry_after_s",
          "handled_at": "src/cortex/api/admin_status.py: appended to subsystems['circuit_breakers'].detail['llm']"
        },
        {
          "kind": "absent",
          "type": "no wrapped LLM client in state -> llm breaker list is empty, subsystem healthy/unknown as configured",
          "handled_at": "src/cortex/api/admin_status.py: the list starts empty and only non-None clients are inspected"
        },
        {
          "kind": "raises",
          "type": "no ordinary exception — reads the breaker state property",
          "handled_at": "src/cortex/api/admin_status.py: probe try/except marks circuit_breakers unhealthy"
        },
        {
          "kind": "effect",
          "type": "none",
          "handled_at": null
        }
      ]
    },
    {
      "site": "admin_stats_route",
      "callee": "collect_stats",
      "exits": [
        {
          "kind": "returns",
          "type": "dict with generated_at and sections sessions, goals, memory, rules, minions, traces, safety, tokens",
          "handled_at": "src/cortex/api/routes/admin_panel.py: admin_stats_route returns it as the JSON body of GET /admin/stats"
        },
        {
          "kind": "absent",
          "type": "never None — unavailable sections answer {\"unavailable\": message} while others stay present",
          "handled_at": "src/cortex/api/admin_stats.py: each section is collected in its own try/except"
        },
        {
          "kind": "raises",
          "type": "DB failure during a section becomes that section's unavailable marker; unexpected top-level failure is 500",
          "handled_at": "src/cortex/api/admin_stats.py: per-section try/except; src/cortex/api/main.py: global handler 500"
        },
        {
          "kind": "effect",
          "type": "SELECT-only reads on Postgres and the safety store",
          "handled_at": null
        }
      ]
    },
    {
      "site": "admin_config_get",
      "callee": "config_snapshot",
      "exits": [
        {
          "kind": "returns",
          "type": "dict — {config_file, restart_required, sections}",
          "handled_at": "src/cortex/api/routes/admin_panel.py: admin_config_get returns it as the JSON body of GET /admin/config"
        },
        {
          "kind": "absent",
          "type": "config file may be absent: sections report defaults/dotenv/env, config_file is the resolved target path",
          "handled_at": "src/cortex/config/readout.py: absent file is treated as empty YAML; resolve result falls back to ~/.config/cortex/config/config.yaml"
        },
        {
          "kind": "raises",
          "type": "ErrnoError/ValidationError if a source is unreadable or invalid -> 500",
          "handled_at": "src/cortex/api/routes/admin_panel.py: route lets the global exception handler return 500 with detail"
        },
        {
          "kind": "effect",
          "type": "reads config sources; no writes",
          "handled_at": null
        }
      ]
    },
    {
      "site": "config_snapshot",
      "callee": "resolve_config_file",
      "exits": [
        {
          "kind": "returns",
          "type": "Path | None — CONFIG_FILE, else find_config_file(), else ~/.config/cortex/config/config.yaml",
          "handled_at": "src/cortex/config/readout.py: the resolved path is reported as config_file and read as the file source"
        },
        {
          "kind": "absent",
          "type": "None only when no explicit path is configured and no candidate exists; readout uses the conventional target path",
          "handled_at": "src/cortex/config/readout.py: falls back to Path.home()/'.config/cortex/config/config.yaml'"
        },
        {
          "kind": "raises",
          "type": "no ordinary exception — environment and path checks only",
          "handled_at": "src/cortex/api/routes/admin_panel.py: global handler 500 if an OS error still escapes"
        },
        {
          "kind": "effect",
          "type": "none",
          "handled_at": null
        }
      ]
    },
    {
      "site": "admin_config_put",
      "callee": "apply_config_changes",
      "exits": [
        {
          "kind": "returns",
          "type": "dict — {changed, backup, restart_required, values}",
          "handled_at": "src/cortex/api/routes/admin_panel.py: admin_config_put adds config_file and returns 200 JSON"
        },
        {
          "kind": "absent",
          "type": "empty changes -> 400 invalid_request; never a silent success",
          "handled_at": "src/cortex/api/routes/admin_panel.py: route rejects an empty changes dict before calling the writer; src/cortex/config/writer.py: writer also raises ConfigRejected('invalid_request')"
        },
        {
          "kind": "raises",
          "type": "ConfigRejected(invalid_request 400 / env_locked 409 / validation_error 422) or ConfigWriteFailed (500), file untouched",
          "handled_at": "src/cortex/api/routes/admin_panel.py: catches ConfigRejected and maps its status/code/detail to HTTPException; ConfigWriteFailed becomes 500 write_failed"
        },
        {
          "kind": "effect",
          "type": "writes one backup file in <safety store>/config-backups/ and atomically replaces the config file",
          "handled_at": null
        }
      ]
    }
  ]
}
```

## Tests (the exits above are the list)

- `GET /admin/status`, `GET /admin/stats`, `GET /admin/config`, `PUT /admin/config` answer 401
  without or with an invalid Bearer token; `GET /admin` serves HTML with no data.
- A collector that raises marks only its subsystem `unhealthy`; the response is still 200 with
  the other subsystems present. Same for a failing stats section (`{"unavailable": ...}`).
- `EventBus.status()` reports running, subscription count and published count; `publish` increments
  the counter. `CircuitBreakerLLMClient.breaker_status()` reports module, state and retry_after
  for closed/open/half_open.
- Host-access entry carries only `enabled`, `socket`, `token_file` and reachability — no policy
  or audit content.
- `config_snapshot`: sources follow env > file > dotenv > default; secret fields have
  `value=null, secret=true`; `database.url` is masked; `editable` excludes env-locked and
  non-allowlisted keys; `restart_required` tracks file mtime vs process start.
- `apply_config_changes`: valid change is written line-preserving, backed up under
  `<store>/config-backups/`, re-parses and reloads to the new value; rejected requests
  (empty/unknown/secret/non-editable 400, env-locked 409, validation 422, unknown tool name 422)
  leave the file byte-identical; a backup/write failure returns 500 and leaves the original file;
  env still wins over the file after a write.
- Docker compose: `config-file` one-shot creates a missing config from `./config.yaml`, never
  overwrites an existing one, chowns to UID/GID; app mounts the config directory rw and sets
  `CONFIG_FILE`.

## Decision — host config directory mounted rw into the container

- **Choice**: a dedicated host directory `~/.config/cortex/config/` holds `config.yaml`; compose
  mounts that directory at `/var/lib/cortex/config` rw and sets
  `CONFIG_FILE=/var/lib/cortex/config/config.yaml`; a `config-file` one-shot seeds the file from
  `./config.yaml` only when missing and chowns it to the app's uid/gid. Env precedence is
  unchanged; env-locked keys are read-only in the panel.
- **Alternatives rejected**: mounting `./config.yaml` from the repo makes every UI edit dirty the
  git tree; a single-file mount cannot host the temp file the atomic rename needs (read-only
  rootfs); an overlay in the safety store splits configuration into two files; editing the baked
  image file would vanish on the next container.
- **Consequences**: the panel persists edits across container recreation; secrets and bootstrap
  keys stay read-only; the directory mount is writable by the app user, which is the same trust
  level as the host file.
- **Owner sign-off**: 2026-12-25, owner in chat — "File config host montato (Recommended)".

## Decision — non-secret allowlist, validated, atomic write with backup, restart required

- **Choice**: `PUT /admin/config` accepts only an explicit allowlist of non-secret keys whose
  effective source is not the environment; validation runs through `load_settings` before any
  byte is written; the previous bytes go to `<safety store>/config-backups/` and the target file
  is replaced atomically; the response and the page report `restart_required: true` because
  `get_settings()` stays cached per process.
- **Alternatives rejected**: live reload/overlay in DB needs reload plumbing in every module;
  rewriting the YAML with `safe_dump` would drop the file's comments; allowing all keys would let
  a UI edit clobber env-locked bootstrap settings and secrets.
- **Consequences**: edits take effect on restart; comments outside the edited key survive; every
  accepted change has a restorable backup; rejected requests are side-effect free.
- **Owner sign-off**: 2026-12-25, owner in chat — "config.yaml + avviso riavvio (Recommended)" and
  "Ok approvo tutto".

## Decision — reuse the existing Bearer API token

- **Choice**: every `/admin` JSON route depends on the existing `get_api_key`; the browser stores
  the same token in localStorage as `/ui`; no role column or migration is added.
- **Alternatives rejected**: an admin/client role split needs a migration and token re-issuance
  for a single-user personal system; localhost-only access is unsafe on LAN/tailnet.
- **Consequences**: any valid token can read the panel and edit allowlisted config; `/admin` HTML
  carries no data and requires no token itself.
- **Owner sign-off**: 2026-12-25, owner in chat — "Stesso token API (Recommended)".
