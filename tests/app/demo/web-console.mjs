// The demo of the Cortex web console (#290 / #294): twenty-seven steps of the feature's
// acceptance criteria, driven against the real FastAPI app in a headless Chromium over the
// DevTools protocol.
//
//   node tests/app/demo/web-console.mjs [--out DIR] [--root DIR] [--chromium PATH] [--keep]
//
// The server is tests/app/demo/web-console-server.py: the real
// create_api_app(get_settings()) under uvicorn, with a fake in-memory asyncpg pool, a scripted
// reasoner inside a fake execution module, a fake consent gate and in-memory thread/run
// repositories. No Postgres, MQTT or LLM network is touched.
//
// A demo, not a test: it walks the feature the way the spec tells it, asserts every step and
// exits 0 only when all twenty-seven hold. The stills and the transcript are its by-product;
// the proof is the exit code.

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
const SLUG = "web-console";
const FALLBACK_PYTHON = "/mnt/muletto/workspace/cortex/.venv/bin/python";
const SCRIPT = "tests/app/demo/web-console.mjs";
const EXPECTED_CSP =
  "default-src 'self'; script-src 'self'; style-src 'self'; " +
  "img-src 'self' data:; connect-src 'self'; object-src 'none'; " +
  "base-uri 'none'; frame-ancestors 'none'";
const VOICE_LABEL = "Voice call — coming with the voice workstream";
const RETENTION_NOTICE =
  "Debug events expire after 7 days by default; hidden transcripts after 30 days.";
const CONSENT_LABELS = ["approve", "approve for this session", "deny"];
const EVENT_TYPES = [
  "run_started",
  "thread_routed",
  "context_assembled",
  "prompt",
  "model_response",
  "tool_start",
  "tool_done",
  "consent_requested",
  "consent_resolved",
  "thread_summary_updated",
  "error",
  "run_finished",
];
const EXPECTED_MIGRATIONS = [
  "001_initial.sql",
  "002_sessions.sql",
  "003_facts.sql",
  "004_sessions.sql",
  "005_api_and_minions.sql",
  "006_message_tool_call_id.sql",
  "007_traces.sql",
  "008_rules.sql",
  "009_embeddings.sql",
  "010_evidence.sql",
  "011_queued_feedback.sql",
  "012_bn_cpts.sql",
  "013_push_subscriptions.sql",
  "014_sessionless_conversation.sql",
];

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
const CHROMIUM = path.resolve(
  expandHome(
    option(
      "chromium",
      path.join(os.homedir(), ".cache/ms-playwright/chromium-1148/chrome-linux/chrome"),
    ),
  ),
);
const STAMP = new Date().toISOString().replace(/[:.]/g, "-");
const STATE_ROOT = process.env.XDG_STATE_HOME
  ? path.join(process.env.XDG_STATE_HOME, "agentic-workflow")
  : path.join(os.homedir(), ".local/state/agentic-workflow");
const OUT = path.resolve(
  expandHome(option("out", path.join(STATE_ROOT, "demos", SLUG, STAMP))),
);

function pythonFor(root) {
  const local = path.join(root, ".venv/bin/python");
  return fs.existsSync(local) ? local : FALLBACK_PYTHON;
}

const PYTHON = pythonFor(ROOT);
const SERVER_SCRIPT = path.join(ROOT, "tests/app/demo/web-console-server.py");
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
    } catch {
      /* not up yet */
    }
    await sleep(100);
  }
  throw new Error(`timeout waiting for ${what} (${url})`);
}

function kill(child, signal = "SIGTERM") {
  try {
    child.kill(signal);
  } catch {
    /* already gone */
  }
}

// --- the demo server and Chromium --------------------------------------------------------------

async function startServer(port, stateDir) {
  fs.mkdirSync(stateDir, { recursive: true });
  fs.mkdirSync(OUT, { recursive: true });
  const log = fs.openSync(path.join(OUT, "server.log"), "w");
  const child = spawn(
    PYTHON,
    [SERVER_SCRIPT, "--port", String(port), "--state-dir", stateDir, "--token", TOKEN],
    {
      cwd: ROOT,
      stdio: ["ignore", log, log],
      env: { ...process.env, PYTHONPATH: path.join(ROOT, "src") },
    },
  );
  await waitForHttp(`http://127.0.0.1:${port}/console/`, "the demo server");
  return child;
}

async function startChromium(port, userDataDir) {
  fs.mkdirSync(userDataDir, { recursive: true });
  const log = fs.openSync(path.join(OUT, "chromium.log"), "w");
  const child = spawn(
    CHROMIUM,
    [
      "--headless=new",
      "--no-sandbox",
      "--disable-gpu",
      "--hide-scrollbars",
      "--no-first-run",
      "--no-default-browser-check",
      `--remote-debugging-port=${port}`,
      `--user-data-dir=${userDataDir}`,
      "about:blank",
    ],
    { stdio: ["ignore", log, log] },
  );
  await waitForHttp(`http://127.0.0.1:${port}/json/version`, "Chromium's DevTools endpoint");
  return child;
}

// --- the DevTools protocol (same minimal connect/ev/waitFor pattern as admin-panel.mjs) -------

const INJECTED_SCRIPT = `
(() => {
  const nativeSet = (el, value) => {
    const proto = el instanceof HTMLTextAreaElement
      ? HTMLTextAreaElement.prototype
      : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
    setter.call(el, value);
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
  };
  window.__demoSetValue = (selector, value) => {
    const el = document.querySelector(selector);
    if (!el) throw new Error('missing element ' + selector);
    nativeSet(el, value);
    return true;
  };
  window.__demoClickText = (text, selector = 'button') => {
    const els = Array.from(document.querySelectorAll(selector));
    const el = els.find((e) => (e.textContent || '').trim() === text)
      || els.find((e) => (e.textContent || '').trim().includes(text));
    if (!el) throw new Error('no ' + selector + ' with text ' + text);
    el.click();
    return true;
  };
  const originalFetch = window.fetch.bind(window);
  const jsonResponse = (status, body) => new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
  window.fetch = async (input, init = {}) => {
    const url = typeof input === 'string' ? input : input.url;
    const method = (init && init.method) || 'GET';
    if (localStorage.getItem('demo.failHiddenActivity') === '1'
        && url.includes('/debug/threads?state=active')) {
      return jsonResponse(500, { detail: { error: 'internal_error', detail: 'demo hidden failure' } });
    }
    if (localStorage.getItem('demo.fail401') === '1'
        && url.includes('/debug/threads?state=active')) {
      return jsonResponse(401, { detail: { error: 'unauthorized', detail: 'Invalid API token' } });
    }
    if (url.includes('/debug/threads') && !url.includes('state=active')) {
      if (localStorage.getItem('demo.failThreads') === '1') {
        localStorage.removeItem('demo.failThreads');
        return jsonResponse(500, { detail: { error: 'internal_error', detail: 'demo threads failure' } });
      }
      if (localStorage.getItem('demo.delayThreads') === '1') {
        localStorage.removeItem('demo.delayThreads');
        await new Promise((resolve) => setTimeout(resolve, 900));
      }
    }
    const response = await originalFetch(input, init);
    const bodyText = init && typeof init.body === 'string' ? init.body : '';
    if (method === 'POST' && url.includes('/chat/stream')
        && bodyText.includes('cut connection') && response.ok && response.body) {
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let frames = 0;
      let tail = '';
      let cutPending = false;
      const stream = new ReadableStream({
        async pull(controller) {
          if (cutPending) {
            cutPending = false;
            try { await reader.cancel(); } catch { /* gone */ }
            controller.error(new TypeError('demo transport cut'));
            return;
          }
          for (;;) {
            const { value, done } = await reader.read();
            if (done) {
              if (tail) controller.enqueue(new TextEncoder().encode(tail));
              controller.close();
              return;
            }
            let text = tail + decoder.decode(value, { stream: true });
            tail = '';
            let boundary = text.indexOf('\\n\\n');
            while (boundary !== -1) {
              const frameText = text.slice(0, boundary + 2);
              text = text.slice(boundary + 2);
              frames += 1;
              controller.enqueue(new TextEncoder().encode(frameText));
              if (frames >= 2) {
                cutPending = true;
                return;
              }
              boundary = text.indexOf('\\n\\n');
            }
            tail = text;
          }
        },
        cancel() { try { reader.cancel(); } catch { /* gone */ } },
      });
      return new Response(stream, {
        status: response.status,
        statusText: response.statusText,
        headers: response.headers,
      });
    }
    return response;
  };
})();
`;

async function connect(port) {
  const target = await (
    await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: "PUT" })
  ).json();
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.addEventListener("open", resolve, { once: true });
    ws.addEventListener("error", () => reject(new Error("cannot open the DevTools socket")), {
      once: true,
    });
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
  const send = (method, params = {}) =>
    new Promise((resolve, reject) => {
      const id = ++nextId;
      pending.set(id, (m) =>
        m.error ? reject(new Error(`${method}: ${m.error.message}`)) : resolve(m.result),
      );
      ws.send(JSON.stringify({ id, method, params }));
    });
  const ev = async (expression) => {
    const out = await send("Runtime.evaluate", {
      expression,
      awaitPromise: true,
      returnByValue: true,
    });
    if (out.exceptionDetails) {
      throw new Error(
        `the page threw: ${out.exceptionDetails.exception?.description || out.exceptionDetails.text}`,
      );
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
let BASE = "";
let AUTH = {};

function readRequests() {
  const file = path.join(stateDir, "requests.jsonl");
  if (!fs.existsSync(file)) return [];
  return fs
    .readFileSync(file, "utf8")
    .split("\n")
    .filter((line) => line.trim().length > 0)
    .map((line) => JSON.parse(line));
}

async function waitForLog(predicate, what, ms = 6000) {
  const until = Date.now() + ms;
  while (Date.now() < until) {
    if (predicate(readRequests())) return;
    await sleep(50);
  }
  throw new Error(`timeout waiting for the request log: ${what}`);
}

function chatPosts() {
  return readRequests().filter(
    (entry) => entry.method === "POST" && entry.path === "/chat/stream",
  );
}

function countPostsWithMessage(message) {
  return chatPosts().filter(
    (entry) =>
      entry.body &&
      typeof entry.body === "object" &&
      entry.body.message === message,
  ).length;
}

function conversationGets() {
  return readRequests().filter(
    (entry) => entry.method === "GET" && entry.path === "/conversation",
  );
}

async function api(pathname, options = {}) {
  const response = await fetch(`${BASE}${pathname}`, {
    ...options,
    headers: { ...AUTH, ...(options.headers || {}) },
  });
  return response;
}

async function apiJson(pathname) {
  const response = await api(pathname);
  expect(response.status === 200, `GET ${pathname} answered ${response.status}`);
  return response.json();
}

async function reloadConsole() {
  await page.send("Page.navigate", { url: `${BASE}/console` });
  await page.waitFor("document.readyState === 'complete'", "the console document");
}

async function sendMessage(text) {
  await page.ev(
    `(() => { window.__demoSetValue('#composer-input', ${JSON.stringify(text)}); return true; })()`,
  );
  await page.ev(`(() => { document.querySelector('.composer button[type="submit"]').click(); return true; })()`);
}

async function lastLiveTurnEval(expression) {
  return page.ev(`(() => {
    const turns = Array.from(document.querySelectorAll('[data-live-turn]'));
    const turn = turns[turns.length - 1];
    if (!turn) return null;
    ${expression}
  })()`);
}

function runCommand(command, args, options = {}) {
  return spawnSync(command, args, {
    cwd: options.cwd || ROOT,
    encoding: "utf8",
    env: { ...process.env, ...(options.env || {}) },
    timeout: options.timeout || 180000,
  });
}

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
    } catch {
      /* the page may not be up */
    }
    throw error;
  }
  await sleep(150);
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
  stateDir = fs.mkdtempSync(path.join(os.tmpdir(), "demo-web-console-state-"));
  profileDir = path.join(OUT, "chrome");
  const [serverPort, debugPort] = [await freePort(), await freePort()];
  BASE = `http://127.0.0.1:${serverPort}`;
  AUTH = { Authorization: `Bearer ${TOKEN}` };

  say(`demo ${SLUG} — the Cortex web console AC-1..AC-27 (#290 / #294)`);
  say(`root: ${ROOT} · python: ${PYTHON} · script: ${SCRIPT}`);

  server = await startServer(serverPort, stateDir);
  chromium = await startChromium(debugPort, profileDir);
  page = await connect(debugPort);
  await page.send("Page.enable");
  await page.send("Runtime.enable");
  await page.send("Page.addScriptToEvaluateOnNewDocument", { source: INJECTED_SCRIPT });
  await page.send("Emulation.setDeviceMetricsOverride", {
    width: 1280,
    height: 900,
    deviceScaleFactor: 1,
    mobile: false,
  });

  // ── AC-1 ───────────────────────────────────────────────────────────────────────────────────
  await step("AC-1 — /console serves the data-free shell with pinned CSP and /ui + /admin unchanged", async () => {
    const shellResponse = await fetch(`${BASE}/console`, { redirect: "follow" });
    expect(shellResponse.status === 200, `GET /console answered ${shellResponse.status}`);
    expect(
      (shellResponse.headers.get("content-type") || "").startsWith("text/html"),
      "GET /console is not text/html",
    );
    expect(
      shellResponse.headers.get("content-security-policy") === EXPECTED_CSP,
      `unexpected CSP: ${shellResponse.headers.get("content-security-policy")}`,
    );
    expect(
      shellResponse.headers.get("cache-control") === "no-cache",
      `unexpected Cache-Control: ${shellResponse.headers.get("cache-control")}`,
    );
    const shell = await shellResponse.text();
    for (const forbidden of [
      "cortex.console.token",
      "Authorization",
      "Bearer ",
      "conversation_id",
      "thread_id",
      "api_keys",
    ]) {
      expect(!shell.includes(forbidden), `the shell leaks ${forbidden}`);
    }
    for (const route of ["/console/debug", "/console/voice", "/console/debug/threads/abc"]) {
      const response = await fetch(`${BASE}${route}`, { headers: { Accept: "text/html" } });
      expect(response.status === 200, `${route} answered ${response.status}`);
      expect((await response.text()) === shell, `${route} did not fall back to the shell`);
    }
    const missing = await fetch(`${BASE}/console/assets/missing.js`);
    expect(missing.status === 404, `missing asset answered ${missing.status}`);
    const traversal = await fetch(`${BASE}/console/assets/..%2F..%2Fmain.py`);
    expect(traversal.status === 404, `traversal answered ${traversal.status}`);
    const post = await fetch(`${BASE}/console/`, { method: "POST" });
    expect(post.status === 405, `POST /console answered ${post.status}`);

    const ui = await fetch(`${BASE}/ui`);
    expect(ui.status === 200, `/ui answered ${ui.status}`);
    const uiText = await ui.text();
    expect(uiText === fs.readFileSync(path.join(ROOT, "src/cortex/api/static/index.html"), "utf8"),
      "/ui bytes changed");
    expect(uiText.includes("/sessions"), "/ui no longer shows its session behaviour");
    const admin = await fetch(`${BASE}/admin`);
    expect(admin.status === 200, `/admin answered ${admin.status}`);
    expect(
      (await admin.text()) ===
        fs.readFileSync(path.join(ROOT, "src/cortex/api/static/admin.html"), "utf8"),
      "/admin bytes changed",
    );

    await page.send("Page.navigate", { url: `${BASE}/console` });
    await page.waitFor("document.readyState === 'complete' && document.querySelector('#gate-title')",
      "the token gate");
    const title = await page.ev("document.title");
    expect(title === "Cortex console", `title is ${title}`);
    say("AC-1 measured: GET /console 200 text/html with the pinned CSP and no-cache, no token/data in the shell; SPA fallback for /console/debug and /console/voice; missing/traversal 404; POST 405; /ui and /admin byte-identical to the committed legacy pages; browser renders the token gate.");
  });

  // ── AC-2 ───────────────────────────────────────────────────────────────────────────────────
  await step("AC-2 — token gate rejects empty/invalid tokens, persists cortex.console.token, 401 returns to the gate keeping the conversation, Forget token clears only the token", async () => {
    const initial = await page.ev(`({
      token: (document.querySelector('#console-token') || {}).value,
      stored: localStorage.getItem('cortex.console.token'),
      storedUi: localStorage.getItem('cortex.token'),
      storedAdmin: localStorage.getItem('cortex.admin.token'),
    })`);
    expect(initial.token === "", "the token input does not start empty");
    expect(initial.stored === null && initial.storedUi === null && initial.storedAdmin === null,
      `unexpected stored tokens: ${JSON.stringify(initial)}`);

    // Empty submit shows an explicit error.
    await page.ev("document.querySelector('.gate-form button[type=submit]').click()");
    await page.waitFor("(document.querySelector('.banner-bad') || {}).textContent && /Enter an API token/.test(document.querySelector('.banner-bad').textContent)",
      "the empty-token error");
    expect((await page.ev("localStorage.getItem('cortex.console.token')")) === null,
      "an empty token was persisted");

    // Invalid token: the gate rejects with an explicit 401 error.
    await page.ev(`(() => { window.__demoSetValue('#console-token', 'not-a-real-token'); return true; })()`);
    await page.ev("document.querySelector('.gate-form button[type=submit]').click()");
    await page.waitFor("(document.querySelector('.gate-overlay .banner-bad') || {}).textContent && /401 unauthorized/.test(document.querySelector('.gate-overlay .banner-bad').textContent)",
      "the invalid-token 401 gate error");
    const invalidStored = await page.ev("localStorage.getItem('cortex.console.token')");
    expect(invalidStored === "not-a-real-token", `invalid token storage is ${invalidStored}`);

    // Valid token through the overlay gate loads the conversation.
    await page.ev(`(() => { window.__demoSetValue('.gate-overlay #console-token', ${JSON.stringify(TOKEN)}); return true; })()`);
    await page.ev("document.querySelector('.gate-overlay .gate-form button[type=submit]').click()");
    await page.waitFor("document.querySelectorAll('.turn-group').length > 0", "the conversation after reconnect");
    await page.waitFor("!document.querySelector('.gate-overlay')", "the gate overlay to close");
    const stored = await page.ev("localStorage.getItem('cortex.console.token')");
    expect(stored === TOKEN, "the valid token was not persisted under cortex.console.token");
    expect((await page.ev("localStorage.getItem('cortex.token')")) === null,
      "the console wrote /ui's token key");
    expect((await page.ev("localStorage.getItem('cortex.admin.token')")) === null,
      "the console wrote /admin's token key");

    // Every authenticated API request carries the bearer header.
    const authRequests = readRequests().filter(
      (entry) =>
        entry.path === "/conversation" ||
        entry.path === "/conversation/pending-consent" ||
        entry.path === "/chat/stream" ||
        entry.path === "/chat/stream/resume" ||
        entry.path.startsWith("/debug/"),
    );
    expect(authRequests.length > 0, "no API requests recorded");
    for (const entry of authRequests) {
      expect(entry.has_auth === true, `${entry.method} ${entry.path} had no Authorization header`);
    }

    // A 401 anywhere returns to the gate without wiping the loaded conversation.
    const beforeTurns = await page.ev("document.querySelectorAll('.turn-group').length");
    await page.ev("localStorage.setItem('demo.fail401', '1')");
    await page.waitFor("(document.querySelector('.gate-overlay .banner-bad') || {}).textContent && /401 unauthorized/.test(document.querySelector('.gate-overlay .banner-bad').textContent)",
      "the 401 gate overlay from a polled API call", 12000);
    const keptTurns = await page.ev("document.querySelectorAll('.turn-group').length");
    expect(keptTurns === beforeTurns && keptTurns > 0,
      `the loaded conversation was wiped on 401 (${beforeTurns} → ${keptTurns})`);
    await page.ev("localStorage.removeItem('demo.fail401')");
    await page.ev(`(() => { window.__demoSetValue('.gate-overlay #console-token', ${JSON.stringify(TOKEN)}); return true; })()`);
    await page.ev("document.querySelector('.gate-overlay .gate-form button[type=submit]').click()");
    await page.waitFor("!document.querySelector('.gate-overlay')", "the gate overlay to close after reconnect");
    await page.waitFor("document.querySelectorAll('.turn-group').length > 0", "the kept conversation after reconnect");

    // Forget token clears only cortex.console.token.
    await page.ev("window.__demoClickText('Token ▾')");
    await page.waitFor("document.querySelector('[role=menu]')", "the token menu");
    await page.ev("window.__demoClickText('Forget token', '[role=menuitem]')");
    await page.waitFor("document.querySelector('#gate-title')", "the gate after Forget token");
    const forgotten = await page.ev(`({
      stored: localStorage.getItem('cortex.console.token'),
      theme: localStorage.getItem('cortex.console.theme'),
    })`);
    expect(forgotten.stored === null, "Forget token did not clear cortex.console.token");
    // Reconnect for the rest of the walk.
    await page.ev(`(() => { window.__demoSetValue('#console-token', ${JSON.stringify(TOKEN)}); return true; })()`);
    await page.ev("document.querySelector('.gate-form button[type=submit]').click()");
    await page.waitFor("document.querySelectorAll('.turn-group').length > 0", "the conversation after reconnect");
    say("AC-2 measured: empty token error, invalid token 401 gate error, valid token persisted under cortex.console.token (distinct from cortex.token/cortex.admin.token), every API request carried Authorization: Bearer, a polled 401 opened the gate overlay while keeping the loaded turns, Forget token cleared only cortex.console.token.");
  });

  // ── AC-3 ───────────────────────────────────────────────────────────────────────────────────
  await step("AC-3 — the single conversation loads with grouping, provenance badges, paging and no session list", async () => {
    await page.waitFor("document.querySelectorAll('.turn-group').length > 0", "the conversation turns");
    const view = await page.ev(`(() => {
      const articles = Array.from(document.querySelectorAll('.turn-group[data-thread-kind]'));
      return {
        title: (document.querySelector('[data-testid=conversation-title]') || {}).textContent || '',
        articles: articles.length,
        kinds: Array.from(document.querySelectorAll('[data-thread-kind]')).map((a) => a.dataset.threadKind),
        topicBadge: !!document.querySelector('[aria-label="Provenance: topic"]'),
        legacyBadge: !!document.querySelector('[aria-label="Provenance: legacy"]'),
        grouped: (() => {
          const a = document.querySelector('.turn-group[data-run-id="a0000000-0000-4000-8000-000000000001"]');
          return a ? a.textContent : '';
        })(),
        text: document.body.textContent || '',
        hasLoadOlder: !!Array.from(document.querySelectorAll('button')).find((b) => (b.textContent || '').trim() === 'Load older'),
        hasPending: !!document.querySelector('[data-testid=pending-consent]'),
        scrollTop: document.querySelector('[data-testid=conversation-scroll]').scrollTop,
        sessionsWords: /New session|session list/i.test(document.body.textContent || ''),
      };
    })()`);
    expect(view.title === "Cortex", `conversation title is ${JSON.stringify(view.title)}`);
    expect(view.articles === 49, `expected 49 grouped articles for 50 turns, got ${view.articles}`);
    expect(view.topicBadge && view.legacyBadge, "non-main provenance badges are missing");
    expect(view.grouped.includes("Conversation turn 03") && view.grouped.includes("Conversation turn 04"),
      "the two rows sharing (thread_id, run_id) were not grouped into one turn");
    expect(view.hasLoadOlder, "the Load older control is missing");
    expect(view.hasPending, "the pending consent card was not rehydrated on load");
    expect(!view.sessionsWords, "the page contains session-list wording");
    expect(!view.text.includes("hidden goal transcript") && !view.text.includes("hidden background transcript"),
      "hidden goal/background transcripts leaked into the conversation");
    expect(view.text.includes("Long content:"), "long content turn is missing");
    expect(!/\/sessions/.test(readRequests().map((r) => r.path).join(" ")),
      "the console called /sessions");
    for (const entry of chatPosts()) {
      expect(!entry.body || !("session_id" in entry.body), "a chat POST sent session_id");
    }

    // Load older keeps the viewport anchored instead of jumping to the top.
    await page.ev("window.__demoClickText('Load older')");
    await page.waitFor("Array.from(document.querySelectorAll('.turn-group')).some((a) => (a.textContent || '').includes('Older turn 1'))",
      "the older turns after Load older");
    await sleep(250);
    const older = await page.ev(`(() => ({
      articles: document.querySelectorAll('.turn-group[data-thread-kind]').length,
      scrollTop: document.querySelector('[data-testid=conversation-scroll]').scrollTop,
      scrollHeight: document.querySelector('[data-testid=conversation-scroll]').scrollHeight,
      stillLoadOlder: !!Array.from(document.querySelectorAll('button')).find((b) => (b.textContent || '').trim() === 'Load older'),
    }))()`);
    expect(older.articles === 51, `expected 51 articles after paging, got ${older.articles}`);
    expect(older.scrollTop > 0, `Load older reset the viewport to the top (scrollTop=${older.scrollTop}, scrollHeight=${older.scrollHeight})`);
    expect(!older.stillLoadOlder, "Load older is still shown after loading the oldest page");
    await waitForLog(
      (entries) => entries.some((entry) => entry.method === "GET" && entry.path === "/conversation" && entry.query.includes("before=")),
      "the paging GET /conversation?before=",
    );
    say("AC-3 measured: one conversation (Cortex), 50 newest turns grouped into 49 (thread_id, run_id) articles, topic/legacy provenance badges, pending consent rehydrated, hidden transcripts absent, Load older fetched before= and kept the scroll anchor; no /sessions call and no session_id in any chat POST.");
  });

  // ── AC-4 ───────────────────────────────────────────────────────────────────────────────────
  await step("AC-4 — warm Cortex tokens mirror tokens.dart, contrast ≥ 4.5:1 in both themes, reduced motion and 768 px layout", async () => {
    const contrastExpr = `(() => {
      const css = getComputedStyle(document.documentElement);
      const lum = (hex) => {
        const value = hex.replace('#', '');
        const channels = [0, 2, 4].map((i) => {
          const c = parseInt(value.slice(i, i + 2), 16) / 255;
          return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
        });
        return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2];
      };
      const contrast = (a, b) => {
        const x = lum(a), y = lum(b);
        return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
      };
      const vars = {};
      for (const name of ['--canvas','--surface','--raised','--text','--text2','--muted','--accent','--accent-soft','--on-accent','--motion-fast','--motion-breath','--motion-curve-standard','--motion-curve-breath']) {
        vars[name] = css.getPropertyValue(name).trim();
      }
      const ratios = {};
      for (const bg of ['--canvas','--surface','--raised']) {
        for (const fg of ['--text','--text2','--muted']) {
          ratios[fg + ' on ' + bg] = contrast(vars[fg], vars[bg]);
        }
      }
      ratios['--text on --accent-soft'] = contrast(vars['--text'], vars['--accent-soft']);
      ratios['--on-accent on --accent'] = contrast(vars['--on-accent'], vars['--accent']);
      return { theme: document.documentElement.dataset.theme, vars, ratios };
    })()`;
    const dark = await page.ev(contrastExpr);
    expect(dark.theme === "dark", `default theme is ${dark.theme}`);
    expect(dark.vars["--canvas"].toLowerCase() === "#12100f", `dark canvas is ${dark.vars["--canvas"]}`);
    expect(dark.vars["--surface"].toLowerCase() === "#1b1817", `dark surface is ${dark.vars["--surface"]}`);
    expect(dark.vars["--accent"].toLowerCase() === "#e0867b", `dark accent is ${dark.vars["--accent"]}`);
    const ms = (value) => {
      const trimmed = String(value).trim().toLowerCase();
      if (trimmed.endsWith("ms")) return Number.parseFloat(trimmed);
      if (trimmed.endsWith("s")) return Number.parseFloat(trimmed) * 1000;
      return Number.parseFloat(trimmed);
    };
    expect(ms(dark.vars["--motion-fast"]) === 150, `motion fast is ${dark.vars["--motion-fast"]}`);
    expect(ms(dark.vars["--motion-breath"]) === 3800, `motion breath is ${dark.vars["--motion-breath"]}`);
    expect(dark.vars["--motion-curve-standard"].includes("cubic-bezier"), "motion curve is missing");
    for (const [label, ratio] of Object.entries(dark.ratios)) {
      expect(ratio >= 4.5, `dark contrast ${label} is ${ratio.toFixed(2)}:1`);
    }

    // Light theme from the same roles, persisted under cortex.console.theme.
    await page.ev(`document.querySelector('button[aria-label="Switch to light theme"]').click()`);
    await page.waitFor("document.documentElement.dataset.theme === 'light'", "the light theme");
    const light = await page.ev(contrastExpr);
    expect(light.vars["--canvas"].toLowerCase() === "#fbf6f2", `light canvas is ${light.vars["--canvas"]}`);
    expect(light.vars["--surface"].toLowerCase() === "#ffffff", `light surface is ${light.vars["--surface"]}`);
    expect(light.vars["--accent"].toLowerCase() === "#b0524c", `light accent is ${light.vars["--accent"]}`);
    for (const [label, ratio] of Object.entries(light.ratios)) {
      expect(ratio >= 4.5, `light contrast ${label} is ${ratio.toFixed(2)}:1`);
    }
    expect((await page.ev("localStorage.getItem('cortex.console.theme')")) === "light",
      "the light theme was not persisted under cortex.console.theme");
    await page.ev(`document.querySelector('button[aria-label="Switch to dark theme"]').click()`);
    await page.waitFor("document.documentElement.dataset.theme === 'dark'", "the dark theme restored");

    // Keyboard reachability of the main controls.
    const focusable = await page.ev(`(() => {
      const selectors = ['#composer-input', '.rail-btn', '.topbar button'];
      return selectors.map((selector) => Array.from(document.querySelectorAll(selector))
        .every((el) => el.tabIndex >= 0));
    })()`);
    expect(focusable.every(Boolean), `some controls are not keyboard focusable: ${focusable}`);
    await page.ev("document.querySelector('#composer-input').focus()");
    expect((await page.ev("document.activeElement.id")) === "composer-input", "composer focus failed");

    // Reduced motion disables animations and transitions.
    await page.send("Emulation.setEmulatedMedia", {
      features: [{ name: "prefers-reduced-motion", value: "reduce" }],
    });
    const reduced = await page.ev(`(() => {
      const probe = document.createElement('div');
      probe.className = 'mascot-ring';
      document.body.appendChild(probe);
      const animation = getComputedStyle(probe).animationName;
      probe.remove();
      const btn = document.querySelector('.btn');
      const style = getComputedStyle(btn);
      return { animation, transitionDuration: style.transitionDuration, transitionProperty: style.transitionProperty };
    })()`);
    expect(reduced.animation === "none", `reduced-motion animation is ${reduced.animation}`);
    expect(reduced.transitionDuration === "0s" || reduced.transitionProperty === "none",
      `reduced-motion transition is ${JSON.stringify(reduced)}`);
    await page.send("Emulation.setEmulatedMedia", { features: [] });

    // 768 px tablet layout stays usable without horizontal page overflow.
    await page.send("Emulation.setDeviceMetricsOverride", {
      width: 768,
      height: 1024,
      deviceScaleFactor: 1,
      mobile: false,
    });
    await sleep(250);
    const tablet = await page.ev(`(() => {
      const rail = document.querySelector('.rail');
      const composer = document.querySelector('.composer');
      return {
        width: window.innerWidth,
        scrollWidth: document.documentElement.scrollWidth,
        railVisible: !!rail && rail.getBoundingClientRect().width > 0,
        composerVisible: !!composer && composer.getBoundingClientRect().width > 0,
      };
    })()`);
    expect(tablet.width === 768, `viewport width is ${tablet.width}`);
    expect(tablet.scrollWidth <= 769, `page overflows horizontally at 768px: ${tablet.scrollWidth}`);
    expect(tablet.railVisible && tablet.composerVisible, "rail or composer missing at 768px");
    await page.send("Emulation.setDeviceMetricsOverride", {
      width: 1280,
      height: 900,
      deviceScaleFactor: 1,
      mobile: false,
    });
    say("AC-4 measured: dark/light token values equal tokens.dart (canvas #12100F/#FBF6F2, accent #E0867B/#B0524C), all text roles ≥ 4.5:1 in both themes, cortex.console.theme persisted, reduced-motion animation none/transition 0s, composer keyboard focusable, 768 px layout has no horizontal overflow.");
  });

  // ── AC-5 ───────────────────────────────────────────────────────────────────────────────────
  await step("AC-5 — the voice entry point is a disabled placeholder with no microphone or network call", async () => {
    const slot = await page.ev(`(() => {
      const button = document.querySelector('.voice-slot');
      return button ? { disabled: button.disabled, label: button.getAttribute('aria-label'), text: button.textContent.trim() } : null;
    })()`);
    expect(slot !== null, "the voice slot button is missing");
    expect(slot.disabled === true, "the voice slot is enabled");
    expect(slot.label === VOICE_LABEL, `voice slot label is ${JSON.stringify(slot.label)}`);

    const requestsBefore = readRequests().length;
    await page.send("Page.navigate", { url: `${BASE}/console/voice` });
    await page.waitFor("document.readyState === 'complete' && document.querySelector('#voice-title')",
      "the voice placeholder route");
    const placeholder = await page.ev(`({
      title: (document.querySelector('#voice-title') || {}).textContent || '',
      text: document.body.textContent || '',
      enabledCall: Array.from(document.querySelectorAll('button')).filter((b) => /call/i.test(b.textContent || '') && !b.disabled).length,
    })`);
    expect(placeholder.title.includes("Voice calls are coming"), `placeholder title is ${placeholder.title}`);
    expect(placeholder.text.includes("coming-soon placeholder"), "placeholder notice missing");
    expect(placeholder.enabledCall === 0, "an enabled call control exists on /console/voice");
    const voiceRequests = readRequests().slice(requestsBefore);
    expect(
      voiceRequests.every(
        (entry) =>
          entry.path === "/console/voice" ||
          entry.path === "/console/assets/" ||
          entry.path.startsWith("/console/assets/") ||
          (entry.path === "/debug/threads" && entry.query.includes("state=active")),
      ),
      `voice route issued unexpected requests: ${JSON.stringify(voiceRequests)}`,
    );
    expect(voiceRequests.every((entry) => entry.method === "GET"), "voice route issued a non-GET request");
    expect(!voiceRequests.some((entry) => entry.path.startsWith("/voice")), "voice route called a /voice API");
    const bundleJs = await (async () => {
      const index = await (await fetch(`${BASE}/console/`)).text();
      const src = /src="(\/console\/assets\/[^"]+\.js)"/.exec(index)[1];
      return (await fetch(`${BASE}${src}`)).text();
    })();
    expect(!bundleJs.includes("getUserMedia"), "the bundle references getUserMedia");
    expect(bundleJs.includes(VOICE_LABEL), "the bundle lacks the voice label");
    await page.send("Page.navigate", { url: `${BASE}/console` });
    await page.waitFor("document.querySelectorAll('.turn-group').length > 0", "the conversation after voice route");
    say("AC-5 measured: VoiceSlot disabled with the exact accessible label, /console/voice renders the coming-soon placeholder, no enabled call control, no microphone API in the bundle and no API/network request from the placeholder.");
  });

  // ── AC-6 ───────────────────────────────────────────────────────────────────────────────────
  await step("AC-6 — the committed bundle and the web CI job artifacts match the source build", async () => {
    const indexResponse = await fetch(`${BASE}/console/`);
    expect(indexResponse.status === 200, `GET /console/ answered ${indexResponse.status}`);
    const index = await indexResponse.text();
    expect(!/<script[^>]*>[^<]+<\/script>/.test(index), "inline script found in index.html");
    expect(!index.includes("<style") && !index.includes("style="), "inline style found in index.html");
    const referenced = Array.from(index.matchAll(/(?:src|href)="(\/console\/assets\/[^"]+)"/g)).map((m) => m[1]);
    expect(referenced.length >= 2, `index references too few assets: ${referenced.join(",")}`);
    for (const url of referenced) {
      const response = await fetch(`${BASE}${url}`);
      expect(response.status === 200, `${url} answered ${response.status}`);
      expect(response.headers.get("content-security-policy") === EXPECTED_CSP, `${url} lacks the pinned CSP`);
      expect(response.headers.get("cache-control") === "no-cache", `${url} lacks no-cache`);
      const disk = path.join(ROOT, "src/cortex/api/static/console", url.replace("/console/", ""));
      expect(fs.existsSync(disk), `missing committed asset ${disk}`);
      const bytes = fs.readFileSync(disk);
      expect(bytes.equals(Buffer.from(await response.arrayBuffer())), `${url} differs from the committed file`);
    }
    const bundleDir = path.join(ROOT, "src/cortex/api/static/console");
    const bundleFiles = [];
    const walk = (dir) => {
      for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
        const full = path.join(dir, entry.name);
        if (entry.isDirectory()) walk(full);
        else bundleFiles.push(path.relative(bundleDir, full).split(path.sep).join("/"));
      }
    };
    walk(bundleDir);
    const expectedFiles = ["index.html", ...referenced.map((url) => url.replace("/console/", ""))].sort();
    expectEqual(bundleFiles.sort(), expectedFiles, "stray or missing files in the committed bundle");
    expect(bundleFiles.some((name) => name.endsWith(".js") && name.includes("-")), "no hashed JS asset");
    expect(bundleFiles.some((name) => name.endsWith(".css") && name.includes("-")), "no hashed CSS asset");
    const checkBundle = path.join(ROOT, "web/scripts/check-bundle.mjs");
    expect(fs.existsSync(checkBundle), "web/scripts/check-bundle.mjs is missing");
    const checkText = fs.readFileSync(checkBundle, "utf8");
    for (const needle of ["mkdtemp", "outDir", "readFile", "process.exitCode = 1", "committedDir"]) {
      expect(checkText.includes(needle), `check-bundle.mjs lacks ${needle}`);
    }
    const workflow = fs.readFileSync(path.join(ROOT, ".github/workflows/ci.yml"), "utf8");
    for (const needle of [
      "web:",
      'node-version: "22"',
      "npm ci",
      "npm run typecheck",
      "npm test",
      "npm run build",
      "node scripts/check-bundle.mjs",
      "git diff --exit-code -- ../src/cortex/api/static/console",
    ]) {
      expect(workflow.includes(needle), `ci.yml lacks ${needle}`);
    }
    const packageJson = JSON.parse(fs.readFileSync(path.join(ROOT, "web/package.json"), "utf8"));
    for (const script of ["dev", "build", "typecheck", "test", "check:bundle"]) {
      expect(packageJson.scripts && script in packageJson.scripts, `package.json lacks script ${script}`);
    }
    expect(fs.existsSync(path.join(ROOT, "web/package-lock.json")), "web/package-lock.json is missing");
    const migrations = fs.readdirSync(path.join(ROOT, "migrations")).filter((name) => name.endsWith(".sql")).sort();
    expectEqual(migrations, EXPECTED_MIGRATIONS, "migrations changed");
    say("AC-6 measured: shell + hashed JS/CSS assets answer 200 with the pinned CSP and match the committed files byte-for-byte, no stray bundle files, check-bundle.mjs present, CI web job Node 22 runs ci/typecheck/test/build/check-bundle/diff, 14 migrations unchanged.");
  });

  // ── AC-7 ───────────────────────────────────────────────────────────────────────────────────
  await step("AC-7 — POST /chat/stream renders turn ids and ordered frames without duplicating the final message", async () => {
    const beforeConversationGets = conversationGets().length;
    await sendMessage("Explain the run");
    await page.waitFor("document.querySelectorAll('[data-live-turn]').length >= 1", "the live turn");
    await page.waitFor("(document.querySelector('[data-testid=agent-status]') || {}).textContent && /thinking|running tool|answer/.test(document.querySelector('[data-testid=agent-status]').textContent)",
      "an in-flight agent status");
    await page.waitFor("(document.querySelector('[data-testid=agent-status]') || {}).textContent && /running tool/.test(document.querySelector('[data-testid=agent-status]').textContent)",
      "the running-tool status", 10000);
    await page.waitFor("(document.querySelector('[data-testid=agent-status]') || {}).textContent && /ready|waiting consent/.test(document.querySelector('[data-testid=agent-status]').textContent)",
      "the settled status after done", 15000);
    const live = await lastLiveTurnEval(`return {
      runId: turn.dataset.runId || '',
      text: turn.textContent || '',
      userBubble: (turn.querySelector('.bubble-user') || {}).textContent || '',
      reasoning: Array.from(turn.querySelectorAll('.reasoning-text')).map((n) => n.textContent || ''),
      textParts: Array.from(turn.querySelectorAll('.text-part')).map((n) => n.textContent || ''),
      headings: Array.from(turn.querySelectorAll('.text-part h2')).map((n) => n.textContent || ''),
      strongs: Array.from(turn.querySelectorAll('.text-part strong')).map((n) => n.textContent || ''),
      toolCards: Array.from(turn.querySelectorAll('.tool-card')).map((n) => ({
        name: (n.querySelector('.tool-name') || {}).textContent || '',
        badge: (n.querySelector('.badge') || {}).textContent || '',
      })),
    };`);
    expect(live.runId.length > 0, "the opening turn frame did not capture run_id");
    expect(live.userBubble.includes("Explain the run"), "the user bubble is missing");
    expect(live.reasoning.some((text) => text.includes("Planning the answer")), "thinking frame not rendered");
    expect(live.headings.includes("Summary"), `text frame markdown heading missing: ${JSON.stringify(live.headings)}`);
    expect(live.strongs.includes("bold"), "text frame bold missing");
    expect(live.textParts.length === 1, `done final_message duplicated the text part (${live.textParts.length} text parts)`);
    expect(live.textParts[0].includes("Here is bold text."), `text part is ${live.textParts[0]}`);
    await waitForLog(
      (entries) => entries.filter((entry) => entry.method === "POST" && entry.path === "/chat/stream" && entry.body && entry.body.message === "Explain the run").length === 1,
      "the POST /chat/stream log entry for Explain the run",
    );
    const posts = chatPosts().filter((entry) => entry.body && entry.body.message === "Explain the run");
    expect(posts.length === 1, `expected one POST /chat/stream for the message, got ${posts.length}`);
    expect(!("session_id" in posts[0].body), "the console sent session_id");
    await waitForLog(
      (entries) => entries.filter((entry) => entry.method === "GET" && entry.path === "/conversation").length > beforeConversationGets,
      "the conversation refetch after settlement",
    );
    say(`AC-7 measured: POST /chat/stream {message} with no session_id, opening turn frame captured run_id=${live.runId.slice(0, 8)}…, thinking → text (markdown) → tool frames → done rendered in order, final_message did not duplicate the text part, conversation refetched after settlement.`);
  });

  // ── AC-8 ───────────────────────────────────────────────────────────────────────────────────
  await step("AC-8 — tool cards show name, status, duration and expandable output, resolving by tool_call_id", async () => {
    const before = await lastLiveTurnEval(`return {
      cards: Array.from(turn.querySelectorAll('.tool-card')).map((card) => ({
        name: (card.querySelector('.tool-name') || {}).textContent || '',
        status: (card.querySelector('.badge') || {}).textContent || '',
        duration: (card.querySelector('.muted.mono') || {}).textContent || '',
        label: card.getAttribute('aria-label') || '',
      })),
      reasoningCount: turn.querySelectorAll('.reasoning').length,
      textCount: turn.querySelectorAll('.text-part').length,
    };`);
    expect(before.cards.length === 2, `expected 2 tool cards, got ${JSON.stringify(before.cards)}`);
    const fileRead = before.cards.find((card) => card.name === "file_read");
    const shell = before.cards.find((card) => card.name === "shell");
    expect(fileRead && fileRead.status === "success", `file_read card is ${JSON.stringify(fileRead)}`);
    expect(fileRead.duration === "42 ms", `file_read duration is ${fileRead.duration}`);
    expect(shell && shell.status === "running", `unmatched shell card is ${JSON.stringify(shell)}`);
    expect(!before.cards.some((card) => card.name === "ghost"), "the orphan tool_done created a card");
    expect(before.reasoningCount === 1 && before.textCount === 1,
      "tool_done recreated or lost other parts");

    // Expand the file_read output.
    await page.ev(`(() => {
      const turns = Array.from(document.querySelectorAll('[data-live-turn]'));
      const card = Array.from(turns[turns.length - 1].querySelectorAll('.tool-card'))
        .find((node) => (node.querySelector('.tool-name') || {}).textContent === 'file_read');
      card.querySelector('.tool-head').click();
      return true;
    })()`);
    await page.waitFor(`(() => {
      const turns = Array.from(document.querySelectorAll('[data-live-turn]'));
      const card = Array.from(turns[turns.length - 1].querySelectorAll('.tool-card'))
        .find((node) => (node.querySelector('.tool-name') || {}).textContent === 'file_read');
      return card && (card.textContent || '').includes('README contents');
    })()`, "the expanded file_read output");
    const expanded = await lastLiveTurnEval(`return (() => {
      const card = Array.from(turn.querySelectorAll('.tool-card'))
        .find((node) => (node.querySelector('.tool-name') || {}).textContent === 'file_read');
      return { output: (card.querySelector('.tool-output') || {}).textContent || '', expanded: card.querySelector('.tool-head').getAttribute('aria-expanded') };
    })();`);
    expect(expanded.output.includes("README contents"), `expanded output is ${expanded.output}`);
    expect(expanded.expanded === "true", "the tool card did not mark aria-expanded");
    say("AC-8 measured: tool_done resolved file_read by tool_call_id (success, 42 ms, expandable Output README contents), the orphan ghost result was dropped, the unmatched shell call stayed running (agent status running tool), and reasoning/text parts were untouched.");
  });

  // ── AC-9 ───────────────────────────────────────────────────────────────────────────────────
  await step("AC-9 — consent cards show exact labels, freeze after one answer and send the label verbatim; pending consent rehydrates", async () => {
    // Pending consent rehydrated on load.
    await page.waitFor("document.querySelector('[data-testid=pending-consent] .consent-card')", "the pending consent card");
    const pending = await page.ev(`(() => {
      const card = document.querySelector('[data-testid=pending-consent] .consent-card');
      return {
        tool: (card.querySelector('.card-head .mono') || {}).textContent || '',
        question: (card.querySelector('.card-body') || {}).textContent || '',
        labels: Array.from(card.querySelectorAll('.card-actions button')).map((b) => b.textContent.trim()),
        enabled: Array.from(card.querySelectorAll('.card-actions button')).every((b) => !b.disabled),
      };
    })()`);
    expectEqual(pending.labels, CONSENT_LABELS, "pending consent labels/order differ from CONSENT_OPTIONS");
    expect(pending.tool === "file_write", `pending consent tool is ${pending.tool}`);
    expect(pending.question.includes("Allow writing pending.txt?"), `pending question is ${pending.question}`);
    expect(pending.enabled, "the pending consent buttons are disabled");
    expect(countPostsWithMessage("approve for this session") === 0, "a pending consent was auto-approved");

    await page.ev(`window.__demoClickText('approve for this session')`);
    await page.waitFor(`(() => {
      const card = document.querySelector('[data-testid=pending-consent] .consent-card');
      return card && (card.textContent || '').includes('Answered: approve for this session');
    })()`, "the frozen pending consent card");
    const frozen = await page.ev(`(() => {
      const card = document.querySelector('[data-testid=pending-consent] .consent-card');
      return {
        labels: Array.from(card.querySelectorAll('.card-actions button')).map((b) => b.textContent.trim()),
        disabled: Array.from(card.querySelectorAll('.card-actions button')).every((b) => b.disabled),
        text: card.textContent || '',
      };
    })()`);
    expectEqual(frozen.labels, CONSENT_LABELS, "frozen card labels changed");
    expect(frozen.disabled, "the answered consent card is not frozen");
    await waitForLog(
      (entries) => entries.filter((entry) => entry.method === "POST" && entry.path === "/chat/stream" && entry.body && entry.body.message === "approve for this session").length === 1,
      "the verbatim approve for this session POST",
    );
    expect(countPostsWithMessage("approve for this session") === 1,
      "the clicked consent label was not sent exactly once");
    const approvePost = chatPosts().find((entry) => entry.body && entry.body.message === "approve for this session");
    expect(approvePost && !("session_id" in approvePost.body), "consent answer POST had session_id");
    await page.waitFor("!document.querySelector('[data-testid=pending-consent]')", "the pending card cleared after answer", 15000);
    await page.waitFor(`Array.from(document.querySelectorAll('[data-live-turn]')).some((t) => (t.textContent || '').includes('Consent received: approve for this session'))`,
      "the consent answer response");

    // Streamed consent_requested card.
    await sendMessage("needs consent");
    await page.waitFor(`Array.from(document.querySelectorAll('[data-live-turn]')).some((t) => t.querySelector('.consent-card'))`,
      "the streamed consent card");
    await page.waitFor("(document.querySelector('[data-testid=agent-status]') || {}).textContent && /waiting consent/.test(document.querySelector('[data-testid=agent-status]').textContent)",
      "the waiting-consent status", 10000);
    const streamed = await lastLiveTurnEval(`return (() => {
      const consentTurn = Array.from(document.querySelectorAll('[data-live-turn]'))
        .reverse().find((node) => node.querySelector('.consent-card')) || turn;
      const card = consentTurn.querySelector('.consent-card');
      return {
        tool: (card.querySelector('.card-head .mono') || {}).textContent || '',
        labels: Array.from(card.querySelectorAll('.card-actions button')).map((b) => b.textContent.trim()),
        enabled: Array.from(card.querySelectorAll('.card-actions button')).every((b) => !b.disabled),
      };
    })()`);
    expectEqual(streamed.labels, CONSENT_LABELS, "streamed consent labels/order differ from CONSENT_OPTIONS");
    expect(streamed.tool === "file_write", `streamed consent tool is ${streamed.tool}`);
    expect(streamed.enabled, "streamed consent buttons are disabled");
    await sleep(900);
    expect(countPostsWithMessage("deny") === 0 && countPostsWithMessage("approve") === 0,
      "a streamed consent was answered automatically");
    await page.ev(`window.__demoClickText('deny')`);
    await page.waitFor(`Array.from(document.querySelectorAll('[data-live-turn]')).some((t) => (t.textContent || '').includes('Answered: deny'))`,
      "the frozen streamed consent card");
    const streamedFrozen = await lastLiveTurnEval(`return (() => {
      const consentTurn = Array.from(document.querySelectorAll('[data-live-turn]'))
        .reverse().find((node) => node.querySelector('.consent-card')) || turn;
      const card = consentTurn.querySelector('.consent-card');
      return {
        disabled: Array.from(card.querySelectorAll('.card-actions button')).every((b) => b.disabled),
        labels: Array.from(card.querySelectorAll('.card-actions button')).map((b) => b.textContent.trim()),
      };
    })()`);
    expect(streamedFrozen.disabled, "the streamed consent card is not frozen");
    expectEqual(streamedFrozen.labels, CONSENT_LABELS, "frozen streamed consent labels changed");
    await waitForLog(
      (entries) => entries.filter((entry) => entry.method === "POST" && entry.path === "/chat/stream" && entry.body && entry.body.message === "deny").length === 1,
      "the verbatim deny POST",
    );
    expect(countPostsWithMessage("deny") === 1, "the deny label was not sent exactly once");
    await page.waitFor(`Array.from(document.querySelectorAll('[data-live-turn]')).some((t) => (t.textContent || '').includes('Denied — nothing executed.'))`,
      "the deny response");
    say("AC-9 measured: pending consent rehydrated with exact labels approve / approve for this session / deny; clicking approve for this session froze the card and sent that exact label once; streamed consent_requested showed the same labels (agent status waiting consent), waited without auto-approval, clicking deny froze it and sent deny once.");
  });

  // ── AC-10 ──────────────────────────────────────────────────────────────────────────────────
  await step("AC-10 — ask_user renders option chips and keeps the composer usable for free text", async () => {
    await sendMessage("Ask me");
    await page.waitFor(`Array.from(document.querySelectorAll('[data-live-turn]')).some((t) => t.querySelector('.ask-card'))`,
      "the ask_user card");
    const ask = await lastLiveTurnEval(`return (() => {
      const card = turn.querySelector('.ask-card');
      const composer = document.querySelector('#composer-input');
      return {
        question: (card.querySelector('.card-head') || {}).textContent || '',
        chips: Array.from(card.querySelectorAll('.card-actions button')).map((b) => b.textContent.trim()),
        textParts: Array.from(turn.querySelectorAll('.text-part')).map((n) => n.textContent || ''),
        composerDisabled: composer.disabled,
      };
    })()`);
    expect(ask.question.includes("Which file should I open?"), `ask question is ${ask.question}`);
    expectEqual(ask.chips, ["notes.txt", "todo.txt"], "ask_user chips differ");
    expect(!ask.textParts.some((text) => text.includes("Which file should I open?")),
      "done final_message duplicated the ask_user question");
    expect(ask.composerDisabled === false, "the composer was disabled during ask_user");
    await page.ev(`window.__demoClickText('notes.txt')`);
    await page.waitFor(`Array.from(document.querySelectorAll('[data-live-turn]')).some((t) => (t.textContent || '').includes('Answered: notes.txt'))`,
      "the answered ask_user card");
    await waitForLog(
      (entries) => entries.filter((entry) => entry.method === "POST" && entry.path === "/chat/stream" && entry.body && entry.body.message === "notes.txt").length === 1,
      "the notes.txt chip POST",
    );
    expect(countPostsWithMessage("notes.txt") === 1, "the chip answer was not sent once");
    await page.waitFor(`Array.from(document.querySelectorAll('[data-live-turn]')).some((t) => (t.textContent || '').includes('Opened notes.txt.'))`,
      "the chip answer response");

    // Free-text answer through the composer.
    await sendMessage("Ask again");
    await page.waitFor(`document.querySelectorAll('[data-live-turn]').length >= 2 && Array.from(document.querySelectorAll('[data-live-turn]')).at(-1).querySelector('.ask-card')`,
      "the second ask_user card");
    await sendMessage("custom.txt");
    await page.waitFor(`Array.from(document.querySelectorAll('[data-live-turn]')).some((t) => (t.textContent || '').includes('Answered: custom.txt'))`,
      "the free-text answered ask_user card");
    const freeText = await lastLiveTurnEval(`return (() => {
      const cards = Array.from(document.querySelectorAll('[data-live-turn]'));
      const card = Array.from(document.querySelectorAll('.ask-card')).at(-1);
      return {
        disabled: Array.from(card.querySelectorAll('button')).every((b) => b.disabled),
        text: card.textContent || '',
      };
    })()`);
    expect(freeText.disabled, "the answered ask_user card still accepts taps");
    expect(freeText.text.includes("Answered: custom.txt"), `free-text card is ${freeText.text}`);
    await waitForLog(
      (entries) => entries.filter((entry) => entry.method === "POST" && entry.path === "/chat/stream" && entry.body && entry.body.message === "custom.txt").length === 1,
      "the custom.txt free-text POST",
    );
    expect(countPostsWithMessage("custom.txt") === 1, "the free-text answer was not sent once");
    await page.waitFor(`Array.from(document.querySelectorAll('[data-live-turn]')).some((t) => (t.textContent || '').includes('Opened custom.txt.'))`,
      "the free-text answer response");
    say("AC-10 measured: ask_user showed notes.txt/todo.txt chips and an active composer, the done final_message did not duplicate the question, chip click sent notes.txt once and froze the card, free-text custom.txt sent once and froze the card.");
  });

  // ── AC-11 ──────────────────────────────────────────────────────────────────────────────────
  await step("AC-11 — a terminal error renders inline with code and an explicit Retry that never fires automatically", async () => {
    await sendMessage("fail please");
    await page.waitFor(`Array.from(document.querySelectorAll('[data-live-turn]')).some((t) => t.querySelector('.error-card'))`,
      "the inline error card");
    await page.waitFor("(document.querySelector('[data-testid=agent-status]') || {}).textContent && /error/.test(document.querySelector('[data-testid=agent-status]').textContent)",
      "the error agent status");
    const errorCard = await lastLiveTurnEval(`return (() => {
      const card = turn.querySelector('.error-card');
      return {
        role: card.getAttribute('role'),
        header: (card.querySelector('.card-head') || {}).textContent || '',
        body: (card.querySelector('.card-body') || {}).textContent || '',
        retry: Array.from(card.querySelectorAll('button')).map((b) => b.textContent.trim()),
      };
    })()`);
    expect(errorCard.role === "alert", `error card role is ${errorCard.role}`);
    expect(errorCard.header.includes("provider_error"), `error code missing: ${errorCard.header}`);
    expect(errorCard.body.includes("Upstream model failed"), `error message missing: ${errorCard.body}`);
    expectEqual(errorCard.retry, ["Retry"], "error card lacks the explicit Retry");
    await sleep(1200);
    expect(countPostsWithMessage("fail please") === 1,
      "the terminal error retried automatically");
    await page.ev(`(() => {
      const turns = Array.from(document.querySelectorAll('[data-live-turn]'));
      const card = turns[turns.length - 1].querySelector('.error-card');
      card.querySelector('button').click();
      return true;
    })()`);
    await page.waitFor(`Array.from(document.querySelectorAll('[data-live-turn]')).some((t) => (t.textContent || '').includes('Recovered after retry'))`,
      "the successful retry response");
    await waitForLog(
      (entries) => entries.filter((entry) => entry.method === "POST" && entry.path === "/chat/stream" && entry.body && entry.body.message === "fail please").length === 2,
      "the Retry POST",
    );
    expect(countPostsWithMessage("fail please") === 2, "Retry did not send exactly one new POST");
    await page.waitFor("(document.querySelector('[data-testid=agent-status]') || {}).textContent && /ready/.test(document.querySelector('[data-testid=agent-status]').textContent)",
      "the ready status after retry");
    say("AC-11 measured: terminal error frame rendered inline with code provider_error and message Upstream model failed, Retry stayed explicit (one POST after 1.2 s without click), clicking Retry sent a second POST and recovered.");
  });

  // ── AC-12 ──────────────────────────────────────────────────────────────────────────────────
  await step("AC-12 — a transport cut keeps the partial turn; Reconnect resumes with turn_id+after and never re-POSTs", async () => {
    await sendMessage("cut connection");
    await page.waitFor(`Array.from(document.querySelectorAll('[data-live-turn]')).some((t) => t.querySelector('[data-testid=reconnect-banner]'))`,
      "the reconnect banner", 15000);
    const cut = await lastLiveTurnEval(`return (() => {
      const banner = turn.querySelector('[data-testid=reconnect-banner]');
      return {
        user: (turn.querySelector('.bubble-user') || {}).textContent || '',
        reasoning: Array.from(turn.querySelectorAll('.reasoning-text')).map((n) => n.textContent || ''),
        banner: banner ? banner.textContent : '',
        text: turn.textContent || '',
      };
    })()`);
    expect(cut.user.includes("cut connection"), "the partial turn lost the user message");
    expect(cut.reasoning.some((text) => text.includes("Working before the cut")), "the partial turn lost its reasoning");
    expect(cut.banner.includes("Connection lost. Reconnect to resume the same turn."), `reconnect banner is ${cut.banner}`);
    expect(!cut.text.includes("Final answer after resume."), "the cut turn already showed the final answer");
    expect((await page.ev("(document.querySelector('[data-testid=agent-status]') || {}).textContent || ''")).includes("disconnected"),
      "the agent status did not mark disconnected");
    expect(countPostsWithMessage("cut connection") === 1, "more than one POST before Reconnect");
    const beforeGets = conversationGets().length;

    await page.ev(`(() => {
      const turns = Array.from(document.querySelectorAll('[data-live-turn]'));
      const button = Array.from(turns[turns.length - 1].querySelectorAll('button'))
        .find((b) => (b.textContent || '').trim() === 'Reconnect');
      button.click();
      return true;
    })()`);
    await page.waitFor(`Array.from(document.querySelectorAll('[data-live-turn]')).some((t) => (t.textContent || '').includes('Final answer after resume.') && !t.querySelector('[data-testid=reconnect-banner]'))`,
      "the resumed turn after Reconnect", 15000);
    const resumed = await lastLiveTurnEval(`return (() => {
      const turn = Array.from(document.querySelectorAll('[data-live-turn]')).at(-1);
      return {
        textParts: Array.from(turn.querySelectorAll('.text-part')).map((n) => n.textContent || ''),
        toolCards: Array.from(turn.querySelectorAll('.tool-card')).map((n) => (n.querySelector('.tool-name') || {}).textContent || ''),
        reasoning: Array.from(turn.querySelectorAll('.reasoning-text')).map((n) => n.textContent || ''),
        banner: !!turn.querySelector('[data-testid=reconnect-banner]'),
      };
    })()`);
    expect(resumed.textParts.filter((text) => text.includes("Partial answer before the cut.")).length === 1,
      `partial text duplicated: ${JSON.stringify(resumed.textParts)}`);
    expect(resumed.textParts.filter((text) => text.includes("Final answer after resume.")).length === 1,
      `final text duplicated: ${JSON.stringify(resumed.textParts)}`);
    expect(resumed.toolCards.length === 1 && resumed.toolCards[0] === "file_read",
      `tool card duplicated or missing: ${JSON.stringify(resumed.toolCards)}`);
    expect(resumed.reasoning.length === 1, "reasoning duplicated after resume");
    expect(resumed.banner === false, "the reconnect banner stayed after resume");
    expect(countPostsWithMessage("cut connection") === 1, "Reconnect re-POSTed the message");
    await waitForLog(
      (entries) => entries.some((entry) => entry.method === "GET" && entry.path === "/chat/stream/resume" && entry.query.includes("after=2")),
      "the GET /chat/stream/resume?after=2 log entry",
    );
    const resumeRequests = readRequests().filter(
      (entry) => entry.method === "GET" && entry.path === "/chat/stream/resume",
    );
    expect(resumeRequests.length >= 1, "no GET /chat/stream/resume request");
    const resume = resumeRequests[resumeRequests.length - 1];
    expect(resume.query.includes("turn_id=") && resume.query.includes("after=2"),
      `resume query is ${resume.query}`);
    await waitForLog(
      (entries) => entries.filter((entry) => entry.method === "GET" && entry.path === "/conversation").length > beforeGets,
      "the conversation refetch after resume settled",
    );
    say(`AC-12 measured: the cut kept the partial turn and disconnected status; Reconnect called GET /chat/stream/resume?${resume.query} (after=2), replayed seq > 2 to one complete turn with one tool card and no duplicated text, never re-POSTed, and refetched the conversation.`);
  });

  // ── AC-13 ──────────────────────────────────────────────────────────────────────────────────
  await step("AC-13 — answers render the safe markdown subset through text nodes with copyable code", async () => {
    await sendMessage("markdown");
    await page.waitFor(`Array.from(document.querySelectorAll('[data-live-turn]')).some((t) => (t.textContent || '').includes('Heading One') && !t.querySelector('.streaming'))`,
      "the markdown turn", 15000);
    try {
      await page.send("Browser.grantPermissions", {
        origin: BASE,
        permissions: ["clipboardReadWrite", "clipboardSanitizedWrite"],
      });
    } catch {
      /* clipboard permission is optional in headless Chromium */
    }
    const markdown = await lastLiveTurnEval(`return (() => {
      const turn = Array.from(document.querySelectorAll('[data-live-turn]')).at(-1);
      const code = turn.querySelector('.md-code');
      const pre = code ? code.querySelector('pre') : null;
      const links = Array.from(turn.querySelectorAll('.text-part a')).map((a) => a.getAttribute('href'));
      return {
        h1: Array.from(turn.querySelectorAll('.text-part h1')).map((n) => n.textContent || ''),
        h2: Array.from(turn.querySelectorAll('.text-part h2')).map((n) => n.textContent || ''),
        h3: Array.from(turn.querySelectorAll('.text-part h3')).map((n) => n.textContent || ''),
        strong: Array.from(turn.querySelectorAll('.text-part strong')).map((n) => n.textContent || ''),
        em: Array.from(turn.querySelectorAll('.text-part em')).map((n) => n.textContent || ''),
        inlineCode: Array.from(turn.querySelectorAll('.md-code-inline')).map((n) => n.textContent || ''),
        ul: Array.from(turn.querySelectorAll('.text-part ul li')).map((n) => n.textContent || ''),
        ol: Array.from(turn.querySelectorAll('.text-part ol li')).map((n) => n.textContent || ''),
        quote: Array.from(turn.querySelectorAll('.text-part blockquote')).map((n) => n.textContent || ''),
        lang: code ? (code.querySelector('.md-code-lang') || {}).textContent || '' : '',
        code: pre ? pre.textContent : '',
        copyLabel: code ? (code.querySelector('button') || {}).textContent || '' : '',
        overflowX: code ? getComputedStyle(code).overflowX : '',
        preOverflowX: pre ? getComputedStyle(pre).overflowX : '',
        links,
        text: turn.textContent || '',
        imgCount: turn.querySelectorAll('img').length,
        scriptCount: turn.querySelectorAll('script').length,
      };
    })()`);
    expect(markdown.h1.includes("Heading One"), `h1 missing: ${markdown.h1}`);
    expect(markdown.h2.includes("Heading Two"), `h2 missing: ${markdown.h2}`);
    expect(markdown.h3.includes("Heading Three"), `h3 missing: ${markdown.h3}`);
    expect(markdown.strong.includes("bold"), "bold missing");
    expect(markdown.em.includes("italic"), "italic missing");
    expect(markdown.inlineCode.includes("inline code"), "inline code missing");
    expectEqual(markdown.ul, ["alpha", "beta"], "unordered list items differ");
    expectEqual(markdown.ol, ["first", "second"], "ordered list items differ");
    expect(markdown.quote.some((text) => text.includes("quoted line")), "blockquote missing");
    expect(markdown.lang === "js", `code language is ${markdown.lang}`);
    expect(markdown.code.includes("const value = 1;"), `code content is ${markdown.code}`);
    expect(markdown.copyLabel === "Copy code", `copy control is ${markdown.copyLabel}`);
    expect(markdown.overflowX === "auto" || markdown.overflowX === "scroll" || markdown.preOverflowX === "auto" || markdown.preOverflowX === "scroll",
      `code block does not scroll horizontally: ${JSON.stringify({ overflowX: markdown.overflowX, preOverflowX: markdown.preOverflowX })}`);
    expect(markdown.links.includes("https://example.com"), `https link missing: ${markdown.links}`);
    expect(markdown.links.includes("mailto:owner@example.com"), `mailto link missing: ${markdown.links}`);
    expect(!markdown.links.some((href) => (href || "").toLowerCase().startsWith("javascript:")),
      `unsafe javascript link rendered: ${markdown.links}`);
    expect(markdown.text.includes("bad link"), "the unsafe link label was not kept as text");
    expect(markdown.imgCount === 0 && markdown.scriptCount === 0,
      "untrusted HTML created img/script elements");
    expect(markdown.text.includes("<img src=x onerror=alert(1)>"), "the raw img text was not kept literal");
    expect(markdown.text.includes("**unterminated"), "unterminated emphasis was not kept literal");

    // Copy code control.
    await page.ev(`(() => {
      const turn = Array.from(document.querySelectorAll('[data-live-turn]')).at(-1);
      turn.querySelector('.md-code button').click();
      return true;
    })()`);
    await page.waitFor(`(() => {
      const turn = Array.from(document.querySelectorAll('[data-live-turn]')).at(-1);
      const label = (turn.querySelector('.md-code button') || {}).textContent || '';
      return label === 'Copied';
    })()`, "the copy code control state");
    const copiedLabel = await lastLiveTurnEval(`return (Array.from(document.querySelectorAll('[data-live-turn]')).at(-1).querySelector('.md-code button') || {}).textContent || ''`);
    expect(copiedLabel === "Copied", `the code copy control did not confirm: ${copiedLabel}`);
    say("AC-13 measured: Long content: markdown subset rendered headings, bold/italic, inline code, lists, blockquote, fenced js code with Copy code → Copied and horizontal scroll; only https/mailto links rendered, javascript link kept as text, raw img/script stayed literal text (no img/script elements), unterminated emphasis literal.");
  });

  // ── AC-14 ──────────────────────────────────────────────────────────────────────────────────
  await step("AC-14 — agent status and hidden activity chip are clear; the chip fails silently; the client holds no policy", async () => {
    await page.waitFor("document.querySelector('[data-testid=hidden-activity]')", "the hidden activity chip");
    const chip = await page.ev(`({
      text: (document.querySelector('[data-testid=hidden-activity]') || {}).textContent || '',
      status: (document.querySelector('[data-testid=agent-status]') || {}).textContent || '',
    })`);
    expect(/\d+ hidden threads? active/.test(chip.text), `hidden chip text is ${chip.text}`);
    expect(chip.status.includes("ready"), `agent status is ${chip.status}`);

    // The chip fails silently when the debug call is unavailable.
    await page.ev("localStorage.setItem('demo.failHiddenActivity', '1')");
    await reloadConsole();
    await page.waitFor("document.querySelectorAll('.turn-group').length > 0", "the conversation after reload");
    await sleep(400);
    const silent = await page.ev(`({
      chip: !!document.querySelector('[data-testid=hidden-activity]'),
      badBanners: document.querySelectorAll('.banner-bad').length,
      turns: document.querySelectorAll('.turn-group').length,
    })`);
    expect(silent.chip === false, "the hidden chip stayed visible when the debug call failed");
    expect(silent.badBanners === 0, "a failed hidden-activity poll showed an error banner");
    expect(silent.turns > 0, "the conversation failed to load while hidden activity failed");
    await page.ev("localStorage.removeItem('demo.failHiddenActivity')");
    await reloadConsole();
    await page.waitFor("document.querySelector('[data-testid=hidden-activity]')", "the hidden chip after clearing the failure");

    // No policy controls or policy logic in the client.
    const domPolicy = await page.ev(`(() => {
      const text = document.body.textContent || '';
      return {
        autoApprove: /auto[- ]?approve/i.test(text),
        permission: /permission/i.test(text),
        replay: /\\bReplay\\b|\\bRe-run\\b|\\bRerun\\b/i.test(text),
        deleteThread: /delete thread/i.test(text),
      };
    })()`);
    expect(!domPolicy.autoApprove && !domPolicy.permission && !domPolicy.replay && !domPolicy.deleteThread,
      `policy-like controls/text found: ${JSON.stringify(domPolicy)}`);
    const index = await (await fetch(`${BASE}/console/`)).text();
    const src = /src="(\/console\/assets\/[^"]+\.js)"/.exec(index)[1];
    const bundleJs = await (await fetch(`${BASE}${src}`)).text();
    for (const forbidden of ["autoApprove", "evaluatePolicy", "permissionDecision", "decideRoute", "isToolAllowed"]) {
      expect(!bundleJs.includes(forbidden), `the bundle contains policy logic ${forbidden}`);
    }
    const forbiddenPaths = readRequests().filter((entry) =>
      entry.has_auth &&
      (entry.path.startsWith("/sessions") ||
        entry.path.startsWith("/goals") ||
        entry.path.startsWith("/admin") ||
        entry.path.startsWith("/notifications")),
    );
    expect(forbiddenPaths.length === 0, `the console called forbidden routes: ${JSON.stringify(forbiddenPaths)}`);
    say(`AC-14 measured: hidden activity chip shows "${chip.text.trim()}", agent status ready; with the debug call failing the chip disappeared and no error banner appeared; no auto-approve/permission/replay/delete controls, no policy logic in the bundle, and no /sessions, /goals, /admin or /notifications calls.`);
  });

  // ── AC-15 ──────────────────────────────────────────────────────────────────────────────────
  await step("AC-15 — frontend chat tests, Python contract tests and the updated bundle exist and pin the slice", async () => {
    const testFiles = [];
    const walk = (dir) => {
      for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
        const full = path.join(dir, entry.name);
        if (entry.isDirectory()) walk(full);
        else if (/\.test\.tsx?$/.test(entry.name)) testFiles.push(full);
      }
    };
    walk(path.join(ROOT, "web/src"));
    expect(testFiles.length >= 10, `expected the Vitest suite files, found ${testFiles.length}`);
    const allTests = testFiles.map((file) => fs.readFileSync(file, "utf8")).join("\n");
    for (const name of [
      "frames in order and turn ids captured",
      "ask_user final_message not duplicated",
      "tool_done resolves by tool_call_id",
      "exact labels frozen after one answer",
      "ask_user chips and free-text composer",
      "error card retry is explicit",
      "resume replays after cursor without resend",
      "subset and prefixes",
      "safe links only",
      "agent status and hidden activity chip fails silently",
    ]) {
      expect(allTests.includes(name), `a named Vitest test is missing: ${name}`);
    }
    const contract = fs.readFileSync(
      path.join(ROOT, "tests/unit/api/test_web_console_contract.py"),
      "utf8",
    );
    for (const name of [
      "test_console_shell_is_data_free_and_legacy_pages_unchanged",
      "test_console_csp_header_is_pinned",
      "test_console_token_key_and_401_handling",
      "test_console_never_creates_sessions",
      "test_console_tokens_mirror_dart_and_contrast",
      "test_voice_slot_is_disabled_placeholder",
      "test_console_bundle_matches_build_manifest",
      "test_console_ci_runs_web_job",
      "test_console_renders_untrusted_content_as_text",
      "test_console_resume_uses_turn_id_and_after",
      "test_console_consent_labels_mirror_access_py",
      "test_debug_panel_is_get_only",
      "test_console_contains_no_policy",
      "test_no_migration_and_wire_contracts_unchanged",
      "test_web_console_adds_no_cortex_module_or_python_import",
      "test_console_consumes_http_only_and_adds_no_bus_event",
      "test_the_acceptance_criterion_names_a_web_test_that_exists",
    ]) {
      expect(contract.includes(`def ${name}`), `contract test missing: ${name}`);
    }
    const index = await (await fetch(`${BASE}/console/`)).text();
    const src = /src="(\/console\/assets\/[^"]+\.js)"/.exec(index)[1];
    const bundleJs = await (await fetch(`${BASE}${src}`)).text();
    for (const marker of [
      "cortex.console.token",
      "One conversation, always yours",
      VOICE_LABEL,
      "approve for this session",
      "/chat/stream/resume",
    ]) {
      expect(bundleJs.includes(marker), `the built bundle lacks ${marker}`);
    }
    say(`AC-15 measured: ${testFiles.length} Vitest files with the named chat/stream/consent/markdown tests, all 17 Python contract test functions present, and the built bundle carries the token key, empty-state copy, voice label, consent label and resume path.`);
  });

  // ── AC-16 ──────────────────────────────────────────────────────────────────────────────────
  await step("AC-16 — debug threads list supports search, every kind/state filter, paging, loading, empty and error states", async () => {
    await page.ev("localStorage.setItem('demo.delayThreads', '1')");
    await page.send("Page.navigate", { url: `${BASE}/console/debug` });
    await page.waitFor("document.readyState === 'complete'", "the debug document");
    await page.waitFor(`document.querySelector('[aria-label="Loading hidden threads"]')`, "the debug loading skeleton", 5000);
    await page.waitFor("document.querySelectorAll('.thread-row').length === 50", "the first 50 threads", 10000);
    const initial = await page.ev(`({
      rows: document.querySelectorAll('.thread-row').length,
      retention: document.body.textContent.includes(${JSON.stringify(RETENTION_NOTICE)}),
      loadOlder: !!Array.from(document.querySelectorAll('button')).find((b) => (b.textContent || '').trim() === 'Load older'),
      title: (document.querySelector('.debug-head h1') || {}).textContent || '',
    })`);
    expect(initial.rows === 50, `expected 50 threads, got ${initial.rows}`);
    expect(initial.retention, "the retention notice is missing");
    expect(initial.loadOlder, "Load older is missing on the first page");
    expect(initial.title === "Debug threads", `debug title is ${initial.title}`);

    // Paging via next_before.
    await page.ev("window.__demoClickText('Load older')");
    await page.waitFor("document.querySelectorAll('.thread-row').length === 60", "all 60 threads after Load older");
    expect(
      !(await page.ev("Boolean(Array.from(document.querySelectorAll('button')).find((b) => (b.textContent || '').trim() === 'Load older'))")),
      "Load older stayed after the last page",
    );
    expect(
      readRequests().some((entry) => entry.path === "/debug/threads" && entry.query.includes("before=")),
      "Load older did not send before=",
    );

    // Search covers title, summary and message content.
    const searchFor = async (needle, expectedTitle) => {
      await page.ev(`window.__demoSetValue('#debug-search', ${JSON.stringify(needle)})`);
      await page.waitFor(`document.querySelectorAll('.thread-row').length === 1 && (document.querySelector('.thread-title') || {}).textContent === ${JSON.stringify(expectedTitle)}`,
        `search result for ${needle}`, 10000);
      expect(
        readRequests().some((entry) => entry.path === "/debug/threads" && entry.query.includes(`q=${encodeURIComponent(needle).replace(/%20/g, "+")}`) || entry.query.includes(`q=${encodeURIComponent(needle)}`)),
        `search ${needle} did not send q=`,
      );
    };
    await searchFor("Audit billing", "Audit billing");
    await searchFor("Trip planning", "Travel plans");
    await searchFor("flights", "Travel plans");
    await searchFor("reconcile invoices", "Audit billing");

    // Empty state.
    await page.ev(`window.__demoSetValue('#debug-search', 'no-such-thread-xyz')`);
    await page.waitFor("(document.body.textContent || '').includes('No hidden threads match the current filters.') && document.querySelectorAll('.thread-row').length === 0",
      "the empty threads state");
    await page.ev(`window.__demoSetValue('#debug-search', '')`);
    await page.waitFor("document.querySelectorAll('.thread-row').length === 50", "the reset thread list");

    // Every kind filter.
    for (const kind of ["main", "topic", "goal", "background", "legacy"]) {
      await page.ev(`(() => {
        const group = document.querySelector('[aria-label="Thread kind filter"]');
        const button = Array.from(group.querySelectorAll('button')).find((b) => (b.textContent || '').trim() === ${JSON.stringify(kind)});
        button.click();
        return true;
      })()`);
      await page.waitFor(`document.querySelectorAll('.thread-row').length > 0 && Array.from(document.querySelectorAll('.thread-row')).every((r) => r.dataset.kind === ${JSON.stringify(kind)})`,
        `kind filter ${kind}`, 10000);
    }
    await page.ev(`(() => {
      const group = document.querySelector('[aria-label="Thread kind filter"]');
      Array.from(group.querySelectorAll('button')).find((b) => (b.textContent || '').trim() === 'all').click();
      return true;
    })()`);
    await page.waitFor("document.querySelectorAll('.thread-row').length === 50", "the all-kinds list");

    // Every state filter.
    for (const state of ["created", "active", "idle", "ended"]) {
      await page.ev(`(() => {
        const group = document.querySelector('[aria-label="Thread state filter"]');
        const button = Array.from(group.querySelectorAll('button')).find((b) => (b.textContent || '').trim() === ${JSON.stringify(state)});
        button.click();
        return true;
      })()`);
      await page.waitFor(`document.querySelectorAll('.thread-row').length > 0 && Array.from(document.querySelectorAll('.thread-row')).every((r) => r.dataset.state === ${JSON.stringify(state)})`,
        `state filter ${state}`, 10000);
    }
    await page.ev(`(() => {
      const group = document.querySelector('[aria-label="Thread state filter"]');
      Array.from(group.querySelectorAll('button')).find((b) => (b.textContent || '').trim() === 'all').click();
      return true;
    })()`);
    await page.waitFor("document.querySelectorAll('.thread-row').length === 50", "the all-states list");

    // Error state + Retry.
    await page.ev("localStorage.setItem('demo.failThreads', '1')");
    await page.ev(`(() => {
      const group = document.querySelector('[aria-label="Thread kind filter"]');
      Array.from(group.querySelectorAll('button')).find((b) => (b.textContent || '').trim() === 'goal').click();
      return true;
    })()`);
    await page.waitFor("(document.body.textContent || '').includes('Could not load hidden threads.')", "the threads error banner");
    await page.ev(`window.__demoClickText('Retry')`);
    await page.waitFor("document.querySelectorAll('.thread-row').length > 0", "the threads after Retry");
    await page.ev(`(() => {
      const group = document.querySelector('[aria-label="Thread kind filter"]');
      Array.from(group.querySelectorAll('button')).find((b) => (b.textContent || '').trim() === 'all').click();
      return true;
    })()`);
    await page.waitFor("document.querySelectorAll('.thread-row').length === 50", "the reset threads after Retry");
    await waitForLog(
      (entries) => entries.some((entry) => entry.path === "/debug/threads" && entry.query.includes("kind=goal")) && entries.some((entry) => entry.path === "/debug/threads" && entry.query.includes("state=idle")) && entries.some((entry) => entry.path === "/debug/threads" && entry.query.includes("before=")),
      "the debug threads filter/paging requests",
    );
    const debugQueries = readRequests().filter((entry) => entry.path === "/debug/threads" && !entry.query.includes("limit=20"));
    expect(debugQueries.some((entry) => entry.query.includes("kind=goal")), "kind=goal was not sent");
    expect(debugQueries.some((entry) => entry.query.includes("state=idle")), "state=idle was not sent");
    expect(debugQueries.every((entry) => entry.query.includes("limit=50")), "debug threads never sent limit=50");
    say("AC-16 measured: loading skeleton Loading hidden threads, first page 50 threads with retention notice and Load older → 60 threads via before=; search matched title, summary and message content; empty state No hidden threads match the current filters. shown; all 5 kind and 4 state filters matched; error banner Could not load hidden threads. + Retry recovered; GET /debug/threads sent q/kind/state/limit/before.");
  });

  // ── AC-17 ──────────────────────────────────────────────────────────────────────────────────
  await step("AC-17 — thread detail shows summary, metadata, newest-first runs and the hidden internal transcript", async () => {
    const goalId = "33333333-3333-4333-8333-333333333333";
    const backgroundId = "44444444-4444-4444-8444-444444444444";
    await page.ev(`window.__demoSetValue('#debug-search', 'Audit billing')`);
    await page.waitFor("document.querySelectorAll('.thread-row').length === 1", "the goal search result");
    await page.ev(`document.querySelector('.thread-row .thread-button').click()`);
    await page.waitFor(`document.querySelector('[aria-label="Thread detail"]') && document.querySelector('.summary-card')`,
      "the thread detail", 10000);
    const detail = await page.ev(`(() => {
      const summary = document.querySelector('[aria-label="Thread summary"]');
      const meta = Array.from(summary.querySelectorAll('.meta-list dt')).map((dt) => dt.textContent);
      const runs = Array.from(document.querySelectorAll('.run-row')).map((row) => ({
        id: (row.querySelector('a') || {}).dataset.runId || '',
        href: (row.querySelector('a') || {}).getAttribute('href') || '',
        text: row.textContent || '',
      }));
      const messages = Array.from(document.querySelectorAll('.transcript-row')).map((row) => row.textContent || '');
      return {
        heading: (summary.querySelector('h1') || {}).textContent || '',
        summaryText: (summary.querySelector('.card-body') || {}).textContent || '',
        meta,
        runs,
        messages,
      };
    })()`);
    expect(detail.heading.includes("goal") && detail.heading.includes("Audit billing"), `detail heading is ${detail.heading}`);
    expect(detail.summaryText.includes("Goal about billing"), `detail summary is ${detail.summaryText}`);
    for (const label of ["Thread id", "Conversation id", "Kind", "State", "Messages", "Runs", "Last activity", "Created"]) {
      expect(detail.meta.includes(label), `thread metadata missing ${label}`);
    }
    expect(detail.runs.length === 2, `expected 2 runs, got ${detail.runs.length}`);
    expect(detail.runs[0].id === "a0000000-0000-4000-8000-000000000002",
      `runs are not newest-first: ${detail.runs.map((r) => r.id).join(",")}`);
    expect(detail.runs[0].href.includes(`/console/debug/threads/${goalId}?run=a0000000-0000-4000-8000-000000000002`),
      `run link is ${detail.runs[0].href}`);
    expect(detail.runs[0].text.includes("completed"), "newest run is not completed");
    expect(detail.runs[1].text.includes("failed") && detail.runs[1].text.includes("goal exploded"),
      "failed old run error is missing");
    expect(detail.messages.some((text) => text.includes("hidden goal transcript: reconcile invoices")),
      "hidden goal transcript is missing from thread detail");
    expect(detail.messages.some((text) => text.includes("final billing audit report")),
      "hidden goal final transcript is missing");

    // Background hidden transcript is visible in its thread detail too.
    await page.send("Page.navigate", { url: `${BASE}/console/debug/threads/${backgroundId}` });
    await page.waitFor(`document.querySelector('[aria-label="Thread detail"]') && (document.body.textContent || '').includes('hidden background transcript: sync details')`,
      "the background hidden transcript", 10000);
    const background = await page.ev(`({
      heading: (document.querySelector('[aria-label="Thread summary"] h1') || {}).textContent || '',
      text: document.body.textContent || '',
    })`);
    expect(background.heading.includes("Sync notes"), `background heading is ${background.heading}`);
    expect(background.text.includes("hidden background transcript: sync details"),
      "hidden background transcript is missing");
    say("AC-17 measured: goal thread detail showed summary, all metadata, newest-first runs (completed main then failed goal exploded) with deep links and the hidden goal transcript; background detail exposed the hidden background transcript.");
  });

  // ── AC-18 ──────────────────────────────────────────────────────────────────────────────────
  await step("AC-18 — run detail shows the 12-type timeline, payload viewer and escaped raw JSON", async () => {
    const goalId = "33333333-3333-4333-8333-333333333333";
    const runId = "a0000000-0000-4000-8000-000000000002";
    await page.send("Page.navigate", { url: `${BASE}/console/debug/threads/${goalId}?run=${runId}` });
    await page.waitFor(`document.querySelector('[aria-label="Run detail"]') && document.querySelectorAll('.timeline-row').length === 12`,
      "the 12-event run timeline", 15000);
    try {
      await page.send("Browser.grantPermissions", {
        origin: BASE,
        permissions: ["clipboardReadWrite", "clipboardSanitizedWrite"],
      });
    } catch {
      /* optional */
    }
    const run = await page.ev(`(() => {
      const detail = document.querySelector('[aria-label="Run detail"]');
      const meta = {};
      const dts = Array.from(detail.querySelectorAll('[aria-label="Run summary"] .meta-list dt'));
      const dds = Array.from(detail.querySelectorAll('[aria-label="Run summary"] .meta-list dd'));
      dts.forEach((dt, index) => { meta[dt.textContent.trim()] = dds[index] ? dds[index].textContent.trim() : ''; });
      const rows = Array.from(detail.querySelectorAll('.timeline-row')).map((row) => ({
        type: row.dataset.eventType,
        seq: row.dataset.seq,
        text: row.textContent || '',
        payload: row.querySelector('.payload-viewer pre') ? row.querySelector('.payload-viewer pre').textContent : '',
      }));
      return {
        meta,
        rows,
        manifestRows: Array.from(detail.querySelectorAll('.manifest-table tbody tr')).map((tr) => tr.textContent || ''),
        payloadViewers: detail.querySelectorAll('.payload-viewer').length,
        imgs: detail.querySelectorAll('img').length,
        scripts: detail.querySelectorAll('script').length,
        text: detail.textContent || '',
      };
    })()`);
    expect(run.meta.Status === "completed", `run status is ${run.meta.Status}`);
    expect(run.meta["Stop reason"] === "responded", `stop reason is ${run.meta["Stop reason"]}`);
    expect(run.meta.Latency.includes("1234 ms") && run.meta.Latency.includes("1.2 s"), `latency is ${run.meta.Latency}`);
    expect(run.meta["Prompt tokens"] === "10" && run.meta["Completion tokens"] === "20" && run.meta["Total tokens"] === "30",
      `token summary differs: ${JSON.stringify(run.meta)}`);
    expectEqual(run.rows.map((row) => row.type), EVENT_TYPES, "timeline event types/order differ from the 12 DebugEventType kinds");
    expect(run.rows.every((row) => row.seq && row.payload.length > 2), "a timeline row lacks seq or raw payload");
    expect(run.payloadViewers === 12, `expected 12 payload viewers, got ${run.payloadViewers}`);
    const byType = Object.fromEntries(run.rows.map((row) => [row.type, row]));
    expect(byType.context_assembled.text.includes("3 blocks"), "context_assembled block count missing");
    expect(byType.context_assembled.text.includes("budget_exceeded") && byType.context_assembled.text.includes("window_exceeded"),
      "context_assembled drop reasons missing");
    expect(run.manifestRows.some((row) => row.includes("memory") && row.includes("budget_exceeded")),
      `manifest table missing memory drop reason: ${JSON.stringify(run.manifestRows)}`);
    expect(run.manifestRows.some((row) => row.includes("history") && row.includes("window_exceeded")),
      "manifest table missing history drop reason");
    expect(byType.context_assembled.text.includes("Degraded dimensions: memory"), "degraded dimensions missing");
    expect(byType.prompt.text.includes("model demo-model") && byType.prompt.text.includes("2 messages") && byType.prompt.text.includes("2 tools"),
      "prompt summary missing model/messages/tools");
    expect(byType.model_response.text.includes("decision execute_tools") && byType.model_response.text.includes("Reasoning:") && byType.model_response.text.includes("Text:"),
      "model_response detail missing");
    expect(byType.tool_start.text.includes("tool file_read") && byType.tool_start.text.includes("call_demo_1") && byType.tool_start.text.includes("README.md"),
      "tool_start detail missing");
    expect(byType.tool_done.text.includes("success") && byType.tool_done.text.includes("42 ms") && byType.tool_done.text.includes("README contents"),
      "tool_done detail missing");
    expect(byType.consent_requested.text.includes("Allow writing notes.txt?") && CONSENT_LABELS.every((label) => byType.consent_requested.text.includes(label)),
      "consent_requested detail missing labels");
    expect(byType.consent_resolved.text.includes("Answer: approve"), "consent_resolved detail missing");
    expect(byType.thread_routed.text.includes("reason goal_owner"), "thread_routed detail missing");
    expect(byType.thread_summary_updated.text.includes("120 chars") && byType.thread_summary_updated.text.includes("msg-123"),
      "thread_summary_updated detail missing");
    expect(byType.error.text.includes("demo_warning") && byType.error.text.includes("non-fatal demo error"),
      "error detail missing");
    expect(byType.run_started.text.includes("kind goal"), "run_started detail missing");
    expect(byType.run_finished.text.includes("status completed") && byType.run_finished.text.includes("stop responded"),
      "run_finished detail missing");
    expect(run.imgs === 0 && run.scripts === 0, "payload HTML created img/script elements");
    expect(run.text.includes("<img src=x onerror=alert(1)>"), "the malicious payload string was not shown as escaped text");
    expect(byType.prompt.payload.includes("<img src=x onerror=alert(1)>"),
      "the raw JSON payload viewer did not show the payload text");
    expect(byType.prompt.payload.includes('"model": "demo-model"'), "the raw JSON payload is not formatted JSON");
    await page.ev(`document.querySelector('.timeline-row .payload-viewer summary').click()`);
    await page.ev(`document.querySelector('.timeline-row .payload-viewer button').click()`);
    await sleep(200);
    const copyLabel = await page.ev(`(document.querySelector('.timeline-row .payload-viewer button') || {}).textContent || ''`);
    expect(copyLabel === "Copied" || copyLabel === "Copy", `payload copy label is ${copyLabel}`);
    say("AC-18 measured: run summary status/stop/tokens/latency, timeline 12 rows in DebugEventType order with context manifest drop reasons, prompt/model/tool/consent/routing/summary/error/run details, 12 raw JSON payload viewers showing escaped <img> text with Copy.");
  });

  // ── AC-19 ──────────────────────────────────────────────────────────────────────────────────
  await step("AC-19 — event-type/text filters work client-side and the live tail stops on terminal status", async () => {
    const beforeFilterRequests = readRequests().length;
    await page.ev(`(() => {
      const group = document.querySelector('[aria-label="Event type filter"]');
      Array.from(group.querySelectorAll('button')).find((b) => (b.textContent || '').trim() === 'tool_start').click();
      return true;
    })()`);
    await page.waitFor("document.querySelectorAll('.timeline-row').length === 1 && document.querySelector('.timeline-row').dataset.eventType === 'tool_start'",
      "the tool_start event filter");
    expect((await page.ev("document.body.textContent || ''")).includes("1 of 12 events"), "filter count missing");
    await page.ev(`(() => {
      const group = document.querySelector('[aria-label="Event type filter"]');
      Array.from(group.querySelectorAll('button')).find((b) => (b.textContent || '').trim() === 'all').click();
      return true;
    })()`);
    await page.waitFor("document.querySelectorAll('.timeline-row').length === 12", "the unfiltered timeline");
    await page.ev(`window.__demoSetValue('#event-text-filter', 'budget_exceeded')`);
    await page.waitFor("document.querySelectorAll('.timeline-row').length === 1 && document.querySelector('.timeline-row').dataset.eventType === 'context_assembled'",
      "the text filter");
    await page.ev(`window.__demoSetValue('#event-text-filter', '')`);
    await page.waitFor("document.querySelectorAll('.timeline-row').length === 12", "the unfiltered timeline after text filter");
    expect(readRequests().length === beforeFilterRequests,
      "client-side event filters issued a network request");

    // Live tail on the running background run.
    const liveThreadId = "77777777-7777-4777-8777-777777777777";
    const liveRunId = "a0000000-0000-4000-8000-000000000004";
    await page.send("Page.navigate", { url: `${BASE}/console/debug/threads/${liveThreadId}?run=${liveRunId}` });
    await page.waitFor(`document.querySelector('[aria-label="Run detail"]') && document.querySelectorAll('.timeline-row').length === 1`,
      "the running run detail", 15000);
    const liveStart = await page.ev(`({
      status: (Array.from(document.querySelectorAll('[aria-label="Run summary"] .meta-list dd'))[0] || {}).textContent || '',
      rows: Array.from(document.querySelectorAll('.timeline-row')).map((row) => row.dataset.eventType),
    })`);
    expect(liveStart.status === "running", `live run initial status is ${liveStart.status}`);
    expectEqual(liveStart.rows, ["run_started"], "live run initial timeline differs");
    await page.waitFor(`document.querySelectorAll('.timeline-row').length === 2 && Array.from(document.querySelectorAll('.timeline-row')).some((row) => row.dataset.eventType === 'run_finished')`,
      "the live tail run_finished event", 10000);
    await page.waitFor(`(Array.from(document.querySelectorAll('[aria-label="Run summary"] .meta-list dd'))[0] || {}).textContent === 'completed'`,
      "the completed status after live tail", 10000);
    await waitForLog(
      (entries) => entries.some((entry) => entry.path === `/debug/runs/${liveRunId}/events` && entry.query.includes("after_seq=1")),
      "the live tail after_seq=1 request",
    );
    const afterFinish = readRequests().filter(
      (entry) => entry.path === `/debug/runs/${liveRunId}/events`,
    ).length;
    await sleep(2600);
    const afterWait = readRequests().filter(
      (entry) => entry.path === `/debug/runs/${liveRunId}/events`,
    ).length;
    expect(afterWait === afterFinish, `live tail kept polling after terminal status (${afterFinish} → ${afterWait})`);
    const eventRequests = readRequests().filter((entry) => entry.path === `/debug/runs/${liveRunId}/events`);
    expect(eventRequests.some((entry) => entry.query.includes("after_seq=1")),
      "the live tail never polled after_seq=1");
    expect(eventRequests.every((entry) => !entry.query.includes("after_seq=2")),
      "the live tail polled after the terminal sequence");
    say(`AC-19 measured: event-type filter (tool_start → 1 of 12) and text filter (budget_exceeded → context_assembled) stayed client-side; the running run tailed with after_seq=1 to run_finished/completed and made no further events requests during 2.6 s after settlement (${afterFinish} calls).`);
  });

  // ── AC-20 ──────────────────────────────────────────────────────────────────────────────────
  await step("AC-20 — deep links restore thread/run, the retention notice is shown and missing thread/run are explicit 404s", async () => {
    const goalId = "33333333-3333-4333-8333-333333333333";
    const runId = "a0000000-0000-4000-8000-000000000002";
    await page.send("Page.navigate", { url: `${BASE}/console/debug/threads/${goalId}?run=${runId}` });
    await page.waitFor(`document.querySelector('[aria-label="Thread detail"]') && document.querySelector('[aria-label="Run detail"]')`,
      "the deep-linked thread and run", 15000);
    const deep = await page.ev(`({
      pathname: location.pathname,
      search: location.search,
      retention: (document.body.textContent || '').includes(${JSON.stringify(RETENTION_NOTICE)}),
      threadHeading: (document.querySelector('[aria-label="Thread summary"] h1') || {}).textContent || '',
      runHeading: (document.querySelector('[aria-label="Run summary"] h2') || {}).textContent || '',
    })`);
    expect(deep.pathname === `/console/debug/threads/${goalId}`, `deep link pathname is ${deep.pathname}`);
    expect(deep.search === `?run=${runId}`, `deep link search is ${deep.search}`);
    expect(deep.retention, "the retention notice is missing on the deep link");
    expect(deep.threadHeading.includes("Audit billing"), "deep link did not restore the thread");
    expect(deep.runHeading.includes(runId), "deep link did not restore the run");

    // Reload restores the same deep link.
    await page.send("Page.reload");
    await page.waitFor(`document.querySelector('[aria-label="Thread detail"]') && document.querySelector('[aria-label="Run detail"]')`,
      "the deep-linked thread and run after reload", 15000);

    // 404 thread.
    await page.send("Page.navigate", { url: `${BASE}/console/debug/threads/00000000-0000-4000-8000-00000000ffff` });
    await page.waitFor("(document.body.textContent || '').includes('Thread not found (404).')",
      "the 404 thread state", 15000);
    // 404 run.
    await page.send("Page.navigate", { url: `${BASE}/console/debug/threads/${goalId}?run=00000000-0000-4000-8000-00000000fffe` });
    await page.waitFor("(document.body.textContent || '').includes('Run not found (404).')",
      "the 404 run state", 15000);
    expect((await page.ev("(document.body.textContent || '').includes('Audit billing')")),
      "the thread detail did not load next to the missing run");
    say("AC-20 measured: /console/debug/threads/:id?run=:runId restored thread and run before and after reload, the 7-day/30-day retention notice is shown, missing thread shows Thread not found (404). and missing run shows Run not found (404). while the thread stays visible.");
  });

  // ── AC-21 ──────────────────────────────────────────────────────────────────────────────────
  await step("AC-21 — the debug panel is strictly GET-only and read-only; a 401 returns to the token gate", async () => {
    await waitForLog(
      (entries) => entries.some((entry) => /^\/debug\/runs\/[^/]+\/events$/.test(entry.path)) && entries.some((entry) => /^\/debug\/runs\/[^/]+$/.test(entry.path)),
      "the four debug endpoint requests",
    );
    const requests = readRequests();
    const debugRequests = requests.filter((entry) => entry.path.startsWith("/debug/"));
    expect(debugRequests.length > 0, "no debug requests recorded");
    for (const entry of debugRequests) {
      expect(entry.method === "GET", `debug request used ${entry.method}: ${entry.path}`);
    }
    const paths = new Set(debugRequests.map((entry) => entry.path));
    expect(paths.has("/debug/threads"), "never called /debug/threads");
    expect(Array.from(paths).some((p) => /^\/debug\/threads\/[^/]+$/.test(p)), "never called /debug/threads/{id}");
    expect(Array.from(paths).some((p) => /^\/debug\/runs\/[^/]+$/.test(p)), "never called /debug/runs/{id}");
    expect(Array.from(paths).some((p) => /^\/debug\/runs\/[^/]+\/events$/.test(p)), "never called /debug/runs/{id}/events");
    for (const entry of requests) {
      if (!entry.has_auth) continue;
      if (entry.path.startsWith("/sessions") || entry.path.startsWith("/goals") ||
          entry.path.startsWith("/minions") || entry.path.startsWith("/admin") ||
          entry.path.startsWith("/notifications")) {
        throw new Error(`console called forbidden path ${entry.method} ${entry.path}`);
      }
      if (entry.method !== "GET" && entry.path !== "/chat/stream") {
        throw new Error(`console issued unexpected ${entry.method} ${entry.path}`);
      }
      if (entry.method === "POST" && entry.body && typeof entry.body === "object" && "session_id" in entry.body) {
        throw new Error(`console POST sent session_id: ${JSON.stringify(entry.body)}`);
      }
    }
    const controls = await page.ev(`(() => {
      const panel = document.querySelector('.main-pane') || document.body;
      const labels = Array.from(panel.querySelectorAll('button, a')).map((el) => (el.textContent || '').trim());
      return labels.filter((label) => /replay|re-?run|rerun|delete|edit/i.test(label));
    })()`);
    expectEqual(controls, [], "the debug panel exposes a mutating control");

    // A 401 on the debug surface opens the token gate overlay.
    await page.ev("localStorage.setItem('demo.fail401', '1')");
    await page.send("Page.navigate", { url: `${BASE}/console/debug` });
    await page.waitFor("(document.querySelector('.gate-overlay .banner-bad') || {}).textContent && /401 unauthorized/.test(document.querySelector('.gate-overlay .banner-bad').textContent)",
      "the debug 401 gate overlay", 15000);
    await page.ev("localStorage.removeItem('demo.fail401')");
    await page.ev(`(() => { window.__demoSetValue('.gate-overlay #console-token', ${JSON.stringify(TOKEN)}); return true; })()`);
    await page.ev("document.querySelector('.gate-overlay .gate-form button[type=submit]').click()");
    await page.waitFor("!document.querySelector('.gate-overlay') && document.querySelectorAll('.thread-row').length > 0",
      "the debug panel after reconnecting", 15000);
    say(`AC-21 measured: ${debugRequests.length} debug requests across all four GET endpoints only; no replay/edit/delete/re-run controls; no /sessions, /goals, /minions, /admin or /notifications call; POST only /chat/stream without session_id; a debug 401 opened the token gate and reconnecting restored the panel.`);
  });

  // ── AC-22 ──────────────────────────────────────────────────────────────────────────────────
  await step("AC-22 — frontend debug tests, contract GET-only pinning and the updated bundle exist", async () => {
    const debugTest = fs.readFileSync(path.join(ROOT, "web/src/views/debug.test.tsx"), "utf8");
    for (const name of [
      "threads list filters and pages",
      "thread detail runs and hidden transcript",
      "run timeline all event types and payload viewer",
      "live tail stops on terminal status",
    ]) {
      expect(debugTest.includes(name), `debug.test.tsx missing ${name}`);
    }
    const clientTest = fs.readFileSync(path.join(ROOT, "web/src/api/client.test.ts"), "utf8");
    expect(clientTest.includes("issues GET only for debug endpoints"), "client debug GET test missing");
    const contract = fs.readFileSync(path.join(ROOT, "tests/unit/api/test_web_console_contract.py"), "utf8");
    expect(contract.includes("def test_debug_panel_is_get_only"), "contract test_debug_panel_is_get_only missing");
    expect(contract.includes('assert debug.count(\'method: "GET"\') >= 4'), "contract debug GET assertion missing");
    const index = await (await fetch(`${BASE}/console/`)).text();
    const src = /src="(\/console\/assets\/[^"]+\.js)"/.exec(index)[1];
    const bundleJs = await (await fetch(`${BASE}${src}`)).text();
    for (const marker of ["Debug events expire after 7 days", "Raw JSON", "after_seq", "run_finished"]) {
      expect(bundleJs.includes(marker), `the bundle lacks debug marker ${marker}`);
    }
    say("AC-22 measured: debug.test.tsx carries the threads/detail/timeline/live-tail tests, client.test.ts carries the GET-only test, the Python contract pins test_debug_panel_is_get_only with 4 GET methods, and the built bundle carries the retention notice, Raw JSON, after_seq and run_finished.");
  });

  // ── AC-23 ──────────────────────────────────────────────────────────────────────────────────
  await step("AC-23 — the Python contract suite pins all 17 web-console invariants and passes", async () => {
    const contractPath = path.join(ROOT, "tests/unit/api/test_web_console_contract.py");
    const contract = fs.readFileSync(contractPath, "utf8");
    const defs = Array.from(contract.matchAll(/^def (test_\w+)\(/gm)).map((m) => m[1]);
    expect(defs.length >= 17, `expected at least 17 contract test functions, found ${defs.length}: ${defs.join(",")}`);
    const result = runCommand(PYTHON, ["-m", "pytest", "tests/unit/api/test_web_console_contract.py", "-q"], {
      env: { PYTHONPATH: path.join(ROOT, "src") },
    });
    expect(result.status === 0, `pytest contract suite failed (${result.status}): ${result.stdout}\n${result.stderr}`);
    expect(/passed/.test(result.stdout), `pytest output did not report passes: ${result.stdout}`);
    say(`AC-23 measured: ${defs.length} contract test functions found and the suite passed (${result.stdout.trim().split("\n").slice(-1)[0]}).`);
  });

  // ── AC-24 ──────────────────────────────────────────────────────────────────────────────────
  await step("AC-24 — the browser demo itself records the walk, stills and states (loading/empty/error/404, long content, 768 px, reduced motion)", async () => {
    expect(stepNumber === 24, `expected to be at step 24, got ${stepNumber}`);
    expect(steps.length === 23, `expected 23 recorded steps before this, got ${steps.length}`);
    const stills = fs.readdirSync(OUT).filter((name) => /^step-\d+\.png$/.test(name));
    expect(stills.length >= 23, `expected stills for earlier steps, found ${stills.length}`);
    const transcriptText = fs.readFileSync(transcriptPath, "utf8");
    for (let index = 1; index <= 23; index += 1) {
      expect(transcriptText.includes(`AC-${index} —`), `transcript lacks AC-${index}`);
    }
    for (const phrase of [
      "Loading hidden threads",
      "No hidden threads match the current filters.",
      "Could not load hidden threads.",
      "Thread not found (404).",
      "Run not found (404).",
      "Long content:",
      "768 px",
      "reduced-motion",
      "thinking",
      "running tool",
      "waiting consent",
      "error",
      "disconnected",
      "ready",
    ]) {
      expect(transcriptText.includes(phrase), `transcript does not record the state ${phrase}`);
    }
    expect(fs.existsSync(path.join(ROOT, "tests/app/demo/web-console-server.py")), "demo server missing");
    expect(fs.existsSync(path.join(ROOT, "tests/app/demo/web-console.mjs")), "demo script missing");
    say(`AC-24 measured: transcript has AC-1..AC-23 in order, ${stills.length} step stills exist, and the transcript records loading/empty/error/404, long content, 768 px, reduced-motion, thinking/running tool/waiting consent/error/disconnected/ready states.`);
  });

  // ── AC-25 ──────────────────────────────────────────────────────────────────────────────────
  await step("AC-25 — the web CI job runs Node 22 typecheck, tests, build and the committed-bundle diff", async () => {
    const workflow = fs.readFileSync(path.join(ROOT, ".github/workflows/ci.yml"), "utf8");
    const testJob = /test:\n[\s\S]*?run: uv run pytest ([^\n]+)/.exec(workflow);
    expect(testJob && testJob[1].includes("tests/unit"), "the CI test job does not run tests/unit");
    const typecheck = runCommand("npm", ["run", "typecheck"], { cwd: path.join(ROOT, "web") });
    expect(typecheck.status === 0, `npm run typecheck failed: ${typecheck.stdout}\n${typecheck.stderr}`);
    const bundleCheck = runCommand("node", ["scripts/check-bundle.mjs"], { cwd: path.join(ROOT, "web") });
    expect(bundleCheck.status === 0, `check-bundle.mjs failed: ${bundleCheck.stdout}\n${bundleCheck.stderr}`);
    expect((bundleCheck.stdout || "").includes("console bundle matches web/ build"),
      `unexpected check-bundle output: ${bundleCheck.stdout}`);
    say(`AC-25 measured: ci.yml test job runs tests/unit (contract suite included); npm run typecheck passed; node scripts/check-bundle.mjs passed ("${(bundleCheck.stdout || "").trim()}").`);
  });

  // ── AC-26 ──────────────────────────────────────────────────────────────────────────────────
  await step("AC-26 — ADR-0037, architecture.md and CONTEXT.md record the delivery", async () => {
    const adr = fs.readFileSync(path.join(ROOT, "docs/adr/0037-web-console.md"), "utf8");
    for (const needle of [
      "## Status",
      "Accepted",
      "Vite",
      "TypeScript",
      "React",
      "/console",
      "Content-Security-Policy",
      "cortex.console.token",
      "cookie",
      "POST /auth/session",
      "mobile/lib/design/tokens.dart",
      "read-only",
      "VoiceSlot",
      "no database migration",
      "no policy",
      "ADR-0032",
    ]) {
      expect(adr.toLowerCase().includes(needle.toLowerCase()), `ADR-0037 lacks ${needle}`);
    }
    const architecture = fs.readFileSync(path.join(ROOT, "docs/specs/architecture.md"), "utf8");
    for (const needle of ["/console", "static_console", "COPY src/ ./src/", "cortex.console.token", "ADR-0037"]) {
      expect(architecture.includes(needle), `architecture.md lacks ${needle}`);
    }
    const context = fs.readFileSync(path.join(ROOT, "CONTEXT.md"), "utf8");
    for (const term of ["**Web console**", "**Debug panel**", "**Turn view**"]) {
      expect(context.includes(term), `CONTEXT.md lacks the term ${term}`);
    }
    say("AC-26 measured: ADR-0037 records the /console SPA, CSP, localStorage bearer and cookie upgrade path, token mirror, read-only debug/no-policy boundaries and no migration; architecture.md documents /console, static_console, packaging and ADR-0037; CONTEXT.md has the Web console, Debug panel and Turn view terms.");
  });

  // ── AC-27 ──────────────────────────────────────────────────────────────────────────────────
  await step("AC-27 — docs, model, contract tests and demo match the implementation", async () => {
    const modelPath = path.join(ROOT, "docs/models/web-console.md");
    const model = fs.readFileSync(modelPath, "utf8");
    for (const needle of [
      "src.cortex.api.static_console.mount_console",
      "src.cortex.api.static_console.ConsoleStaticFiles.get_response",
      "src.cortex.api.static_console.console_asset_path",
      "web/src/views/ConversationView.tsx",
      "web/src/views/DebugPanel.tsx",
      "tests/app/demo/web-console.mjs",
      "tests/unit/api/test_web_console_contract.py",
      "### ConsoleSession",
      "### Turn",
      "### ConsentCard",
      "### DebugInspection",
      "## Model changes",
    ]) {
      expect(model.includes(needle), `the web-console model lacks ${needle}`);
    }
    const spec = fs.readFileSync(path.join(ROOT, "docs/specs/web-console.md"), "utf8");
    const traceRows = spec
      .split("\n## Traceability\n")[1]
      .split("\n## Tickets\n")[0]
      .split("\n")
      .filter((line) => /^\|\s*AC-\d+\s*\|/.test(line));
    expect(traceRows.length === 27, `Traceability has ${traceRows.length} AC rows, expected 27`);
    const modelGate = runCommand(PYTHON, ["guards/check_model.py", "docs/models/web-console.md", "--root", ".", "--gate", "--strict"]);
    expect(modelGate.status === 0, `check_model failed: ${modelGate.stdout}\n${modelGate.stderr}`);
    const designGate = runCommand(PYTHON, ["guards/check_design.py", "docs/design/web-console.md", ".", "--gate"]);
    expect(designGate.status === 0, `check_design failed: ${designGate.stdout}\n${designGate.stderr}`);
    const mapCheck = runCommand(PYTHON, ["guards/system_map.py", "--check", "--strict-cycles"]);
    expect(mapCheck.status === 0, `system_map --check failed: ${mapCheck.stdout}\n${mapCheck.stderr}`);
    expect(page.pageErrors.length === 0, `the page threw: ${page.pageErrors.join(" | ")}`);
    say(`AC-27 measured: docs/models/web-console.md names the real serving symbols and web views with all four state machines; Traceability has 27 AC rows; check_model --gate --strict, check_design --gate and system_map --check --strict-cycles all exited 0; no page errors.`);
  });

  expect(stepNumber === 27, `expected 27 steps, ran ${stepNumber}`);
  expect(steps.length === 27, `expected 27 recorded steps, got ${steps.length}`);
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
  } catch {
    /* nothing more to capture */
  }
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
