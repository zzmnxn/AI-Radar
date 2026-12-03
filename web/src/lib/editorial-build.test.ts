import assert from "node:assert/strict";
import { cpSync, existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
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
    build();
    assert.equal(status(), "ok");
    for (const path of Object.keys(editorial.files)) assert.ok(existsSync(join(out, "data", path)));

    writeFileSync(join(dir, "editorial/tech/gh-arvindell-sessiongraph.json"), "{}");
    build();
    assert.equal(status(), "invalid");
    assert.ok(!existsSync(join(out, "data/editorial")));
    assert.ok(existsSync(join(out, "data/manifest.json")));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
