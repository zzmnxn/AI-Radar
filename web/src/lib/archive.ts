import type { YearIndex } from "./types.gen.ts";

export type ExploreFilters = { q: string; cat: string; sort: "latest" | "oldest" };
export const defaultExploreFilters: ExploreFilters = { q: "", cat: "", sort: "latest" };

export type Route =
  | { page: "today" }
  | { page: "saved" }
  | { page: "archive"; date: string | null }
  | { page: "explore"; filters: ExploreFilters }
  | { page: "tech"; key: string };

export function exploreHash({ q, cat, sort }: ExploreFilters) {
  const params = new URLSearchParams();
  if (q) params.set("q", q);
  if (cat) params.set("cat", cat);
  if (sort !== "latest") params.set("sort", sort);
  return params.size ? `#explore?${params}` : "#explore";
}

export function replaceExploreFilters(history: Pick<History, "replaceState">, filters: ExploreFilters) {
  history.replaceState(null, "", exploreHash(filters));
}

export const isoDay = /^\d{4}-\d{2}-\d{2}$/;

export function techHash(key: string) {
  return `#tech/${encodeURIComponent(key)}`;
}

export function readRoute(hash: string): Route {
  if (hash === "#saved") return { page: "saved" };
  if (hash.startsWith("#tech/") || hash === "#tech") {
    try {
      return { page: "tech", key: decodeURIComponent(hash.slice("#tech/".length)) };
    } catch {
      return { page: "tech", key: "" };
    }
  }
  if (hash === "#explore" || hash.startsWith("#explore?")) {
    const params = new URLSearchParams(hash.slice("#explore".length));
    return {
      page: "explore",
      filters: {
        q: params.get("q") ?? "",
        cat: params.get("cat") ?? "",
        sort: params.get("sort") === "oldest" ? "oldest" : "latest",
      },
    };
  }
  if (hash === "#archive") return { page: "explore", filters: defaultExploreFilters };
  if (hash === "#briefings") return { page: "archive", date: null };
  if (hash.startsWith("#archive/")) {
    const date = hash.slice("#archive/".length);
    return { page: "archive", date: isoDay.test(date) ? date : null };
  }
  return { page: "today" };
}

export function archiveYears(files: Record<string, string>): string[] {
  return Object.keys(files).flatMap((path) => {
    const match = /^index\/(\d{4})\.json$/.exec(path);
    return match ? [match[1]] : [];
  }).sort().reverse();
}

const normalize = (value: string) => value.normalize("NFKC").toLowerCase();

export function filterArchive(index: YearIndex, query: string, category: string, tag: string) {
  const terms = normalize(query).trim().split(/\s+/).filter(Boolean);
  return Object.entries(index)
    .filter(([day, entry]) => {
      if (category && !entry.categories.includes(category)) return false;
      if (tag && !entry.tags.includes(tag)) return false;
      const corpus = normalize([
        day, entry.headline_ko, ...entry.categories, ...entry.tags, ...(entry.titles ?? []),
      ].join(" "));
      return terms.every((term) => corpus.includes(term));
    })
    .sort(([first], [second]) => second.localeCompare(first));
}
