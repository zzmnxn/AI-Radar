import { TIERS } from "./radar.ts";
import type {
  BriefingV2,
  EditorialArchiveItemV1,
  EditorialArchiveV1,
  EditorialFeedV1,
  EditorialStoryV1,
  ResearchCard,
} from "./types.gen.ts";

export type StoryRelation = {
  relation?: "first_coverage" | "rediscovery" | "update" | null;
  coverageCount: number;
  detailKey?: string;
  technologyId?: string;
  techHeadline?: string;
};

export type DeckStory = {
  headline: string;
  hook?: string;
  what: string;
  why?: string;
  whyReason?: string;
  card: ResearchCard;
  content?: EditorialStoryV1["content"];
  tech?: StoryRelation;
};

function relationFrom(item?: EditorialArchiveItemV1, card?: ResearchCard): StoryRelation | undefined {
  if (item) {
    return {
      relation: item.coverage_relation ?? (item.coverage_count <= 1 ? "first_coverage" : null),
      coverageCount: item.coverage_count,
      detailKey: item.detail_key,
      technologyId: item.technology_id,
      techHeadline: item.headline,
    };
  }
  if (card?.update_of) {
    return { relation: "update", coverageCount: 1 };
  }
  return undefined;
}

/** Build deck stories from a validated EditorialFeedV1 paired with its BriefingV2 cards. */
export function buildFeedStories(
  feed: EditorialFeedV1,
  briefing: BriefingV2,
  archive?: EditorialArchiveV1 | null,
): DeckStory[] | null {
  const storyCards = new Map(briefing.cards.map((card) => [card.card_id, card]));
  const itemsByTech = new Map(archive?.items.map((item) => [item.technology_id, item]));
  const itemsByCard = new Map(archive?.items.map((item) => [item.representative_card_id, item]));
  const stories: DeckStory[] = [];

  for (const story of feed.stories) {
    const card = storyCards.get(story.primary_card_id);
    if (!card) return null;
    const item = itemsByTech.get(story.technology_id) ?? itemsByCard.get(card.card_id);
    if (archive && !item) return null;
    stories.push({
      headline: story.headline,
      hook: story.hook,
      what: story.what.text,
      why: story.why?.text,
      card: { ...card, tier: feed.tiers?.[card.card_id] ?? card.tier },
      whyReason: story.why_source === "chief" ? story.why_reason ?? undefined : undefined,
      content: story.content,
      tech: relationFrom(item, card),
    });
  }
  return stories;
}

/** Pick up to 5 top unique-event cards from BriefingV2 when no Editorial feed is available. */
export function buildFallbackStories(
  briefing: BriefingV2,
  representatives?: Map<string, EditorialArchiveItemV1>,
  extraItems?: Map<string, EditorialArchiveItemV1>,
): DeckStory[] {
  return [...briefing.cards]
    .sort((first, second) => TIERS.indexOf(first.tier) - TIERS.indexOf(second.tier) || second.score - first.score)
    .filter((card, position, ordered) => ordered.findIndex((entry) => entry.event_id === card.event_id) === position)
    .slice(0, 5)
    .map((card) => {
      const item = representatives?.get(card.card_id) ?? extraItems?.get(card.card_id);
      return {
        headline: card.title_ko,
        what: card.what[0]?.text ?? "",
        why: card.why[0]?.text,
        card,
        tech: relationFrom(item, card),
      };
    });
}
