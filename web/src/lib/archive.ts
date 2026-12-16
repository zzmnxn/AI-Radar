import type { YearIndex } from "./types.gen.ts";

export type ExploreFilters = { q: string; cat: string; sort: "latest" | "oldest" | "score" };
export const defaultExploreFilters: ExploreFilters = { q: "", cat: "", sort: "latest" };

export function readExploreSort(value: string | null): ExploreFilters["sort"] {
  return value === "oldest" || value === "score" ? value : "latest";
}

export type Route =
  | { page: "today"; more?: boolean }
  | { page: "saved" }
  | { page: "week"; week: string | null }
  | { page: "month" }
  | { page: "archive"; date: string | null; lane?: "week" }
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

const DAY_MS = 86_400_000;
const dayText = (time: number) => new Date(time).toISOString().slice(0, 10);

/** The ISO week before `day`: the one a weekly edition published on `day` covers. */
export function previousWeek(day: string) {
  const weekday = (new Date(day).getUTCDay() + 6) % 7;
  const thursday = Date.parse(day) - (weekday + 4) * DAY_MS;
  const year = new Date(thursday).getUTCFullYear();
  const week = Math.floor((thursday - Date.UTC(year, 0, 1)) / DAY_MS / 7) + 1;
  return `${year}-W${String(week).padStart(2, "0")}`;
}

export function weekRange(week: string) {
  const [year, number] = week.split("-W").map(Number);
  const fourth = Date.UTC(year, 0, 4);
  const monday = fourth - ((new Date(fourth).getUTCDay() + 6) % 7) * DAY_MS + (number - 1) * 7 * DAY_MS;
  return { start: dayText(monday), end: dayText(monday + 6 * DAY_MS) };
}

export function techHash(key: string) {
  return `#tech/${encodeURIComponent(key)}`;
}

export function readRoute(hash: string): Route {
  if (hash === "#today/more") return { page: "today", more: true };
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
        sort: readExploreSort(params.get("sort")),
      },
    };
  }
  if (hash === "#week") return { page: "week", week: null };
  if (hash.startsWith("#week/")) return { page: "week", week: hash.slice("#week/".length) };
  if (hash === "#month") return { page: "month" };
  if (hash.startsWith("#archive?")) {
    return new URLSearchParams(hash.slice("#archive".length)).get("lane") === "week"
      ? { page: "archive", date: null, lane: "week" } : { page: "archive", date: null };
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
