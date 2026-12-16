import { useEffect, useRef, useState, type ReactNode } from "react";
import { Blocks } from "./blocks/blocks";
import { Explanation, issueNumber, Text } from "./briefing";
import type { DeckStory } from "./lib/stories";
import { techHash } from "./lib/archive";
import type { CardClaim, EditorialArchiveItemV1, EditorialFeedV1, EditorialStoryV1, LastRun, ResearchCard } from "./lib/types.gen";

export type TodayStory = DeckStory & {
  actions?: ReactNode;
};

type CardTab = "summary" | "deep" | "source";

const tiers = { must_know: "꼭 알아야 할 것", worth_trying: "직접 써볼 것", worth_watching: "지켜볼 것" };
const relationLabels = { first_coverage: "첫 소개", rediscovery: "다시 소개", update: "업데이트" };
const verifLabels = { verified: "원문 검증됨", partial: "일부 확인", community: "커뮤니티 · 미검증" };
const claimStatus = { supported: "원문 확인", partial: "일부 확인", community_unverified: "커뮤니티 · 미검증" };
const agents: Record<string, string> = { chatgpt_scheduled: "GPT", claude_scheduled: "Claude" };
const readingKey = "radar-today-reading";

function safeLink(url: string) {
  return /^https?:\/\//i.test(url) ? url : undefined;
}

function sourceHost(url: string): string | null {
  try {
    return /^https?:$/i.test(new URL(url).protocol) ? new URL(url).hostname.replace(/^www\./, "") : null;
  } catch {
    return null;
  }
}

function buildFactCells(card: ResearchCard): { label: string; value: string }[] {
  const factsBlock = (card.blocks ?? []).find((block) => block.type === "facts");
  if (factsBlock && factsBlock.type === "facts" && factsBlock.items.length > 0) {
    return factsBlock.items.slice(0, 4);
  }
  const cells: { label: string; value: string }[] = [];
  const host = card.sources[0]?.url ? sourceHost(card.sources[0].url) : null;
  if (host) cells.push({ label: "출처", value: host });
  const finders = [...new Set(card.found_by.map((item) => agents[item.agent] ?? item.agent))];
  if (finders.length) cells.push({ label: "수집", value: finders.join(" · ") });
  cells.push({ label: "중요도", value: `${card.score}점` });
  if (card.interest_fit != null) cells.push({ label: "관심 적합도", value: `${card.interest_fit}` });
  return cells;
}

function StoryBody({ story, onCite }: { story: TodayStory; onCite: (ids: string[]) => void }) {
  const content: EditorialStoryV1["content"] | undefined = story.content;
  if (!content) return null;
  switch (content.type) {
    case "story": {
      const extra = content.paragraphs.filter(({ text }) => text !== story.what && text !== story.why);
      if (!extra.length) return null;
      return (
        <div className="deck-extra-prose">
          {extra.map(({ text }, index) => (
            <p key={index}><Text sentence={text} claims={story.card.claims} onCite={onCite} /></p>
          ))}
        </div>
      );
    }
    case "chat":
      return (
        <ol className="today-chat" aria-label="대화">
          {content.messages.map((message, index) => (
            <li key={index} className={message.speaker === "reader" ? "chat-reader" : "chat-narrator"}>
              <strong>{message.speaker === "reader" ? "독자" : "레이더"}</strong>
              <p><Text sentence={message.text} claims={story.card.claims} onCite={onCite} /></p>
            </li>
          ))}
        </ol>
      );
    case "comparison":
      return (
        <div className="today-comparison">
          {(["left", "right"] as const).map((side) => (
            <section key={side}>
              <h3>{side === "left" ? `이전 (${content.left_label})` : `이번 (${content.right_label})`}</h3>
              <dl>
                {content.rows.map((row, index) => (
                  <div key={index}>
                    <dt>{row.label}</dt>
                    <dd><Text sentence={row[side].text} claims={story.card.claims} onCite={onCite} /></dd>
                  </div>
                ))}
              </dl>
            </section>
          ))}
        </div>
      );
  }
}

export function TodayLoading({ date, archived = false }: { date?: string; archived?: boolean }) {
  return (
    <section className="today-stories" aria-busy="true">
      <header className="edition-cover">
        <div>
          <h1>{archived ? "날짜별 AI 레이더" : "오늘의 AI 레이더"}</h1>
          {date && (
            <div className="edition-line">
              <time dateTime={date}>{date}</time>
              <span className="issue">No.{issueNumber(date)}</span>
            </div>
          )}
        </div>
      </header>
      <div className="today-story">
        <p className="today-skeleton" aria-hidden="true"><span /><span /><span /></p>
        <span className="muted" role="status">불러오는 중입니다.</span>
      </div>
    </section>
  );
}

export const fallbackReasons = {
  price_unknown: "모델 단가 누락",
  budget: "예산 또는 호출 상한 도달",
  schema: "편집 결과 형식 오류",
  input_too_large: "편집장 입력 초과",
  call_failed: "편집장 호출 실패",
};

export function PromptDriftNotice({ run }: { run: LastRun }) {
  const count = run.prompt_drift?.length ?? 0;
  if (!count) return null;
  return <p className="notice" role="status">
    <strong>예약 프롬프트 버전 확인 필요 · {count}개 작업</strong>
    <time dateTime={run.date}>{run.date} 발행 실행</time>
  </p>;
}

/** Top warnings are only for publishing problems; the action list sits below the stories. */
export function EditorialNotes({ feed }: { feed: EditorialFeedV1 | null }) {
  if (!feed?.fallback) return null;
  return <p className="notice" role="status">
    자동 순서{feed.fallback_reason && ` · ${fallbackReasons[feed.fallback_reason]}`}
  </p>;
}

export function ActionNeeded({ feed, cards }: { feed: EditorialFeedV1 | null; cards: ResearchCard[] }) {
  if (!feed?.action_needed?.length) return null;
  const titles = new Map(cards.map((card) => [card.card_id, card.title_ko]));
  return <section className="action-needed" aria-label="조치 필요">
    <h2>조치 필요 · AI 판단</h2>
    <ul>
      {feed.action_needed.map(({ card_id, action }) => <li key={card_id}>
        <strong>{titles.get(card_id)}</strong> · {action}
      </li>)}
    </ul>
  </section>;
}

/**
 * Splits today's cards that are not in the deck: `other` is what Today lists under
 * "그 밖의 소식", `more` is what Today does not show at all (deck, that list, action list).
 */
export function splitToday(cards: ResearchCard[], deck: ResearchCard[], actionIds: string[] = []) {
  const events = new Set(deck.map((card) => card.event_id));
  const rest = cards.filter((card) => !events.has(card.event_id));
  const other = rest.filter((card) => card.lane !== "weekly");
  const shown = new Set([...other.map((card) => card.event_id),
    ...cards.filter((card) => actionIds.includes(card.card_id)).map((card) => card.event_id)]);
  return { other, more: rest.filter((card) => !shown.has(card.event_id)) };
}

export function MoreLink({ count }: { count: number }) {
  if (!count) return null;
  return <p className="week-link"><a href="#today/more">더 보기 · 오늘 화면에 없는 소식 {count}건 →</a></p>;
}

/** The `#today/more` page: what was collected today but is not on the Today screen. */
export function MoreNews({ date, cards, items }: {
  date: string;
  cards: ResearchCard[];
  items: Map<string, EditorialArchiveItemV1>;
}) {
  return <section className="other-news">
    <a className="back-link" href="#today">← 오늘</a>
    <h2>오늘 화면에 없는 소식 <span>{cards.length}</span></h2>
    <p className="muted"><time dateTime={date}>{date.replaceAll("-", ".")}</time> · 오늘 수집한 소식이에요.</p>
    {!cards.length ? <p>더 볼 소식이 없어요.</p> : <ul className="thin-list more-headlines">{cards.map((card) => {
      const item = items.get(card.card_id);
      const url = card.sources[0]?.url;
      const source = url && safeLink(url);
      return <li key={card.card_id}>
        {source ? <a className="row-title" href={source} target="_blank" rel="noreferrer">
          <Text sentence={card.title_ko} />&nbsp;<span aria-hidden="true">↗</span>
        </a> : <span className="row-title"><Text sentence={card.title_ko} /></span>}
        <p className="row-meta">
          {source && sourceHost(source) && <span>{sourceHost(source)}</span>}
          {item && <a href={techHash(item.detail_key)}>기술 상세 →</a>}
        </p>
      </li>;
    })}</ul>}
  </section>;
}

/** Today's remaining cards; weekly-lane cards belong to the weekly edition. */
export function OtherNews({ cards, shown, tiers: edited, items }: {
  cards: ResearchCard[];
  shown: ResearchCard[];
  tiers?: EditorialFeedV1["tiers"];
  items: Map<string, EditorialArchiveItemV1>;
}) {
  const rest = splitToday(cards, shown).other;
  if (!rest.length) return null;
  return <section className="other-news">
    <h2>그 밖의 소식 <span>{rest.length}</span></h2>
    <ul className="thin-list">{rest.map((card) => {
      const item = items.get(card.card_id);
      const source = card.sources[0]?.url;
      const href = item ? techHash(item.detail_key) : source && safeLink(source);
      return <li key={card.card_id}>
        {href ? <a className="row-title" href={href}><Text sentence={card.title_ko} /></a> : <span className="row-title"><Text sentence={card.title_ko} /></span>}
        <p className="row-meta">
          <span>{tiers[edited?.[card.card_id] ?? card.tier]}</span>
          {source && sourceHost(source) && <span>{sourceHost(source)}</span>}
        </p>
      </li>;
    })}</ul>
  </section>;
}

export function TodayStories({
  date,
  fingerprint,
  stories,
  archived = false,
  headerSlot,
  emptyHref = "#explore",
  emptyLabel = "Explore에서 더 보기 →",
}: {
  date: string;
  fingerprint: string;
  stories: TodayStory[];
  archived?: boolean;
  headerSlot?: ReactNode;
  emptyHref?: string;
  emptyLabel?: string;
}) {
  const [position, setPosition] = useState(() => {
    try {
      const saved = JSON.parse(sessionStorage.getItem(readingKey) ?? "null");
      if (
        saved?.fingerprint === fingerprint &&
        Number.isInteger(saved.position) &&
        saved.position >= 0 &&
        saved.position <= stories.length
      ) {
        return saved.position as number;
      }
    } catch { /* Reading works with storage disabled. */ }
    return 0;
  });
  const [tab, setTab] = useState<CardTab>("summary");
  const [activeClaimIds, setActiveClaimIds] = useState<string[] | null>(null);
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
    setTab("summary");
    setActiveClaimIds(null);
    try {
      sessionStorage.setItem(readingKey, JSON.stringify({ fingerprint, position: next }));
    } catch { /* Keep the position in the current screen. */ }
  }

  function toggleCite(claimIds: string[]) {
    setActiveClaimIds((current) =>
      current && current.length === claimIds.length && current.every((id, i) => id === claimIds[i])
        ? null
        : claimIds,
    );
  }

  const story = stories[position];
  const following = stories[position + 1];
  const visualBlocks = (story?.card.blocks ?? []).filter((block) => block.type !== "facts");
  const primaryBlock = visualBlocks[0];
  const remainingBlocks = visualBlocks.slice(1);
  const facts = story ? buildFactCells(story.card) : [];
  const activeClaims: CardClaim[] = story && activeClaimIds
    ? story.card.claims.filter((claim) => activeClaimIds.includes(claim.claim_id))
    : [];
  const defaultQuote = story?.card.claims.find((claim) =>
    claim.status === "supported" && story.card.why[0]?.claim_ids.includes(claim.claim_id),
  ) ?? story?.card.claims[0];

  return (
    <section className="today-stories">
      <header className="edition-cover">
        <div>
          <h1>{archived ? "날짜별 AI 레이더" : "오늘의 AI 레이더"}</h1>
          <div className="edition-line">
            <time dateTime={date}>{date.replaceAll("-", ".")}</time>
            <span className="issue">No.{issueNumber(date)}</span>
            {stories.length > 0 && <span className="read-eta">핵심 {stories.length}건 · 약 {Math.max(1, stories.length)}분</span>}
          </div>
        </div>
        {headerSlot}
      </header>

      {!stories.length ? (
        <div className="today-story empty-state">
          <p>{archived ? "이 날짜에는 선별된 핵심 소식이 없어요." : "오늘은 주목할 새 소식이 없어요."}</p>
          <a className="btn-link" href={emptyHref}>{emptyLabel}</a>
        </div>
      ) : (
        <>
          <div className="deck-progress">
            <div className="deck-dots" role="group" aria-label="카드 진행">
              {stories.map((entry, index) => (
                <button
                  key={entry.card.card_id}
                  type="button"
                  className={`deck-dot${index < position ? " done" : ""}${index === position ? " active" : ""}`}
                  aria-label={`${index + 1}번 카드: ${entry.headline}`}
                  aria-current={index === position ? "step" : undefined}
                  onClick={() => go(index)}
                />
              ))}
            </div>
            <details className="today-contents">
              <summary>한눈에 <span>{Math.min(position + 1, stories.length)}/{stories.length}</span></summary>
              <ol>
                {stories.map((entry, index) => (
                  <li key={entry.card.card_id}>
                    <button
                      type="button"
                      aria-current={index === position ? "step" : undefined}
                      onClick={(event) => {
                        event.currentTarget.closest("details")?.removeAttribute("open");
                        go(index);
                      }}
                    >
                      <span className="contents-num">{String(index + 1).padStart(2, "0")}</span>
                      <span>{entry.headline}</span>
                    </button>
                  </li>
                ))}
              </ol>
            </details>
          </div>

          {story ? (
            <article key={story.card.card_id} className="today-story">
              <div className="story-badges">
                <span className="pill">{story.card.category}</span>
                <span className="pill subtle">{tiers[story.card.tier]}</span>
                {story.tech?.relation && (
                  <span className={`pill relation-${story.tech.relation}`}>
                    {relationLabels[story.tech.relation]}
                    {story.tech.coverageCount > 1 ? ` · ${story.tech.coverageCount}회` : ""}
                  </span>
                )}
                <span className={`pill verif-${story.card.verification}`}>
                  {verifLabels[story.card.verification]}
                </span>
              </div>

              <h2 ref={heading} tabIndex={-1}>{story.headline}</h2>
              {story.hook && story.hook !== story.what && <p className="story-hook">{story.hook}</p>}

              {facts.length > 0 && (
                <dl className="facts-strip" aria-label="핵심 정보">
                  {facts.map((cell, index) => (
                    <div key={index}>
                      <dt>{cell.label}</dt>
                      <dd>{cell.value}</dd>
                    </div>
                  ))}
                </dl>
              )}

              <div className="card-tabs" role="tablist" aria-label="카드 읽기 깊이">
                <button
                  type="button"
                  role="tab"
                  aria-selected={tab === "summary"}
                  className={tab === "summary" ? "active" : undefined}
                  onClick={() => setTab("summary")}
                >
                  핵심 이해
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={tab === "deep"}
                  className={tab === "deep" ? "active" : undefined}
                  onClick={() => setTab("deep")}
                >
                  어떻게·차이·한계
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={tab === "source"}
                  className={tab === "source" ? "active" : undefined}
                  onClick={() => setTab("source")}
                >
                  원문·근거 ({story.card.claims.length})
                </button>
              </div>

              {/* Tab 1: 30-second Summary */}
              <div role="tabpanel" hidden={tab !== "summary"} className="card-pane">
                <div className="qa-block">
                  <span className="qa-label">무엇인가</span>
                  <p className="today-what">
                    <Text sentence={story.what} claims={story.card.claims} onCite={toggleCite} />
                  </p>
                </div>

                {story.why && (
                  <div className="qa-block">
                    <span className="qa-label">왜 볼 만할까</span>
                    <p><Text sentence={story.why} claims={story.card.claims} onCite={toggleCite} /></p>
                  </div>
                )}

                {story.whyReason && (
                  <div className="qa-block">
                    <span className="qa-label">왜 골랐나요 · AI 판단</span>
                    <p>{story.whyReason}</p>
                  </div>
                )}

                <StoryBody story={story} onCite={toggleCite} />

                {primaryBlock && (
                  <div className="primary-visual">
                    <span className="qa-label">바로 감 잡기</span>
                    <Blocks blocks={[primaryBlock]} />
                  </div>
                )}

                {activeClaims.length > 0 && (
                  <div className="inline-cite-drawer" role="region" aria-label="선택한 원문 근거">
                    <div className="cite-drawer-head">
                      <strong>선택한 원문 근거</strong>
                      <button type="button" onClick={() => setActiveClaimIds(null)}>닫기</button>
                    </div>
                    {activeClaims.map((claim) => (
                      <blockquote key={claim.claim_id}>
                        <span className="pill subtle">{claimStatus[claim.status]}</span>{" "}
                        {claim.quote ?? claim.text}
                        {safeLink(claim.url) && (
                          <> <a href={safeLink(claim.url)} target="_blank" rel="noreferrer">원문 ↗</a></>
                        )}
                      </blockquote>
                    ))}
                  </div>
                )}

                {!activeClaims.length && defaultQuote && (
                  <details className="today-source">
                    <summary>원문 근거 한 줄 보기</summary>
                    <blockquote>
                      {defaultQuote.quote ?? defaultQuote.text}
                      {safeLink(defaultQuote.url) && (
                        <> <a href={safeLink(defaultQuote.url)} target="_blank" rel="noreferrer">원문 ↗</a></>
                      )}
                    </blockquote>
                  </details>
                )}
              </div>

              {/* Tab 2: Deep Understanding (O2) */}
              <div role="tabpanel" hidden={tab !== "deep"} className="card-pane">
                {!!story.card.how.length && (
                  <div className="qa-block">
                    <span className="qa-label">어떻게 써볼까</span>
                    {story.card.how.map((item, index) => (
                      <p key={index}><Text sentence={item.text} claims={story.card.claims} onCite={toggleCite} /></p>
                    ))}
                  </div>
                )}
                {remainingBlocks.length > 0 && <Blocks blocks={remainingBlocks} />}
                <Explanation explanation={story.card.explanation} />
                {(story.card.detail || !!story.card.detail_blocks?.length || !!story.card.constraints?.length) && (
                  <section className="unverified" aria-label="AI 정리, 원문 확인 안 됨">
                    <p className="unverified-label">AI 정리 · 원문 확인 안 됨</p>
                    <Blocks blocks={story.card.detail_blocks ?? []} />
                    {!!story.card.constraints?.length && (
                      <>
                        <b>주의·한계</b>
                        <ul>
                          {story.card.constraints.map((text, index) => (
                            <li key={index}><Text sentence={text} /></li>
                          ))}
                        </ul>
                      </>
                    )}
                    {story.card.detail && (
                      <details className="background">
                        <summary>배경 더 읽기</summary>
                        <p><Text sentence={story.card.detail} /></p>
                      </details>
                    )}
                  </section>
                )}
                {!story.card.how.length && !remainingBlocks.length && !story.card.explanation && !story.card.detail && !story.card.constraints?.length && (
                  <p className="muted">추가 동작 설명이나 제약 사항이 기록되지 않았습니다.</p>
                )}
              </div>

              {/* Tab 3: Sources & Traceability (O4) */}
              <div role="tabpanel" hidden={tab !== "source"} className="card-pane">
                {story.card.sources.length > 0 && (
                  <div className="qa-block">
                    <span className="qa-label">원문 출처</span>
                    <ul className="source-links-list">
                      {story.card.sources.map((source) => (
                        <li key={source.url}>
                          {safeLink(source.url) ? (
                            <a href={safeLink(source.url)} target="_blank" rel="noreferrer">
                              {source.title || source.url} <span aria-hidden="true">↗</span>
                            </a>
                          ) : (
                            <span>{source.title}</span>
                          )}
                          {sourceHost(source.url) && <span className="muted"> · {sourceHost(source.url)}</span>}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {story.card.claims.length > 0 && (
                  <div className="qa-block">
                    <span className="qa-label">인용 근거 {story.card.claims.length}개</span>
                    <div className="claims-list">
                      {story.card.claims.map((claim, index) => (
                        <blockquote key={claim.claim_id}>
                          <div className="claim-meta">
                            <span className="cite-sup">[{index + 1}]</span>
                            <span className="pill subtle">{claimStatus[claim.status]}</span>
                            {safeLink(claim.url) && (
                              <a href={safeLink(claim.url)} target="_blank" rel="noreferrer">원문 ↗</a>
                            )}
                          </div>
                          <p>{claim.quote ?? claim.text}</p>
                        </blockquote>
                      ))}
                    </div>
                  </div>
                )}

                <details className="why-picked">
                  <summary>{story.whyReason ? "편집에 참고한 정보" : "왜 골랐나요"}</summary>
                  <p>
                    {story.card.category} · {tiers[story.card.tier]} · {story.card.score}점 ·{" "}
                    {story.card.interest_fit ?? "관심 적합도 기록 없음"} · {verifLabels[story.card.verification]}
                  </p>
                </details>
              </div>

              <footer className="card-footer">
                <div className="today-actions">{story.actions}</div>
                <div className="deck-nav">
                  {position > 0 && (
                    <button className="deck-prev" type="button" onClick={() => go(position - 1)}>
                      ← 이전
                    </button>
                  )}
                  <button className="today-next" type="button" onClick={() => go(position + 1)}>
                    {following ? `다음: ${following.headline}` : "완독하기"}
                  </button>
                </div>
              </footer>
            </article>
          ) : (
            <section className="today-story deck-complete">
              <h2 ref={heading} tabIndex={-1}>
                {archived ? `${date.replaceAll("-", ".")} 핵심 ${stories.length}가지를 다 봤어요` : `오늘 ${stories.length}가지를 다 봤어요`}
              </h2>
              <ol className="complete-list">
                {stories.map((entry, index) => (
                  <li key={entry.card.card_id}>
                    <button type="button" onClick={() => go(index)}>
                      <span className="contents-num">{String(index + 1).padStart(2, "0")}</span>
                      <span>{entry.headline}</span>
                    </button>
                  </li>
                ))}
              </ol>
              <a className="btn-link" href={emptyHref}>{emptyLabel}</a>
            </section>
          )}
        </>
      )}
    </section>
  );
}
