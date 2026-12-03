import { isoDay } from "./archive.ts";
import { readPublished } from "./data.ts";
import type { EditorialArchiveV1, EditorialFeedV1, EditorialManifestV1, EditorialTechV1, Manifest } from "./types.gen.ts";

const base = import.meta.env?.BASE_URL ?? "/";
const options = { cache: "no-store", headers: { Accept: "application/json" } } as const;

export type EditorialSnapshot =
  | { status: "ok"; manifest: EditorialManifestV1 }
  | { status: "invalid" | "not_published" };

export async function loadEditorial(research: Manifest, signal: AbortSignal): Promise<EditorialSnapshot> {
  try {
    const response = await fetch(`${base}data/editorial/manifest.json`, { ...options, signal });
    if (response.status === 404) {
      const marker = await fetch(`${base}data/editorial-status.json`, { ...options, signal });
      return { status: marker.ok && (await marker.json()).status === "invalid" ? "invalid" : "not_published" };
    }
    if (!response.ok) return { status: "invalid" };
    const manifest: EditorialManifestV1 = await response.json();
    const snapshot = research.published;
    const day = manifest.published_date;
    if (!snapshot || !isoDay.test(day) || manifest.schema_version !== "editorial-manifest-1.0" ||
        snapshot.date !== day || snapshot.run_id !== manifest.source_run_id ||
        snapshot.files[`briefings/${day}.json`] !== manifest.source_sha256 ||
        !manifest.files[`editorial/feeds/${day}.json`] || !manifest.files["editorial/archive.json"]) {
      return { status: "invalid" };
    }
    return { status: "ok", manifest };
  } catch (error) {
    if (signal.aborted) throw error;
    return { status: "invalid" };
  }
}

export async function loadEditorialFeed(manifest: EditorialManifestV1, signal: AbortSignal) {
  const day = manifest.published_date;
  if (!isoDay.test(day)) throw new Error("Invalid Editorial date");
  const feed = await readPublished<EditorialFeedV1>(manifest.files, `editorial/feeds/${day}.json`, signal);
  if (feed.schema_version !== "editorial-1.0" || feed.date !== day ||
      feed.source_run_id !== manifest.source_run_id || feed.source_sha256 !== manifest.source_sha256 ||
      feed.editorial_run_id !== manifest.editorial_run_id) throw new Error("Invalid Editorial feed");
  return feed;
}

export async function loadEditorialArchive(manifest: EditorialManifestV1, signal: AbortSignal) {
  const archive = await readPublished<EditorialArchiveV1>(manifest.files, "editorial/archive.json", signal);
  if (archive.schema_version !== "editorial-archive-1.0") throw new Error("Invalid Editorial archive");
  return archive;
}

export async function loadEditorialTech(manifest: EditorialManifestV1, key: string, signal: AbortSignal) {
  if (!/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(key) || /\s/.test(key)) throw new Error("Invalid Editorial key");
  const detail = await readPublished<EditorialTechV1>(manifest.files, `editorial/tech/${key}.json`, signal);
  if (detail.schema_version !== "editorial-tech-1.0") throw new Error("Invalid Editorial detail");
  return detail;
}
