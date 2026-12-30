#!/usr/bin/env node
// Rebuild web/ into a temporary directory and compare every file byte-for-byte
// with the committed bundle under src/cortex/api/static/console/. Exits 1 on
// any missing, stray or changed file so CI catches a stale checked-in build.
import { mkdtemp, readFile, readdir, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { build } from "vite";

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const webRoot = path.resolve(scriptDir, "..");
const repoRoot = path.resolve(webRoot, "..");
const committedDir = path.join(repoRoot, "src", "cortex", "api", "static", "console");
const tempDir = await mkdtemp(path.join(tmpdir(), "cortex-console-build-"));

async function listFiles(dir) {
  const files = [];
  async function walk(current) {
    const entries = await readdir(current, { withFileTypes: true });
    for (const entry of entries) {
      const full = path.join(current, entry.name);
      if (entry.isDirectory()) {
        await walk(full);
      } else if (entry.isFile()) {
        files.push(path.relative(dir, full).split(path.sep).join("/"));
      }
    }
  }
  await walk(dir);
  return files.sort();
}

async function readBytes(file) {
  return readFile(file);
}

try {
  await build({
    root: webRoot,
    configFile: path.join(webRoot, "vite.config.ts"),
    logLevel: "warn",
    build: {
      outDir: tempDir,
      emptyOutDir: true,
    },
  });

  let committed;
  try {
    committed = await listFiles(committedDir);
  } catch {
    console.error(`check-bundle: missing committed bundle at ${committedDir}`);
    process.exitCode = 1;
    committed = null;
  }

  if (committed !== null) {
    const fresh = await listFiles(tempDir);
    const missing = committed.filter((file) => !fresh.includes(file));
    const extra = fresh.filter((file) => !committed.includes(file));
    const changed = [];
    for (const file of fresh) {
      if (!committed.includes(file)) continue;
      const [a, b] = await Promise.all([
        readBytes(path.join(tempDir, file)),
        readBytes(path.join(committedDir, file)),
      ]);
      if (!a.equals(b)) changed.push(file);
    }

    if (missing.length > 0 || extra.length > 0 || changed.length > 0) {
      console.error("check-bundle: console bundle is out of date with web/ source");
      for (const file of missing) console.error(`  missing in build: ${file}`);
      for (const file of extra) console.error(`  stray in build: ${file}`);
      for (const file of changed) console.error(`  bytes differ: ${file}`);
      console.error("Run `npm run build` in web/ and commit the result.");
      process.exitCode = 1;
    } else {
      console.log(`check-bundle: console bundle matches web/ build (${fresh.length} files)`);
    }
  }
} finally {
  await rm(tempDir, { recursive: true, force: true });
}
