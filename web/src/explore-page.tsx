import { useCallback, useEffect, useRef, useState } from "react";
import { TechnologyRowText } from "./technology-row";
import { SaveButton } from "./saved-page";
import { DataMessage } from "./archive-page";
import { ExploreRadar } from "./explore-radar";
import { defaultExploreFilters, readExploreSort, techHash, type ExploreFilters } from "./lib/archive";
import {
  buildExploreRadar,
  latestAnchorDate,
  matchesRecency,
  RECENCY_RINGS,
  type RecencyFilter,
} from "./lib/explore-radar";
import type { EditorialIndex } from "./lib/editorial-data";
import { compareExploreItems, loadExploreScores } from "./lib/explore-sort";
import { useResource, type Resource } from "./lib/resource";
import type { Manifest } from "./lib/types.gen";

export function Explore({ result, research, filters, onFilters, retry }: {
  result: Resource<EditorialIndex | null>;
  research: Manifest;
  filters: ExploreFilters;
  onFilters: (filters: ExploreFilters) => void;
  retry: () => void;
}) {
  const [recency, setRecency] = useState<RecencyFilter>("");
  const [scoreAttempt, retryScores] = useState(0);
  const archive = result && "data" in result ? result.data?.archive : null;
  const sortByScore = filters.sort === "score";
  const readScores = useCallback(async (signal: AbortSignal) => {
    return sortByScore && archive ? loadExploreScores(archive.items, research, signal) : null;
  }, [archive, research, sortByScore, scoreAttempt]);
  const scoreResult = useResource(readScores);
  const scores = scoreResult && "data" in scoreResult ? scoreResult.data : null;
  const scoresPending = sortByScore && !scoreResult;
  const scoresFailed = sortByScore && scoreResult && "error" in scoreResult;
  const categories = [...new Set(archive?.items.map((item) => item.category))].sort((a, b) => a.localeCompare(b, "ko"));
  const terms = filters.q.normalize("NFKC").toLowerCase().trim().split(/\s+/).filter(Boolean);
  const anchorDate = archive ? latestAnchorDate(archive.items) : "";
  const queryMatches = archive?.items.filter((item) => {
    const corpus = [item.headline, item.summary ?? "", item.category, item.technology_id].join(" ").normalize("NFKC").toLowerCase();
    return terms.every((term) => corpus.includes(term));
  });
  const radarData = archive && queryMatches
    ? buildExploreRadar(archive.items, anchorDate, terms.length ? queryMatches : undefined)
    : null;
  const matches = queryMatches?.filter((item) =>
    (!filters.cat || item.category === filters.cat) && matchesRecency(item, anchorDate, recency),
  ).sort(compareExploreItems(filters.sort, scores ?? undefined));

  const list = useRef<HTMLUListElement>(null);
  useEffect(() => {
    if (!archive || scoresPending) return;
    const origin = window.history.state?.exploreOrigin;
    if (typeof origin?.href !== "string" || typeof origin.scrollY !== "number") return;
    const link = Array.from(list.current?.querySelectorAll("a") ?? [])
      .find((candidate) => candidate.getAttribute("href") === origin.href);
    if (!link) return;
    window.scrollTo({ top: origin.scrollY, behavior: "instant" });
    link.focus({ preventScroll: true });
  }, [archive, scoresPending]);

  const recencyLabel = recency ? RECENCY_RINGS.find((ring) => ring.key === recency)?.label : null;

  return <>
    <section className="lead">
      <h1>찾아보기</h1>
      <a href="#briefings">날짜별 브리핑 보기 →</a>
    </section>
    {archive ? <>
      {radarData && (
        <ExploreRadar
          data={radarData}
          filters={filters}
          recency={recency}
          onFilters={onFilters}
          onRecency={setRecency}
        />
      )}
      <div className="explore-filters" role="search" aria-label="기술 탐색">
        <label>기술명·키워드 <input type="search" value={filters.q}
          onChange={(event) => onFilters({ ...filters, q: event.target.value })} /></label>
        <label>분류 <select value={filters.cat}
          onChange={(event) => onFilters({ ...filters, cat: event.target.value })}>
          <option value="">전체</option>
          {filters.cat && !categories.includes(filters.cat) && <option value={filters.cat}>{filters.cat}</option>}
          {categories.map((category) => <option key={category}>{category}</option>)}
        </select></label>
        <label>정렬 <select value={filters.sort}
          onChange={(event) => onFilters({ ...filters, sort: readExploreSort(event.target.value) })}>
          <option value="latest">최신순</option>
          <option value="oldest">오래된순</option>
          <option value="score">점수순</option>
        </select></label>
      </div>
      <p className="muted" aria-live="polite">
        결과 {matches?.length ?? 0}건{recencyLabel ? ` · ${recencyLabel}` : ""}
      </p>
      {scoresPending ? <p role="status">점수를 불러오는 중이에요.</p>
      : scoresFailed ? <>
        <p role="status">점수를 불러오지 못했어요.</p>
        <button type="button" onClick={() => retryScores((value) => value + 1)}>다시 시도</button>
      </> : matches?.length ? <ul className="explore-list" ref={list}>
        {matches.map((item) => <li key={item.item_id}>
          <a href={techHash(item.detail_key)} onClick={(event) => {
            if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return;
            window.history.replaceState({
              ...window.history.state,
              exploreOrigin: { href: techHash(item.detail_key), scrollY: window.scrollY },
            }, "");
          }}>
            <TechnologyRowText item={item} />
          </a>
          <SaveButton id={item.technology_id} name={item.headline} />
        </li>)}
      </ul> : <>
        <p>찾는 기술이 없어요.</p>
        <button type="button" onClick={() => { onFilters(defaultExploreFilters); setRecency(""); }}>필터 초기화</button>
      </>}
    </> : result && "data" in result ? <p role="status">아직 공개된 기술 색인이 없어요.</p>
      : <>
        <DataMessage resource={result} />
        {result && <button type="button" onClick={retry}>다시 시도</button>}
      </>}
  </>;
}
