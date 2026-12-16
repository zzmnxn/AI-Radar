import { CATEGORIES } from "./radar.ts";
import type { EditorialArchiveItemV1 } from "./types.gen.ts";

export type RecencyKey = "7d" | "30d" | "older";
export type RecencyFilter = "" | RecencyKey;
export type RecencyRingIndex = 0 | 1 | 2;

export const RECENCY_RINGS = [
  { key: "7d" as const, ring: 0 as const, label: "최근 7일", shortLabel: "7일" },
  { key: "30d" as const, ring: 1 as const, label: "최근 30일", shortLabel: "30일" },
  { key: "older" as const, ring: 2 as const, label: "30일 이전", shortLabel: "이전" },
] as const;

export const RADAR_VIEW = {
  width: 720,
  height: 316,
  cx: 360,
  cy: 296,
  innerRadius: 64,
  bands: [126, 188, 250] as const,
  labelRadius: 266,
} as const;

const DAY_MS = 86_400_000;
const MIN_BUBBLE_R = 2.5;
const MAX_BUBBLE_R = 9;

export type RadarBubble = {
  ring: RecencyRingIndex;
  key: RecencyKey;
  count: number;
  cx: number;
  cy: number;
  r: number;
};

export type RadarSector = {
  category: string;
  index: number;
  startAngle: number;
  endAngle: number;
  midAngle: number;
  labelX: number;
  labelY: number;
  labelAnchor: "start" | "middle" | "end";
  total: number;
  rings: [number, number, number];
  updateCount: number;
  rediscoveryCount: number;
  repeatCount: number;
  bubbles: [RadarBubble, RadarBubble, RadarBubble];
};

export type ExploreRadarData = {
  anchorDate: string;
  totalItems: number;
  ringTotals: [number, number, number];
  maxCellCount: number;
  sectors: RadarSector[];
};

function normalizeCategory(category: string | undefined | null): string {
  const trimmed = (category ?? "").trim();
  return trimmed || "기타";
}

/** Latest briefing_date across archive items so builds and tests stay deterministic. */
export function latestAnchorDate(items: Pick<EditorialArchiveItemV1, "briefing_date">[]): string {
  let latest = "";
  for (const item of items) {
    if (item.briefing_date && item.briefing_date > latest) latest = item.briefing_date;
  }
  return latest;
}

/** Whole UTC days between `date` and `anchorDate` (0 on the anchor date). */
export function daysBetween(date: string, anchorDate: string): number {
  const anchorMs = Date.parse(`${anchorDate}T00:00:00Z`);
  const dateMs = Date.parse(`${date}T00:00:00Z`);
  if (!Number.isFinite(anchorMs) || !Number.isFinite(dateMs)) return Number.NaN;
  return Math.round((anchorMs - dateMs) / DAY_MS);
}

/** Map a briefing_date to ring 0 (7d: 0..6d), 1 (30d: 7..29d), or 2 (older: >=30d). */
export function recencyRingOf(date: string, anchorDate: string): RecencyRingIndex {
  const diff = daysBetween(date, anchorDate);
  if (!Number.isFinite(diff)) return 2;
  if (diff <= 6) return 0;
  if (diff <= 29) return 1;
  return 2;
}

export function matchesRecency(
  item: Pick<EditorialArchiveItemV1, "briefing_date">,
  anchorDate: string,
  recency: RecencyFilter,
): boolean {
  if (!recency) return true;
  return RECENCY_RINGS[recencyRingOf(item.briefing_date, anchorDate)].key === recency;
}

/** Deterministic category order: CATEGORIES + "기타" + any extra categories sorted in Korean. */
export function orderedCategories(items: Pick<EditorialArchiveItemV1, "category">[]): string[] {
  const base = [...CATEGORIES, "기타"];
  const known = new Set(base);
  const extras = new Set<string>();
  for (const item of items) {
    const cat = normalizeCategory(item.category);
    if (!known.has(cat)) extras.add(cat);
  }
  return [...base, ...[...extras].sort((a, b) => a.localeCompare(b, "ko"))];
}

export function polarPoint(angle: number, radius: number): { x: number; y: number } {
  return {
    x: RADAR_VIEW.cx + radius * Math.cos(angle),
    y: RADAR_VIEW.cy - radius * Math.sin(angle),
  };
}

/** SVG path for an annular sector spanning [endAngle, startAngle] (left-to-right in π..0). */
export function sectorArcPath(startAngle: number, endAngle: number, innerRadius: number, outerRadius: number): string {
  const p1 = polarPoint(startAngle, outerRadius);
  const p2 = polarPoint(endAngle, outerRadius);
  const p3 = polarPoint(endAngle, innerRadius);
  const p4 = polarPoint(startAngle, innerRadius);
  const largeArc = startAngle - endAngle > Math.PI ? 1 : 0;
  return [
    `M ${p1.x.toFixed(2)} ${p1.y.toFixed(2)}`,
    `A ${outerRadius} ${outerRadius} 0 ${largeArc} 1 ${p2.x.toFixed(2)} ${p2.y.toFixed(2)}`,
    `L ${p3.x.toFixed(2)} ${p3.y.toFixed(2)}`,
    `A ${innerRadius} ${innerRadius} 0 ${largeArc} 0 ${p4.x.toFixed(2)} ${p4.y.toFixed(2)}`,
    "Z",
  ].join(" ");
}

/** Aggregate archive items into Category x Recency sectors and scaled bubble geometry. */
export function buildExploreRadar(
  items: EditorialArchiveItemV1[],
  anchorDate: string = latestAnchorDate(items),
  activeQueryItems?: EditorialArchiveItemV1[],
): ExploreRadarData {
  const sourceItems = activeQueryItems ?? items;
  const categories = orderedCategories(activeQueryItems ? [...items, ...activeQueryItems] : items);
  const countMap = new Map<string, {
    rings: [number, number, number];
    updateCount: number;
    rediscoveryCount: number;
  }>();

  for (const cat of categories) {
    countMap.set(cat, { rings: [0, 0, 0], updateCount: 0, rediscoveryCount: 0 });
  }

  const ringTotals: [number, number, number] = [0, 0, 0];
  for (const item of sourceItems) {
    const cat = normalizeCategory(item.category);
    const entry = countMap.get(cat);
    if (!entry) continue;
    const ring = recencyRingOf(item.briefing_date, anchorDate);
    entry.rings[ring] += 1;
    ringTotals[ring] += 1;
    if (item.coverage_relation === "update") entry.updateCount += 1;
    else if (item.coverage_relation === "rediscovery") entry.rediscoveryCount += 1;
  }

  let maxCellCount = 0;
  for (const entry of countMap.values()) {
    for (const c of entry.rings) {
      if (c > maxCellCount) maxCellCount = c;
    }
  }

  const slotCount = categories.length;
  const sectorSpan = Math.PI / slotCount;
  const bandBounds: ReadonlyArray<readonly [number, number]> = [
    [RADAR_VIEW.innerRadius, RADAR_VIEW.bands[0]],
    [RADAR_VIEW.bands[0], RADAR_VIEW.bands[1]],
    [RADAR_VIEW.bands[1], RADAR_VIEW.bands[2]],
  ];

  const sectors: RadarSector[] = categories.map((category, index) => {
    const startAngle = Math.PI - (index / slotCount) * Math.PI;
    const endAngle = Math.PI - ((index + 1) / slotCount) * Math.PI;
    const midAngle = (startAngle + endAngle) / 2;
    const entry = countMap.get(category)!;
    const total = entry.rings[0] + entry.rings[1] + entry.rings[2];

    const bubbles = ([0, 1, 2] as const).map((ring): RadarBubble => {
      const [innerR, outerR] = bandBounds[ring];
      const midR = (innerR + outerR) / 2;
      const pos = polarPoint(midAngle, midR);
      const count = entry.rings[ring];
      const bandMaxR = Math.min(
        (outerR - innerR) / 2 - 4,
        midR * Math.sin(sectorSpan / 2) - 1.5,
        MAX_BUBBLE_R,
      );
      const r = count > 0 && maxCellCount > 0
        ? Math.max(Math.min(MIN_BUBBLE_R, bandMaxR), Math.min(bandMaxR, MAX_BUBBLE_R * Math.sqrt(count / maxCellCount)))
        : 0;
      return {
        ring,
        key: RECENCY_RINGS[ring].key,
        count,
        cx: pos.x,
        cy: pos.y,
        r,
      };
    }) as [RadarBubble, RadarBubble, RadarBubble];

    const cos = Math.cos(midAngle);
    const sin = Math.sin(midAngle);
    const topBoost = sin > 0.97 ? 8 : 0;
    const labelPos = polarPoint(midAngle, RADAR_VIEW.labelRadius + topBoost);
    const labelAnchor: RadarSector["labelAnchor"] =
      Math.abs(cos) < 0.08 ? "middle" : cos < 0 ? "end" : "start";

    return {
      category,
      index,
      startAngle,
      endAngle,
      midAngle,
      labelX: labelPos.x,
      labelY: labelPos.y,
      labelAnchor,
      total,
      rings: entry.rings,
      updateCount: entry.updateCount,
      rediscoveryCount: entry.rediscoveryCount,
      repeatCount: entry.updateCount + entry.rediscoveryCount,
      bubbles,
    };
  });

  return {
    anchorDate,
    totalItems: sourceItems.length,
    ringTotals,
    maxCellCount,
    sectors,
  };
}
