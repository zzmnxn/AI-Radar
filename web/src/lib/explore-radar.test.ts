import assert from "node:assert/strict";
import test from "node:test";
import {
  buildExploreRadar,
  latestAnchorDate,
  matchesRecency,
  RADAR_VIEW,
  recencyRingOf,
} from "./explore-radar.ts";
import { CATEGORIES } from "./radar.ts";
import type { EditorialArchiveItemV1 } from "./types.gen.ts";

function makeItem(overrides: Partial<EditorialArchiveItemV1> = {}): EditorialArchiveItemV1 {
  return {
    type: "technology_coverage",
    item_id: "item-1",
    technology_id: "gh:owner/repo",
    detail_key: "gh-owner-repo",
    headline: "Sample Tool",
    category: "AI 코딩 도구",
    briefing_date: "2026-12-16",
    representative_card_id: "card-1",
    coverage_count: 1,
    coverage_relation: "first_coverage",
    ...overrides,
  };
}

test("recencyRingOf maps 0-6d to ring 0, 7-29d to ring 1, and >=30d to ring 2", () => {
  const anchor = "2026-12-16";
  assert.equal(recencyRingOf("2026-12-16", anchor), 0); // 0d
  assert.equal(recencyRingOf("2026-12-10", anchor), 0); // 6d
  assert.equal(recencyRingOf("2026-12-09", anchor), 1); // 7d
  assert.equal(recencyRingOf("2026-11-17", anchor), 1); // 29d
  assert.equal(recencyRingOf("2026-11-16", anchor), 2); // 30d
  assert.equal(recencyRingOf("2026-10-01", anchor), 2); // >30d
  assert.equal(recencyRingOf("not-a-date", anchor), 2);
});

test("latestAnchorDate picks the newest briefing_date deterministically", () => {
  const items = [
    makeItem({ item_id: "a", briefing_date: "2026-12-01" }),
    makeItem({ item_id: "b", briefing_date: "2026-12-16" }),
    makeItem({ item_id: "c", briefing_date: "2026-12-10" }),
  ];
  assert.equal(latestAnchorDate(items), "2026-12-16");
  assert.equal(latestAnchorDate([]), "");
});

test("buildExploreRadar orders CATEGORIES + 기타, appends unknown categories, and falls back blank category to 기타", () => {
  const items = [
    makeItem({ item_id: "1", category: "MCP·도구 연결", briefing_date: "2026-12-16", coverage_relation: "update" }),
    makeItem({ item_id: "2", category: "기타", briefing_date: "2026-12-15", coverage_relation: "rediscovery" }),
    makeItem({ item_id: "3", category: "   ", briefing_date: "2026-12-01" }),
    makeItem({ item_id: "4", category: "로봇·피지컬 AI", briefing_date: "2026-11-10" }),
    makeItem({ item_id: "5", category: "가상 에이전트", briefing_date: "2026-12-12" }),
  ];

  const radar = buildExploreRadar(items, "2026-12-16");
  assert.deepEqual(
    radar.sectors.map((sector) => sector.category),
    [...CATEGORIES, "기타", "가상 에이전트", "로봇·피지컬 AI"],
  );
  assert.equal(radar.totalItems, 5);
  assert.deepEqual(radar.ringTotals, [3, 1, 1]);

  const mcp = radar.sectors.find((sector) => sector.category === "MCP·도구 연결")!;
  assert.equal(mcp.total, 1);
  assert.deepEqual(mcp.rings, [1, 0, 0]);
  assert.equal(mcp.updateCount, 1);
  assert.equal(mcp.repeatCount, 1);

  const other = radar.sectors.find((sector) => sector.category === "기타")!;
  assert.equal(other.total, 2);
  assert.deepEqual(other.rings, [1, 1, 0]);
  assert.equal(other.rediscoveryCount, 1);

  // Left-to-right convention: π -> 0
  assert.ok(radar.sectors[0].startAngle > radar.sectors[0].endAngle);
  assert.ok(Math.abs(radar.sectors[0].startAngle - Math.PI) < 1e-9);
  assert.ok(Math.abs(radar.sectors.at(-1)!.endAngle) < 1e-9);
});

test("bubble radii scale monotonically with cell count and stay inside their band and baseline", () => {
  const items: EditorialArchiveItemV1[] = [
    ...Array.from({ length: 16 }, (_, i) => makeItem({
      item_id: `m-${i}`, category: "MCP·도구 연결", briefing_date: "2026-12-16",
    })),
    ...Array.from({ length: 4 }, (_, i) => makeItem({
      item_id: `a-${i}`, category: "AI 코딩 도구", briefing_date: "2026-12-05",
    })),
    makeItem({ item_id: "s-1", category: "보안·운영", briefing_date: "2026-11-01" }),
  ];

  const radar = buildExploreRadar(items, "2026-12-16");
  const mcpBubble = radar.sectors.find((s) => s.category === "MCP·도구 연결")!.bubbles[0];
  const codingBubble = radar.sectors.find((s) => s.category === "AI 코딩 도구")!.bubbles[1];
  const secBubble = radar.sectors.find((s) => s.category === "보안·운영")!.bubbles[2];
  const emptyBubble = radar.sectors.find((s) => s.category === "기타")!.bubbles[0];

  assert.equal(radar.maxCellCount, 16);
  assert.equal(emptyBubble.r, 0);
  assert.ok(mcpBubble.r > codingBubble.r);
  assert.ok(codingBubble.r > secBubble.r);
  assert.ok(secBubble.r > 0);

  const bounds: ReadonlyArray<readonly [number, number]> = [
    [RADAR_VIEW.innerRadius, RADAR_VIEW.bands[0]],
    [RADAR_VIEW.bands[0], RADAR_VIEW.bands[1]],
    [RADAR_VIEW.bands[1], RADAR_VIEW.bands[2]],
  ];
  for (const sector of radar.sectors) {
    for (const bubble of sector.bubbles) {
      if (bubble.count === 0) continue;
      const dist = Math.hypot(bubble.cx - RADAR_VIEW.cx, bubble.cy - RADAR_VIEW.cy);
      const [innerR, outerR] = bounds[bubble.ring];
      assert.ok(dist - bubble.r >= innerR - 1e-6);
      assert.ok(dist + bubble.r <= outerR + 1e-6);
      assert.ok(bubble.cy + bubble.r <= RADAR_VIEW.cy + 1e-6);
    }
  }
});

test("buildExploreRadar uses activeQueryItems for counts while keeping all archive categories", () => {
  const allItems = [
    makeItem({ item_id: "1", category: "AI 코딩 도구", briefing_date: "2026-12-16" }),
    makeItem({ item_id: "2", category: "보안·운영", briefing_date: "2026-12-01" }),
  ];
  const queryItems = [allItems[0]];

  const radar = buildExploreRadar(allItems, "2026-12-16", queryItems);
  assert.equal(radar.totalItems, 1);
  assert.equal(radar.sectors.find((s) => s.category === "AI 코딩 도구")!.total, 1);
  assert.equal(radar.sectors.find((s) => s.category === "보안·운영")!.total, 0);
  assert.equal(radar.sectors.length, CATEGORIES.length + 1);

  assert.equal(matchesRecency(allItems[0], "2026-12-16", "7d"), true);
  assert.equal(matchesRecency(allItems[1], "2026-12-16", "7d"), false);
  assert.equal(matchesRecency(allItems[1], "2026-12-16", "30d"), true);
  assert.equal(matchesRecency(allItems[1], "2026-12-16", ""), true);
});
