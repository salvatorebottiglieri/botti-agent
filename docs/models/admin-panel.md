---
feature: admin-panel
area: api
entities: [HealthStatus, ConfigEdit]
issue: https://github.com/salvatorebottiglieri/botti-agent/issues/244
---

# Model: admin-panel

The owner-only admin surface as built through #244/#245/#246/#247: one static page
and four JSON endpoints over the system's subsystems and configuration. Spec:
`docs/specs/admin-panel.md`; design: `docs/design/admin-panel.md`.

## Lifecycle inventory

| Entity | Moves in time? | Statechart |
|---|---|---|
| `HealthStatus` | yes — derived per request from probes (`healthy`, `unhealthy`, `unknown`) | required, see [HealthStatus](#healthstatus) |
| `ConfigEdit` | yes — proposed, rejected on validation, saved (restart required), applied after a process restart | required, see [ConfigEdit](#configedit) |
| `AdminPage` | no — a stateless browser view whose token lives in localStorage | — |

## Elements

| ID | Kind | Code | Source |
|---|---|---|---|
| AdminPage | route | src.cortex.api.routes.admin_panel.admin_page | `src/cortex/api/routes/admin_panel.py:39` |
| StatusRoute | route | src.cortex.api.routes.admin_panel.admin_status_route | `src/cortex/api/routes/admin_panel.py:55` |
| StatsRoute | route | src.cortex.api.routes.admin_panel.admin_stats_route | `src/cortex/api/routes/admin_panel.py:71` |
| ConfigGet | route | src.cortex.api.routes.admin_panel.admin_config_get | `src/cortex/api/routes/admin_panel.py:84` |
| ConfigPut | route | src.cortex.api.routes.admin_panel.admin_config_put | `src/cortex/api/routes/admin_panel.py:96` |
| StatusCollector | module | src.cortex.api.admin_status | `src/cortex/api/admin_status.py` |
| StatsCollector | module | src.cortex.api.admin_stats | `src/cortex/api/admin_stats.py` |
| Readout | module | src.cortex.config.readout | `src/cortex/config/readout.py` |
| Writer | module | src.cortex.config.writer | `src/cortex/config/writer.py` |
| ResolveConfig | symbol | src.cortex.config.loader.resolve_config_file | `src/cortex/config/loader.py` |
| ConfigSnapshot | symbol | src.cortex.config.readout.config_snapshot | `src/cortex/config/readout.py` |
| ApplyChanges | symbol | src.cortex.config.writer.apply_config_changes | `src/cortex/config/writer.py` |
| CollectStatus | symbol | src.cortex.api.admin_status.collect_status | `src/cortex/api/admin_status.py` |
| CollectStats | symbol | src.cortex.api.admin_stats.collect_stats | `src/cortex/api/admin_stats.py` |
| EventBusStatus | symbol | src.cortex.events.bus.EventBus.status | `src/cortex/events/bus.py` |
| BreakerStatus | symbol | src.cortex.llm.wrapper.CircuitBreakerLLMClient.breaker_status | `src/cortex/llm/wrapper.py` |
| HealthStatus | entity | src.cortex.api.schemas.HealthStatus | `src/cortex/api/schemas.py` |
| SafetyStore | module | src.cortex.safety | `src/cortex/safety/` |
| HostAccess | module | src.cortex.hostaccess | `src/cortex/hostaccess/` |
| Compose | external | docker-compose.yml | `docker-compose.yml` |

## Flow

```mermaid
flowchart LR
  Browser[AdminPage] -->|Bearer token| Router[admin_panel router]
  Router -->|invalid token| E401[401]
  Router --> Status[StatusRoute]
  Status --> CollectStatus[CollectStatus]
  CollectStatus --> DB[(Postgres)]
  CollectStatus --> Bus[EventBusStatus]
  CollectStatus --> Breaker[BreakerStatus]
  CollectStatus --> Safety[(SafetyStore)]
  CollectStatus --> Sidecar[HostAccess health only]
  Router --> Stats[StatsRoute]
  Stats --> CollectStats[CollectStats]
  CollectStats --> DB
  CollectStats --> Safety
  Router --> Get[ConfigGet]
  Get --> Readout[Readout]
  Readout --> Snapshot[ConfigSnapshot]
  Snapshot --> Resolve[ResolveConfig]
  Router --> Put[ConfigPut]
  Put --> Writer[Writer]
  Writer --> Apply[ApplyChanges]
  Apply -->|valid| Backup[Backup in SafetyStore]
  Backup --> File[Atomic write config.yaml]
  Compose[Compose] -->|mounts rw| File
  Apply -->|rejected 400/409/422| Untouched[File untouched]
```

## Sequence

```mermaid
sequenceDiagram
  participant B as Browser (admin.html)
  participant R as admin_panel router
  participant A as get_api_key
  participant C as StatusCollector / StatsCollector
  participant CFG as readout / writer
  participant DB as Postgres
  participant FS as SafetyStore + config.yaml

  B->>R: GET /admin/status (Bearer)
  R->>A: validate token
  A-->>R: valid or 401
  R->>C: collect_status(state, settings)
  C->>DB: SELECT 1 and counts
  C->>FS: backups and journal
  C-->>R: subsystems
  R-->>B: 200 JSON

  B->>R: PUT /admin/config {changes}
  R->>CFG: apply_config_changes
  CFG->>CFG: allowlist, env-lock, load_settings validation
  alt rejected
    CFG-->>R: ConfigRejected 400/409/422
    R-->>B: error JSON, file untouched
  else accepted
    CFG->>FS: backup previous bytes + atomic replace
    CFG-->>R: changed, backup, restart_required
    R-->>B: 200 JSON + restart banner
  end
```

## State machines

### HealthStatus

Every subsystem probe in `collect_status` ends in one of the existing `HealthStatus`
values; a failing collector turns only its own entry unhealthy (N-7).

```mermaid
stateDiagram-v2
  %% HealthStatus
  [*] --> unknown : probe absent
  unknown --> healthy : probe succeeds
  unknown --> unhealthy : probe fails
  healthy --> unhealthy : probe fails
  unhealthy --> healthy : probe succeeds
  healthy --> [*]
  unhealthy --> [*]
  unknown --> [*]
```

### ConfigEdit

The config write path: validation runs before any byte is written, a rejected edit
never touches the file, and a saved edit needs a restart to become the process's
cached settings.

```mermaid
stateDiagram-v2
  %% ConfigEdit
  [*] --> proposed : PUT /admin/config
  proposed --> rejected : invalid or locked (400/409/422)
  proposed --> saved : validated, backup + atomic write
  saved --> applied : process restart reloads settings
  rejected --> [*]
  saved --> [*]
  applied --> [*]
```

## Model changes

| # | Element | Change | Why | Approval |
|---|---|---|---|---|
| 1 | `HealthStatus` | + | #245 builds the per-subsystem status collector and the Status view over the existing `HealthStatus` values (`healthy` / `unhealthy` / `unknown`) | https://github.com/salvatorebottiglieri/botti-agent/issues/245 |
| 2 | `ConfigEdit` | + | #247 adds the configuration write lifecycle: proposed → rejected or saved, applied after restart | https://github.com/salvatorebottiglieri/botti-agent/issues/247 |
