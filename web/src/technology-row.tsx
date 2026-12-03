import type { EditorialArchiveItemV1 } from "./lib/types.gen";

export function TechnologyRowText({ item }: { item: EditorialArchiveItemV1 }) {
  const relation = item.coverage_relation === "update" ? "업데이트"
    : item.coverage_relation === "rediscovery" ? "다시 소개" : null;
  return <>
    <h2>{item.headline}</h2>
    {item.summary && <p>{item.summary}</p>}
    <p>{item.category} · Radar <time dateTime={item.briefing_date}>{item.briefing_date}</time>
      {relation && ` · ${relation}`}
      {item.coverage_count > 1 && ` · 소개 ${item.coverage_count}회`}</p>
  </>;
}
