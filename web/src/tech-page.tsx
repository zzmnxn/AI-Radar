import { useCallback, useEffect, useRef, useState } from "react";
import { isoDay, techHash } from "./lib/archive";
import { loadEditorial, loadEditorialArchive, loadEditorialTech, replaceTechnologyRoute, resolveTechnology } from "./lib/editorial-data";
import { useResource } from "./lib/resource";
import type { EditorialArchiveItemV1, EditorialTechV1, Manifest } from "./lib/types.gen";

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

export function TechContent({ item, detail, related = [] }: {
  item: EditorialArchiveItemV1;
  detail: EditorialTechV1;
  related?: { item: EditorialArchiveItemV1; label: string }[];
}) {
  const sources = [...new Set([detail.canonical_url, ...detail.sources])]
    .filter((url): url is string => !!url && /^https?:\/\//i.test(url));
  return <article className="tech-page">
    <a href="#explore">← Explore</a>
    <p className="muted tech-category">{item.category}</p>
    <TechHeading>{detail.display_name}</TechHeading>
    {detail.summary ? <p className="tech-summary">{detail.summary.text}</p>
      : <p className="notice">아직 검증된 기능 설명이 없어요</p>}
    <section>
      <h2>Radar 소개 이력</h2>
      <ol className="tech-history">
        {[...detail.articles].reverse().map((entry) => <li key={entry.card_id}>
          <time dateTime={entry.date}>{entry.date}</time>
          <strong>{labels[entry.relation]}</strong>
          {isoDay.test(entry.date) && <a href={`#archive/${entry.date}`}>원본 브리핑 →</a>}
        </li>)}
      </ol>
    </section>
    {related.length > 0 && <section>
      <h2>관련 기술</h2>
      <ul>{related.map(({ item, label }) => <li key={item.technology_id}>
        <a href={techHash(item.detail_key)}>{item.headline}</a> · {label}
      </li>)}</ul>
    </section>}
    {sources.length > 0 && <section>
      <h2>{detail.summary ? "근거와 원문" : "원문"}</h2>
      <ul>{sources.map((url) => <li key={url}><a href={url} target="_blank" rel="noreferrer">{url}</a></li>)}</ul>
    </section>}
  </article>;
}

export function TechPage({ manifest, detailKey }: { manifest: Manifest; detailKey: string }) {
  const [attempt, retry] = useState(0);
  const read = useCallback(async (signal: AbortSignal) => {
    if (!detailKey) return { status: "missing" } as const;
    const snapshot = await loadEditorial(manifest, signal);
    if (snapshot.status === "invalid") throw new Error("Invalid Editorial snapshot");
    if (snapshot.status !== "ok") return { status: "not_published" } as const;

    const archive = await loadEditorialArchive(snapshot.manifest, signal);
    const item = await resolveTechnology(archive, detailKey);
    if (!item) return { status: "missing" } as const;
    const detail = await loadEditorialTech(snapshot.manifest, item.detail_key, signal);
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
  }, [manifest, detailKey, attempt]);
  const result = useResource(read);
  const data = result && "data" in result ? result.data : null;
  const canonical = data?.status === "ok" ? data.item.detail_key : null;
  useEffect(() => {
    if (canonical) replaceTechnologyRoute(window.history, detailKey, canonical);
  }, [canonical, detailKey]);

  if (data?.status === "missing") return <TechMissing />;
  if (data?.status === "ok") return <TechContent key={data.item.detail_key} {...data} />;
  return <section className="tech-page">
    <a href="#explore">← Explore</a>
    <h1>기술 상세</h1>
    <p role="status">{data?.status === "not_published" ? "아직 공개된 기술 색인이 없어요."
      : result ? "기술 상세를 불러오지 못했어요." : "불러오는 중입니다."}</p>
    {result && "error" in result && <button type="button" onClick={() => retry((value) => value + 1)}>다시 시도</button>}
    <p><a href="#archive">날짜별 브리핑 보기 →</a></p>
  </section>;
}
