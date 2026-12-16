import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import test from "node:test";
import { compareExploreItems, loadExploreScores } from "./explore-sort.ts";
import type { EditorialArchiveItemV1, Manifest } from "./types.gen.ts";

function item(id: string, briefing_date: string, headline = id): EditorialArchiveItemV1 {
  return {
    item_id: id, representative_card_id: `card-${id}`, headline, briefing_date,
    type: "technology_coverage", category: "기타", technology_id: id, detail_key: id, coverage_count: 1,
  };
}

test("Explore sorts scored items descending, resolves ties by latest date, and puts missing scores last", () => {
  const items = [
    item("missing-new", "2026-12-17"),
    item("tie-old", "2026-12-13"),
    item("zero", "2026-12-16"),
    item("tie-new-b", "2026-12-15", "나"),
    item("missing-old", "2026-12-14"),
    item("highest", "2026-12-12"),
    item("tie-new-a", "2026-12-15", "가"),
  ];
  const scores = new Map([
    ["highest", 90], ["tie-old", 70], ["tie-new-a", 70], ["tie-new-b", 70], ["zero", 0],
  ]);
  assert.deepEqual([...items].sort(compareExploreItems("score", scores)).map((entry) => entry.item_id),
    ["highest", "tie-new-a", "tie-new-b", "tie-old", "zero", "missing-new", "missing-old"]);
  assert.deepEqual([...items].sort(compareExploreItems("latest")).map((entry) => entry.item_id),
    ["missing-new", "zero", "tie-new-a", "tie-new-b", "missing-old", "tie-old", "highest"]);
  assert.deepEqual([...items].sort(compareExploreItems("oldest")).map((entry) => entry.item_id),
    ["highest", "tie-old", "missing-old", "tie-new-a", "tie-new-b", "zero", "missing-new"]);
});

test("Explore reads each listed briefing once and uses the representative card's score", async (t) => {
  const day = "2026-12-17";
  const path = `briefings/${day}.json`;
  const body = JSON.stringify({
    schema_version: 2, date: day, run_id: "run", cards: [
      { card_id: "card-first", score: 0 }, { card_id: "card-second", score: 80 },
      { card_id: "card-unrelated", score: 100 },
    ],
  });
  const manifest = { published: {
    date: day, run_id: "run", files: { [path]: createHash("sha256").update(body).digest("hex") },
  } } as Manifest;
  const calls: string[] = [];
  t.mock.method(globalThis, "fetch", async (url) => {
    calls.push(String(url));
    return new Response(body);
  });
  const scores = await loadExploreScores([
    item("first", day), item("second", day), item("missing-card", day), item("missing-day", "2026-12-16"),
  ], manifest, new AbortController().signal);
  assert.deepEqual(calls, [`/data/${path}`]);
  assert.deepEqual(scores, new Map([["first", 0], ["second", 80]]));
});
