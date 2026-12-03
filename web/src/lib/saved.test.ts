import assert from "node:assert/strict";
import { test } from "node:test";
import { migrateSaved, readSaved, toggleSaved } from "./saved.ts";

test("older entries retain their date and gain a name when their ID merges", () => {
  const saved = readSaved(JSON.stringify([
    { technology_id: "unresolved:tool", saved_at: "2026-12-02T00:00:00Z", schema_version: 1 },
    { technology_id: "gh:org/tool", saved_at: "2026-12-01T00:00:00Z", schema_version: 2, display_name: "Old" },
  ]));
  assert.deepEqual(migrateSaved(saved, new Map([["unresolved:tool", "gh:org/tool"]]), new Map([["gh:org/tool", "Tool"]])), [
    { technology_id: "gh:org/tool", saved_at: "2026-12-02T00:00:00Z", schema_version: 2, display_name: "Tool" },
  ]);
});

test("removed items keep their stored name and can be removed by ID", () => {
  const entry = { technology_id: "gh:old/tool", saved_at: "2026-12-03T00:00:00Z", schema_version: 2, display_name: "Old tool" };
  const saved = migrateSaved(readSaved(JSON.stringify([entry])), new Map(), new Map());
  assert.deepEqual(saved, [entry]);
  assert.deepEqual(toggleSaved(saved, entry.technology_id, entry.display_name, entry.saved_at), []);
});

test("invalid input triggers a storage fallback instead of silently overwriting it", () => {
  for (const value of ["{", "{}", "[null]", '[{"technology_id":"x","saved_at":"y","schema_version":52}]']) {
    assert.throws(() => readSaved(value));
  }
  assert.deepEqual(readSaved(null), []);
});
