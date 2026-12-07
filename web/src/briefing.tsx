import { useState } from "react";
import { Blocks } from "./blocks/blocks";
import type { AnyBriefing } from "./lib/data";
import { byImportance, cardRing, layout, RING_LABELS, SIZE, TIER_LABELS, TIERS, type Dot, type Ring } from "./lib/radar";
import { parseInline } from "./lib/text";
import type { Access, Briefing, BriefingV2, Card, CardClaim, ResearchCard, ResearchExplanation } from "./lib/types.gen";

const availability: Record<Card["availability"], string> = {
  available: "이용 가능", beta: "베타", preview: "프리뷰", research: "연구",
  announced: "발표", unknown: "미확인",
};
const access: Record<Access["type"], string> = {
  open: "공개", signup: "가입 필요", waitlist: "대기 명단", paid: "유료",
  enterprise: "기업용", region_limited: "지역 제한", api_only: "API 전용", unknown: "미확인",
};
const labels = {
  what: "무엇이 바뀌었나", why: "왜 중요한가", how: "어떻게 쓰나",
  availability: "이용 단계", access: "접근 조건",
};

export const dateTime = new Intl.DateTimeFormat("ko-KR", {
  timeZone: "Asia/Seoul", year: "numeric", month: "short", day: "numeric",
  hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});

const FIRST_ISSUE = Date.UTC(2026, 10, 18);
export function issueNumber(date: string) {
  const days = Math.round((Date.parse(`${date}T00:00:00Z`) - FIRST_ISSUE) / 86_400_000);
  return Math.max(days + 1, 1);
}

function safeLink(url: string) {
  return /^https?:\/\//i.test(url) ? url : undefined;
}

export function Text({ sentence, claims, onCite }: {
  sentence: string;
  claims?: CardClaim[];
  onCite?: (claimIds: string[]) => void;
}) {
  const claimOrder = new Map((claims ?? []).map((claim, index) => [claim.claim_id, index + 1]));
  return <>{parseInline(sentence).map((part, i) => {
    if (part.kind === "code") return <code key={i}>{part.text}</code>;
    if (part.kind === "cite") {
      const firstKnown = part.claimIds.find((id) => claimOrder.has(id));
      const label = firstKnown ? claimOrder.get(firstKnown) : undefined;
      if (!label) return null;
      return onCite ? (
        <button key={i} type="button" className="cite-btn" aria-label={`근거 ${label} 보기`}
          onClick={() => onCite(part.claimIds)}>{label}</button>
      ) : (
        <sup key={i} className="cite-sup">[{label}]</sup>
      );
    }
    return part.text;
  })}</>;
}

function Sentences({ items }: { items: string[] }) {
  return <>{items.map((sentence, i) => <p key={i}><Text sentence={sentence} /></p>)}</>;
}

const no = (index: number) => String(index + 1);

export function Radar({ cards, emerging, active, onPick, compact = false }: {
  cards: (Dot & { card_id: string; category: string })[]; emerging: Briefing["emerging"]; active?: string | null; onPick?: (id: string) => void; compact?: boolean;
}) {
  const { blips, emerging: marks } = layout(cards, emerging.length);
  const ringLabels = cards.some((card) => card.tier) ? TIER_LABELS : RING_LABELS;
  const { width, cx, cy, bands } = SIZE;
  return (
    <svg className={compact ? "radar compact" : "radar"} viewBox={`-8 -8 ${width + 16} ${width + 16}`} aria-hidden="true">
      <circle className="dial-rim" cx={cx} cy={cy} r={152} />
      {[...bands].reverse().map((r, i) => (
        <circle key={r} className={`band band-${2 - i}`} cx={cx} cy={cy} r={r} />
      ))}
      <line className="axis" x1={cx - bands[2]} y1={cy} x2={cx + bands[2]} y2={cy} />
      <line className="axis" x1={cx} y1={cy - bands[2]} x2={cx} y2={cy + bands[2]} />
      {ringLabels.map((label, ring) => (
        <text key={label} className="ring-label" x={cx} y={cy + (ring ? (bands[ring - 1] + bands[ring]) / 2 : bands[0] / 2)} textAnchor="middle">{label}</text>
      ))}
      {marks.map((p, i) => (
        <path key={emerging[i].tag} className={`mark ${emerging[i].kind}`} d={`M ${p.x} ${p.y - 6} l 6 10 h -12 z`}>
          <title>{emerging[i].tag}</title>
        </path>
      ))}
      {cards.map((card, i) => (
        <g key={card.card_id} className={`blip ring-${cardRing(card)}${active === card.card_id ? " active" : ""}`}
          onClick={onPick && (() => onPick(card.card_id))}>
          <circle cx={blips[i].x} cy={blips[i].y} r={active === card.card_id ? 11 : 9} />
          <text x={blips[i].x} y={blips[i].y + 3.5} textAnchor="middle">{no(i)}</text>
        </g>
      ))}
    </svg>
  );
}

function Item({ card, index, open, onToggle, onHover }: {
  card: Card; index: number; open: boolean; onToggle: (open: boolean) => void; onHover: (on: boolean) => void;
}) {
  const ring: Ring = cardRing(card);
  const claims = card.verification_summary.claims;
  const [why, ...moreWhy] = card.why;
  return (
    <li className={`item ring-${ring}`} id={card.card_id}
      onMouseEnter={() => onHover(true)} onMouseLeave={() => onHover(false)}>
      <details open={open} onToggle={(event) => onToggle(event.currentTarget.open)}>
        <summary>
          <span className="item-no">{String(index + 1).padStart(2, "0")}</span>
          <span className="item-head">
            <span className="item-category">{card.category}</span>
            <span className="item-title">{card.title_ko}{card.update_of && <span className="update"> 업데이트</span>}</span>
            {card.what[0] && <span className="item-what"><Text sentence={card.what[0]} /></span>}

          </span>
        </summary>
        <div className="item-body">
          <p className="metadata">
            <span>{card.category}</span>
            {card.sources.map((source) => <span key={source.url}>{source.org}</span>)}
            {card.published_at && <time dateTime={card.published_at}>{dateTime.format(new Date(card.published_at))}</time>}
            {card.availability !== "unknown" && <span className="badge">{availability[card.availability]}</span>}
            {card.access.type !== "unknown" && <span className="badge access">{access[card.access.type]}</span>}
          </p>
          {card.what.length > 1 && <Sentences items={card.what.slice(1)} />}
          {why && <div className="item-why-full">
            <b>{labels.why}</b><Sentences items={[why, ...moreWhy]} />
          </div>}
          <p className="sources">
            {card.sources.map((source) => (
              <a key={source.url} href={safeLink(source.url)} target="_blank" rel="noreferrer">
                {card.sources.length > 1 ? `${source.org} 원문` : "원문 보기"} <span aria-hidden="true">↗</span>
              </a>
            ))}
          </p>
          <details className="more">
            <summary>사용법 · 인용 근거 {claims.length}개</summary>
            <dl>
              <dt>{labels.how}</dt>
              <dd>{card.how.length ? <Sentences items={card.how} /> : <p className="muted">사용법 근거 부족. 원문을 참고하세요.</p>}</dd>
              {!!claims.length && <><dt>인용 근거</dt><dd>
                {claims.map((claim, i) => (
                  <blockquote key={i}>
                    <a href={safeLink(claim.evidence_url)}>{labels[claim.role]}</a> {claim.evidence_quote}
                  </blockquote>
                ))}
                {card.verification_summary.uncertainty && <p className="muted">{card.verification_summary.uncertainty}</p>}
              </dd></>}
              {!!card.tags.length && <><dt>태그</dt><dd className="tags">{card.tags.map((tag) => <span key={tag}>#{tag}</span>)}</dd></>}
            </dl>
          </details>
        </div>
      </details>
    </li>
  );
}

const agents: Record<string, string> = { chatgpt_scheduled: "GPT", claude_scheduled: "Claude" };
const claimStatus = { supported: "원문 확인", partial: "일부 확인", community_unverified: "커뮤니티 · 미검증" };
const tierTitles = { must_know: "꼭 알아야 할 것", worth_trying: "직접 써볼 것", worth_watching: "지켜볼 것" };

const run = (item: { agent: string; slot: string }) => `${agents[item.agent] ?? item.agent} ${item.slot}`;

type ItemState = { open: boolean; onToggle: (open: boolean) => void; onHover: (on: boolean) => void };

const explanationFields = [
  ["what_is", "이게 뭔가요"],
  ["how_it_works", "어떻게 동작하나요"],
  ["difference", "기존·대안과 무엇이 다른가요"],
  ["try_it", "써보는 법"],
  ["limits", "한계"],
] as const;

export function Explanation({ explanation }: { explanation?: ResearchExplanation | null }) {
  if (!explanation) return null;
  const fields = explanationFields.map(([key, label]) => ({ label, text: explanation[key]?.trim() }));
  const filled = fields.filter((field): field is { label: typeof field.label; text: string } =>
    !!field.text && field.text !== "확인 안 됨");
  if (!filled.length) return null;
  const missing = fields.filter((field) => !filled.some(({ label }) => label === field.label)).map(({ label }) => label);
  return <section className="tech-explanation" aria-label="이해하기">
    <h2>이해하기</h2>
    <p className="unverified-label">AI 정리 · 원문 확인 안 됨</p>
    <dl>{filled.map(({ label, text }) => <div key={label}>
      <dt>{label}</dt><dd><Text sentence={text} /></dd>
    </div>)}</dl>
    {missing.length > 0 && <p className="muted">확인 안 됨: {missing.join(", ")}</p>}
  </section>;
}

export function ResearchEvidence({ card }: { card: ResearchCard }) {
  const sentences = (items: ResearchCard["what"]) => <Sentences items={items.map((item) => item.text)} />;
  return <>
    {card.published_at && <p className="metadata"><time dateTime={card.published_at}>{dateTime.format(new Date(card.published_at))}</time></p>}
    {card.what.length > 1 && sentences(card.what.slice(1))}
    {!!card.why.length && <div className="item-why-full"><b>{labels.why}</b>{sentences(card.why)}</div>}
    {!!card.how.length && <div className="item-why-full"><b>{labels.how}</b>{sentences(card.how)}</div>}
    <Blocks blocks={card.blocks ?? []} />
    {(card.detail || !!card.detail_blocks?.length || !!card.constraints?.length) && (
      <section className="unverified" aria-label="AI 정리, 원문 확인 안 됨">
        <p className="unverified-label">AI 정리 · 원문 확인 안 됨</p>
        <Blocks blocks={card.detail_blocks ?? []} />
        {!!card.constraints?.length && <><b>주의할 조건</b><ul>{card.constraints.map((text, i) => <li key={i}><Text sentence={text} /></li>)}</ul></>}
        {card.detail && <details className="background"><summary>배경 더 읽기</summary><p><Text sentence={card.detail} /></p></details>}
      </section>
    )}
    <p className="sources">
      {card.sources.map((source) => (
        <a key={source.url} href={safeLink(source.url)} target="_blank" rel="noreferrer">
          {source.title} <span aria-hidden="true">↗</span>
        </a>
      ))}
    </p>
    <details className="more">
      <summary>자세히 · 인용 근거 {card.claims.length}개</summary>
      <dl>
        <dt>인용 근거</dt>
        <dd>{card.claims.map((claim) => (
          <blockquote key={claim.claim_id}>
            <a href={safeLink(claim.url)} target="_blank" rel="noreferrer">{claimStatus[claim.status]}</a> {claim.quote}
          </blockquote>
        ))}</dd>
        {!!card.tags.length && <><dt>태그</dt><dd className="tags">{card.tags.map((tag) => <span key={tag}>#{tag}</span>)}</dd></>}
      </dl>
    </details>
  </>;
}

function ResearchItem({ card, index, open, onToggle, onHover, actions }: ItemState & {
  card: ResearchCard; index: number; actions?: React.ReactNode;
}) {
  return (
    <li className={`item ring-${cardRing(card)}`} id={card.card_id}
      onMouseEnter={() => onHover(true)} onMouseLeave={() => onHover(false)}>
      <details open={open} onToggle={(event) => onToggle(event.currentTarget.open)}>
        <summary>
          <span className="item-no">{String(index + 1).padStart(2, "0")}</span>
          <span className="item-head">
            <span className="item-category">{card.category}</span>
            <span className="item-title">{card.title_ko}{card.update_of && <span className="update"> 업데이트</span>}</span>
            <span className="item-what"><Text sentence={card.what[0].text} /></span>
            <span className="item-facts">
              {[...new Set(card.found_by.map((item) => agents[item.agent] ?? item.agent))].map((name) => <span key={name}>{name}</span>)}
              {card.verification === "community" && <span>커뮤니티 주장 · 원문 미검증</span>}
              {card.verification === "partial" && <span>일부만 확인</span>}
            </span>
          </span>
        </summary>
        <div className="item-body">
          <ResearchEvidence card={card} />
        </div>
      </details>
      {actions && <div className="research-actions">{actions}</div>}
    </li>
  );
}

function CoverageNotice({ coverage }: { coverage: BriefingV2["coverage"] }) {
  const { missing, incomplete, rejected_rows: rejected } = coverage;
  if (!missing.length && !incomplete.length && !rejected) return null;
  return (
    <p className="notice coverage" role="status">
      <strong>리서치 실행 {coverage.runs_expected}개 중 {coverage.runs_seen}개 반영</strong>
      {!!missing.length && <span>누락 {missing.map(run).join(", ")}</span>}
      {!!incomplete.length && <span>미완료 {incomplete.map(run).join(", ")}</span>}
      {!!rejected && <span>형식 오류 {rejected}건 제외</span>}
    </p>
  );
}

export function Edition({ briefing, success, archived = false, researchActions }: {
  briefing: AnyBriefing; success?: string; archived?: boolean; researchActions?: (id: string) => React.ReactNode;
}) {
  const cards: (Card | ResearchCard)[] = byImportance<Card | ResearchCard>(briefing.cards);
  const [opened, setOpened] = useState<Set<string>>(() => new Set());
  const [hovered, setHovered] = useState<string | null>(null);
  const [concept, setConcept] = useState<string | null>(null);
  const toggle = (id: string, open: boolean) => setOpened((prev) => {
    if (prev.has(id) === open) return prev;
    const next = new Set(prev);
    if (open) next.add(id); else next.delete(id);
    return next;
  });
  const pick = (id: string) => {
    toggle(id, true);
    document.getElementById(id)?.scrollIntoView({ block: "nearest" });
  };
  const active = hovered ?? [...opened].at(-1) ?? null;
  const itemState = (id: string): ItemState => ({
    open: opened.has(id),
    onToggle: (open) => toggle(id, open),
    onHover: (on) => setHovered(on ? id : null),
  });
  const heading = archived ? "이날 포착된 소식" : "오늘 포착된 소식";
  const sections = briefing.schema_version === 2
    ? TIERS.map((tier) => ({ key: tier as string, title: tierTitles[tier], members: cards.filter((card) => "tier" in card && card.tier === tier) }))
      .filter((section) => section.members.length)
    : [{ key: "all", title: heading, members: cards }].filter((section) => section.members.length);
  const selectedConcept = briefing.emerging.find((item) => item.tag === concept);

  return (
    <section className="snapshot">
      <header className="edition-cover">
        <h1>{archived ? "지난 AI 레이더" : "오늘의 AI 레이더"}</h1>
        <div className="edition-line">
          <time dateTime={briefing.date}>{briefing.date.replaceAll("-", ".")}</time>
          <span className="issue">No.{issueNumber(briefing.date)}</span>
        </div>
      </header>
      <div className="reading-spread">
        <aside className="scope-column" aria-label="브리핑 레이더">
          <div className="cover-scope"><Radar cards={cards} emerging={briefing.emerging} active={active} onPick={pick} /></div>
          <div className="scope-caption">
            {!!cards.length && <p>중심에 가까울수록 중요한 소식입니다.<br />번호를 눌러 기사를 펼쳐보세요.</p>}
            {success && <small>업데이트 {success}</small>}
          </div>
        </aside>
        <div className="reading-column">
      {briefing.schema_version === 2 && <CoverageNotice coverage={briefing.coverage} />}
      {briefing.schema_version === 2 && !cards.length && <p className="muted">{briefing.headline_ko}</p>}
      {sections.map((section) => <section className="signal-list" key={section.key}>
        <div className="signals-heading"><div><span>DAILY SIGNALS</span><h2>{section.title}</h2></div><span>{section.members.length}건 · 중요도순</span></div>
        <ol className="items" aria-label={section.title}>
          {section.members.map((card) => "tier" in card
            ? <ResearchItem key={card.card_id} card={card} actions={researchActions?.(card.card_id)} index={cards.indexOf(card)} {...itemState(card.card_id)} />
            : <Item key={card.card_id} card={card} index={cards.indexOf(card)} {...itemState(card.card_id)} />)}
        </ol>
      </section>)}
      {!!briefing.emerging.length && <div className="concepts">
        <span className="concepts-label">▲ 떠오르는 개념</span>
        {briefing.emerging.map((item) => (
          <button type="button" key={item.tag} className={`chip ${item.kind}`} aria-expanded={concept === item.tag}
            onClick={() => setConcept(concept === item.tag ? null : item.tag)}>{item.tag}</button>
        ))}
        {selectedConcept && <div className="concept-details"><p className="concept-reason">{selectedConcept.reason_ko}</p>
          {selectedConcept.sources?.length ? <ul>{selectedConcept.sources.map((source) => {
            const related = cards.find((card) => card.event_id === source.event_id);
            return <li key={source.event_id}><a href={safeLink(source.url)} target="_blank" rel="noreferrer">{source.title} ↗</a><span> {source.org}{source.published_at ? ` · ${dateTime.format(new Date(source.published_at))}` : ""}</span>{related && <button type="button" onClick={() => pick(related.card_id)}>브리핑 보기</button>}</li>;
          })}</ul> : <p className="muted">이 브리핑에는 관련 자료가 저장되어 있지 않습니다.</p>}
        </div>}
      </div>}
        {briefing.schema_version !== 2 && <p className="lead-note">원본 {briefing.counts.raw.toLocaleString("ko-KR")}건 중 {briefing.counts.analyzed.toLocaleString("ko-KR")}건을 평가해 {briefing.counts.selected}건을 골랐습니다.</p>}
        </div>
      </div>
    </section>
  );
}
