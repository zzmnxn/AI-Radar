import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { DataMessage } from "./archive-page";
import { dateTime, Text } from "./briefing";
import { LaneHeader } from "./lane-header";
import { SaveButton } from "./saved-page";
import { fallbackReasons } from "./today-stories";
import { techHash } from "./lib/archive";
import { loadEditorialWeekly, technologyFor, weeklyEditions, type EditorialIndex } from "./lib/editorial-data";
import { useResource, type Resource } from "./lib/resource";
import type { EditionWeeklyV1, EditorialArchiveV1, WeeklyDigestV1, WeeklyPickV1, WeeklyResurgingV1 } from "./lib/types.gen";

const number = new Intl.NumberFormat("ko-KR");
const signed = (value: number) => `${value > 0 ? "+" : ""}${number.format(value)}`;
const shortDay = (day: string) => day.slice(5).replace("-", ".");

function webUrl(url?: string | null) {
  return url && /^https?:\/\//i.test(url) ? new URL(url) : null;
}

function repository(url: URL | null) {
  return url?.hostname === "github.com" ? url.pathname.split("/").slice(1, 3).join("/") : null;
}

function Sparkline({ values, days }: { values: number[]; days: number }) {
  if (values.length < 3) return null;
  const low = Math.min(...values);
  const span = Math.max(...values) - low || 1;
  const points = values.map((value, i) =>
    `${(2 + (i * 92) / (values.length - 1)).toFixed(1)},${(22 - ((value - low) * 20) / span).toFixed(1)}`).join(" ");
  return <svg className="sparkline" viewBox="0 0 96 24" width="96" height="24" role="img"
    aria-label={`${days}일 동안 별 ${number.format(values[0])}개에서 ${number.format(values[values.length - 1])}개로`}>
    <polyline points={points} fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
  </svg>;
}

function CopyCommand({ command }: { command: string }) {
  const code = useRef<HTMLElement>(null);
  const [message, setMessage] = useState("");
  async function copy() {
    try {
      await navigator.clipboard.writeText(command);
      setMessage("복사됨");
      setTimeout(() => setMessage(""), 2000);
    } catch {
      if (code.current) window.getSelection()?.selectAllChildren(code.current);
      setMessage("직접 복사하세요");
    }
  }
  return <div className="copy-command">
    <code ref={code} tabIndex={0}>{command}</code>
    <button type="button" onClick={copy} aria-label="설치 명령 복사">{message || "복사"}</button>
    <span className="sr-only" role="status">{message}</span>
  </div>;
}

function Reason({ label, text }: { label: string; text?: string | null }) {
  return text ? <div className="qa-block">
    <span className="qa-label">{label} · AI 판단</span>
    <p>{text}</p>
  </div> : null;
}

function RisingCard({ pick, archive }: { pick: WeeklyPickV1; archive: EditorialArchiveV1 }) {
  const item = technologyFor(archive, pick.card_id, pick.url);
  const url = webUrl(pick.url);
  const name = pick.title ?? item?.headline ?? pick.card_id;
  return <li className="week-card">
    <div className="week-tool">
      <div>
        <h3><Text sentence={name} /></h3>
        {url && <a className="week-repo" href={url.href} target="_blank" rel="noreferrer">
          {repository(url) ?? url.hostname} <span aria-hidden="true">↗</span></a>}
        {pick.what && <p><Text sentence={pick.what} /></p>}
      </div>
      {pick.stars != null && <p className="week-stars">
        {pick.delta_7d != null && <strong>별 {signed(pick.delta_7d)}
          {pick.delta_days && <small> {pick.delta_days}일간</small>}</strong>}
        <Sparkline values={pick.star_history ?? []} days={pick.delta_days ?? 7} />
        <span className="muted">현재 {number.format(pick.stars)}</span>
      </p>}
    </div>
    {pick.try_command && <CopyCommand command={pick.try_command} />}
    <Reason label="써볼 이유" text={pick.reason} />
    {(pick.reappear || pick.suspect) && <p className="week-labels">
      {pick.reappear && <span className="pill subtle">지난번 소개 이후 급상승</span>}
      {pick.suspect && <span className="pill warn">별 증가 확인 필요</span>}
    </p>}
    {item && <div className="week-actions">
      <a className="tech-link" href={techHash(item.detail_key)}>기술 상세 →</a>
      <SaveButton id={item.technology_id} name={item.headline} />
    </div>}
  </li>;
}

function DiscussedReason({ text }: { text: string }) {
  const paragraph = useRef<HTMLParagraphElement>(null);
  const [expanded, setExpanded] = useState(false);
  const [clipped, setClipped] = useState(false);
  useEffect(() => {
    const node = paragraph.current;
    if (!node || expanded) return;
    const observer = new ResizeObserver(() => setClipped(node.scrollHeight > node.clientHeight));
    observer.observe(node);
    return () => observer.disconnect();
  }, [expanded, text]);

  return <div className="qa-block week-discussed-reason">
    <span className="qa-label">왜 골랐나요 · AI 판단</span>
    <p ref={paragraph} className={expanded ? undefined : "week-discussed-preview"}>{text}</p>
    {clipped && <button type="button" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
      {expanded ? "접기" : "이유 더 보기"}
    </button>}
  </div>;
}

function DiscussedRow({ pick, archive }: { pick: WeeklyPickV1; archive: EditorialArchiveV1 }) {
  const item = technologyFor(archive, pick.card_id, pick.url);
  const url = webUrl(pick.url);
  const name = pick.title ?? item?.headline ?? pick.card_id;
  return <li className="week-discussed-row">
    {pick.hn_points != null && <div className="week-discussed-score">
      <strong>{number.format(pick.hn_points)}점</strong> Hacker News
    </div>}
    <div className="week-discussed-body">
      <h3>{url ? <a className="row-title" href={url.href} target="_blank" rel="noreferrer">
        <Text sentence={name} /> <span aria-hidden="true">↗</span>
      </a> : <Text sentence={name} />}</h3>
      {url && <span className="week-discussed-domain">{url.hostname.replace(/^www\./, "")}</span>}
      {pick.reason && <DiscussedReason text={pick.reason} />}
      {item && <div className="week-actions">
        <a className="tech-link" href={techHash(item.detail_key)}>기술 상세 →</a>
        <SaveButton id={item.technology_id} name={item.headline} />
      </div>}
    </div>
  </li>;
}

const SPOTLIGHT_LIMIT = 6;
const SPOTLIGHT_CHANGES = 3;
const MULTI_VISIBLE = 6;
const SINGLE_VISIBLE = 10;

function splitProductName(product: string): { title: string; repo: string | null } {
  const trimmed = product.trim();
  const match = /^([^/\s]+)\/([^/\s]+)$/.exec(trimmed);
  if (!match) return { title: trimmed, repo: null };
  return { title: match[2], repo: `${match[1]}/${match[2]}` };
}

function sourceLabel(rawUrl: string): string {
  const parsed = webUrl(rawUrl);
  if (!parsed) return "원문";
  if (parsed.hostname === "github.com") {
    const release = /\/releases\/tag\/([^/?#]+)/.exec(parsed.pathname);
    if (release) {
      try { return decodeURIComponent(release[1]); } catch { return release[1]; }
    }
    const advisory = /\/security\/advisories\/([^/?#]+)/.exec(parsed.pathname);
    if (advisory) return advisory[1];
  }
  return parsed.hostname.replace(/^www\./, "");
}

function partitionDigest(groups: WeeklyDigestV1[]) {
  const sorted = [...groups].sort((a, b) =>
    (b.changes?.length ?? 0) - (a.changes?.length ?? 0) ||
    b.card_ids.length - a.card_ids.length
  );
  const multi = sorted.filter((group) => (group.changes?.length ?? 0) >= 2);
  const singles = sorted.filter((group) => (group.changes?.length ?? 0) < 2);
  return {
    spotlight: multi.slice(0, SPOTLIGHT_LIMIT),
    moreMulti: multi.slice(SPOTLIGHT_LIMIT),
    singles,
  };
}

function ProductTitle({ product }: { product: string }) {
  const { title, repo } = splitProductName(product);
  return <span className="digest-name">
    <strong>{title}</strong>
    {repo && <span className="digest-repo">{repo}</span>}
  </span>;
}

function DigestSources({ urls }: { urls?: string[] }) {
  const links = [...new Set(urls)].filter((url) => webUrl(url));
  if (!links.length) return null;
  if (links.length === 1) return <a className="digest-link" href={links[0]} target="_blank" rel="noreferrer">
    {sourceLabel(links[0])} <span aria-hidden="true">↗</span>
  </a>;

  return <details className="digest-sources">
    <summary>원문 {number.format(links.length)}개</summary>
    <ol>
      {links.map((url) => {
        const { hostname, pathname, hash } = new URL(url);
        const label = sourceLabel(url);
        const path = label === hostname.replace(/^www\./, "") ? pathname + hash : label;
        return <li key={url}><a className="digest-link" href={url} target="_blank" rel="noreferrer">
          <span>{hostname}</span> {path} <span aria-hidden="true">↗</span>
        </a></li>;
      })}
    </ol>
  </details>;
}

function SpotlightDigestCard({ group }: { group: WeeklyDigestV1 }) {
  const changes = group.changes ?? [];
  const preview = changes.slice(0, SPOTLIGHT_CHANGES);
  const rest = changes.slice(SPOTLIGHT_CHANGES);
  const [expanded, setExpanded] = useState(false);

  return <li className="digest-card">
    <div className="digest-card-head">
      <ProductTitle product={group.product} />
      <span className="pill subtle digest-count">변경 {number.format(changes.length)}건</span>
    </div>
    {group.summary && <p className="digest-ai">
      <span className="digest-ai-badge">AI 판단</span>
      <span>{group.summary}</span>
    </p>}
    {preview.length > 0 && <ul className="digest-bullets">
      {preview.map((change, i) => <li key={i}><Text sentence={change} /></li>)}
    </ul>}
    {rest.length > 0 && <details className="digest-card-more"
      onToggle={(event) => setExpanded(event.currentTarget.open)}>
      <summary>{expanded ? `나머지 ${number.format(rest.length)}건 접기` : `나머지 ${number.format(rest.length)}건 더 보기`}</summary>
      <ul className="digest-bullets">
        {rest.map((change, i) => <li key={i}><Text sentence={change} /></li>)}
      </ul>
    </details>}
    <DigestSources urls={group.urls} />
  </li>;
}

function ResurgingRow({ tool, archive }: { tool: WeeklyResurgingV1; archive: EditorialArchiveV1 }) {
  const url = `https://github.com/${tool.repo}`;
  const item = technologyFor(archive, tool.card_id, url);
  return <li className="week-discussed-row">
    <div className="week-discussed-body">
      <h3><a className="row-title" href={url} target="_blank" rel="noreferrer">
        <Text sentence={tool.title} /> <span aria-hidden="true">↗</span>
      </a></h3>
      <span className="week-discussed-domain">{tool.repo}</span>
      <p className="row-meta">
        <span>처음 소개 {tool.first_seen.slice(5).replace("-", "/")}</span>
        <span>· 별 {tool.stars_then != null && `${number.format(tool.stars_then)} → `}{number.format(tool.stars)}</span>
        <span>· 지난 7일 {signed(tool.delta_7d)} (전주 {signed(tool.prev_delta_7d)})</span>
      </p>
      {item && <div className="week-actions">
        <a className="tech-link" href={techHash(item.detail_key)}>기술 상세 →</a>
        <SaveButton id={item.technology_id} name={item.headline} />
      </div>}
    </div>
  </li>;
}

function ProductDigest({ group }: { group: WeeklyDigestV1 }) {
  const changes = group.changes ?? [];
  return <details className="week-digest">
    <summary>
      <span className="digest-summary-wrap">
        <span className="digest-summary-head">
          <ProductTitle product={group.product} />
          <span className="pill subtle digest-count">변경 {number.format(changes.length)}건</span>
        </span>
        {group.summary ? <span className="digest-summary">
          <span className="digest-ai-badge">AI 판단</span>{group.summary}
        </span> : changes[0] && <span className="digest-summary"><Text sentence={changes[0]} /></span>}
      </span>
    </summary>
    <div className="digest-detail-body">
      <ul className="digest-bullets">{changes.map((change, i) => <li key={i}><Text sentence={change} /></li>)}</ul>
      <DigestSources urls={group.urls} />
    </div>
  </details>;
}

function SingleDigestRow({ group }: { group: WeeklyDigestV1 }) {
  const changes = group.changes ?? [];
  return <li className="digest-single">
    <div className="digest-single-head">
      <ProductTitle product={group.product} />
      <DigestSources urls={group.urls} />
    </div>
    {changes[0] && <p className="digest-single-change"><Text sentence={changes[0]} /></p>}
    {group.summary && <p className="digest-ai">
      <span className="digest-ai-badge">AI 판단</span>
      <span>{group.summary}</span>
    </p>}
  </li>;
}

function DigestFold({ count, label, children }: { count: number; label: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return <details className="digest-fold" onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary>{open ? `${label} 접기` : `${label} ${number.format(count)}개 더 보기`}</summary>
    {children}
  </details>;
}

function DigestSection({ digest }: { digest: WeeklyDigestV1[] }) {
  if (!digest.length) return <p>이번 주에 소개할 제품 변경 사항이 없습니다.</p>;
  const { spotlight, moreMulti, singles } = partitionDigest(digest);
  const tierCount = [spotlight.length > 0, moreMulti.length > 0, singles.length > 0].filter(Boolean).length;
  const multiVisible = moreMulti.slice(0, MULTI_VISIBLE);
  const multiHidden = moreMulti.slice(MULTI_VISIBLE);
  const singleVisible = singles.slice(0, SINGLE_VISIBLE);
  const singleHidden = singles.slice(SINGLE_VISIBLE);

  return <>
    {spotlight.length > 0 && <div className="digest-tier">
      {tierCount > 1 && <h3 className="digest-tier-title">변경이 많은 도구 <span>{spotlight.length}</span></h3>}
      <ol className="digest-spotlight">
        {spotlight.map((group) => <SpotlightDigestCard key={group.product} group={group} />)}
      </ol>
    </div>}
    {moreMulti.length > 0 && <div className="digest-tier">
      {tierCount > 1 && <h3 className="digest-tier-title">그 밖의 여러 건 변경 <span>{moreMulti.length}</span></h3>}
      <div className="digest-multi-list">
        {multiVisible.map((group) => <ProductDigest key={group.product} group={group} />)}
      </div>
      {multiHidden.length > 0 && <DigestFold count={multiHidden.length} label="여러 건 변경">
        <div className="digest-multi-list digest-fold-body">
          {multiHidden.map((group) => <ProductDigest key={group.product} group={group} />)}
        </div>
      </DigestFold>}
    </div>}
    {singles.length > 0 && <div className="digest-tier">
      {tierCount > 1 && <h3 className="digest-tier-title">한 건씩 바뀐 도구 <span>{singles.length}</span></h3>}
      <ul className="digest-singles">
        {singleVisible.map((group) => <SingleDigestRow key={group.product} group={group} />)}
      </ul>
      {singleHidden.length > 0 && <DigestFold count={singleHidden.length} label="한 건 변경">
        <ul className="digest-singles digest-fold-body">
          {singleHidden.map((group) => <SingleDigestRow key={group.product} group={group} />)}
        </ul>
      </DigestFold>}
    </div>}
  </>;
}

export function WeekContent({ edition, archive }: { edition: EditionWeeklyV1; archive: EditorialArchiveV1 }) {
  const resurging = edition.resurging ?? [];
  const rising = { id: "week-rising", title: "급상승 도구", count: edition.rising.length };
  const again = { id: "week-resurging", title: "다시 뜨는 도구", count: resurging.length };
  const discussed = { id: "week-discussed", title: "반응 큰 글", count: edition.discussed.length };
  const digest = { id: "week-digest", title: "제품별 변경", count: edition.digest.length };
  const sections = [rising, ...(resurging.length ? [again] : []), discussed, digest];
  const short = edition.rising.some((pick) => pick.delta_days != null && pick.delta_days < 7);
  const heading = ({ id, title, count }: typeof rising) =>
    <h2 id={id} tabIndex={-1}>{title} <span>{count}</span></h2>;
  return <>
    <p className="muted week-generated">{dateTime.format(new Date(edition.generated_at))} KST 발행</p>
    {edition.fallback && <p className="notice" role="status">
      자동 순서{edition.fallback_reason && ` · ${fallbackReasons[edition.fallback_reason]}`} — 편집장 판단 없이 증가량과 점수 순으로 보여줍니다.
    </p>}
    <nav className="week-jump" aria-label="구역 바로가기">
      {/* The hash is the page address, so jumps move focus instead of using anchors. */}
      {sections.map(({ id, title, count }) => <button type="button" key={id}
        onClick={() => document.getElementById(id)?.focus()}>{title} <span>{count}</span></button>)}
    </nav>
    <section className="week-section">
      {heading(rising)}
      {short && <p className="muted">별 기록이 아직 7일보다 짧은 도구는 실제로 잰 기간을 표시합니다.</p>}
      {edition.rising.length ? <ol className="week-rising">{edition.rising.map((pick) =>
        <RisingCard key={pick.card_id} pick={pick} archive={archive} />)}</ol>
        : <p>이번 주는 기준을 넘은 급상승 도구가 없습니다.</p>}
    </section>
    {resurging.length > 0 && <section className="week-section">
      {heading(again)}
      <p className="muted">예전에 소개했는데 이번 주 다시 빠르게 오르는 도구</p>
      <ul className="week-discussed-list">{resurging.map((tool) =>
        <ResurgingRow key={tool.repo} tool={tool} archive={archive} />)}</ul>
    </section>}
    <section className="week-section">
      {heading(discussed)}
      {edition.discussed.length ? <ul className="week-discussed-list">{edition.discussed.map((pick) =>
        <DiscussedRow key={pick.card_id} pick={pick} archive={archive} />)}</ul>
        : <p>이번 주는 Hacker News 반응이 확인된 글이 없습니다.</p>}
    </section>
    <section className="week-section">
      {heading(digest)}
      <DigestSection digest={edition.digest} />
    </section>
  </>;
}

export function WeekPage({ index, week, retry }: {
  index: Resource<EditorialIndex | null>; week: string | null; retry: () => void;
}) {
  const editorial = index && "data" in index ? index.data : null;
  const weeks = weeklyEditions(editorial?.manifest);
  const current = week ?? weeks[0];
  const position = weeks.indexOf(current);
  const [attempt, again] = useState(0);
  const read = useCallback((signal: AbortSignal) => {
    void attempt;
    return editorial && position >= 0 ? loadEditorialWeekly(editorial.manifest, current, signal) : Promise.resolve(null);
  }, [editorial, current, position, attempt]);
  const result = useResource(read);
  const edition = result && "data" in result ? result.data : null;
  const href = (at: number) => weeks[at] && `#week/${weeks[at]}`;

  let content;
  if (!index || "error" in index) {
    content = <>
      <DataMessage resource={index} />
      {index && <button type="button" className="btn-link" onClick={retry}>다시 시도</button>}
    </>;
  } else if (position < 0) {
    content = weeks.length ? <p>그 주의 호가 없습니다. <a href="#week">최신 호 보기 →</a></p>
      : <p>아직 발행된 이번 주 호가 없습니다. 첫 호가 나오면 여기에 표시됩니다. <a href="#today">오늘 보기 →</a></p>;
  } else {
    content = edition && editorial ? <WeekContent key={current} edition={edition} archive={editorial.archive} /> : <>
      <DataMessage resource={result && "error" in result ? result : null} />
      {result && "error" in result && <button type="button" className="btn-link" onClick={() => again((value) => value + 1)}>다시 시도</button>}
    </>;
  }

  return <section className="week-page">
    {position >= 0 ? <LaneHeader title="이번 주" edition={current} older={href(position + 1)} newer={href(position - 1)}
      range={edition ? `${shortDay(edition.range_start)}–${shortDay(edition.range_end)}` : undefined}
      archive="#archive?lane=week" /> : <LaneHeader title="이번 주" />}
    <p className="muted">
      오늘은 그날 들어온 소식 가운데 AI 편집장이 중요한 것을 골라요.{" "}
      이번 주는 지난주(월~일) 소식을 숫자로 살펴 GitHub 별이 <strong>100개 이상</strong> 늘어난 도구와
      Hacker News에서 <strong>100점 이상</strong> 받은 글을 고르고, 도구별 변경을 묶어요.
    </p>
    {content}
  </section>;
}
