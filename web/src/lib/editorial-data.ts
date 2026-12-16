import { isoDay, techHash } from "./archive.ts";
import { readPublished } from "./data.ts";
import type { EditionWeeklyV1, EditorialArchiveItemV1, EditorialArchiveV1, EditorialFeedV1, EditorialManifestV1, EditorialTechV1, Manifest } from "./types.gen.ts";

const base = import.meta.env?.BASE_URL ?? "/";
const options = { cache: "no-store", headers: { Accept: "application/json" } } as const;

export type EditorialIndex = { manifest: EditorialManifestV1; archive: EditorialArchiveV1 };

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
    if (manifest.source_history_sha256 != null) {
      const inputs = Object.keys(snapshot.files).filter((path) => path.startsWith("briefings/")).sort()
        .map((path) => `${path}:${snapshot.files[path]}\n`).join("");
      const bytes = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(inputs)));
      const history = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
      if (manifest.source_history_sha256 !== history) return { status: "invalid" };
    }
    return { status: "ok", manifest };
  } catch (error) {
    if (signal.aborted) throw error;
    return { status: "invalid" };
  }
}

export async function loadEditorialFeed(
  manifest: EditorialManifestV1,
  signal: AbortSignal,
  day: string = manifest.published_date,
) {
  if (!isoDay.test(day)) throw new Error("Invalid Editorial date");
  const path = `editorial/feeds/${day}.json`;
  if (!manifest.files[path]) return null;
  const feed = await readPublished<EditorialFeedV1>(manifest.files, path, signal);
  const current = day === manifest.published_date;
  if (
    feed.schema_version !== "editorial-1.0" ||
    feed.date !== day ||
    (current && (
      feed.source_run_id !== manifest.source_run_id ||
      feed.source_sha256 !== manifest.source_sha256 ||
      feed.editorial_run_id !== manifest.editorial_run_id
    ))
  ) {
    throw new Error("Invalid Editorial feed");
  }
  return feed;
}

/** Published weekly editions, newest first. */
export function weeklyEditions(manifest?: EditorialManifestV1 | null) {
  return Object.keys(manifest?.files ?? {}).flatMap((path) => {
    const match = /^editorial\/weekly\/(\d{4}-W\d{2})\.json$/.exec(path);
    return match ? [match[1]] : [];
  }).sort().reverse();
}

export async function loadEditorialWeekly(manifest: EditorialManifestV1, week: string, signal: AbortSignal) {
  const edition = await readPublished<EditionWeeklyV1>(manifest.files, `editorial/weekly/${week}.json`, signal);
  if (edition.schema_version !== "edition-weekly-1.0" || edition.week !== week) throw new Error("Invalid weekly edition");
  return edition;
}

/** The technology page for a weekly card: by its card first, then by its repository. */
export function technologyFor(archive: EditorialArchiveV1, cardId: string, url?: string | null): EditorialArchiveItemV1 | undefined {
  const repo = /^https:\/\/github\.com\/([^/?#]+\/[^/?#]+)/i.exec(url ?? "")?.[1].toLowerCase();
  return archive.items.find((item) => item.representative_card_id === cardId)
    ?? (repo ? archive.items.find((item) => item.technology_id.toLowerCase() === `gh:${repo}`) : undefined);
}

export async function loadEditorialArchive(manifest: EditorialManifestV1, signal: AbortSignal) {
  const archive = await readPublished<EditorialArchiveV1>(manifest.files, "editorial/archive.json", signal);
  if (archive.schema_version !== "editorial-archive-1.0") throw new Error("Invalid Editorial archive");
  if (manifest.source_history_sha256 == null) {
    return { ...archive, items: archive.items.map((item) => ({ ...item, summary: null })) };
  }
  return archive;
}

export async function loadEditorialTech(manifest: EditorialManifestV1, key: string, signal: AbortSignal) {
  if (!/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(key) || /\s/.test(key)) throw new Error("Invalid Editorial key");
  const detail = await readPublished<EditorialTechV1>(manifest.files, `editorial/tech/${key}.json`, signal);
  if (detail.schema_version !== "editorial-tech-1.0") throw new Error("Invalid Editorial detail");
  return manifest.source_history_sha256 == null ? { ...detail, summary: null } : detail;
}

export async function resolveTechnology(archive: EditorialArchiveV1, key: string) {
  const direct = archive.items.find((item) => item.detail_key === key || item.technology_id === key);
  if (direct) return direct;
  const aliases = Object.entries(archive.aliases ?? {});
  const oldId = aliases.find(([id]) => id === key);
  if (oldId) return archive.items.find((item) => item.technology_id === oldId[1]);
  const match = /^([a-z0-9-]+)-([a-f0-9]{16})$/.exec(key);
  if (!match) return undefined;

  // Old public URLs use the same slug and SHA-256 suffix as the publisher.
  for (const [id, target] of aliases) {
    const slug = id.toLowerCase().replace(/[^a-z0-9]+/g, "-")
      .replace(/^-|-$/g, "").slice(0, 64).replace(/-$/, "");
    if (slug !== match[1]) continue;
    const bytes = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(id)));
    const suffix = Array.from(bytes.subarray(0, 8), (byte) => byte.toString(16).padStart(2, "0")).join("");
    if (suffix === match[2]) return archive.items.find((item) => item.technology_id === target);
  }
}

export function replaceTechnologyRoute(history: Pick<History, "replaceState">, requested: string, canonical: string) {
  if (requested !== canonical) history.replaceState(null, "", techHash(canonical));
}
