import { useCallback, useEffect, useMemo, useState } from "react";
import { createRoot } from "react-dom/client";
import { Archive, availableBriefingDates, DataMessage, WeekArchive } from "./archive-page";
import { Edition, dateTime } from "./briefing";
import { ActionNeeded, EditorialNotes, MoreLink, MoreNews, OtherNews, PromptDriftNotice, splitToday, TodayLoading, TodayStories, type TodayStory } from "./today-stories";
import { navIcons } from "./icons";
import { LaneHeader } from "./lane-header";
import { WeekPage } from "./week-page";
import { TechPage } from "./tech-page";
import { Explore } from "./explore-page";
import { SavedContext, SavedPage, SaveButton, useSaved } from "./saved-page";
import { loadEditorial, loadEditorialArchive, loadEditorialFeed, loadEditorialTech, weeklyEditions, type EditorialIndex } from "./lib/editorial-data";
import type { EditorialArchiveItemV1 } from "./lib/types.gen";
import { previousWeek, readRoute, replaceExploreFilters, techHash } from "./lib/archive";
import { loadBriefing, loadSnapshot, type Snapshot } from "./lib/data";
import { useResource, type Resource } from "./lib/resource";
import { buildFallbackStories, buildFeedStories, type DeckStory } from "./lib/stories";
import { briefingStatus } from "./lib/status";
import "./style.css";

function attachActions(
  stories: DeckStory[],
  representatives: Map<string, EditorialArchiveItemV1>,
  remaining?: Map<string, EditorialArchiveItemV1>,
): TodayStory[] {
  return stories.map((story) => {
    const detailKey = story.tech?.detailKey;
    const techId = story.tech?.technologyId;
    const techName = story.tech?.techHeadline ?? story.headline;
    const item = !detailKey ? (representatives.get(story.card.card_id) ?? remaining?.get(story.card.card_id)) : undefined;
    const key = detailKey ?? item?.detail_key;
    const id = techId ?? item?.technology_id;
    const name = item?.headline ?? techName;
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

function Today({ manifest, index, retryEditorial, more = false }: Snapshot & {
  more?: boolean;
  index: Resource<EditorialIndex | null>;
  retryEditorial: () => void;
}) {
  const editorial = index && "data" in index ? index.data : null;
  const [attempt, retry] = useState(0);
  const published = manifest.published;
  const read = useCallback(
    (signal: AbortSignal) => {
      void attempt;
      return published ? loadBriefing(manifest, published.date, signal) : Promise.resolve(null);
    },
    [manifest, published, attempt],
  );
  const result = useResource(read);
  const representatives = useMemo(() => new Map(editorial?.archive.items.map(
    (item) => [item.representative_card_id, item],
  )), [editorial]);
  const briefing = result && "data" in result ? result.data : null;
  const readRemaining = useCallback(async (signal: AbortSignal) => {
    const mapped = new Map<string, EditorialArchiveItemV1>();
    if (!editorial || briefing?.schema_version !== 2) return mapped;
    const missing = new Set(briefing.cards.map((card) => card.card_id).filter((id) => !representatives.has(id)));
    if (!missing.size) return mapped;
    const candidates = editorial.archive.items.filter((item) => item.briefing_date === briefing.date && item.coverage_count > 1);
    await Promise.allSettled(candidates.map(async (item) => {
      const detail = await loadEditorialTech(editorial.manifest, item.detail_key, signal);
      if (detail.technology_id !== item.technology_id) return;
      for (const article of detail.articles) {
        if (article.date === briefing.date && missing.has(article.card_id)) mapped.set(article.card_id, item);
      }
    }));
    return mapped;
  }, [briefing, editorial, representatives]);
  const remaining = useResource(readRemaining);
  const remainingMap = remaining && "data" in remaining ? remaining.data : undefined;

  const readFeed = useCallback((signal: AbortSignal) =>
    editorial ? loadEditorialFeed(editorial.manifest, signal) : Promise.resolve(null), [editorial]);
  const feedResult = useResource(readFeed);
  const feed = feedResult && "data" in feedResult ? feedResult.data : null;

  const feedStories = feed && editorial && briefing?.schema_version === 2
    ? buildFeedStories(feed, briefing, editorial.archive)
    : null;
  const fingerprint = editorial && feed && editorial.manifest.files[`editorial/feeds/${feed.date}.json`];
  const hasPager = !!feed && !!fingerprint && !!feedStories && briefing?.schema_version === 2;
  const waiting = !!published && (!result || (briefing?.schema_version === 2 && (!index || (editorial && !feedResult))));
  const fallback = briefing?.schema_version === 2 && !waiting && !hasPager;
  const stories = hasPager
    ? attachActions(feedStories, representatives, remainingMap)
    : fallback
      ? attachActions(buildFallbackStories(briefing, representatives, remainingMap), representatives, remainingMap)
      : [];

  const status = briefingStatus(manifest, new Date());
  const success = manifest.last_success_at
    ? dateTime.format(new Date(manifest.last_success_at)) + " KST"
    : "기록 없음";

  const older = availableBriefingDates(published?.files)[1];
  const week = published && new Date(published.date).getUTCDay() === 1 ? previousWeek(published.date) : null;
  const weekIsOut = !!week && weeklyEditions(editorial?.manifest).includes(week);
  const items = new Map([...representatives, ...(remainingMap ?? [])]);
  const rest = briefing?.schema_version === 2
    ? splitToday(briefing.cards, stories.map(({ card }) => card),
      hasPager ? feed.action_needed?.map(({ card_id }) => card_id) : []).more
    : [];

  return (
    <>
      {published && !more && <div className="archive-topbar">
        <a className="back-link" href="#briefings">지난 호 전체 →</a>
        {older && <a className="day-step" href={`#archive/${older}`}>← {older.slice(5)}</a>}
      </div>}
      {weekIsOut && !more && <p className="week-link"><a href={`#week/${week}`}>이번 주 호가 나왔습니다 · {week} →</a></p>}
      {status !== "ok" && <p className="notice" role="status">
        <strong>{status === "failed" ? "오늘 브리핑 생성 실패" : "오늘 브리핑 미발행"}</strong>
        <span>마지막 성공 {success}</span>
      </p>}
      <PromptDriftNotice run={manifest.last_run} />
      {waiting ? <TodayLoading date={published?.date} />
        : more && briefing?.schema_version === 2 ? <MoreNews date={briefing.date} cards={rest} items={items} />
        : hasPager ? <>
          <EditorialNotes feed={feed} />
          <TodayStories key={fingerprint} date={feed.date} fingerprint={fingerprint} stories={stories} />
          <ActionNeeded feed={feed} cards={briefing.cards} />
          <OtherNews cards={briefing.cards} shown={stories.map(({ card }) => card)} tiers={feed.tiers} items={items} />
          <MoreLink count={rest.length} />
        </>
        : fallback ? <>
          <p className="notice" role="status">자동 순서 · 편집본 갱신 지연
            <button type="button" onClick={retryEditorial}>편집본 다시 시도</button>
          </p>
          <TodayStories key={`research:${briefing.run_id}`} date={briefing.date}
            fingerprint={`research:${published?.files[`briefings/${briefing.date}.json`]}`} stories={stories} />
          <OtherNews cards={briefing.cards} shown={stories.map(({ card }) => card)} items={items} />
          <MoreLink count={rest.length} />
        </>
        : briefing ? <Edition briefing={briefing} success={status === "ok" ? success : undefined} />
        : <section className="lead"><h1>오늘의 브리핑</h1>
          {!published ? <p>첫 브리핑을 기다리고 있습니다.</p>
            : <>
              <DataMessage resource={result && "error" in result ? result : null} />
              <p>마지막 성공 {success}</p>
              <button type="button" onClick={() => retry((value) => value + 1)}>다시 시도</button>
            </>}
        </section>}
    </>
  );
}

function Footer({ manifest, build }: Snapshot) {
  const sources = manifest.last_run.sources;
  return (
    <footer className="wrap">
      <span>수집 완료 {sources.complete} · 부분 {sources.partial} · 실패 {sources.failed}</span>
      {build && <span>빌드 {build.commit.slice(0, 7)} · {dateTime.format(new Date(build.built_at))} KST</span>}
    </footer>
  );
}

function App() {
  const [theme, setTheme] = useState<"light" | "dark">(() => {
    try {
      const saved = localStorage.getItem("radar-theme");
      if (saved === "light" || saved === "dark") return saved;
    } catch { /* Use the system preference when storage is unavailable. */ }
    return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  });
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem("radar-theme", theme); } catch { /* The theme still works for this session. */ }
  }, [theme]);
  const [route, setRoute] = useState(() => readRoute(window.location.hash));
  const [snapshotAttempt, retrySnapshot] = useState(0);
  const readSnapshot = useCallback((signal: AbortSignal) => {
    void snapshotAttempt;
    return loadSnapshot(signal);
  }, [snapshotAttempt]);
  const snapshot = useResource(readSnapshot);
  const data = snapshot && "data" in snapshot ? snapshot.data : null;
  const manifest = data?.manifest;
  const [indexAttempt, retryIndex] = useState(0);
  const readIndex = useCallback(async (signal: AbortSignal) => {
    void indexAttempt;
    if (!manifest) return null;
    const snapshot = await loadEditorial(manifest, signal);
    if (snapshot.status === "invalid") throw new Error("Invalid Editorial snapshot");
    return snapshot.status === "ok"
      ? { manifest: snapshot.manifest, archive: await loadEditorialArchive(snapshot.manifest, signal) } : null;
  }, [manifest, indexAttempt]);
  const index = useResource(readIndex);
  const retryEditorial = () => retryIndex((value) => value + 1);
  const editorial = index && "data" in index ? index.data ?? undefined : undefined;
  const saved = useSaved(editorial?.archive);
  const heading = { today: "오늘의 브리핑", week: "이번 주", month: "이번 달", explore: "찾아보기", archive: "날짜별 브리핑", tech: "기술 상세", saved: "저장" }[route.page];
  const exploreActive = route.page === "explore" || route.page === "tech";

  useEffect(() => {
    const change = () => {
      setRoute(readRoute(window.location.hash));
      document.getElementById("content")?.focus();
    };
    window.addEventListener("hashchange", change);
    return () => window.removeEventListener("hashchange", change);
  }, []);

  return (
    <SavedContext.Provider value={saved}>
      <header className="masthead">
        <div className="wrap masthead-inner">
          <a className="wordmark" href="#today" aria-label="AI Radar 오늘의 브리핑">AI <span>Radar</span></a>
          <nav aria-label="주 메뉴">
            <a href="#today" aria-current={route.page === "today" ? "page" : undefined}>{navIcons.today}오늘</a>
            <a href="#week" aria-current={route.page === "week" ? "page" : undefined}>{navIcons.week}이번 주</a>
            <a href="#month" aria-current={route.page === "month" ? "page" : undefined}>{navIcons.month}이번 달</a>
            <a href="#explore" aria-current={exploreActive ? "page" : undefined}>{navIcons.explore}찾아보기</a>
            <a href="#saved" aria-current={route.page === "saved" ? "page" : undefined}>{navIcons.saved}저장
              {saved.entries.length > 0 && <span className="nav-count">{saved.entries.length}</span>}</a>
          </nav>
          <button className="theme-toggle" type="button" onClick={() => setTheme(theme === "light" ? "dark" : "light")}
            aria-label={theme === "light" ? "어두운 테마로 전환" : "밝은 테마로 전환"}>
            <span aria-hidden="true">{theme === "light" ? "☾" : "☀"}</span>
            <span className="theme-label">{theme === "light" ? "다크" : "라이트"}</span>
          </button>
        </div>
      </header>
      <main className="wrap" id="content" tabIndex={-1}>
        {route.page === "saved" ? <SavedPage archive={editorial?.archive}
          indexStatus={editorial ? "ready" : !index || !snapshot ? "loading" : "error" in index || "error" in snapshot ? "error" : "missing"}
          retry={snapshot && "error" in snapshot ? () => retrySnapshot((value) => value + 1) : retryEditorial} /> : data ? (route.page === "today" ? <Today {...data} more={route.more} index={index} retryEditorial={retryEditorial} />
          : route.page === "week" ? <WeekPage index={index} week={route.week} retry={retryEditorial} />
          : route.page === "month" ? <section className="week-page">
            <LaneHeader title="이번 달" />
            <p>이번 달 호는 아직 발행하지 않습니다. <a href="#week">이번 주 보기 →</a></p>
          </section>
          : route.page === "archive" && route.lane ? <WeekArchive index={index} retry={retryEditorial} />
          : route.page === "archive" ? <Archive manifest={data.manifest} index={index} date={route.date} />
          : route.page === "tech" ? <TechPage research={data.manifest} index={index} detailKey={route.key} retryIndex={retryEditorial} />
          : <Explore result={index} research={data.manifest} retry={retryEditorial} filters={route.filters} onFilters={(filters) => {
            replaceExploreFilters(window.history, filters);
            setRoute({ page: "explore", filters });
          }} />)
          : !snapshot && route.page === "today" ? <TodayLoading /> : <section className="lead">
            <h1>{heading}</h1>
            {snapshot && "data" in snapshot
              ? <p>첫 브리핑을 기다리고 있습니다.</p>
              : snapshot ? <>
                <DataMessage resource={snapshot} />
                {route.page === "today" && <button type="button" onClick={() => retrySnapshot((value) => value + 1)}>다시 시도</button>}
              </> : <DataMessage resource={null} />}
          </section>}
      </main>
      {data && <Footer {...data} />}
    </SavedContext.Provider>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
