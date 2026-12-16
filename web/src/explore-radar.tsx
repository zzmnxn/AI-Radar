import { useId, useState } from "react";
import type { ExploreFilters } from "./lib/archive";
import {
  RADAR_VIEW,
  RECENCY_RINGS,
  sectorArcPath,
  type ExploreRadarData,
  type RecencyFilter,
} from "./lib/explore-radar";

export function ExploreRadar({
  data,
  filters,
  recency,
  onFilters,
  onRecency,
}: {
  data: ExploreRadarData;
  filters: ExploreFilters;
  recency: RecencyFilter;
  onFilters: (filters: ExploreFilters) => void;
  onRecency: (recency: RecencyFilter) => void;
}) {
  const panelId = useId();
  const [open, setOpen] = useState(() =>
    typeof window !== "undefined" && typeof window.matchMedia === "function"
      ? !window.matchMedia("(max-width: 767px)").matches
      : true,
  );
  const [hoveredCategory, setHoveredCategory] = useState<string | null>(null);

  const activeCategory = filters.cat;
  const focusedCategory = hoveredCategory ?? (activeCategory || null);
  const focusedSector = focusedCategory
    ? data.sectors.find((sector) => sector.category === focusedCategory) ?? null
    : null;

  const toggleCategory = (category: string) => {
    onFilters({ ...filters, cat: activeCategory === category ? "" : category });
  };

  const bandBounds: ReadonlyArray<readonly [number, number]> = [
    [RADAR_VIEW.innerRadius, RADAR_VIEW.bands[0]],
    [RADAR_VIEW.bands[0], RADAR_VIEW.bands[1]],
    [RADAR_VIEW.bands[1], RADAR_VIEW.bands[2]],
  ];

  return (
    <section className="explore-radar-card" aria-label="분야 및 최신성 레이더 분포">
      <div className="explore-radar-head">
        <div className="explore-radar-title">
          <h2>분야 × 최신성 레이더</h2>
          <span className="explore-radar-meta">
            {data.anchorDate ? `기준 ${data.anchorDate} · ` : ""}
            {data.totalItems}건
          </span>
        </div>
        <button
          type="button"
          className="explore-radar-toggle"
          aria-expanded={open}
          aria-controls={panelId}
          onClick={() => setOpen((prev) => !prev)}
        >
          {open ? "접기" : "레이더 분포 보기"}
        </button>
      </div>

      {open && (
        <div id={panelId} className="explore-radar-body">
          <div className="explore-radar-canvas">
            <svg
              className="explore-radar-svg"
              viewBox={`0 0 ${RADAR_VIEW.width} ${RADAR_VIEW.height}`}
              role="group"
              aria-label="분야별 최신성 레이더"
            >
              {[2, 1, 0].map((ringIndex) => {
                const ring = RECENCY_RINGS[ringIndex];
                const [innerR, outerR] = bandBounds[ringIndex];
                const isRingActive = recency === ring.key;
                return (
                  <path
                    key={ring.key}
                    className={`radar-band radar-band-${ringIndex}${isRingActive ? " is-active" : ""}`}
                    d={sectorArcPath(Math.PI, 0, innerR, outerR)}
                  />
                );
              })}

              <line
                className="radar-axis"
                x1={RADAR_VIEW.cx - RADAR_VIEW.bands[2]}
                y1={RADAR_VIEW.cy}
                x2={RADAR_VIEW.cx + RADAR_VIEW.bands[2]}
                y2={RADAR_VIEW.cy}
              />

              <text
                className="radar-hub-count"
                x={RADAR_VIEW.cx}
                y={RADAR_VIEW.cy - 14}
                textAnchor="middle"
              >
                {data.totalItems}건
              </text>

              {data.sectors.map((sector) => {
                const isSelected = activeCategory === sector.category;
                const isHovered = hoveredCategory === sector.category;
                const isDimmed = Boolean(activeCategory) && !isSelected;
                const isEmpty = sector.total === 0;
                const sectorClass = [
                  "radar-sector",
                  isSelected ? "is-selected" : "",
                  isHovered ? "is-hovered" : "",
                  isDimmed ? "is-dimmed" : "",
                  isEmpty ? "is-empty" : "",
                ].filter(Boolean).join(" ");

                const ariaLabel = `${sector.category} 총 ${sector.total}건 (최근 7일 ${sector.rings[0]}건, 최근 30일 ${sector.rings[1]}건, 30일 이전 ${sector.rings[2]}건)`;

                return (
                  <g
                    key={sector.category}
                    className={sectorClass}
                    role="button"
                    tabIndex={0}
                    aria-pressed={isSelected}
                    aria-label={ariaLabel}
                    onClick={() => toggleCategory(sector.category)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter" || event.key === " ") {
                        event.preventDefault();
                        toggleCategory(sector.category);
                      }
                    }}
                    onMouseEnter={() => setHoveredCategory(sector.category)}
                    onMouseLeave={() => setHoveredCategory((prev) => (prev === sector.category ? null : prev))}
                    onFocus={() => setHoveredCategory(sector.category)}
                    onBlur={() => setHoveredCategory((prev) => (prev === sector.category ? null : prev))}
                  >
                    <path
                      className="radar-sector-wedge"
                      d={sectorArcPath(
                        sector.startAngle,
                        sector.endAngle,
                        RADAR_VIEW.innerRadius,
                        RADAR_VIEW.bands[2],
                      )}
                    />
                    {sector.bubbles.map((bubble) => bubble.count > 0 && (
                      <circle
                        key={bubble.key}
                        className={[
                          "radar-bubble",
                          `ring-${bubble.ring}`,
                          recency && recency !== bubble.key ? "is-ring-dimmed" : "",
                          recency === bubble.key ? "is-ring-active" : "",
                        ].filter(Boolean).join(" ")}
                        cx={bubble.cx}
                        cy={bubble.cy}
                        r={bubble.r}
                      >
                        <title>{`${sector.category} · ${RECENCY_RINGS[bubble.ring].label} ${bubble.count}건`}</title>
                      </circle>
                    ))}
                    <text
                      className="radar-sector-label"
                      x={sector.labelX}
                      y={sector.labelY}
                      textAnchor={sector.labelAnchor}
                      dominantBaseline="middle"
                    >
                      {sector.category}
                    </text>
                  </g>
                );
              })}

              {RECENCY_RINGS.map((ring, idx) => {
                const [innerR, outerR] = bandBounds[idx];
                const midR = (innerR + outerR) / 2;
                return (
                  <text
                    key={ring.key}
                    className={`radar-ring-label${recency === ring.key ? " is-active" : ""}`}
                    x={RADAR_VIEW.cx + midR}
                    y={RADAR_VIEW.cy + 13}
                    textAnchor="middle"
                  >
                    {ring.shortLabel}
                  </text>
                );
              })}
            </svg>
          </div>

          <p className="explore-radar-readout" aria-live="polite">
            {focusedSector ? (
              <>
                <strong>{focusedSector.category}</strong>
                {" · "}총 {focusedSector.total}건 (최근 7일 {focusedSector.rings[0]} · 30일 {focusedSector.rings[1]} · 이전 {focusedSector.rings[2]})
                {focusedSector.repeatCount > 0 ? ` · 업데이트·재소개 ${focusedSector.repeatCount}건` : ""}
              </>
            ) : (
              <>
                <strong>{filters.q.trim() ? "검색 일치 분포" : "전체 분포"}</strong>
                {" · "}총 {data.totalItems}건 (최근 7일 {data.ringTotals[0]} · 30일 {data.ringTotals[1]} · 이전 {data.ringTotals[2]})
                {" · "}섹터를 눌러 분류를 선택하세요
              </>
            )}
          </p>

          <div className="explore-radar-legend" role="group" aria-label="최신성 필터">
            <button
              type="button"
              className={`radar-pill${recency === "" ? " is-active" : ""}`}
              aria-pressed={recency === ""}
              onClick={() => onRecency("")}
            >
              전체 <span className="radar-pill-count">{data.totalItems}</span>
            </button>
            {RECENCY_RINGS.map((ring) => (
              <button
                key={ring.key}
                type="button"
                className={`radar-pill${recency === ring.key ? " is-active" : ""}`}
                aria-pressed={recency === ring.key}
                onClick={() => onRecency(recency === ring.key ? "" : ring.key)}
              >
                <span className={`radar-swatch ring-${ring.ring}`} aria-hidden="true" />
                {ring.label} <span className="radar-pill-count">{data.ringTotals[ring.ring]}</span>
              </button>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}
