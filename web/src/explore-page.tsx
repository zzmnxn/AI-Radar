import { useCallback, useState } from "react";
import { DataMessage } from "./archive-page";
import { defaultExploreFilters, techHash, type ExploreFilters } from "./lib/archive";
import { loadEditorial, loadEditorialArchive } from "./lib/editorial-data";
import { useResource } from "./lib/resource";
import type { EditorialArchiveV1, Manifest } from "./lib/types.gen";

export function Explore({ manifest, filters, onFilters }: {
  manifest: Manifest;
  filters: ExploreFilters;
  onFilters: (filters: ExploreFilters) => void;
}) {
  const [attempt, setAttempt] = useState(0);
  const read = useCallback(async (signal: AbortSignal) => {
    const snapshot = await loadEditorial(manifest, signal);
    if (snapshot.status === "invalid") throw new Error("Invalid Editorial snapshot");
    return snapshot.status === "ok" ? loadEditorialArchive(snapshot.manifest, signal) : null;
  }, [manifest]);
  return <ExploreResults key={attempt} read={read} filters={filters} onFilters={onFilters}
    retry={() => setAttempt((value) => value + 1)} />;
}

function ExploreResults({ read, filters, onFilters, retry }: {
  read: (signal: AbortSignal) => Promise<EditorialArchiveV1 | null>;
  filters: ExploreFilters;
  onFilters: (filters: ExploreFilters) => void;
  retry: () => void;
}) {
  const result = useResource(read);
  const archive = result && "data" in result ? result.data : null;
  const categories = [...new Set(archive?.items.map((item) => item.category))].sort((a, b) => a.localeCompare(b, "ko"));
  const terms = filters.q.normalize("NFKC").toLowerCase().trim().split(/\s+/).filter(Boolean);
  const matches = archive?.items.filter((item) => {
    const corpus = [item.headline, item.category, item.technology_id].join(" ").normalize("NFKC").toLowerCase();
    return (!filters.cat || item.category === filters.cat) && terms.every((term) => corpus.includes(term));
  }).sort((a, b) => (filters.sort === "latest"
    ? b.briefing_date.localeCompare(a.briefing_date)
    : a.briefing_date.localeCompare(b.briefing_date)) || a.headline.localeCompare(b.headline, "ko"));

  return <>
    <section className="lead">
      <h1>Explore</h1>
      <a href="#archive">날짜별 브리핑 보기 →</a>
    </section>
    {archive ? <>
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
          onChange={(event) => onFilters({ ...filters, sort: event.target.value === "oldest" ? "oldest" : "latest" })}>
          <option value="latest">최신순</option>
          <option value="oldest">오래된순</option>
        </select></label>
      </div>
      <p className="muted" aria-live="polite">결과 {matches?.length ?? 0}건</p>
      {matches?.length ? <ul className="explore-list">
        {matches.map((item) => <li key={item.item_id}>
          <a href={techHash(item.detail_key)}>
            <h2>{item.headline}</h2>
            <p>{item.category} · Radar <time dateTime={item.briefing_date}>{item.briefing_date}</time>
              {item.coverage_count > 1 && ` · 소개 ${item.coverage_count}회`}</p>
          </a>
        </li>)}
      </ul> : <>
        <p>찾는 기술이 없어요.</p>
        <button type="button" onClick={() => onFilters(defaultExploreFilters)}>필터 초기화</button>
      </>}
    </> : result && "data" in result ? <p role="status">아직 공개된 기술 색인이 없어요.</p>
      : <>
        <DataMessage resource={result} />
        {result && <button type="button" onClick={retry}>다시 시도</button>}
      </>}
  </>;
}
