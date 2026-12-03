import { useEffect, useRef, useState, type ReactNode } from "react";
import { Blocks } from "./blocks/blocks";
import { Explanation, issueNumber, Text } from "./briefing";
import type { EditorialStoryV1, ResearchCard } from "./lib/types.gen";

export type TodayStory = {
  headline: string;
  what: string;
  why?: string;
  card: ResearchCard;
  content?: EditorialStoryV1["content"];
  actions?: ReactNode;
};

const tiers = { must_know: "꼭 알아야 할 것", worth_trying: "직접 써볼 것", worth_watching: "지켜볼 것" };
const readingKey = "radar-today-reading";

function StoryBody({ story }: { story: TodayStory }) {
  const content = story.content;
  if (!content) return null;
  switch (content.type) {
    case "story":
      return content.paragraphs.filter(({ text }) => text !== story.what && text !== story.why)
        .map(({ text }, index) => <p key={index}><Text sentence={text} /></p>);
    case "chat":
      return <ol className="today-chat" aria-label="대화">
        {content.messages.map((message, index) => <li key={index}>
          <strong>{message.speaker === "reader" ? "독자" : "레이더"}</strong>
          <p><Text sentence={message.text} /></p>
        </li>)}
      </ol>;
    case "comparison":
      return <div className="today-comparison">
        {(["left", "right"] as const).map((side) => <section key={side}>
          <h3>{side === "left" ? `이전 (${content.left_label})` : `이번 (${content.right_label})`}</h3>
          <dl>{content.rows.map((row, index) => <div key={index}>
            <dt>{row.label}</dt><dd><Text sentence={row[side].text} /></dd>
          </div>)}</dl>
        </section>)}
      </div>;
  }
}

export function TodayLoading({ date }: { date?: string }) {
  return <section className="today-stories" aria-busy="true">
    <header className="edition-cover">
      <h1>오늘의 AI 레이더</h1>
      {date && <div className="edition-line"><time dateTime={date}>{date}</time> <span className="issue">No.{issueNumber(date)}</span></div>}
    </header>
    <p className="today-skeleton" aria-hidden="true"><span /><span /></p>
    <span className="muted" role="status">불러오는 중입니다.</span>
  </section>;
}

export function TodayStories({ date, fingerprint, stories }: {
  date: string; fingerprint: string; stories: TodayStory[];
}) {
  const [position, setPosition] = useState(() => {
    try {
      const saved = JSON.parse(sessionStorage.getItem(readingKey) ?? "null");
      if (saved?.fingerprint === fingerprint && Number.isInteger(saved.position) &&
          saved.position >= 0 && saved.position <= stories.length) return saved.position as number;
    } catch { /* Reading works with storage disabled. */ }
    return 0;
  });
  const heading = useRef<HTMLHeadingElement>(null);
  const moved = useRef(false);
  useEffect(() => {
    if (!moved.current) return;
    heading.current?.focus();
    moved.current = false;
  }, [position]);

  function go(next: number) {
    if (next === position) return;
    moved.current = true;
    setPosition(next);
    try { sessionStorage.setItem(readingKey, JSON.stringify({ fingerprint, position: next })); }
    catch { /* Keep the position in the current screen. */ }
  }

  const story = stories[position];
  const following = stories[position + 1];
  const blocks = story?.card.blocks ?? [];
  const quote = story?.card.claims.find((claim) =>
    claim.status === "supported" && story.card.why[0]?.claim_ids.includes(claim.claim_id));
  return <section className="today-stories">
    <header className="edition-cover">
      <h1>오늘의 AI 레이더</h1>
      <div className="edition-line"><time dateTime={date}>{date}</time> <span className="issue">No.{issueNumber(date)}</span></div>
    </header>
    {!stories.length ? <><p>오늘은 주목할 새 소식이 없어요.</p><a href="#explore">Explore에서 더 보기 →</a></> : <>
      <details className="today-contents">
        <summary>한눈에 <span>{Math.min(position + 1, stories.length)}/{stories.length}</span></summary>
        <ol>{stories.map((entry, index) => <li key={entry.card.card_id}>
          <button type="button" aria-current={index === position ? "step" : undefined}
            onClick={(event) => {
              event.currentTarget.closest("details")?.removeAttribute("open");
              go(index);
            }}>{entry.headline}</button>
        </li>)}</ol>
      </details>
      {story ? <article key={story.card.card_id} className="today-story">
        <p className="today-meta">{story.card.category} · {tiers[story.card.tier]} · {story.card.score}점
          {story.card.interest_fit != null && ` · 관심 적합도 ${story.card.interest_fit}`}</p>
        <h2 ref={heading} tabIndex={-1}>{story.headline}</h2>
        {story.card.verification !== "verified" && <p className="notice">
          {story.card.verification === "community" ? "커뮤니티 주장 · 원문 미검증" : "일부만 확인"}
        </p>}
        <p className="today-what"><Text sentence={story.what} /></p>
        <Blocks blocks={blocks.slice(0, 1)} />
        {(story.why || quote) && <section><h3>왜 볼 만할까</h3>
          {story.why && <p><Text sentence={story.why} /></p>}
          {quote && <details className="today-source"><summary>원문 근거 보기</summary><blockquote>{quote.quote}{/^https?:\/\//i.test(quote.url) &&
            <> <a href={quote.url} target="_blank" rel="noreferrer">원문 ↗</a></>}</blockquote></details>}
        </section>}
        <StoryBody story={story} />
        <Explanation explanation={story.card.explanation} />
        <Blocks blocks={blocks.slice(1)} />
        <details><summary>왜 골랐나요</summary>
          <p>AI 판단 아님 · 브리핑에 기록된 분류·등급·점수·관심 적합도·검증 상태를 표시합니다.</p>
          <p>{story.card.category} · {tiers[story.card.tier]} · {story.card.score}점 ·
            {story.card.interest_fit ?? "관심 적합도 기록 없음"} ·
            {{ verified: "검증됨", partial: "일부 확인", community: "커뮤니티 주장" }[story.card.verification]}</p>
        </details>
        {!!story.card.constraints?.length && <section><h3>주의</h3>
          <p className="unverified-label">AI 정리 · 원문 확인 안 됨</p>
          <ul>{story.card.constraints.map((text, index) => <li key={index}><Text sentence={text} /></li>)}</ul>
        </section>}
        {story.actions && <div className="today-actions">{story.actions}</div>}
        <button className="today-next" type="button" onClick={() => go(position + 1)}>
          {following ? `다음: ${following.headline}` : "완독하기"}
        </button>
      </article> : <section className="today-story">
        <h2 ref={heading} tabIndex={-1}>오늘 {stories.length}가지를 다 봤어요</h2>
        <ol>{stories.map((entry, index) => <li key={entry.card.card_id}>
          <button type="button" onClick={() => go(index)}>{entry.headline}</button>
        </li>)}</ol>
        <a href="#explore">Explore에서 더 보기 →</a>
      </section>}
    </>}
  </section>;
}
