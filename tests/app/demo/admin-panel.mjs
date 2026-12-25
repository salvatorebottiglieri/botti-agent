// The demo of the admin panel (#244): fifteen steps of its acceptance criteria, driven against the
// real FastAPI app in a headless Chromium over the DevTools protocol.
//
//   node tests/app/demo/admin-panel.mjs [--out DIR] [--store PATH] [--root DIR]
//                                       [--chromium PATH] [--keep]
//
// The server is tests/app/demo/admin-panel-server.py: the real create_api_app(get_settings()) under
// uvicorn, with a fake in-memory asyncpg pool, a real EventBus, a real LLM circuit breaker and a
// real tool circuit breaker. No Postgres, MQTT or LLM network is touched.
//
// A demo, not a test: it walks the feature the way the spec tells it, asserts every step and
// exits 0 only when all fifteen hold. The stills and the transcript are its by-product; the proof
// is the exit code.
//
// The fifteen steps, in order (docs/specs/admin-panel.md):
//   AC-1  /admin/status needs a valid Bearer token; /admin serves the page shell;
//   AC-2  a failing collector degrades only its subsystem;
//   AC-3  event-bus counters and the llm circuit breaker entry are reported;
//   AC-4  browser: empty state, token entry, ten subsystem rows and tiles, reload persistence;
//   AC-5  host_access reports only enabled/socket/token_file/reachable (no policy/audit);
//   AC-6  /admin/stats reports every section with the fake pool counts;
//   AC-7  a failing stats section is local and the recent lists stay bounded;
//   AC-8  the read paths issue only SELECTs and add no migration;
//   AC-9  browser: Statistiche tab tiles, scrollable journal and empty/error containers;
//   AC-10 /admin/config reports sources, masking and editability;
//   AC-11 a valid PUT backs up and writes atomically; the page shows the restart banner;
//   AC-12 rejected edits answer 400/409/422 and leave the file byte-identical;
//   AC-13 env still wins after the write; restart_required flips false -> true;
//   AC-14 compose and docker/config-file.sh seed the host config safely;
//   AC-15 browser: source badges, locked env key, valid edit and invalid edit banners.

import { deepStrictEqual as expectEqual, ok as expect } from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url)); // tests/app/demo
const DEFAULT_REPO = path.resolve(HERE, "..", "..", ".."); // the checkout
const SLUG = "admin-panel";
const FALLBACK_PYTHON = "/mnt/muletto/workspace/cortex/.venv/bin/python";
const SCRIPT = "tests/app/demo/admin-panel.mjs";

// --- arguments ----------------------------------------------------------------------------------

function expandHome(value) {
  if (typeof value !== "string") return value;
  if (value === "~") return os.homedir();
  if (value.startsWith("~/")) return path.join(os.homedir(), value.slice(2));
  return value;
}

function option(name, fallback) {
  const at = process.argv.indexOf(`--${name}`);
  if (at === -1) return fallback;
  const value = process.argv[at + 1];
  return value === undefined || value.startsWith("--") ? fallback : value;
}

const KEEP = process.argv.includes("--keep");
const ROOT = path.resolve(expandHome(option("root", DEFAULT_REPO)));
const CHROMIUM = path.resolve(expandHome(option("chromium", path.join(os.homedir(),
  ".cache/ms-playwright/chromium-1148/chrome-linux/chrome"))));
const STAMP = new Date().toISOString().replace(/[:.]/g, "-");
const STATE_ROOT = process.env.XDG_STATE_HOME
  ? path.join(process.env.XDG_STATE_HOME, "agentic-workflow")
  : path.join(os.homedir(), ".local/state/agentic-workflow");
const OUT = path.resolve(expandHome(option("out", path.join(STATE_ROOT, "demos", SLUG, STAMP))));
// --store is accepted for parity with the workflow's demo runner and ignored: this demo writes
// only stills and a transcript under --out.
option("store", "");

function pythonFor(root) {
  const local = path.join(root, ".venv/bin/python");
  return fs.existsSync(local) ? local : FALLBACK_PYTHON;
}

const PYTHON = pythonFor(ROOT);
const SERVER_SCRIPT = path.join(ROOT, "tests/app/demo/admin-panel-server.py");
const TOKEN = `ctx_demo_${crypto.randomBytes(16).toString("hex")}`;

// --- helpers ------------------------------------------------------------------------------------

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const started = Date.now();
const transcript = [];
let transcriptPath = null;

function flushTranscript() {
  if (transcriptPath) fs.writeFileSync(transcriptPath, `${transcript.join("\n")}\n`);
}

function say(line) {
  console.log(line);
  transcript.push(line);
  flushTranscript();
}

function freePort() {
  return new Promise((resolve, reject) => {
    const probe = net.createServer();
    probe.on("error", reject);
    probe.listen(0, "127.0.0.1", () => {
      const { port } = probe.address();
      probe.close(() => resolve(port));
    });
  });
}

async function waitForHttp(url, what, ms = 30000) {
  const until = Date.now() + ms;
  while (Date.now() < until) {
    try {
      const response = await fetch(url);
      if (response.ok) return;
    } catch { /* not up yet */ }
    await sleep(100);
  }
  throw new Error(`timeout waiting for ${what} (${url})`);
}

function kill(child, signal = "SIGTERM") {
  try { child.kill(signal); } catch { /* already gone */ }
}

// --- the demo server and Chromium --------------------------------------------------------------

async function startServer(port, stateDir) {
  fs.mkdirSync(stateDir, { recursive: true });
  fs.mkdirSync(OUT, { recursive: true });
  const log = fs.openSync(path.join(OUT, "server.log"), "w");
  const child = spawn(PYTHON, [
    SERVER_SCRIPT,
    "--port", String(port),
    "--state-dir", stateDir,
    "--token", TOKEN,
  ], {
    cwd: ROOT,
    stdio: ["ignore", log, log],
    env: { ...process.env, PYTHONPATH: path.join(ROOT, "src") },
  });
  await waitForHttp(`http://127.0.0.1:${port}/`, "the demo server");
  return child;
}

async function startChromium(port, userDataDir) {
  fs.mkdirSync(userDataDir, { recursive: true });
  const log = fs.openSync(path.join(OUT, "chromium.log"), "w");
  const child = spawn(CHROMIUM, ["--headless=new", "--no-sandbox", "--disable-gpu",
    "--hide-scrollbars", "--no-first-run", "--no-default-browser-check",
    `--remote-debugging-port=${port}`, `--user-data-dir=${userDataDir}`, "about:blank"],
    { stdio: ["ignore", log, log] });
  await waitForHttp(`http://127.0.0.1:${port}/json/version`, "Chromium's DevTools endpoint");
  return child;
}

// --- the DevTools protocol (same minimal connect/ev/waitFor pattern as home-light.mjs) ---------

async function connect(port) {
  const target = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`,
    { method: "PUT" })).json();
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.addEventListener("open", resolve, { once: true });
    ws.addEventListener("error", () => reject(new Error("cannot open the DevTools socket")), { once: true });
  });
  let nextId = 0;
  const pending = new Map();
  const pageErrors = [];
  ws.addEventListener("message", (event) => {
    const message = JSON.parse(event.data);
    if (message.id) {
      const done = pending.get(message.id);
      pending.delete(message.id);
      if (done) done(message);
    } else if (message.method === "Runtime.exceptionThrown") {
      pageErrors.push(message.params.exceptionDetails.text);
    }
  });
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++nextId;
    pending.set(id, (m) => (m.error ? reject(new Error(`${method}: ${m.error.message}`)) : resolve(m.result)));
    ws.send(JSON.stringify({ id, method, params }));
  });
  const ev = async (expression) => {
    const out = await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
    if (out.exceptionDetails) {
      throw new Error(`the page threw: ${out.exceptionDetails.exception?.description || out.exceptionDetails.text}`);
    }
    return out.result.value;
  };
  const waitFor = async (expression, what, ms = 30000) => {
    const until = Date.now() + ms;
    while (Date.now() < until) {
      if (await ev(`Boolean(${expression})`)) return;
      await sleep(100);
    }
    throw new Error(`timeout waiting for ${what}`);
  };
  return { ws, send, ev, waitFor, pageErrors };
}

// --- the demo ----------------------------------------------------------------------------------

let server = null;
let chromium = null;
let page = null;
let stateDir = null;
let profileDir = null;
let exitCode = 1;
let stepNumber = 0;
let currentStepName = null;
const artefacts = [];
const steps = [];

async function step(name, run) {
  stepNumber += 1;
  currentStepName = name;
  const at = Date.now();
  process.stdout.write(`${stepNumber}. ${name} … `);
  try {
    await run();
  } catch (error) {
    try {
      const shot = await page.send("Page.captureScreenshot", { format: "png" });
      const file = path.join(OUT, `step-${stepNumber}-fail.png`);
      fs.writeFileSync(file, Buffer.from(shot.data, "base64"));
      artefacts.push(file);
    } catch { /* the page may not be up */ }
    throw error;
  }
  await sleep(250);
  const shot = await page.send("Page.captureScreenshot", { format: "png" });
  const file = path.join(OUT, `step-${stepNumber}.png`);
  fs.writeFileSync(file, Buffer.from(shot.data, "base64"));
  artefacts.push(file);
  steps.push(name);
  const line = `${stepNumber}. ${name} — ok (${Date.now() - at} ms) → ${path.basename(file)}`;
  transcript.push(line);
  flushTranscript();
  console.log(`ok (${path.basename(file)})`);
}

try {
  fs.mkdirSync(OUT, { recursive: true });
  transcriptPath = path.join(OUT, "transcript.txt");
  stateDir = fs.mkdtempSync(path.join(os.tmpdir(), "demo-admin-panel-state-"));
  profileDir = path.join(OUT, "chrome");
  const [serverPort, debugPort] = [await freePort(), await freePort()];
  const base = `http://127.0.0.1:${serverPort}`;
  const authHeaders = { Authorization: `Bearer ${TOKEN}` };
  const configFile = path.join(stateDir, "config", "config.yaml");
  const configBackupsDir = path.join(stateDir, "safety", "config-backups");
  const queriesPath = path.join(stateDir, "queries.json");
  let initialConfigBytes = null;
  let initialConfigMtime = 0;
  let initialRestartRequired = null;
  let statsSnapshot = null;

  const getStatus = async () => {
    const response = await fetch(`${base}/admin/status`, { headers: authHeaders });
    expect(response.status === 200, `GET /admin/status answered ${response.status}`);
    return response.json();
  };
  const getStats = async () => {
    const response = await fetch(`${base}/admin/stats`, { headers: authHeaders });
    expect(response.status === 200, `GET /admin/stats answered ${response.status}`);
    return response.json();
  };
  const getConfig = async () => {
    const response = await fetch(`${base}/admin/config`, { headers: authHeaders });
    expect(response.status === 200, `GET /admin/config answered ${response.status}`);
    return response.json();
  };

  say(`demo ${SLUG} — status, statistics and configuration of the admin panel (#244)`);
  say(`root: ${ROOT} · python: ${PYTHON} · script: ${SCRIPT}`);

  server = await startServer(serverPort, stateDir);
  chromium = await startChromium(debugPort, profileDir);
  page = await connect(debugPort);
  await page.send("Page.enable");
  await page.send("Runtime.enable");
  await page.send("Emulation.setDeviceMetricsOverride",
    { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });

  await step("AC-1 — /admin/status needs a valid Bearer token and /admin serves the panel", async () => {
    const anon = await fetch(`${base}/admin/status`);
    expect(anon.status === 401, `GET /admin/status without a token answered ${anon.status}`);
    const anonBody = await anon.json();
    expect(!("subsystems" in anonBody) && !("status" in anonBody),
      "an unauthenticated status response leaked subsystem data");
    const bad = await fetch(`${base}/admin/status`,
      { headers: { Authorization: "Bearer not-a-real-token" } });
    expect(bad.status === 401, `GET /admin/status with an invalid token answered ${bad.status}`);
    const badBody = await bad.json();
    expect(!("subsystems" in badBody), "an invalid-token status response leaked subsystem data");
    const good = await fetch(`${base}/admin/status`, { headers: authHeaders });
    expect(good.status === 200, `GET /admin/status with the valid token answered ${good.status}`);
    const body = await good.json();
    const ten = ["database", "event_bus", "mqtt", "minions", "llm", "circuit_breakers",
      "background_tasks", "trace_sidecar", "host_access", "safety_store"].sort();
    expectEqual(Object.keys(body.subsystems).sort(), ten,
      "the status response does not carry all ten subsystems");
    expect(body.status === "healthy" || body.status === "unhealthy",
      `unexpected overall status ${body.status}`);
    expect(typeof body.version === "string" && body.version.length > 0, "missing version");
    expect(typeof body.timestamp === "string" && !Number.isNaN(Date.parse(body.timestamp)),
      "missing timestamp");

    const pageResponse = await fetch(`${base}/admin`);
    expect(pageResponse.status === 200, `GET /admin answered ${pageResponse.status}`);
    expect((pageResponse.headers.get("content-type") || "").startsWith("text/html"),
      "GET /admin is not text/html");
    const html = await pageResponse.text();
    expect(html.includes("Cortex Admin"), "the admin page shell is missing its title");
    await page.send("Page.navigate", { url: `${base}/admin` });
    await page.waitFor("document.readyState === 'complete' && document.querySelector('#token')",
      "the admin page shell");
    await page.waitFor("document.title === 'Cortex Admin'", "the admin page title");
    const tabs = await page.ev("Array.from(document.querySelectorAll('.tab')).map((t) => t.dataset.tab)");
    expectEqual(tabs, ["status", "stats", "config"],
      "the admin page tabs are not status/stats/config");
    say("AC-1 measured: /admin/status 401 without and with an invalid Bearer token, 200 with the valid token and all ten subsystems; /admin serves the HTML shell with three tabs.");
  });

  await step("AC-2 — one failing collector degrades only its subsystem", async () => {
    const response = await fetch(`${base}/admin/status`, { headers: authHeaders });
    expect(response.status === 200, `status answered ${response.status}`);
    const body = await response.json();
    const s = body.subsystems;
    expect(s.trace_sidecar.status === "unhealthy",
      `trace_sidecar status is ${s.trace_sidecar.status}`);
    expect(s.trace_sidecar.detail.url === "http://127.0.0.1:1",
      `trace_sidecar url is ${s.trace_sidecar.detail.url}`);
    expect("error" in s.trace_sidecar.detail, "trace_sidecar carries no probe error");
    for (const name of ["database", "event_bus", "llm"]) {
      expect(s[name].status === "healthy", `${name} is ${s[name].status}, expected healthy`);
    }
    for (const name of ["mqtt", "minions", "circuit_breakers", "background_tasks", "host_access", "safety_store"]) {
      expect(Boolean(s[name]), `subsystem ${name} is missing`);
    }
    expect(body.status === "unhealthy", `overall status is ${body.status}, expected degraded`);
    expect(typeof s.database.latency_ms === "number", "database latency_ms is not a number");
    expect(s.mqtt.detail.connected === true, "mqtt is not connected");
    say("AC-2 measured: trace_sidecar unhealthy (dead URL http://127.0.0.1:1), database/event_bus/llm healthy, the other six subsystems still present; overall status degraded, HTTP 200.");
  });

  await step("AC-3 — event bus counters and the llm circuit breaker entry are reported", async () => {
    const body = await getStatus();
    const detail = body.subsystems.event_bus.detail;
    expect(detail.running === true, `event_bus running is ${detail.running}`);
    expect(typeof detail.subscriptions === "number" && detail.subscriptions === 1,
      `event_bus subscriptions is ${detail.subscriptions}`);
    expect(typeof detail.published === "number" && detail.published === 1,
      `event_bus published is ${detail.published}`);
    const breakers = body.subsystems.circuit_breakers.detail;
    expect(Array.isArray(breakers.llm), "circuit_breakers.llm is not a list");
    const rules = breakers.llm.find((entry) => entry.module === "rules");
    expect(Boolean(rules), `no llm breaker entry with module "rules": ${JSON.stringify(breakers.llm)}`);
    expect(["closed", "open", "half_open"].includes(rules.state),
      `unexpected breaker state ${rules.state}`);
    expect(Object.prototype.hasOwnProperty.call(rules, "retry_after_s"),
      "breaker entry has no retry_after_s key");
    expect(rules.state === "closed" && rules.retry_after_s === null,
      `rules breaker is ${rules.state}/${rules.retry_after_s}`);
    expect(breakers.tools && typeof breakers.tools.state === "string",
      "tools breaker detail missing");
    expect(breakers.tools.metrics && typeof breakers.tools.metrics.total_calls === "number",
      "tools metrics missing");
    say(`AC-3 measured: event_bus running=${detail.running} subscriptions=${detail.subscriptions} published=${detail.published}; llm breaker module=${rules.module} state=${rules.state} retry_after_s=${rules.retry_after_s}; tools breaker state=${breakers.tools.state} total_calls=${breakers.tools.metrics.total_calls}.`);
  });

  await step("AC-4 — the browser shows the empty state, accepts the token and keeps it across reload", async () => {
    const initial = await page.ev(`(() => {
      const input = document.getElementById('token');
      const styleText = document.querySelector('style') ? document.querySelector('style').textContent : '';
      return {
        token: input ? input.value : null,
        stored: localStorage.getItem('cortex.admin.token'),
        emptyTitle: (document.querySelector('#subsystems .empty-state strong') || {}).textContent || '',
        emptyText: (document.querySelector('#subsystems .empty-state') || {}).textContent || '',
        hasBannerSlot: !!document.getElementById('banner-slot'),
        hasTiles: !!document.getElementById('tiles'),
        hasSubsystems: !!document.getElementById('subsystems'),
        css: {
          loading: styleText.includes('.loading-state'),
          empty: styleText.includes('.empty-state'),
          error: styleText.includes('.banner.error'),
          ok: styleText.includes('.banner.ok'),
          warn: styleText.includes('.banner.warn'),
        },
      };
    })()`);
    expect(initial.token === "", `the token input starts as ${JSON.stringify(initial.token)}`);
    expect(initial.stored === null, `localStorage already holds a token: ${JSON.stringify(initial.stored)}`);
    expect(initial.emptyTitle === "Token richiesto",
      `empty state title is ${JSON.stringify(initial.emptyTitle)}`);
    expect(initial.emptyText.includes("Inserisci il token API"),
      "the empty state does not ask for the token");
    expect(initial.hasBannerSlot && initial.hasTiles && initial.hasSubsystems,
      "status view containers are missing");
    expect(initial.css.loading && initial.css.empty && initial.css.error
      && initial.css.ok && initial.css.warn,
      `loading/error container CSS missing: ${JSON.stringify(initial.css)}`);

    // An invalid token exercises the error container.
    await page.ev(`(() => {
      const input = document.getElementById('token');
      input.value = 'not-a-real-token';
      input.dispatchEvent(new Event('input', { bubbles: true }));
      document.getElementById('refresh').click();
    })()`);
    await page.waitFor(`(document.querySelector('#banner-slot .banner.error') || {}).textContent && /401/.test(document.querySelector('#banner-slot .banner.error').textContent)`,
      "the 401 error banner");
    const errorState = await page.ev(`({
      title: (document.querySelector('#subsystems .empty-state strong') || {}).textContent || '',
      banner: (document.querySelector('#banner-slot .banner.error') || {}).textContent || '',
    })`);
    expect(errorState.title === "Accesso non autorizzato",
      `401 empty state title is ${JSON.stringify(errorState.title)}`);
    expect(errorState.banner.includes("401"),
      `401 banner is ${JSON.stringify(errorState.banner)}`);

    // Enter the valid token through the UI input and refresh.
    await page.ev(`(() => {
      const input = document.getElementById('token');
      input.value = ${JSON.stringify(TOKEN)};
      input.dispatchEvent(new Event('input', { bubbles: true }));
      document.getElementById('refresh').click();
    })()`);
    await page.waitFor("document.querySelectorAll('#subsystems .sub-row').length === 10 && document.querySelectorAll('#tiles .tile').length === 3",
      "the Status view with ten subsystem rows and three tiles");
    const rendered = await page.ev(`(() => ({
      rows: Array.from(document.querySelectorAll('#subsystems .sub-row')).map((r) => (r.querySelector('.name') || {}).textContent || ''),
      tiles: Array.from(document.querySelectorAll('#tiles .tile')).map((t) => ({
        label: (t.querySelector('.label') || {}).textContent || '',
        value: (t.querySelector('.value') || {}).textContent || '',
      })),
      banner: (document.querySelector('#banner-slot .banner') || {}).textContent || '',
      emptyStates: document.querySelectorAll('#subsystems .empty-state').length,
      stored: localStorage.getItem('cortex.admin.token'),
      loadingCss: (document.querySelector('style') ? document.querySelector('style').textContent : '').includes('.loading-state'),
    }))()`);
    expect(rendered.rows.length === 10 && rendered.rows.includes("database")
      && rendered.rows.includes("host_access"),
      `unexpected subsystem rows: ${rendered.rows.join(",")}`);
    expect(rendered.tiles.length === 3, `expected three summary tiles, got ${rendered.tiles.length}`);
    const labels = rendered.tiles.map((tile) => tile.label);
    expect(labels.includes("Database") && labels.includes("Event bus") && labels.includes("LLM"),
      `unexpected tile labels: ${labels.join(",")}`);
    expect(rendered.banner.includes("Sistema degradato"),
      `status banner is ${JSON.stringify(rendered.banner)}`);
    expect(rendered.emptyStates === 0, "an empty state is still rendered next to the subsystems");
    expect(rendered.stored === TOKEN, "the token was not persisted in localStorage");
    expect(rendered.loadingCss, "the loading container CSS is missing");

    // Reload: the token persisted in localStorage renders the status without re-entry.
    await page.send("Page.navigate", { url: `${base}/admin` });
    await page.waitFor("document.readyState === 'complete' && document.querySelector('#token')",
      "the admin page after reload");
    await page.waitFor("document.querySelectorAll('#subsystems .sub-row').length === 10",
      "the Status view from the persisted token", 20000);
    const afterReload = await page.ev(`({
      token: document.getElementById('token').value,
      rows: document.querySelectorAll('#subsystems .sub-row').length,
      tiles: document.querySelectorAll('#tiles .tile').length,
      banner: (document.querySelector('#banner-slot .banner') || {}).textContent || '',
    })`);
    expect(afterReload.token === TOKEN, "the token input was not restored after reload");
    expect(afterReload.rows === 10 && afterReload.tiles === 3,
      `after reload rows=${afterReload.rows} tiles=${afterReload.tiles}`);
    expect(afterReload.banner.includes("Sistema degradato"),
      `after reload banner is ${JSON.stringify(afterReload.banner)}`);
    say("AC-4 measured: empty state (Token richiesto) → 401 error state (Accesso non autorizzato) → valid token renders 10 subsystem rows and 3 tiles → reload renders status from localStorage without re-entry; loading/error containers present.");
  });

  await step("AC-5 — host_access reports only the enabled/socket/token_file/reachable shape", async () => {
    const body = await getStatus();
    const host = body.subsystems.host_access;
    const keys = Object.keys(host.detail).sort();
    const expected = ["enabled", "reachable", "socket", "token_file"];
    expect(keys.every((key) => expected.includes(key)),
      `host_access leaked unexpected keys: ${keys.join(",")}`);
    expectEqual(keys, expected,
      "host_access detail keys differ from enabled/socket/token_file/reachable");
    expect(host.detail.enabled === true, `host_access enabled is ${host.detail.enabled}`);
    expect(host.detail.socket === false, "host_access socket should be false for a missing socket");
    expect(host.detail.token_file === true, "host_access token_file should be true");
    expect(host.detail.reachable === false, "host_access reachable should be false on a dead socket");
    const rendered = JSON.stringify(body);
    for (const needle of ["policy", "audit", "policy-secret-sentinel", "audit-secret-sentinel"]) {
      expect(!rendered.toLowerCase().includes(needle),
        `the status JSON leaks host-only content: ${needle}`);
    }
    say("AC-5 measured: host_access detail keys exactly enabled/reachable/socket/token_file (enabled=true, socket=false, token_file=true, reachable=false); no policy/audit content in the JSON.");
  });

  await step("AC-6 — /admin/stats reports every section with the fake pool counts", async () => {
    const response = await fetch(`${base}/admin/stats`, { headers: authHeaders });
    expect(response.status === 200, `GET /admin/stats answered ${response.status}`);
    const stats = await response.json();
    expectEqual(Object.keys(stats).sort(),
      ["generated_at", "goals", "memory", "minions", "rules", "safety", "sessions", "tokens", "traces"],
      "stats sections differ");
    expect(typeof stats.generated_at === "string" && !Number.isNaN(Date.parse(stats.generated_at)),
      "bad generated_at");
    expect(typeof stats.goals.unavailable === "string"
      && stats.goals.unavailable.includes("goals unavailable"),
      `goals is not unavailable: ${JSON.stringify(stats.goals)}`);
    expect(stats.sessions.total === 12 && stats.sessions.active === 4
      && stats.sessions.ended === 8 && stats.sessions.messages === 30,
      `sessions counts differ: ${JSON.stringify(stats.sessions).slice(0, 200)}`);
    expect(stats.memory.facts === 10 && stats.memory.concepts === 4
      && stats.memory.evidence === 20 && stats.memory.cpt_cells === 6
      && stats.memory.cpt_samples === 42,
      `memory counts differ: ${JSON.stringify(stats.memory)}`);
    expect(stats.rules.total === 3 && stats.rules.by_status.staging === 1
      && stats.rules.by_status.definitive === 2 && stats.rules.uses === 7
      && stats.rules.queued_feedback === 2,
      `rules counts differ: ${JSON.stringify(stats.rules)}`);
    expect(stats.minions.total === 2 && stats.minions.online === 1
      && stats.minions.offline === 1 && stats.minions.items.length === 2,
      `minions counts differ: ${JSON.stringify(stats.minions)}`);
    expect(stats.traces.loop_events === 9 && stats.traces.retention_days === 30,
      `traces counts differ: ${JSON.stringify(stats.traces)}`);
    expect(stats.tokens.total === 5 && stats.tokens.active === 4 && stats.tokens.revoked === 1,
      `tokens counts differ: ${JSON.stringify(stats.tokens)}`);
    const safety = stats.safety;
    expect(safety.backups === 2 && safety.snapshots === 1 && safety.journal_entries === 3,
      `safety counts differ: ${JSON.stringify({ ...safety, recent_journal: undefined })}`);
    expect(safety.latest_backup === "cortex-20261225T110000Z.dump",
      `latest backup is ${safety.latest_backup}`);
    expect(Array.isArray(safety.latest_backups) && safety.latest_backups.length === 2
      && safety.latest_backups[0] === "cortex-20261225T110000Z.dump",
      `latest_backups is ${JSON.stringify(safety.latest_backups)}`);
    expect(Array.isArray(safety.recent_journal) && safety.recent_journal.length === 3,
      `recent_journal length is ${safety.recent_journal && safety.recent_journal.length}`);
    statsSnapshot = stats;
    say(`AC-6 measured: eight sections + generated_at; sessions=${stats.sessions.total}/${stats.sessions.active}/${stats.sessions.ended} messages=${stats.sessions.messages}; memory facts=${stats.memory.facts} concepts=${stats.memory.concepts} evidence=${stats.memory.evidence} cpt=${stats.memory.cpt_cells}/${stats.memory.cpt_samples}; rules=${stats.rules.total} uses=${stats.rules.uses} feedback=${stats.rules.queued_feedback}; minions=${stats.minions.online}/${stats.minions.total}; traces=${stats.traces.loop_events}; tokens=${stats.tokens.total}/${stats.tokens.active}; safety backups=${safety.backups} snapshots=${safety.snapshots} journal=${safety.journal_entries}; goals unavailable.`);
  });

  await step("AC-7 — a failing section is local and the recent lists stay bounded", async () => {
    const response = await fetch(`${base}/admin/stats`, { headers: authHeaders });
    expect(response.status === 200, `stats answered ${response.status}`);
    const stats = await response.json();
    expectEqual(Object.keys(stats.goals), ["unavailable"], "goals section is not exactly {unavailable}");
    expect(typeof stats.goals.unavailable === "string"
      && stats.goals.unavailable.includes("goals unavailable"),
      `goals unavailable message is ${JSON.stringify(stats.goals)}`);
    for (const name of ["sessions", "memory", "rules", "minions", "traces", "safety", "tokens"]) {
      expect(!("unavailable" in stats[name]), `section ${name} is unavailable`);
    }
    expect(Array.isArray(stats.sessions.recent), "sessions.recent is not a list");
    expect(stats.sessions.recent.length === 10,
      `sessions.recent has ${stats.sessions.recent.length} rows, expected 10 (fake returns 12)`);
    expect(stats.safety.recent_journal.length <= 20,
      `recent_journal has ${stats.safety.recent_journal.length} entries`);
    expect(stats.safety.recent_journal.length === 3,
      `recent_journal has ${stats.safety.recent_journal.length} entries, expected 3`);
    expect(stats.minions.items.length === 2, `minions.items has ${stats.minions.items.length} rows`);
    say("AC-7 measured: goals = {unavailable: \"RuntimeError: goals unavailable\"} while the other seven sections answer 200; sessions.recent bounded to 10 of 12 fake rows; recent_journal 3 <= 20; minions.items 2.");
  });

  await step("AC-8 — the read paths issue only SELECTs and add no migration", async () => {
    const statusRes = await fetch(`${base}/admin/status`, { headers: authHeaders });
    expect(statusRes.status === 200, `status answered ${statusRes.status}`);
    const statsRes = await fetch(`${base}/admin/stats`, { headers: authHeaders });
    expect(statsRes.status === 200, `stats answered ${statsRes.status}`);
    const queries = JSON.parse(fs.readFileSync(queriesPath, "utf8"));
    expect(Array.isArray(queries) && queries.length > 0,
      "the demo server recorded no SQL statements");
    const normalized = queries.map((query) => String(query).replace(/\s+/g, " ").trim().toUpperCase());
    for (const statement of normalized) {
      expect(statement.startsWith("SELECT"), `non-SELECT statement recorded: ${statement}`);
      expect(!statement.includes("SELECT *"), `SELECT * recorded: ${statement}`);
      for (const word of ["INSERT ", "UPDATE ", "DELETE ", "DROP ", "ALTER ", "CREATE "]) {
        expect(!statement.includes(word), `write statement recorded: ${statement}`);
      }
    }
    expect(normalized.some((query) => query.includes("FROM GOALS")),
      "the recorded queries never reached the goals section");
    expect(normalized.some((query) => query === "SELECT 1"),
      "the recorded queries never probed SELECT 1");
    const isGit = spawnSync("git", ["-C", ROOT, "rev-parse", "--is-inside-work-tree"], { encoding: "utf8" });
    let migrationNote = "not a git worktree; migration diff skipped";
    if (isGit.status === 0 && (isGit.stdout || "").trim() === "true") {
      const hasBase = spawnSync("git", ["-C", ROOT, "cat-file", "-e", "3e17887^{commit}"], { encoding: "utf8" });
      if (hasBase.status === 0) {
        const diff = spawnSync("git",
          ["-C", ROOT, "diff", "--name-only", "3e17887..HEAD", "--", "migrations"],
          { encoding: "utf8" });
        expect(diff.status === 0, `git diff failed: ${diff.stderr}`);
        expect((diff.stdout || "").trim() === "",
          `migrations changed since 3e17887: ${(diff.stdout || "").trim()}`);
        migrationNote = "git diff 3e17887..HEAD -- migrations is empty";
      } else {
        migrationNote = "base commit 3e17887 not in this checkout; migration diff skipped";
      }
    }
    say(`AC-8 measured: ${queries.length} SQL statements recorded, all SELECTs (no SELECT *, no INSERT/UPDATE/DELETE/DROP/ALTER/CREATE); ${migrationNote}.`);
  });

  await step("AC-9 — the Statistiche tab renders count tiles, a scrollable journal and the empty/error containers", async () => {
    await page.ev(`document.querySelector('.tab[data-tab="stats"]').click()`);
    await page.waitFor("!document.getElementById('view-stats').classList.contains('hidden')",
      "the Statistics view");
    await page.waitFor("document.querySelectorAll('#stats-tiles .tile').length === 7 && document.querySelector('#stats-banner-slot .banner')",
      "the Statistics tiles and banner");
    const view = await page.ev(`(() => {
      const tiles = Array.from(document.querySelectorAll('#stats-tiles .tile')).map((t) => ({
        label: (t.querySelector('.label') || {}).textContent || '',
        value: (t.querySelector('.value') || {}).textContent || '',
        detail: (t.querySelector('.detail') || {}).textContent || '',
      }));
      const journal = document.getElementById('stats-journal');
      const styleText = document.querySelector('style') ? document.querySelector('style').textContent : '';
      return {
        activeTab: (document.querySelector('.tab.active') || {}).dataset ? document.querySelector('.tab.active').dataset.tab : null,
        tiles,
        journalClass: journal.className,
        journalOverflowY: getComputedStyle(journal).overflowY,
        journalRows: Array.from(journal.querySelectorAll('.row')).map((r) => r.textContent),
        sessionsRows: document.querySelectorAll('#stats-sessions .row').length,
        minionRows: document.querySelectorAll('#stats-minions .row').length,
        backupRows: document.querySelectorAll('#stats-backups .row').length,
        goalsEmpty: (document.querySelector('#stats-goals .empty-state') || {}).textContent || '',
        goalsEmptyTitle: (document.querySelector('#stats-goals .empty-state strong') || {}).textContent || '',
        banner: (document.querySelector('#stats-banner-slot .banner') || {}).textContent || '',
        bannerClass: ((document.querySelector('#stats-banner-slot .banner') || {}).className) || '',
        hasLoadingCss: styleText.includes('.loading-state'),
        hasEmptyCss: styleText.includes('.empty-state'),
        emptyStates: document.querySelectorAll('#view-stats .empty-state').length,
        hasBannerSlot: !!document.getElementById('stats-banner-slot'),
      };
    })()`);
    expect(view.activeTab === "stats", `active tab is ${view.activeTab}`);
    const byLabel = Object.fromEntries(view.tiles.map((tile) => [tile.label, tile]));
    expect(view.tiles.length === 7,
      `expected seven stats tiles, got ${view.tiles.length}: ${Object.keys(byLabel).join(",")}`);
    expect(byLabel["Fatti / Concetti"] && byLabel["Fatti / Concetti"].value === "10 / 4",
      `facts tile value is ${JSON.stringify(byLabel["Fatti / Concetti"] && byLabel["Fatti / Concetti"].value)}`);
    expect(byLabel["Fatti / Concetti"].detail.includes("evidenze 20")
      && byLabel["Fatti / Concetti"].detail.includes("42 campioni"),
      `facts tile detail is ${JSON.stringify(byLabel["Fatti / Concetti"].detail)}`);
    expect(byLabel["Sessioni"] && byLabel["Sessioni"].value === "12",
      `sessions tile value is ${JSON.stringify(byLabel["Sessioni"] && byLabel["Sessioni"].value)}`);
    expect(byLabel["Messaggi"] && byLabel["Messaggi"].value === "30",
      `messages tile value is ${JSON.stringify(byLabel["Messaggi"] && byLabel["Messaggi"].value)}`);
    expect(byLabel["Goal"] && byLabel["Goal"].value === "n/d",
      `goal tile value is ${JSON.stringify(byLabel["Goal"] && byLabel["Goal"].value)}`);
    expect(byLabel["Goal"].detail.includes("goals unavailable"),
      `goal tile detail is ${JSON.stringify(byLabel["Goal"].detail)}`);
    expect(byLabel["Regole"] && byLabel["Regole"].value === "3",
      `rules tile value is ${JSON.stringify(byLabel["Regole"] && byLabel["Regole"].value)}`);
    expect(byLabel["Minion"] && byLabel["Minion"].value === "2",
      `minions tile value is ${JSON.stringify(byLabel["Minion"] && byLabel["Minion"].value)}`);
    expect(byLabel["Token"] && byLabel["Token"].value === "5",
      `tokens tile value is ${JSON.stringify(byLabel["Token"] && byLabel["Token"].value)}`);
    expect(view.bannerClass.includes("warn"), `stats banner class is ${view.bannerClass}`);
    expect(view.banner.includes("Statistiche parziali") && view.banner.includes("goals"),
      `stats banner is ${JSON.stringify(view.banner)}`);
    expect(view.journalClass.includes("scroll-box"),
      `journal container class is ${view.journalClass}`);
    expect(["auto", "scroll"].includes(view.journalOverflowY),
      `journal overflow-y is ${view.journalOverflowY}`);
    expect(view.journalRows.length === 3, `journal rows = ${view.journalRows.length}, expected 3`);
    const journalText = view.journalRows.join(" | ");
    expect(journalText.includes("file_write") && journalText.includes("shell")
      && journalText.includes("undo"), "journal rows are missing their actions");
    expect(view.sessionsRows === 10,
      `sessions recent rows in UI = ${view.sessionsRows}, expected the bounded 10`);
    expect(view.minionRows === 2, `minion rows in UI = ${view.minionRows}`);
    expect(view.backupRows === 2, `backup rows in UI = ${view.backupRows}`);
    expect(view.goalsEmptyTitle === "non disponibile",
      `goals empty-state title is ${JSON.stringify(view.goalsEmptyTitle)}`);
    expect(view.goalsEmpty.includes("goals unavailable"),
      `goals empty-state text is ${JSON.stringify(view.goalsEmpty)}`);
    expect(view.hasLoadingCss && view.hasEmptyCss, "loading/empty container CSS missing");
    expect(view.emptyStates >= 1, "no empty-state container in the Statistics view");
    expect(view.hasBannerSlot, "the statistics error banner container is missing");
    say(`AC-9 measured: click Statistiche renders seven tiles (facts 10 / concepts 4, sessions 12, messages 30, rules 3, minions 2, tokens 5, goal n/d), ${view.journalRows.length} journal rows inside .scroll-box (overflow-y=${view.journalOverflowY}), ${view.sessionsRows} bounded recent sessions, ${view.minionRows} minions, ${view.backupRows} backups, and the non disponibile/error containers.`);
  });

  await step("AC-10 — /admin/config reports sources, masking and editability", async () => {
    const response = await fetch(`${base}/admin/config`, { headers: authHeaders });
    expect(response.status === 200, `GET /admin/config answered ${response.status}`);
    const config = await response.json();
    expect(config.config_file === configFile,
      `config_file is ${config.config_file}, expected ${configFile}`);
    expect(config.restart_required === false,
      `initial restart_required is ${config.restart_required}, expected false`);
    expectEqual(Object.keys(config.sections).sort(),
      ["access", "app", "database", "learning", "llm", "logging", "mqtt", "safety", "tools", "trace"],
      "config sections differ");
    const { llm, database, trace, mqtt } = config.sections;
    expect(llm.api_key.value === null && llm.api_key.secret === true
      && llm.api_key.editable === false,
      `llm.api_key = ${JSON.stringify(llm.api_key)}`);
    expect(database.url.value === null && database.url.secret === true
      && database.url.editable === false,
      `database.url = ${JSON.stringify(database.url)}`);
    expect(database.url.source === "file", `database.url source is ${database.url.source}`);
    expect(trace.retention_days.value === 30 && trace.retention_days.source === "file"
      && trace.retention_days.editable === true && trace.retention_days.secret === false,
      `trace.retention_days = ${JSON.stringify(trace.retention_days)}`);
    expect(llm.model.value === "deepseek-v4-flash" && llm.model.source === "env"
      && llm.model.editable === false,
      `llm.model = ${JSON.stringify(llm.model)}`);
    expect(llm.timeout.value === 60 && llm.timeout.source === "file"
      && llm.timeout.editable === true,
      `llm.timeout = ${JSON.stringify(llm.timeout)}`);
    expect(llm.judge_model.source === "dotenv" && llm.judge_model.value === "dotenv-judge",
      `llm.judge_model = ${JSON.stringify(llm.judge_model)}`);
    expect(mqtt.keepalive.source === "default" && mqtt.keepalive.editable === true,
      `mqtt.keepalive = ${JSON.stringify(mqtt.keepalive)}`);
    const rendered = JSON.stringify(config);
    for (const secret of ["demo-secret-key", "demo-password", "access-token-demo-not-real"]) {
      expect(!rendered.includes(secret), `the config response leaked a secret: ${secret}`);
    }
    initialConfigBytes = fs.readFileSync(configFile);
    initialConfigMtime = fs.statSync(configFile).mtimeMs;
    initialRestartRequired = config.restart_required;
    say(`AC-10 measured: ${Object.keys(config.sections).length} sections; llm.api_key value=null secret=true editable=false; database.url value=null secret=true editable=false (source file); trace.retention_days=30 source=file editable=true; llm.model=deepseek-v4-flash source=env editable=false; no secret value in the response; restart_required=${config.restart_required}.`);
  });

  await step("AC-11 — a valid PUT writes atomically with a backup and the page shows the restart banner", async () => {
    const response = await fetch(`${base}/admin/config`, {
      method: "PUT",
      headers: { ...authHeaders, "Content-Type": "application/json" },
      body: JSON.stringify({ changes: { "trace.retention_days": 60 } }),
    });
    const raw = await response.text();
    expect(response.status === 200, `PUT /admin/config answered ${response.status}: ${raw}`);
    const body = JSON.parse(raw);
    expect(body.restart_required === true, `PUT restart_required is ${body.restart_required}`);
    expectEqual(body.changed, ["trace.retention_days"], "PUT changed list differs");
    expect(body.config_file === configFile, `PUT config_file is ${body.config_file}`);
    expect(typeof body.backup === "string" && body.backup.startsWith(`${configBackupsDir}${path.sep}`),
      `PUT backup is ${body.backup}, expected under ${configBackupsDir}`);
    expect(fs.existsSync(body.backup), `the backup file ${body.backup} does not exist`);
    expect(body.backup.endsWith(".yaml"), `backup ${body.backup} is not a .yaml file`);
    expect(body.values["trace.retention_days"] === 60, `PUT values is ${JSON.stringify(body.values)}`);
    const text = fs.readFileSync(configFile, "utf8");
    expect(/retention_days:\s*60\b/.test(text),
      "the config file on disk does not contain retention_days: 60");
    expect(text.includes("# Cortex host configuration"), "the config file comment was lost by the write");
    expect(fs.readFileSync(body.backup).equals(initialConfigBytes),
      "the backup does not hold the pre-write bytes");
    const backups = fs.readdirSync(configBackupsDir).filter((name) => name.endsWith(".yaml"));
    expect(backups.length >= 1, `expected at least one config backup, found ${backups.length}`);

    // The browser Configuration view shows the restart-required banner.
    await page.ev(`document.querySelector('.tab[data-tab="config"]').click()`);
    await page.waitFor("!document.getElementById('view-config').classList.contains('hidden')",
      "the Configuration view");
    await page.waitFor("document.querySelectorAll('#config-sections .cfg-row').length > 0",
      "the Configuration rows");
    await page.waitFor(`/riavvio richiesto/.test((document.querySelector('#config-banner-slot .banner') || {}).textContent || '')`,
      "the restart-required banner");
    const view = await page.ev(`({
      activeTab: (document.querySelector('.tab.active') || {}).dataset ? document.querySelector('.tab.active').dataset.tab : null,
      banner: (document.querySelector('#config-banner-slot .banner') || {}).textContent || '',
      bannerClass: ((document.querySelector('#config-banner-slot .banner') || {}).className) || '',
      configFile: document.getElementById('config-file').textContent,
      rows: document.querySelectorAll('#config-sections .cfg-row').length,
      retentionInput: (() => {
        const row = document.querySelector('#config-sections .cfg-row[data-key="trace.retention_days"]');
        const input = row ? row.querySelector('.cfg-input') : null;
        return input ? input.value : null;
      })(),
    })`);
    expect(view.activeTab === "config", `active tab is ${view.activeTab}`);
    expect(view.banner.includes("riavvio richiesto"), `restart banner is ${JSON.stringify(view.banner)}`);
    expect(view.bannerClass.includes("warn"), `restart banner class is ${view.bannerClass}`);
    expect(view.configFile === configFile,
      `Configuration view config_file is ${view.configFile}`);
    expect(view.retentionInput === "60",
      `Configuration view retention input is ${JSON.stringify(view.retentionInput)}`);
    expect(view.rows > 10, `Configuration view rendered only ${view.rows} rows`);
    say(`AC-11 measured: PUT trace.retention_days=60 → 200 restart_required=true, changed=["trace.retention_days"], backup=${path.basename(body.backup)}; file on disk has retention_days: 60 with the comment kept; browser Configuration view shows the restart-required banner (${view.rows} rows, retention input 60).`);
  });

  await step("AC-12 — rejected edits answer 400/409/422 and leave the file byte-identical", async () => {
    const baseline = fs.readFileSync(configFile);
    const backupsBefore = fs.existsSync(configBackupsDir)
      ? fs.readdirSync(configBackupsDir).length : 0;
    const cases = [
      { label: "unknown key", changes: { "trace.unknown": 1 }, status: 400, code: "invalid_request" },
      { label: "secret llm.api_key", changes: { "llm.api_key": "leak" }, status: 400, code: "invalid_request" },
      { label: "env-locked llm.model", changes: { "llm.model": "other-model" }, status: 409, code: "env_locked" },
      { label: "invalid trace.retention_days 0", changes: { "trace.retention_days": 0 }, status: 422, code: "validation_error" },
    ];
    for (const item of cases) {
      const before = fs.readFileSync(configFile);
      const response = await fetch(`${base}/admin/config`, {
        method: "PUT",
        headers: { ...authHeaders, "Content-Type": "application/json" },
        body: JSON.stringify({ changes: item.changes }),
      });
      const raw = await response.text();
      expect(response.status === item.status,
        `${item.label}: expected ${item.status}, got ${response.status}: ${raw}`);
      const body = JSON.parse(raw);
      expect(body.detail && body.detail.error === item.code,
        `${item.label}: expected error ${item.code}, got ${raw}`);
      const after = fs.readFileSync(configFile);
      expect(after.equals(before), `${item.label}: the config file changed`);
      expect(after.equals(baseline),
        `${item.label}: the config file drifted from the post-write content`);
      expect(!raw.includes("demo-secret-key"),
        `${item.label}: the error response leaked the LLM API key`);
    }
    const backupsAfter = fs.existsSync(configBackupsDir)
      ? fs.readdirSync(configBackupsDir).length : 0;
    expect(backupsAfter === backupsBefore,
      `rejected requests added backups: ${backupsBefore} -> ${backupsAfter}`);
    say(`AC-12 measured: ${cases.length} rejected requests mapped to ${cases.map((c) => c.status).join("/")} with codes ${cases.map((c) => c.code).join(",")}; the config file is byte-identical before/after each; backups unchanged (${backupsBefore}).`);
  });

  await step("AC-13 — env still wins after the write and restart_required flips to true", async () => {
    const config = await getConfig();
    expect(initialRestartRequired === false,
      `the initial restart_required captured in AC-10 was ${initialRestartRequired}`);
    expect(config.restart_required === true,
      `restart_required is ${config.restart_required}, expected true after the write`);
    const trace = config.sections.trace.retention_days;
    expect(trace.value === 60 && trace.source === "file" && trace.editable === true,
      `trace.retention_days after write = ${JSON.stringify(trace)}`);
    const model = config.sections.llm.model;
    expect(model.value === "deepseek-v4-flash" && model.source === "env"
      && model.editable === false,
      `llm.model after write = ${JSON.stringify(model)}`);
    const apiKey = config.sections.llm.api_key;
    expect(apiKey.value === null && apiKey.secret === true,
      `llm.api_key after write = ${JSON.stringify(apiKey)}`);
    expect(!JSON.stringify(config).includes("demo-secret-key"),
      "the config response leaked the LLM API key after the write");
    const stat = fs.statSync(configFile);
    expect(stat.mtimeMs > initialConfigMtime,
      `config mtime ${stat.mtimeMs} did not advance past the initial ${initialConfigMtime}`);
    expect(Math.abs(Date.now() - stat.mtimeMs) < 120000,
      `config mtime ${new Date(stat.mtimeMs).toISOString()} is not near now`);
    say(`AC-13 measured: restart_required ${initialRestartRequired} -> ${config.restart_required}; trace.retention_days value=60 source=file; llm.model source=env unchanged (deepseek-v4-flash); api_key still masked; config mtime advanced by ${Math.round(stat.mtimeMs - initialConfigMtime)} ms.`);
  });

  await step("AC-14 — compose and the config-file one-shot seed the host config safely", async () => {
    const composePath = path.join(ROOT, "docker-compose.yml");
    const scriptPath = path.join(ROOT, "docker", "config-file.sh");
    expect(fs.existsSync(composePath), `missing ${composePath}`);
    expect(fs.existsSync(scriptPath), `missing ${scriptPath}`);
    const compose = fs.readFileSync(composePath, "utf8");
    expect(/(^|\n)  config-file:\n/.test(compose),
      "docker-compose.yml has no config-file one-shot service");
    expect(compose.includes("container_name: cortex-config-file"),
      "the config-file one-shot container name is missing");
    expect(compose.includes("./docker/config-file.sh:/config-file.sh:ro"),
      "the config-file one-shot does not mount docker/config-file.sh");
    expect(compose.includes("${HOME}/.config/cortex/config:/config"),
      "the config-file one-shot does not mount the host config directory");
    expect(compose.includes("${HOME}/.config/cortex/config:/var/lib/cortex/config:rw"),
      "cortex does not mount the host config directory rw at /var/lib/cortex/config");
    expect(compose.includes("CONFIG_FILE: /var/lib/cortex/config/config.yaml"),
      "CONFIG_FILE is not /var/lib/cortex/config/config.yaml");
    expect(compose.includes("      config-file:\n        condition: service_completed_successfully"),
      "cortex does not depend on config-file completing successfully");

    const deployRoot = fs.mkdtempSync(path.join(os.tmpdir(), "demo-admin-panel-deploy-"));
    try {
      const seed = path.join(deployRoot, "seed-config.yaml");
      const seedBytes = "# seed\nllm:\n  timeout: 60\ntrace:\n  retention_days: 30\n";
      fs.writeFileSync(seed, seedBytes);
      const env = { ...process.env };
      delete env.UID_ARG;
      delete env.GID_ARG;
      const run = (configDir) => spawnSync("sh", [scriptPath, configDir, seed], { encoding: "utf8", env });
      const freshDir = path.join(deployRoot, "fresh", "config");
      const first = run(freshDir);
      expect(first.status === 0,
        `config-file.sh on a missing config exited ${first.status}: ${first.stderr}`);
      const seeded = path.join(freshDir, "config.yaml");
      expect(fs.existsSync(seeded), "config-file.sh did not seed a missing config.yaml");
      expect(fs.readFileSync(seeded, "utf8") === seedBytes,
        "the seeded config.yaml differs from the seed");
      const existingDir = path.join(deployRoot, "existing", "config");
      fs.mkdirSync(existingDir, { recursive: true });
      const existingFile = path.join(existingDir, "config.yaml");
      const existingBytes = "trace:\n  retention_days: 45\n# operator edit kept\n";
      fs.writeFileSync(existingFile, existingBytes);
      const second = run(existingDir);
      expect(second.status === 0,
        `config-file.sh on an existing config exited ${second.status}: ${second.stderr}`);
      expect(fs.readFileSync(existingFile, "utf8") === existingBytes,
        "config-file.sh overwrote an existing non-empty config");
    } finally {
      fs.rmSync(deployRoot, { recursive: true, force: true });
    }
    say("AC-14 measured: compose declares the config-file one-shot (container_name cortex-config-file, docker/config-file.sh mounted, host dir /config) and cortex mounts ${HOME}/.config/cortex/config:/var/lib/cortex/config:rw with CONFIG_FILE=/var/lib/cortex/config/config.yaml and depends_on service_completed_successfully; docker/config-file.sh seeded a missing config from the seed and preserved an existing non-empty config byte-identical.");
  });

  await step("AC-15 — the Configuration view badges sources, locks env keys and validates browser edits", async () => {
    const initialView = await page.ev(`(() => {
      const badges = (name) => document.querySelectorAll('#config-sections .badge.' + name).length;
      const row = (key) => document.querySelector('#config-sections .cfg-row[data-key="' + key + '"]');
      const envRow = row('llm.model');
      const fileRow = row('trace.retention_days');
      const dotenvRow = row('llm.judge_model');
      const defaultRow = row('mqtt.keepalive');
      return {
        activeTab: (document.querySelector('.tab.active') || {}).dataset ? document.querySelector('.tab.active').dataset.tab : null,
        badges: { env: badges('env'), file: badges('file'), dotenv: badges('dotenv'), default: badges('default') },
        envRow: envRow ? {
          locked: !!envRow.querySelector('.locked'),
          inputs: envRow.querySelectorAll('.cfg-input').length,
          badge: (envRow.querySelector('.badge') || {}).textContent || '',
        } : null,
        fileRow: fileRow ? {
          inputs: fileRow.querySelectorAll('.cfg-input').length,
          buttons: Array.from(fileRow.querySelectorAll('button')).map((b) => b.textContent.trim()),
          badge: (fileRow.querySelector('.badge') || {}).textContent || '',
        } : null,
        dotenvRow: dotenvRow ? {
          inputs: dotenvRow.querySelectorAll('.cfg-input').length,
          badge: (dotenvRow.querySelector('.badge') || {}).textContent || '',
        } : null,
        defaultRow: defaultRow ? {
          inputs: defaultRow.querySelectorAll('.cfg-input').length,
          badge: (defaultRow.querySelector('.badge') || {}).textContent || '',
        } : null,
        banner: (document.querySelector('#config-banner-slot .banner') || {}).textContent || '',
      };
    })()`);
    expect(initialView.activeTab === "config", `active tab is ${initialView.activeTab}`);
    for (const source of ["env", "file", "dotenv", "default"]) {
      expect(initialView.badges[source] >= 1,
        `no ${source} source badge in the Configuration view: ${JSON.stringify(initialView.badges)}`);
    }
    expect(initialView.envRow && initialView.envRow.locked === true
      && initialView.envRow.inputs === 0 && initialView.envRow.badge === "env",
      `llm.model row is not a locked env key: ${JSON.stringify(initialView.envRow)}`);
    expect(initialView.fileRow && initialView.fileRow.inputs === 1
      && initialView.fileRow.buttons.includes("Salva") && initialView.fileRow.badge === "file",
      `trace.retention_days row is not an editable file key: ${JSON.stringify(initialView.fileRow)}`);
    expect(initialView.dotenvRow && initialView.dotenvRow.inputs === 1
      && initialView.dotenvRow.badge === "dotenv",
      `llm.judge_model row is not a dotenv key: ${JSON.stringify(initialView.dotenvRow)}`);
    expect(initialView.defaultRow && initialView.defaultRow.inputs === 1
      && initialView.defaultRow.badge === "default",
      `mqtt.keepalive row is not a default key: ${JSON.stringify(initialView.defaultRow)}`);
    expect(initialView.banner.includes("riavvio richiesto"),
      `initial Configuration banner is ${JSON.stringify(initialView.banner)}`);

    // Edit an editable value through the input + Salva: the restart banner appears.
    await page.ev(`(() => {
      const row = document.querySelector('#config-sections .cfg-row[data-key="trace.retention_days"]');
      const input = row.querySelector('.cfg-input');
      input.value = '75';
      input.dispatchEvent(new Event('input', { bubbles: true }));
      row.querySelector('button').click();
    })()`);
    await page.waitFor(`/Modifica salvata/.test((document.querySelector('#config-banner-slot .banner') || {}).textContent || '') && /trace.retention_days = 75/.test((document.querySelector('#config-banner-slot .banner') || {}).textContent || '')`,
      "the saved-edit restart banner");
    await page.waitFor(`(document.querySelector('#config-sections .cfg-row[data-key="trace.retention_days"] .cfg-input') || {}).value === '75'`,
      "the re-rendered 75 value");
    const saved = await page.ev(`({
      banner: (document.querySelector('#config-banner-slot .banner') || {}).textContent || '',
      bannerClass: ((document.querySelector('#config-banner-slot .banner') || {}).className) || '',
      input: (document.querySelector('#config-sections .cfg-row[data-key="trace.retention_days"] .cfg-input') || {}).value || '',
    })`);
    expect(saved.banner.includes("riavvio richiesto"),
      `saved banner is ${JSON.stringify(saved.banner)}`);
    expect(saved.bannerClass.includes("warn"), `saved banner class is ${saved.bannerClass}`);
    expect(saved.input === "75", `saved input is ${JSON.stringify(saved.input)}`);
    const savedText = fs.readFileSync(configFile, "utf8");
    expect(/retention_days:\s*75\b/.test(savedText),
      "the browser save did not write retention_days: 75");
    const backupsAfterSave = fs.existsSync(configBackupsDir)
      ? fs.readdirSync(configBackupsDir).filter((name) => name.endsWith(".yaml")).length : 0;
    expect(backupsAfterSave >= 2,
      `expected a second backup after the browser save, found ${backupsAfterSave}`);

    // An invalid value: the validation error banner appears and the file is untouched.
    const beforeInvalid = fs.readFileSync(configFile);
    await page.ev(`(() => {
      const row = document.querySelector('#config-sections .cfg-row[data-key="trace.retention_days"]');
      const input = row.querySelector('.cfg-input');
      input.value = '0';
      input.dispatchEvent(new Event('input', { bubbles: true }));
      row.querySelector('button').click();
    })()`);
    await page.waitFor(`(document.querySelector('#config-banner-slot .banner.error') || {}).textContent && /Errore 422/.test(document.querySelector('#config-banner-slot .banner.error').textContent)`,
      "the validation error banner");
    const invalid = await page.ev(`({
      banner: (document.querySelector('#config-banner-slot .banner.error') || {}).textContent || '',
      inputClass: ((document.querySelector('#config-sections .cfg-row[data-key="trace.retention_days"] .cfg-input') || {}).className) || '',
    })`);
    expect(invalid.banner.includes("Errore 422"),
      `validation banner is ${JSON.stringify(invalid.banner)}`);
    expect(invalid.banner.includes("validation_error"),
      `validation banner is ${JSON.stringify(invalid.banner)}`);
    expect(invalid.banner.includes("File non modificato"),
      `validation banner is ${JSON.stringify(invalid.banner)}`);
    expect(invalid.inputClass.includes("invalid"),
      `invalid input class is ${JSON.stringify(invalid.inputClass)}`);
    expect(fs.readFileSync(configFile).equals(beforeInvalid),
      "the invalid browser edit changed the config file");
    expect(page.pageErrors.length === 0, `the page threw: ${page.pageErrors.join(" | ")}`);
    say(`AC-15 measured: source badges env=${initialView.badges.env} file=${initialView.badges.file} dotenv=${initialView.badges.dotenv} default=${initialView.badges.default}; llm.model locked env row; browser edit retention_days 60→75 saved with the restart banner and a backup (${backupsAfterSave} backups); invalid 0 answered Errore 422 validation_error with the file untouched.`);
  });

  expect(stepNumber === 15, `expected 15 steps, ran ${stepNumber}`);
  expect(steps.length === 15, `expected 15 recorded steps, got ${steps.length}`);
  exitCode = 0;
} catch (error) {
  exitCode = 1;
  const label = currentStepName
    ? `FAIL at ${currentStepName.split(" — ")[0]} (${currentStepName})`
    : "FAIL before the first step";
  const line = `${label}: ${error && error.message ? error.message : String(error)}`;
  console.error(line);
  transcript.push(line);
  flushTranscript();
  try {
    if (page) {
      const shot = await page.send("Page.captureScreenshot", { format: "png" });
      const file = path.join(OUT, `step-${stepNumber || 1}-fail.png`);
      fs.writeFileSync(file, Buffer.from(shot.data, "base64"));
      if (!artefacts.includes(file)) artefacts.push(file);
    }
  } catch { /* nothing more to capture */ }
} finally {
  const seconds = Math.round((Date.now() - started) / 100) / 10;
  kill(chromium);
  kill(server);
  await sleep(300);
  transcript.push(`artefacts: ${artefacts.join(", ")}`);
  transcript.push(`duration: ${seconds}s`);
  transcript.push(`exit: ${exitCode}`);
  flushTranscript();
  if (!KEEP) {
    if (stateDir) fs.rmSync(stateDir, { recursive: true, force: true });
    if (profileDir) fs.rmSync(profileDir, { recursive: true, force: true });
  }
  console.log(`artefacts: ${OUT}`);
  console.log(`exit: ${exitCode} (${seconds}s)`);
}
process.exit(exitCode);
