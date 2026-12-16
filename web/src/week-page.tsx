import { useCallback, useRef, useState } from "react";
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
    <h3><Text sentence={name} /></h3>
    {url && <a className="week-repo" href={url.href} target="_blank" rel="noreferrer">
      {repository(url) ?? url.hostname} <span aria-hidden="true">↗</span></a>}
    {pick.what && <p><Text sentence={pick.what} /></p>}
    {pick.stars != null && <p className="week-stars">
      {pick.delta_7d != null && <strong>별 {signed(pick.delta_7d)}
        {pick.delta_days && <small> {pick.delta_days}일간</small>}</strong>}
      <Sparkline values={pick.star_history ?? []} days={pick.delta_days ?? 7} />
      <span className="muted">현재 {number.format(pick.stars)}</span>
    </p>}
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

function DiscussedRow({ pick, archive }: { pick: WeeklyPickV1; archive: EditorialArchiveV1 }) {
  const item = technologyFor(archive, pick.card_id, pick.url);
  const url = webUrl(pick.url);
  const name = pick.title ?? item?.headline ?? pick.card_id;
  return <li>
    {url ? <a className="row-title" href={url.href} target="_blank" rel="noreferrer"><Text sentence={name} /> <span aria-hidden="true">↗</span></a>
      : <span className="row-title"><Text sentence={name} /></span>}
    <p className="row-meta">
      {url && <span>{url.hostname.replace(/^www\./, "")}</span>}
      {pick.hn_points != null && <span>Hacker News {number.format(pick.hn_points)}점</span>}
      {item && <a href={techHash(item.detail_key)}>기술 상세 →</a>}
    </p>
    <Reason label="왜 골랐나요" text={pick.reason} />
  </li>;
}

function ResurgingRow({ tool, archive }: { tool: WeeklyResurgingV1; archive: EditorialArchiveV1 }) {
  const url = `https://github.com/${tool.repo}`;
  const item = technologyFor(archive, tool.card_id, url);
  return <li>
    <a className="row-title" href={url} target="_blank" rel="noreferrer"><Text sentence={tool.title} /> <span aria-hidden="true">↗</span></a>
    <p className="row-meta">
      <span>처음 소개 {tool.first_seen.slice(5).replace("-", "/")}</span>
      <span>· 별 {tool.stars_then != null && `${number.format(tool.stars_then)} → `}{number.format(tool.stars)}</span>
      <span>· 지난 7일 {signed(tool.delta_7d)} (전주 {signed(tool.prev_delta_7d)})</span>
      {item && <a href={techHash(item.detail_key)}>기술 상세 →</a>}
    </p>
  </li>;
}

function ProductDigest({ group }: { group: WeeklyDigestV1 }) {
  const changes = group.changes ?? [];
  const urls = [...new Set(group.urls)].filter((url) => webUrl(url));
  return <details className="week-digest">
    <summary>
      <strong>{group.product}</strong> <span className="muted">변경 {changes.length}</span>
      {group.summary ? <span className="digest-summary">{group.summary} <small className="muted">AI 판단</small></span>
        : changes[0] && <span className="digest-summary"><Text sentence={changes[0]} /></span>}
    </summary>
    <ul>{changes.map((change, i) => <li key={i}><Text sentence={change} /></li>)}</ul>
    {urls.length > 0 && <p className="sources">{urls.map((url, i) => <a key={url} href={url} target="_blank" rel="noreferrer">
      원문{urls.length > 1 && ` ${i + 1}`} <span aria-hidden="true">↗</span></a>)}</p>}
  </details>;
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
      <ul className="thin-list">{resurging.map((tool) =>
        <ResurgingRow key={tool.repo} tool={tool} archive={archive} />)}</ul>
    </section>}
    <section className="week-section">
      {heading(discussed)}
      {edition.discussed.length ? <ul className="thin-list">{edition.discussed.map((pick) =>
        <DiscussedRow key={pick.card_id} pick={pick} archive={archive} />)}</ul>
        : <p>이번 주는 Hacker News 반응이 확인된 글이 없습니다.</p>}
    </section>
    <section className="week-section">
      {heading(digest)}
      {edition.digest.length ? edition.digest.map((group) => <ProductDigest key={group.product} group={group} />)
        : <p>이번 주는 모은 제품 변경이 없습니다.</p>}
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
