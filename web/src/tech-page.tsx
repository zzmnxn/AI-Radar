import { useCallback, useEffect, useRef, useState } from "react";
import { Explanation, ResearchEvidence } from "./briefing";
import { loadBriefing } from "./lib/data";
import { SaveButton } from "./saved-page";
import { isoDay, techHash } from "./lib/archive";
import { loadEditorialTech, replaceTechnologyRoute, resolveTechnology, type EditorialIndex } from "./lib/editorial-data";
import { useResource, type Resource } from "./lib/resource";
import type { EditorialArchiveItemV1, EditorialTechV1, Manifest, ResearchCard } from "./lib/types.gen";

const labels = { first_coverage: "첫 소개", rediscovery: "다시 소개", update: "업데이트" };

function TechHeading({ children }: { children: string }) {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => heading.current?.focus(), [children]);
  return <h1 ref={heading} tabIndex={-1}>{children}</h1>;
}

export function TechMissing({ back = "#explore" }: { back?: string }) {
  return <section className="tech-page">
    <TechHeading>이 기술을 찾을 수 없어요</TechHeading>
    <p>주소가 바뀌었거나 더 이상 공개되지 않는 기술이에요.</p>
    <a href={back}>Explore에서 찾기 →</a>
  </section>;
}

export function TechContent({ item, detail, related = [], evidence, evidenceFailed }: {
  item: EditorialArchiveItemV1;
  detail: EditorialTechV1;
  evidence?: ResearchCard;
  evidenceFailed?: boolean;
  related?: { item: EditorialArchiveItemV1; label: string }[];
}) {
  const sources = [...new Set([detail.canonical_url, ...detail.sources])]
    .filter((url): url is string => !!url && /^https?:\/\//i.test(url));
  return <article className="tech-page">
    <a className="back-link" href="#explore">← Explore</a>
    <header className="tech-hero">
      <div className="story-badges">
        <span className="pill">{item.category}</span>
        {detail.articles.length > 1 && <span className="pill subtle">Radar 소개 {detail.articles.length}회</span>}
      </div>
      <div className="tech-title">
        <TechHeading>{detail.display_name}</TechHeading>
        <SaveButton id={item.technology_id} name={detail.display_name} />
      </div>
      {detail.summary ? <p className="tech-summary">{detail.summary.text}</p>
        : <p className="notice">아직 검증된 기능 설명이 없어요</p>}
    </header>
    <Explanation explanation={evidence?.explanation} />
    <section>
      <h2>Radar 소개 이력</h2>
      <ol className="tech-history">
        {[...detail.articles].reverse().map((entry) => <li key={entry.card_id}>
          <time dateTime={entry.date}>{entry.date}</time>
          <strong className={`pill relation-${entry.relation}`}>{labels[entry.relation]}</strong>
          {isoDay.test(entry.date) && <a href={`#archive/${entry.date}`}>이날 카드로 보기 →</a>}
        </li>)}
      </ol>
    </section>
    {related.length > 0 && <section>
      <h2>관련 기술</h2>
      <ul className="tech-related-list">{related.map(({ item, label }) => <li key={item.technology_id}>
        <a href={techHash(item.detail_key)}>{item.headline}</a>
        <span className="pill subtle">{label}</span>
      </li>)}</ul>
    </section>}
    {(sources.length > 0 || evidence || evidenceFailed) && <section>
      <h2>{detail.summary || evidence ? "근거와 원문" : "원문"}</h2>
      {evidence && <ResearchEvidence card={evidence} />}
      {evidenceFailed && <p role="status">원본 카드의 근거를 불러오지 못했어요.</p>}
      {sources.length > 0 && <ul className="source-links-list">{sources.map((url) => <li key={url}><a href={url} target="_blank" rel="noreferrer">{url}</a></li>)}</ul>}
    </section>}
  </article>;
}

export function TechPage({ index, detailKey, retryIndex, research }: {
  research: Manifest; index: Resource<EditorialIndex | null>; detailKey: string; retryIndex: () => void;
}) {
  const editorial = index && "data" in index ? index.data : undefined;
  const [attempt, retry] = useState(0);
  const read = useCallback(async (signal: AbortSignal) => {
    if (!detailKey) return { status: "missing" } as const;
    if (!editorial) return null;
    const { archive, manifest } = editorial;
    const item = await resolveTechnology(archive, detailKey);
    if (!item) return { status: "missing" } as const;
    const detail = await loadEditorialTech(manifest, item.detail_key, signal);
    if (detail.technology_id !== item.technology_id) throw new Error("Invalid Editorial technology ID");

    const related: { item: EditorialArchiveItemV1; label: string }[] = [];
    for (const relation of detail.related) {
      if (relation.status !== "verified" || (relation.type !== "related" && relation.type !== "alternative")) continue;
      const target = archive.items.find((candidate) => candidate.technology_id === relation.target_id
        || candidate.representative_card_id === relation.target_id);
      if (target && target !== item && !related.some((entry) => entry.item === target)) {
        related.push({ item: target, label: relation.type === "related" ? "관련" : "대체 도구" });
      }
      if (related.length === 3) break;
    }
    return { status: "ok", item, detail, related } as const;
  }, [editorial, detailKey, attempt]);
  const result = useResource(read);
  const data = result && "data" in result ? result.data : null;
  const canonical = data?.status === "ok" ? data.item.detail_key : null;
  useEffect(() => {
    if (canonical) replaceTechnologyRoute(window.history, detailKey, canonical);
  }, [canonical, detailKey]);

  const representative = data?.status === "ok" ? data.detail.articles.find(
    (article) => article.card_id === data.item.representative_card_id,
  ) : undefined;
  const readEvidence = useCallback(async (signal: AbortSignal) => {
    if (!representative || !research.published?.files[`briefings/${representative.date}.json`]) return undefined;
    const briefing = await loadBriefing(research, representative.date, signal);
    if (briefing.schema_version !== 2) return undefined;
    const card = briefing.cards.find((candidate) => candidate.card_id === representative.card_id);
    if (!card) throw new Error("Representative research card missing");
    return card;
  }, [representative, research]);
  const evidence = useResource(readEvidence);

  if (data?.status === "missing") return <TechMissing />;
  if (data?.status === "ok") return <TechContent key={data.item.detail_key} {...data}
    evidence={evidence && "data" in evidence ? evidence.data : undefined}
    evidenceFailed={!!evidence && "error" in evidence} />;
  const indexError = index && "error" in index;
  const failed = indexError || (result && "error" in result);
  return <section className="tech-page">
    <a className="back-link" href="#explore">← Explore</a>
    <h1>기술 상세</h1>
    <p role="status">{editorial === null ? "아직 공개된 기술 색인이 없어요."
      : failed ? "기술 상세를 불러오지 못했어요." : "불러오는 중입니다."}</p>
    {failed && <button type="button" onClick={indexError ? retryIndex : () => retry((value) => value + 1)}>다시 시도</button>}
    <p><a href="#briefings">날짜별 브리핑 보기 →</a></p>
  </section>;
}
