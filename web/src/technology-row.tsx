import { TIERS, TIER_LABELS } from "./lib/radar";
import type { EditorialArchiveItemV1 } from "./lib/types.gen";

export function TechnologyRowText({ item }: { item: EditorialArchiveItemV1 }) {
  const relation = item.coverage_relation === "update" ? "업데이트"
    : item.coverage_relation === "rediscovery" ? "다시 소개" : null;
  return (
    <>
      <h2>{item.headline}</h2>
      {item.summary && <p className="row-summary">{item.summary}</p>}
      <p className="row-meta">
        <span className="pill">{item.category}</span>
        {item.tier && <span className="pill subtle">{TIER_LABELS[TIERS.indexOf(item.tier)]}</span>}
        <span>Radar <time dateTime={item.briefing_date}>{item.briefing_date}</time></span>
        {relation && <span className={`pill relation-${item.coverage_relation}`}>{relation}</span>}
        {item.coverage_count > 1 && <span className="pill subtle">소개 {item.coverage_count}회</span>}
      </p>
    </>
  );
}
