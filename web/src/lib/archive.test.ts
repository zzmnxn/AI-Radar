import assert from "node:assert/strict";
import test from "node:test";
import { archiveYears, exploreHash, filterArchive, previousWeek, readRoute, replaceExploreFilters, weekRange } from "./archive.ts";
import type { YearIndex } from "./types.gen.ts";

const index = {
  "2026-11-04": {
    path: "briefings/2026-11-04.json", headline_ko: "문서 도구 소식", card_count: 2,
    categories: ["개발 도구"], tags: ["검색", "LLM"], titles: ["Vector 검색 배포"],
  },
  "2026-11-05": {
    path: "briefings/2026-11-05.json", headline_ko: "모델 공개", card_count: 1,
    categories: ["연구"], tags: ["LLM"], titles: ["경량 모델"],
  },
} satisfies YearIndex;

test("archive filters combine category, tag and normalized Korean and English search", () => {
  assert.deepEqual(filterArchive(index, "ＶＥＣＴＯＲ 검색", "개발 도구", "LLM").map(([day]) => day), ["2026-11-04"]);
  assert.deepEqual(filterArchive(index, "벡터", "", ""), []);
  assert.deepEqual(filterArchive(index, "", "연구", "검색"), []);
  assert.deepEqual(filterArchive(index, "", "", "LLM").map(([day]) => day), ["2026-11-05", "2026-11-04"]);
});

test("archives are loaded only for listed years and accept date routes", () => {
  assert.deepEqual(archiveYears({ "index/2024.json": "", "index/2026.json": "", "briefings/2025-01-01.json": "" }), ["2026", "2024"]);
  assert.deepEqual(readRoute("#archive"), readRoute("#explore"));
  assert.deepEqual(readRoute("#briefings"), { page: "archive", date: null });
  assert.deepEqual(readRoute("#archive/2026-11-05"), { page: "archive", date: "2026-11-05" });
  assert.deepEqual(readRoute("#archive/../../index"), { page: "archive", date: null });
  assert.deepEqual(readRoute(""), { page: "today" });
  assert.deepEqual(readRoute("#today"), { page: "today" });
  assert.deepEqual(readRoute("#today/more"), { page: "today", more: true });
});

test("Explore URL round-trips filters and ignores unknown parameters", () => {
  const filters = { q: "도구 + MCP", cat: "코딩 도구", sort: "oldest" as const };
  assert.deepEqual(readRoute(exploreHash(filters)), { page: "explore", filters });
  const scoreFilters = { ...filters, sort: "score" as const };
  assert.deepEqual(readRoute(exploreHash(scoreFilters)), { page: "explore", filters: scoreFilters });
  assert.deepEqual(readRoute("#explore?sort=invalid&utm=other"), {
    page: "explore", filters: { q: "", cat: "", sort: "latest" },
  });
});

test("Explore filter changes replace the current URL", () => {
  const calls: unknown[][] = [];
  const navigation = { replaceState: (...args: unknown[]) => calls.push(args) };
  replaceExploreFilters(navigation, { q: "MCP", cat: "", sort: "latest" });
  replaceExploreFilters(navigation, { q: "MCP", cat: "", sort: "score" });
  assert.deepEqual(calls, [[null, "", "#explore?q=MCP"], [null, "", "#explore?q=MCP&sort=score"]]);
});

test("technology routes retain an encoded legacy ID without accepting invalid encoding", () => {
  assert.deepEqual(readRoute("#tech/gh%3Aowner%2Frepo"), { page: "tech", key: "gh:owner/repo" });
  assert.deepEqual(readRoute("#tech/%FF"), { page: "tech", key: "" });
});

test("weekly routes keep an unknown week instead of showing another one", () => {
  assert.deepEqual(readRoute("#week"), { page: "week", week: null });
  assert.deepEqual(readRoute("#week/2026-W50"), { page: "week", week: "2026-W50" });
  assert.deepEqual(readRoute("#week/nope"), { page: "week", week: "nope" });
  assert.deepEqual(readRoute("#month"), { page: "month" });
  assert.deepEqual(readRoute("#archive?lane=week"), { page: "archive", date: null, lane: "week" });
  assert.deepEqual(readRoute("#archive?lane=today"), { page: "archive", date: null });
});

test("ISO weeks match the publisher across year boundaries", () => {
  assert.equal(previousWeek("2026-12-14"), "2026-W50");
  assert.equal(previousWeek("2026-12-20"), "2026-W50");
  assert.equal(previousWeek("2027-01-04"), "2026-W53");
  assert.equal(previousWeek("2027-01-11"), "2027-W01");
  assert.deepEqual(weekRange("2026-W50"), { start: "2026-12-07", end: "2026-12-13" });
  assert.deepEqual(weekRange("2026-W53"), { start: "2026-12-28", end: "2027-01-03" });
});
