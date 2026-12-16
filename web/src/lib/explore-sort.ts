import type { ExploreFilters } from "./archive.ts";
import { loadBriefing } from "./data.ts";
import type { EditorialArchiveItemV1, Manifest } from "./types.gen.ts";

export async function loadExploreScores(items: EditorialArchiveItemV1[], manifest: Manifest, signal: AbortSignal) {
  const byDate = new Map<string, EditorialArchiveItemV1[]>();
  for (const item of items) {
    const entries = byDate.get(item.briefing_date);
    if (entries) entries.push(item);
    else byDate.set(item.briefing_date, [item]);
  }
  const scores = new Map<string, number>();
  await Promise.all(Array.from(byDate, async ([date, entries]) => {
    if (!manifest.published?.files[`briefings/${date}.json`]) return;
    const briefing = await loadBriefing(manifest, date, signal);
    const cards = new Map(briefing.cards.map((card) => [card.card_id, card.score]));
    for (const item of entries) {
      const score = cards.get(item.representative_card_id);
      if (score !== undefined && Number.isFinite(score)) scores.set(item.item_id, score);
    }
  }));
  return scores;
}

export function compareExploreItems(
  sort: ExploreFilters["sort"],
  scores?: ReadonlyMap<string, number>,
) {
  return (a: EditorialArchiveItemV1, b: EditorialArchiveItemV1) => {
    if (sort === "score") {
      const first = scores?.get(a.item_id) ?? -Infinity;
      const second = scores?.get(b.item_id) ?? -Infinity;
      if (first !== second) return second - first;
    }
    const dateOrder = a.briefing_date.localeCompare(b.briefing_date);
    return (sort === "oldest" ? dateOrder : -dateOrder) || a.headline.localeCompare(b.headline, "ko");
  };
}
