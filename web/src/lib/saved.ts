export type SavedEntry = {
  technology_id: string;
  saved_at: string;
  schema_version: 1 | 2;
  display_name?: string;
};

export function readSaved(raw: string | null): SavedEntry[] {
  if (raw === null) return [];
  const entries: unknown = JSON.parse(raw);
  if (!Array.isArray(entries)) throw new Error("Invalid saved list");
  return entries.map((entry) => {
    if (!entry || typeof entry.technology_id !== "string" || !entry.technology_id.trim() ||
      typeof entry.saved_at !== "string" || !Number.isFinite(Date.parse(entry.saved_at)) ||
      (entry.schema_version !== 1 && entry.schema_version !== 2) ||
      (entry.display_name !== undefined && typeof entry.display_name !== "string")) throw new Error("Invalid saved item");
    return {
      technology_id: entry.technology_id, saved_at: entry.saved_at, schema_version: entry.schema_version,
      ...(entry.display_name ? { display_name: entry.display_name } : {}),
    };
  });
}

export function migrateSaved(entries: SavedEntry[], aliases: Map<string, string>, names: Map<string, string>) {
  const unique = new Map<string, SavedEntry>();
  for (const entry of [...entries].sort((a, b) => Date.parse(b.saved_at) - Date.parse(a.saved_at))) {
    const id = aliases.get(entry.technology_id) ?? entry.technology_id;
    const previous = unique.get(id);
    const name = previous ? previous.display_name || names.get(id) || entry.display_name : entry.display_name || names.get(id);
    unique.set(id, {
      technology_id: id, saved_at: previous?.saved_at ?? entry.saved_at,
      schema_version: name ? 2 : entry.schema_version,
      ...(name ? { display_name: name } : {}),
    });
  }
  return [...unique.values()];
}

export function toggleSaved(entries: SavedEntry[], id: string, name: string, now: string): SavedEntry[] {
  return entries.some((entry) => entry.technology_id === id)
    ? entries.filter((entry) => entry.technology_id !== id)
    : [{ technology_id: id, saved_at: now, schema_version: 2, display_name: name }, ...entries];
}
