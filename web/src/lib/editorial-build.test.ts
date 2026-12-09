import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { execFileSync } from "node:child_process";

const web = fileURLToPath(new URL("../../", import.meta.url));
const fixture = fileURLToPath(new URL("../../../tests/fixtures/editorial/", import.meta.url));

test("Vite includes verified Editorial data and excludes a damaged sidecar as a set", () => {
  const dir = mkdtempSync(join(tmpdir(), "radar-editorial-"));
  try {
    cpSync(fixture, dir, { recursive: true });
    const research = JSON.parse(readFileSync(join(dir, "research-manifest.json"), "utf8"));
    research.published.files = Object.fromEntries(Object.entries(research.published.files)
      .filter(([path]) => existsSync(join(dir, path))));
    writeFileSync(join(dir, "manifest.json"), JSON.stringify(research));
    const editorial = JSON.parse(readFileSync(join(dir, "editorial/manifest.json"), "utf8"));
    const out = join(dir, "build");
    function build() {
      execFileSync(process.execPath, [join(web, "node_modules/vite/bin/vite.js"), "build", "--outDir", out, "--emptyOutDir"],
        { cwd: web, env: { ...process.env, RADAR_DATA: dir, VITE_BASE: "/" }, stdio: "pipe" });
    }
    function status() {
      return JSON.parse(readFileSync(join(out, "data/editorial-status.json"), "utf8")).status;
    }
    const lane = {
      "editorial/exposure.json": { schema_version: "exposure-1.0", items: {} },
      "editorial/weekly/2026-W48.json": { schema_version: "edition-weekly-1.0", week: "2026-W48" },
    };
    for (const [path, payload] of Object.entries(lane)) {
      const bytes = JSON.stringify(payload);
      mkdirSync(join(dir, path, ".."), { recursive: true });
      writeFileSync(join(dir, path), bytes);
      editorial.files[path] = createHash("sha256").update(bytes).digest("hex");
    }
    writeFileSync(join(dir, "editorial/manifest.json"), JSON.stringify(editorial));
    build();
    assert.equal(status(), "ok");
    for (const path of Object.keys(editorial.files)) assert.ok(existsSync(join(out, "data", path)));

    const inputs = Object.keys(research.published.files).filter((path) => path.startsWith("briefings/")).sort()
      .map((path) => `${path}:${research.published.files[path]}\n`).join("");
    editorial.source_history_sha256 = createHash("sha256").update(inputs).digest("hex");
    writeFileSync(join(dir, "editorial/manifest.json"), JSON.stringify(editorial));
    build();
    assert.equal(status(), "ok");

    const historyPath = "briefings/2026-11-29.json";
    const previousHash = research.published.files[historyPath];
    const previousBriefing = readFileSync(join(dir, historyPath));
    const changedBriefing = Buffer.concat([previousBriefing, Buffer.from("\n")]);
    writeFileSync(join(dir, historyPath), changedBriefing);
    research.published.files[historyPath] = createHash("sha256").update(changedBriefing).digest("hex");
    writeFileSync(join(dir, "manifest.json"), JSON.stringify(research));
    build();
    assert.equal(status(), "invalid");
    writeFileSync(join(dir, historyPath), previousBriefing);
    research.published.files[historyPath] = previousHash;
    writeFileSync(join(dir, "manifest.json"), JSON.stringify(research));

    writeFileSync(join(dir, "editorial/tech/gh-arvindell-sessiongraph.json"), "{}");
    build();
    assert.equal(status(), "invalid");
    assert.ok(!existsSync(join(out, "data/editorial")));
    assert.ok(existsSync(join(out, "data/manifest.json")));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
