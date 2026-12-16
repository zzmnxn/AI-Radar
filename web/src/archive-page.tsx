import { useCallback, useMemo, useState } from "react";
import { Edition, issueNumber } from "./briefing";
import { SaveButton } from "./saved-page";
import { ActionNeeded, EditorialNotes, TodayLoading, TodayStories, type TodayStory } from "./today-stories";
import { archiveYears, filterArchive, techHash, weekRange } from "./lib/archive";
import { loadArchive, loadBriefing, SchemaVersionError } from "./lib/data";
import { loadEditorialFeed, weeklyEditions, type EditorialIndex } from "./lib/editorial-data";
import { useResource, type Resource } from "./lib/resource";
import { buildFallbackStories, buildFeedStories, type DeckStory } from "./lib/stories";
import type { EditorialArchiveItemV1, Manifest, YearIndex } from "./lib/types.gen";

export function DataMessage({ resource }: { resource: { error: unknown } | null }) {
  return <p className="muted" role="status">{
    resource?.error instanceof SchemaVersionError
      ? "이 페이지에서 읽을 수 없는 데이터 버전입니다."
      : resource ? "데이터를 불러오지 못했습니다. 잠시 후 다시 시도해 주세요."
      : "불러오는 중입니다."
  }</p>;
}

function attachArchiveActions(
  stories: DeckStory[],
  representatives: Map<string, EditorialArchiveItemV1>,
): TodayStory[] {
  return stories.map((story) => {
    const item = representatives.get(story.card.card_id);
    const key = story.tech?.detailKey ?? item?.detail_key;
    const id = story.tech?.technologyId ?? item?.technology_id;
    const name = item?.headline ?? story.tech?.techHeadline ?? story.headline;
    return {
      ...story,
      actions: key && id ? (
        <>
          <a className="tech-link" href={techHash(key)}>기술 상세 →</a>
          <SaveButton id={id} name={name} />
        </>
      ) : undefined,
    };
  });
}

export function availableBriefingDates(files: Record<string, string> | undefined): string[] {
  return Object.keys(files ?? {})
    .flatMap((path) => {
      const match = /^briefings\/(\d{4}-\d{2}-\d{2})\.json$/.exec(path);
      return match ? [match[1]] : [];
    })
    .sort((a, b) => b.localeCompare(a));
}

function ArchivedEdition({
  manifest,
  index,
  date,
}: {
  manifest: Manifest;
  index?: Resource<EditorialIndex | null>;
  date: string;
}) {
  const [viewMode, setViewMode] = useState<"cards" | "all">("cards");
  const editorial = index && "data" in index ? index.data : null;
  const read = useCallback((signal: AbortSignal) => loadBriefing(manifest, date, signal), [manifest, date]);
  const result = useResource(read);
  const readFeed = useCallback(
    (signal: AbortSignal) => (editorial ? loadEditorialFeed(editorial.manifest, signal, date) : Promise.resolve(null)),
    [editorial, date],
  );
  const feedResult = useResource(readFeed);
  const representatives = useMemo(
    () => new Map(editorial?.archive.items.map((item) => [item.representative_card_id, item])),
    [editorial],
  );

  const dates = useMemo(() => availableBriefingDates(manifest.published?.files), [manifest.published?.files]);
  const currentPos = dates.indexOf(date);
  const newerDate = currentPos > 0 ? dates[currentPos - 1] : null;
  const olderDate = currentPos >= 0 && currentPos < dates.length - 1 ? dates[currentPos + 1] : null;

  const briefing = result && "data" in result ? result.data : null;
  const feed = feedResult && "data" in feedResult ? feedResult.data : null;
  const fileDigest = manifest.published?.files[`briefings/${date}.json`] ?? date;

  const topBar = (
    <div className="archive-topbar">
      <a className="back-link" href="#briefings">← 날짜 목록</a>
      <div className="archive-day-nav">
        {olderDate && <a className="day-step" href={`#archive/${olderDate}`}>← {olderDate.slice(5)}</a>}
        {newerDate && <a className="day-step" href={`#archive/${newerDate}`}>{newerDate.slice(5)} →</a>}
      </div>
    </div>
  );

  if (!briefing) {
    return (
      <>
        {topBar}
        {!result ? <TodayLoading date={date} archived /> : (
          <section className="lead">
            <h1>{date.replaceAll("-", ".")}</h1>
            <DataMessage resource={"error" in result ? result : null} />
          </section>
        )}
      </>
    );
  }

  if (briefing.schema_version !== 2) {
    return (
      <>
        {topBar}
        <Edition briefing={briefing} archived />
      </>
    );
  }

  const feedStories = feed ? buildFeedStories(feed, briefing, editorial?.archive) : null;
  const deckStories = attachArchiveActions(
    feedStories ?? buildFallbackStories(briefing, representatives),
    representatives,
  );

  const modeToggle = (
    <div className="mode-toggle" role="group" aria-label="보기 방식">
      <button
        type="button"
        className={viewMode === "cards" ? "active" : undefined}
        onClick={() => setViewMode("cards")}
      >
        핵심 카드 ({deckStories.length})
      </button>
      <button
        type="button"
        className={viewMode === "all" ? "active" : undefined}
        onClick={() => setViewMode("all")}
      >
        전체 리서치 ({briefing.cards.length})
      </button>
    </div>
  );

  const researchActions = (cardId: string) => {
    const item = representatives.get(cardId);
    return item ? (
      <>
        <a href={techHash(item.detail_key)}>기술 보기 →</a>
        <SaveButton id={item.technology_id} name={item.headline} />
      </>
    ) : undefined;
  };

  return (
    <>
      {topBar}
      <EditorialNotes feed={feed} />
      {viewMode === "cards" ? (
        <TodayStories
          key={`archive:${date}:${feed?.editorial_run_id ?? briefing.run_id}`}
          date={date}
          fingerprint={`archive:${fileDigest}`}
          stories={deckStories}
          archived
          headerSlot={modeToggle}
          emptyHref="#briefings"
          emptyLabel="다른 날짜 보기 →"
        />
      ) : (
        <>
          <div className="archive-all-bar">{modeToggle}</div>
          <Edition briefing={{ ...briefing, cards: briefing.cards.map((card) => ({
            ...card, tier: feed?.tiers?.[card.card_id] ?? card.tier,
          })) }} archived researchActions={researchActions} />
        </>
      )}
      <ActionNeeded feed={feed} cards={briefing.cards} />
    </>
  );
}

function LaneSwitch({ lane }: { lane: "today" | "week" }) {
  return <nav className="mode-toggle" aria-label="지난 호 종류">
    <a href="#briefings" aria-current={lane === "today" ? "page" : undefined}>오늘</a>
    <a href="#archive?lane=week" aria-current={lane === "week" ? "page" : undefined}>이번 주</a>
  </nav>;
}

export function WeekArchive({ index, retry }: { index: Resource<EditorialIndex | null>; retry: () => void }) {
  const weeks = weeklyEditions(index && "data" in index ? index.data?.manifest : null);
  return <section className="archive-page">
    <header className="edition-cover"><h1>지난 주간 호</h1><LaneSwitch lane="week" /></header>
    {!index || "error" in index ? <>
      <DataMessage resource={index} />
      {index && <button type="button" className="btn-link" onClick={retry}>다시 시도</button>}
    </> : weeks.length ? <ol className="archive-grid">{weeks.map((week) => {
      const { start, end } = weekRange(week);
      return <li key={week}><a className="archive-card" href={`#week/${week}`}>
        <div className="archive-card-head"><time dateTime={week}>{week}</time></div>
        <h2>{start.replaceAll("-", ".")} – {end.slice(5).replace("-", ".")}</h2>
        <span className="archive-card-cta">이 호 읽기 →</span>
      </a></li>;
    })}</ol> : <p className="muted">아직 발행된 이번 주 호가 없습니다.</p>}
  </section>;
}

export function Archive({
  manifest,
  index: editorialIndex,
  date,
}: {
  manifest: Manifest;
  index?: Resource<EditorialIndex | null>;
  date: string | null;
}) {
  const years = archiveYears(manifest.published?.files ?? {});
  const initialYear = date?.slice(0, 4) ?? "";
  const [year, setYear] = useState(years.includes(initialYear) ? initialYear : years[0] ?? "");
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("");
  const [tag, setTag] = useState("");
  const read = useCallback(
    (signal: AbortSignal) => (date || !year ? Promise.resolve<YearIndex>({}) : loadArchive(manifest, year, signal)),
    [manifest, year, date],
  );
  const result = useResource(read);

  if (date) return <ArchivedEdition manifest={manifest} index={editorialIndex} date={date} />;

  const index = result && "data" in result ? result.data : null;
  const entries = Object.values(index ?? {});
  const sorted = (values: string[]) => [...new Set(values)].sort((a, b) => a.localeCompare(b, "ko"));
  const categories = sorted(entries.flatMap((entry) => entry.categories));
  const tags = sorted(entries.flatMap((entry) => entry.tags));
  const rows = index ? filterArchive(index, query, category, tag) : [];

  return (
    <section className="archive-page">
      <header className="edition-cover">
        <div>
          <h1>날짜별 브리핑</h1>
          <p className="muted cover-sub">날짜를 선택하면 오늘 화면과 같은 핵심 카드로 바로 읽을 수 있습니다.</p>
        </div>
        <LaneSwitch lane="today" />
      </header>

      {years.length > 0 ? (
        <>
          <form className="archive-filters" role="search" onSubmit={(event) => event.preventDefault()}>
            <label className="search-field">제목·키워드
              <input type="search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="검색어 입력" />
            </label>
            <label>연도
              <select value={year} onChange={(event) => {
                setYear(event.target.value);
                setCategory("");
                setTag("");
              }}>
                {years.map((value) => <option key={value} value={value}>{value}년</option>)}
              </select>
            </label>
            <label>카테고리
              <select value={category} onChange={(event) => setCategory(event.target.value)}>
                <option value="">전체</option>
                {categories.map((value) => <option key={value}>{value}</option>)}
              </select>
            </label>
            <label>태그
              <select value={tag} onChange={(event) => setTag(event.target.value)}>
                <option value="">전체</option>
                {tags.map((value) => <option key={value}>{value}</option>)}
              </select>
            </label>
          </form>

          {!index && <DataMessage resource={result && "error" in result ? result : null} />}
          {index && (
            <>
              <p className="result-count" role="status">
                {rows.length ? `브리핑 ${rows.length}건` : "검색 조건에 맞는 브리핑이 없습니다."}
              </p>
              <ol className="archive-grid">
                {rows.map(([day, entry]) => (
                  <li key={day}>
                    <a className="archive-card" href={`#archive/${day}`}>
                      <div className="archive-card-head">
                        <time dateTime={day}>{day.replaceAll("-", ".")}</time>
                        <span className="issue">No.{issueNumber(day)}</span>
                        <span className="pill subtle">리서치 {entry.card_count}건</span>
                      </div>
                      <h2>{entry.headline_ko}</h2>
                      {entry.categories.length > 0 && (
                        <div className="archive-card-cats">
                          {entry.categories.slice(0, 3).map((cat) => (
                            <span key={cat} className="pill">{cat}</span>
                          ))}
                          {entry.categories.length > 3 && (
                            <span className="muted">+{entry.categories.length - 3}</span>
                          )}
                        </div>
                      )}
                      <span className="archive-card-cta">카드로 읽기 →</span>
                    </a>
                  </li>
                ))}
              </ol>
            </>
          )}
        </>
      ) : (
        <p className="muted">아카이브에 등록된 브리핑이 없습니다.</p>
      )}
    </section>
  );
}
