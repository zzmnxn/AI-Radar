import { createHash } from "node:crypto";
import { existsSync, readFileSync, realpathSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";

const base = process.env.VITE_BASE || "/";
const location = process.env.RADAR_DATA || fileURLToPath(new URL("../data", import.meta.url));

const feedPath = (day) => `editorial/feeds/${day}.json`;
// Keep in sync with PUBLIC_PATH in radar/editorial/models.py.
const editorialPaths = new RegExp("^editorial/(archive\\.json|exposure\\.json|feeds/\\d{4}-\\d{2}-\\d{2}\\.json"
  + "|tech/[a-z0-9]+(?:-[a-z0-9]+)*\\.json|weekly/\\d{4}-W\\d{2}\\.json|monthly/\\d{4}-\\d{2}\\.json)$");
const digest = (contents) => createHash("sha256").update(contents).digest("hex");

function addEditorial(files, research) {
  const manifestPath = resolve(location, "editorial/manifest.json");
  let status = "not_published";
  if (process.env.RADAR_EDITORIAL_INVALID === "1") {
    status = "invalid";
  } else if (existsSync(manifestPath)) {
    try {
      const root = realpathSync(location);
      function read(path) {
        const target = resolve(root, path);
        if (realpathSync(target) !== target) throw new Error("Unexpected Editorial link");
        return readFileSync(target);
      }

      const manifest = read("editorial/manifest.json");
      const editorial = JSON.parse(manifest);
      const day = editorial.published_date;
      const feed = feedPath(day);
      if (!research || editorial.schema_version !== "editorial-manifest-1.0" ||
          day !== research.date || editorial.source_run_id !== research.run_id ||
          editorial.source_sha256 !== research.files[`briefings/${day}.json`] ||
          !editorial.files?.[feed] || !editorial.files["editorial/archive.json"]) {
        throw new Error("Editorial source mismatch");
      }

      if (editorial.source_history_sha256 != null) {
        const inputs = Object.keys(research.files).filter((path) => path.startsWith("briefings/")).sort()
          .map((path) => `${path}:${research.files[path]}\n`).join("");
        if (editorial.source_history_sha256 !== digest(inputs)) throw new Error("Editorial history mismatch");
      }

      const staged = new Map();
      for (const [path, expected] of Object.entries(editorial.files)) {
        if (!editorialPaths.test(path) || path.endsWith("\n")) {
          throw new Error("Unexpected Editorial path");
        }
        const bytes = read(path);
        if (digest(bytes) !== expected) throw new Error("Editorial checksum mismatch");
        const payload = JSON.parse(bytes);
        if (path.startsWith("editorial/feeds/")) {
          const source = `briefings/${payload.date}.json`;
          if (payload.schema_version !== "editorial-1.0" || path !== feedPath(payload.date) ||
              payload.source_sha256 !== research.files[source] ||
              payload.source_run_id !== JSON.parse(files.get(`data/${source}`)).run_id ||
              !Array.isArray(payload.stories) ||
              (path === feed && payload.editorial_run_id !== editorial.editorial_run_id)) {
            throw new Error("Invalid Editorial feed");
          }
        } else if (path === "editorial/archive.json") {
          if (payload.schema_version !== "editorial-archive-1.0" || !Array.isArray(payload.items)) {
            throw new Error("Invalid Editorial archive");
          }
        } else if (path === "editorial/exposure.json") {
          if (payload.schema_version !== "exposure-1.0" || typeof payload.items !== "object") {
            throw new Error("Invalid Editorial exposure");
          }
        } else if (path.startsWith("editorial/weekly/")) {
          if (payload.schema_version !== "edition-weekly-1.0" || path !== `editorial/weekly/${payload.week}.json`) {
            throw new Error("Invalid weekly edition");
          }
        } else if (path.startsWith("editorial/monthly/")) {
          if (typeof payload.schema_version !== "string") throw new Error("Invalid monthly edition");
        } else if (payload.schema_version !== "editorial-tech-1.0" || !Array.isArray(payload.articles)) {
          throw new Error("Invalid Editorial detail");
        }
        staged.set(`data/${path}`, bytes);
      }
      staged.set("data/editorial/manifest.json", manifest);
      for (const [name, bytes] of staged) files.set(name, bytes);
      status = "ok";
    } catch {
      status = "invalid";
    }
  }
  files.set("data/editorial-status.json", JSON.stringify({ status }));
}

function snapshotFiles() {
  const files = new Map();
  const manifestPath = resolve(location, "manifest.json");
  if (!existsSync(manifestPath)) return files;
  const manifest = readFileSync(manifestPath);
  files.set("data/manifest.json", manifest);
  const { published } = JSON.parse(manifest);
  for (const [name, expected] of Object.entries(published?.files ?? {})) {
    if (!/^(briefings\/\d{4}-\d{2}-\d{2}|index\/\d{4})\.json$/.test(name)) {
      throw new Error(`Unexpected published path: ${name}`);
    }
    const contents = readFileSync(resolve(location, name));
    if (digest(contents) !== expected) {
      throw new Error(`Snapshot checksum mismatch: ${name}`);
    }
    files.set(`data/${name}`, contents);
  }
  addEditorial(files, published);
  return files;
}

export default defineConfig({
  base,
  plugins: [{
    name: "radar-snapshot",
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        const name = req.url?.split("?", 1)[0].slice(base.length);
        if (!req.url?.startsWith(`${base}data/`)) return next();
        try {
          const bytes = snapshotFiles().get(name);
          res.statusCode = bytes ? 200 : 404;
          res.setHeader("Content-Type", "application/json");
          res.end(bytes);
        } catch (error) {
          next(error);
        }
      });
    },
    generateBundle() {
      for (const [fileName, source] of snapshotFiles()) {
        this.emitFile({ type: "asset", fileName, source });
      }
      this.emitFile({
        type: "asset",
        fileName: "build-info.json",
        source: JSON.stringify({
          commit: process.env.RADAR_COMMIT ?? process.env.GITHUB_SHA ?? "local",
          built_at: new Date().toISOString(),
        }),
      });
    },
  }],
});
