import assert from "node:assert/strict";
import test, { after, before } from "node:test";
import { fileURLToPath } from "node:url";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer, type ViteDevServer } from "vite";

// Components are TSX, so they are loaded through the Vite already used to build.
let server: ViteDevServer;
let TodayStories: any, EditorialNotes: any, ActionNeeded: any, PromptDriftNotice: any;
let SavedPage: any, SavedContext: any, Explore: any;
let Edition: any, Blocks: any, TechContent: any, TechMissing: any, resolveTechnology: any, replaceTechnologyRoute: any;
let WeekPage: any, WeekContent: any, WeekArchive: any, OtherNews: any, MoreNews: any, MoreLink: any, splitToday: any;
let buildFallbackStories: any, buildFeedStories: any;
before(async () => {
  server = await createServer({
    root: fileURLToPath(new URL("../..", import.meta.url)),
    server: { middlewareMode: true, hmr: false, ws: false },
    appType: "custom", logLevel: "error",
  });
  ({ Explore } = await server.ssrLoadModule("/src/explore-page.tsx"));
  ({ SavedPage, SavedContext } = await server.ssrLoadModule("/src/saved-page.tsx"));
  ({ TodayStories, EditorialNotes, ActionNeeded, PromptDriftNotice } = await server.ssrLoadModule("/src/today-stories.tsx"));
  ({ Edition } = await server.ssrLoadModule("/src/briefing.tsx"));
  ({ TechContent, TechMissing } = await server.ssrLoadModule("/src/tech-page.tsx"));
  ({ resolveTechnology, replaceTechnologyRoute } = await server.ssrLoadModule("/src/lib/editorial-data.ts"));
  ({ buildFallbackStories, buildFeedStories } = await server.ssrLoadModule("/src/lib/stories.ts"));
  ({ WeekPage, WeekContent } = await server.ssrLoadModule("/src/week-page.tsx"));
  ({ WeekArchive } = await server.ssrLoadModule("/src/archive-page.tsx"));
  ({ OtherNews, MoreNews, MoreLink, splitToday } = await server.ssrLoadModule("/src/today-stories.tsx"));
  ({ Blocks } = await server.ssrLoadModule("/src/blocks/blocks.tsx"));
});
after(() => server.close());

const html = (component: any, props: object) => renderToStaticMarkup(createElement(component, props));

const blocks = [
  { type: "steps", items: [{ title: "설치하기", body: "내려받는다", code: "npm i x" }] },
  { type: "code", lang: "toml", code: "<script>alert(1)</script>" },
  { type: "comparison", columns: ["이전", "이후"], rows: [["7일", "30일"]] },
  { type: "checklist", items: ["버전 확인"] },
  { type: "callout", tone: "warn", text: "베타 기능" },
  { type: "advisory", ids: ["CVE-2026-1"], affected: "1.x", fixed: "2.0", action: "갱신한다", exploited: null },
  { type: "timeline", items: [{ date: "11-30", label: "기본값 변경" }] },
];

test("all seven blocks render and text stays text", () => {
  const out = html(Blocks, { blocks });
  for (const text of ["설치하기", "npm i x", "30일", "버전 확인", "베타 기능", "CVE-2026-1", "기본값 변경"]) {
    assert.ok(out.includes(text), text);
  }
  assert.ok(out.includes("&lt;script&gt;") && !out.includes("<script>"));
});

test("unknown block types are ignored", () => {
  assert.equal(html(Blocks, { blocks: [{ type: "iframe", src: "https://x" }] }), "");
});

test("advisories hide internal claim references but retain public identifiers", () => {
  const out = html(Blocks, { blocks: [{ type: "advisory", ids: ["f:abc123#2", "CVE-2026-1"], affected: "1.x", fixed: null, action: "갱신", exploited: null }] });
  assert.ok(!out.includes("f:abc123#2"));
  assert.ok(out.includes("CVE-2026-1"));
});

const card = (id: string, tier: string, score: number, extra: object = {}) => ({
  card_id: id, event_id: id, revision: 1, title_ko: `제목 ${id}`, category: "에이전트 확장", tags: [], tier,
  what: [{ text: "바뀌었다.", claim_ids: ["c"] }], why: [], how: [], constraints: [],
  sources: [{ url: "javascript:alert(1)", title: "원문" }],
  found_by: [{ agent: "claude_scheduled", slot: "A" }, { agent: "chatgpt_scheduled", slot: "B" }],
  claims: [{ claim_id: "c", text: "바뀌었다.", url: "https://example.org", quote: "Changed", status: "supported" }],
  verification: "verified", score, ...extra,
});

const v2 = {
  schema_version: 2, date: "2026-11-27", run_id: "r", generated_at: "2026-11-27T01:07:00+09:00",
  headline_ko: "제목", emerging: [],
  cards: [card("watch", "worth_watching", 99, { verification: "community" }), card("must", "must_know", 75), card("try", "worth_trying", 80)],
  coverage: { runs_expected: 6, runs_seen: 5, missing: [{ agent: "claude_scheduled", slot: "C" }], incomplete: [], rejected_rows: 0 },
};

test("a v2 briefing groups by tier and reports missing runs", () => {
  const out = html(Edition, { briefing: v2 });
  const order = ["제목 must", "제목 try", "제목 watch"].map((title) => out.indexOf(title));
  assert.ok(order[0] >= 0 && order[0] < order[1] && order[1] < order[2], String(order));
  assert.ok(out.includes("6개 중 5개") && out.includes("Claude C"));
  assert.ok(out.includes("GPT") && out.includes("커뮤니티 주장"));
  assert.ok(!out.includes("javascript:"));
});

test("unchecked AI text is shown apart from the verified sentences", () => {
  const extra = { detail: "배경 설명", constraints: ["베타"], detail_blocks: [{ type: "checklist", items: ["확인할 것"] }] };
  const out = html(Edition, { briefing: { ...v2, cards: [card("a", "must_know", 90, extra)] } });
  const label = out.indexOf("원문 확인 안 됨");
  assert.ok(label > out.indexOf("바뀌었다."));
  for (const text of ["배경 설명", "베타", "확인할 것"]) assert.ok(out.indexOf(text) > label, text);
  assert.ok(!html(Edition, { briefing: v2 }).includes("원문 확인 안 됨"));
});

test("claim blocks sit outside the unchecked area and detail components inside", () => {
  const extra = {
    detail: "긴 배경",
    blocks: [{ type: "callout", tone: "info", text: "확인된 블록" }],
    detail_blocks: [{ type: "facts", items: [{ label: "버전", value: "0.172.0" }] }, { type: "text", title: "동작", body: "메모 설명" }],
  };
  const out = html(Edition, { briefing: { ...v2, cards: [card("a", "must_know", 90, extra)] } });
  const label = out.indexOf("원문 확인 안 됨</p>");
  assert.ok(out.indexOf("확인된 블록") < label);
  for (const text of ["0.172.0", "메모 설명", "긴 배경"]) assert.ok(out.indexOf(text) > label, text);
  assert.ok(out.includes("배경 더 읽기"));
});

test("a v1 archive still renders", () => {
  const out = html(Edition, {
    archived: true,
    briefing: {
      schema_version: "1.0.0", date: "2026-11-22", run_id: "r", generated_at: "2026-11-22T01:00:00+09:00",
      headline_ko: "제목", emerging: [],
      counts: { raw: 10, events: 5, candidates: 3, analyzed: 2, accepted: 1, selected: 1, deferred: 0 },
      cards: [{
        card_id: "c1", event_id: "e", revision: 1, analysis_id: "a", title_ko: "예전 카드", category: "새 모델·API", tags: [],
        sources: [{ source_id: "s", source_class: "official", org: "Org", url: "https://example.org", title: "t" }],
        what: ["공개했다."], why: ["쓸 수 있다."], how: [], availability: "beta", access: { type: "open" },
        verification_summary: { level: "verified", claims: [] }, score: 80, pool: "interest",
      }],
    },
  });
  assert.ok(out.includes("예전 카드") && out.includes("지난 AI 레이더"));
});

const technology = {
  technology_id: "gh:owner/repo", detail_key: "gh-owner-repo-canonical",
  headline: "Example", category: "도구",
};

test("v1-only technology displays historical coverage and safe source links", () => {
  const out = html(TechContent, {
    item: technology,
    detail: {
      display_name: "Example", summary: null, canonical_url: null,
      articles: [{ card_id: "card_1", date: "2026-11-29", relation: "rediscovery" }],
      related: [],
      sources: ["https://example.com/release", "javascript:alert(1)"],
    },
  });
  assert.match(out, /아직 검증된 기능 설명이 없어요/);
  assert.match(out, /다시 소개/);
  assert.match(out, /href="#archive\/2026-11-29"/);
  assert.match(out, /href="https:\/\/example.com\/release"/);
  assert.doesNotMatch(out, /javascript:|업데이트/);
});

test("missing technology offers a way back to Explore", () => {
  const out = html(TechMissing, { back: "#explore?q=mcp" });
  assert.match(out, /이 기술을 찾을 수 없어요/);
  assert.match(out, /href="#explore\?q=mcp"/);
});

test("old ID resolves to the canonical detail key and unknown ID stays missing", async () => {
  const archive = { items: [technology], aliases: { "unresolved:old": technology.technology_id } };
  assert.equal(await resolveTechnology(archive, "unresolved:old"), technology);
  const oldHash = (await import("node:crypto")).createHash("sha256").update("unresolved:old").digest("hex").slice(0, 16);
  assert.equal(await resolveTechnology(archive, `unresolved-old-${oldHash}`), technology);
  assert.equal(await resolveTechnology(archive, "unknown"), undefined);
  const calls: unknown[][] = [];
  const history = { replaceState: (...args: unknown[]) => calls.push(args) };
  replaceTechnologyRoute(history, "unresolved:old", technology.detail_key);
  replaceTechnologyRoute(history, technology.detail_key, technology.detail_key);
  assert.deepEqual(calls, [[null, "", "#tech/gh-owner-repo-canonical"]]);
});

test("Saved keeps names for removed items and waits for a verified index before marking them removed", () => {
  const saved = {
    writable: false,
    entries: [{ technology_id: "gh:org/removed", saved_at: "2026-12-03T00:00:00Z", schema_version: 2, display_name: "Removed tool" }],
  };
  const page = (archive?: { items: unknown[] }) => html(SavedContext.Provider, {
    value: saved, children: createElement(SavedPage, { archive, indexStatus: archive ? "ready" : "error" }),
  });
  assert.match(page({ items: [] }), /class="explore-list saved-shelf"/);
  assert.match(page({ items: [] }), /Removed tool.*더 이상 공개되지 않은 기술/);
  assert.match(page({ items: [] }), /목록에서 지우기/);
  assert.match(page(), /이 탭에서만 기억해요/);
  assert.doesNotMatch(page(), /더 이상 공개되지 않은 기술/);
});

test("technology detail keeps original blocks, unchecked text and citations distinguishable", () => {
  const out = html(TechContent, {
    item: technology,
    detail: { display_name: "Example", summary: { text: "요약" }, articles: [], sources: [] },
    evidence: card("a", "must_know", 90, {
      blocks: [{ type: "checklist", items: ["검증 블록"] }],
      detail: "검증 전 배경",
    }),
  });
  assert.match(out, /근거와 원문/);
  assert.match(out, /검증 블록.*AI 정리 · 원문 확인 안 됨.*검증 전 배경.*인용 근거 1개.*Changed/);
  assert.doesNotMatch(out, /javascript:/);
});

test("technology detail displays populated explanation fields above history and names missing fields once", () => {
  const detail = { display_name: "Example", summary: { text: "요약" }, articles: [], sources: [] };
  const evidence = card("a", "must_know", 90, {
    explanation: { what_is: "첫 문단", how_it_works: null, difference: "  ", try_it: "실행 예제", limits: null },
  });
  const out = html(TechContent, { item: technology, detail, evidence });
  assert.match(out, /이해하기.*AI 정리 · 원문 확인 안 됨.*첫 문단.*실행 예제.*확인 안 됨.*어떻게 동작하나요.*기존·대안과 무엇이 다른가요.*한계.*Radar 소개 이력/);
  assert.equal(out.match(/확인 안 됨:/g)?.length, 1);
  assert.doesNotMatch(html(TechContent, { item: technology, detail, evidence: { ...evidence, explanation: null } }), /이해하기/);
});

test("Explore and Saved show consistent row metadata while older indexes still render", () => {
  const item = { ...technology, item_id: "row", briefing_date: "2026-12-03", coverage_count: 2,
    summary: "문서 검색", coverage_relation: "update" };
  const archive = { items: [item] };
  const explore = (archive: object, q = "") => html(Explore, {
    result: { data: { archive } }, filters: { q, cat: "", sort: "latest" },
  });
  const saved = html(SavedContext.Provider, {
    value: { writable: true, has: () => true, entries: [{ technology_id: item.technology_id }] },
    children: createElement(SavedPage, { archive }),
  });
  const metadata = /Example.*문서 검색.*2026-12-03.*업데이트.*소개 2회/;
  assert.match(explore(archive, "문서"), metadata);
  assert.match(saved, metadata);
  assert.match(explore({ items: [{ ...item, coverage_relation: "rediscovery" }] }), /다시 소개/);
  assert.match(explore({ items: [{ ...item, summary: undefined, coverage_relation: undefined }] }), /Example.*소개 2회/);
});

test("Today shows the first story, its source-card explanation and a single next action", () => {
  const heading = "선정된 기술";
  const evidence = card("a", "must_know", 90, {
    explanation: { how_it_works: "원본 카드 설명" },
  });
  const out = html(TodayStories, {
    date: v2.date, fingerprint: "first", stories: [{ headline: heading, what: "첫 문단", card: evidence }],
  });
  assert.match(out, /한눈에.*1\/1.*선정된 기술.*첫 문단.*원본 카드 설명/);
  assert.equal(out.match(/완독하기/g)?.length, 1);
  assert.match(html(TodayStories, { date: v2.date, fingerprint: "none", stories: [] }), /오늘은 주목할 새 소식이 없어요.*Explore/);
});

test("Today renders chat speakers and puts earlier comparison evidence before current evidence", () => {
  const entry = { headline: "선정된 기술", what: "첫 문단", card: card("a", "must_know", 90) };
  const render = (content: object) => html(TodayStories, {
    date: v2.date, fingerprint: "format", stories: [{ ...entry, content }],
  });
  assert.match(render({ type: "chat", messages: [
    { speaker: "reader", intent: "question", text: "무엇이 달라졌나요?" },
    { speaker: "narrator", intent: "fact", text: "원문 링크가 추가됐어요." },
  ] }), /독자.*무엇이 달라졌나요.*레이더.*원문 링크가 추가됐어요/);
  assert.match(render({ type: "comparison", left_label: "11월 30일", right_label: "12월 1일", rows: [
    { label: "링크", left: { text: "기존 내용" }, right: { text: "변경 내용" } },
  ] }), /이전 \(11월 30일\).*기존 내용.*이번 \(12월 1일\).*변경 내용/);
});

test("Today hides raw claim markers, renders facts anchor strip and three depth tabs", () => {
  const c = card("c1", "must_know", 92, {
    blocks: [{ type: "facts", items: [{ label: "형태", value: "CLI 도구" }] }],
    claims: [{ claim_id: "f:abc123#0", text: "요약", url: "https://example.org", quote: "Quote text", status: "supported" }],
  });
  const out = html(TodayStories, {
    date: v2.date,
    fingerprint: "tabs",
    archived: true,
    stories: [{
      headline: "Pithio",
      hook: "짧은 훅",
      what: "출력을 줄인다. [f:abc123#0]",
      card: c,
      tech: { relation: "update", coverageCount: 3 },
    }],
  });
  assert.doesNotMatch(out, /f:abc123#0/);
  assert.match(out, /날짜별 AI 레이더/);
  assert.match(out, /CLI 도구/);
  assert.match(out, /업데이트 · 3회/);
  assert.match(out, /핵심 이해.*어떻게·차이·한계.*원문·근거/);
  assert.match(out, /근거 1 보기/);
});

test("buildFallbackStories caps to 5 unique-event cards sorted by tier and score and buildFeedStories pairs feed items", () => {
  const many = Array.from({ length: 7 }, (_, i) => card(`id_${i}`, i < 2 ? "worth_watching" : "must_know", 70 + i, {
    event_id: i === 6 ? "ev_5" : `ev_${i}`,
  }));
  const fallback = buildFallbackStories({ ...v2, cards: many });
  assert.equal(fallback.length, 5);
  assert.equal(fallback[0].card.card_id, "id_6");
  assert.ok(!fallback.some((story: any) => story.card.card_id === "id_5"));

  const feed = {
    tiers: { must: "worth_trying" },
    stories: [{
      story_id: "s1",
      why_source: "chief",
      why_reason: "개발 환경에 바로 적용할 수 있어요.",
      headline: "헤드라인",
      hook: "훅",
      primary_card_id: "must",
      technology_id: "gh:owner/repo",
      what: { text: "바뀌었다.", claim_ids: ["c"] },
      why: null,
      content: { type: "story", paragraphs: [] },
    }],
  };
  const paired = buildFeedStories(feed, v2, { items: [{ ...technology, coverage_relation: "rediscovery", coverage_count: 2, representative_card_id: "must" }] });
  assert.equal(paired?.length, 1);
  assert.equal(paired?.[0].tech?.relation, "rediscovery");
  assert.equal(paired?.[0].card.tier, "worth_trying");
  assert.match(html(TodayStories, { date: v2.date, fingerprint: "chief", stories: paired }), /왜 골랐나요 · AI 판단/);
});

test("Editorial notes label actions and explain automatic ordering", () => {
  const cards = v2.cards;
  const feed = { action_needed: [{ card_id: cards[0].card_id, action: "설정을 확인하세요." }] };
  assert.equal(html(EditorialNotes, { feed }), "");
  const action = html(ActionNeeded, { feed, cards });
  assert.match(action, /조치 필요 · AI 판단/);
  assert.doesNotMatch(action, /class="notice"/);
  assert.match(action, /설정을 확인하세요/);
  assert.match(html(EditorialNotes, { feed: { fallback: true, fallback_reason: "budget" } }), /자동 순서 · 예산 또는 호출 상한 도달/);
});

test("Today warns about prompt drift and accepts manifests without the field", () => {
  const run = { date: "2026-12-09" };
  assert.equal(html(PromptDriftNotice, { run }), "");
  assert.equal(html(PromptDriftNotice, { run: { ...run, prompt_drift: [] } }), "");
  const prompt_drift = [{ agent: "claude_scheduled", slot: "A", seen: [null], expected: "radar-research-v3.6-A" }];
  assert.match(html(PromptDriftNotice, { run: { ...run, prompt_drift } }), /role="status".*예약 프롬프트 버전 확인 필요 · 1개 작업/);
});

const weekArchive = { items: [{
  item_id: "i", technology_id: "gh:org/tool", representative_card_id: "other", headline: "도구", detail_key: "gh-org-tool",
}] };
const edition = {
  schema_version: "edition-weekly-1.0", week: "2026-W50", range_start: "2026-12-07", range_end: "2026-12-13",
  generated_at: "2026-12-14T07:00:00+09:00", fallback: false,
  rising: [{ card_id: "c1", title: "급상승 카드", what: "`org/tool`은 도구다.", url: "https://github.com/Org/Tool",
    stars: 400, delta_7d: 300, delta_days: 3, star_history: [100, 250, 400], reason: "바로 써볼 수 있다",
    try_command: "npx tool", reappear: true }],
  discussed: [{ card_id: "c2", title: "반응 글", url: "javascript:alert(1)", hn_points: 412, reason: "비용을 줄인다" }],
  digest: [{ product: "org/cli", card_ids: ["c3"], changes: ["경로 버그 수정"], urls: ["https://github.com/org/cli/releases"], summary: "작은 수정" }],
};

test("a weekly edition shows measured days, AI labels and only safe links", () => {
  const out = html(WeekContent, { edition, archive: weekArchive });
  for (const text of ["+300", "3일간", "3일 동안 별 100개에서 400개로", "npx tool", "써볼 이유 · AI 판단", "지난번 소개 이후 급상승",
    "412점", "경로 버그 수정", "AI 판단", "#tech/gh-org-tool"]) assert.ok(out.includes(text), text);
  assert.ok(!out.includes("javascript:") && !out.includes("자동 순서") && !out.includes("7일간"));
});

test("discussed stories lead with points and link the title, detail and save action", () => {
  const discussed = [{ ...edition.discussed[0], card_id: "other", url: "https://www.example.org/post", hn_points: 1010 }];
  const out = html(SavedContext.Provider, {
    value: { has: () => false },
    children: createElement(WeekContent, { archive: weekArchive, edition: { ...edition, rising: [], discussed } }),
  });
  assert.match(out, /week-discussed-score"><strong>1,010점<\/strong> Hacker News/);
  assert.match(out, /<h3><a [^>]*href="https:\/\/www.example.org\/post"[^>]*>반응 글/);
  for (const text of [">example.org<", "왜 골랐나요 · AI 판단", "비용을 줄인다", "#tech/gh-org-tool", 'aria-label="도구 저장"']) {
    assert.ok(out.includes(text), text);
  }
});

test("an automatic weekly edition says so and never invents a reason", () => {
  const pick = { card_id: "c1", stars: 400, reason: null };
  const out = html(WeekContent, { archive: { items: [] },
    edition: { ...edition, fallback: true, fallback_reason: "budget", rising: [pick], discussed: [], digest: [] } });
  assert.match(out, /자동 순서 · 예산 또는 호출 상한 도달/);
  assert.ok(!out.includes("써볼 이유") && !out.includes("sparkline"));
  assert.match(out, /반응이 확인된 글이 없습니다/);
  assert.match(out, /이번 주에 소개할 제품 변경 사항이 없습니다/);
});

test("weekly product digest sorts busiest first, separates repo names, and folds long lists", () => {
  const makeMulti = (name: string, count: number, extra: object = {}) => ({
    product: name,
    card_ids: Array.from({ length: count }, (_, i) => `${name}-${i}`),
    changes: Array.from({ length: count }, (_, i) => `${name} 변경 ${i + 1}`),
    urls: ["https://github.com/org/app/releases/tag/v1.0.0"],
    summary: null,
    ...extra,
  });
  const digest = [
    ...Array.from({ length: 12 }, (_, i) => ({
      product: `single-${i}`,
      card_ids: [`s-${i}`],
      changes: [`단건 변경 ${i + 1}`],
      urls: [`https://example.com/${i}`, "javascript:alert(1)"],
      summary: null,
    })),
    makeMulti("mid/tool-a", 2),
    makeMulti("mid/tool-b", 2),
    makeMulti("mid/tool-c", 2),
    makeMulti("mid/tool-d", 2),
    makeMulti("mid/tool-e", 2),
    makeMulti("mid/tool-f", 2),
    makeMulti("mid/tool-g", 2),
    makeMulti("anthropics/claude-code", 5, {
      summary: "주요 기능과 안정성 개선이 함께 나왔다.",
      urls: [
        "https://github.com/anthropics/claude-code/releases/tag/v2.1.0",
        "https://github.com/anthropics/claude-code/releases/tag/v2.1.0",
        "https://claude.com/changelog/a",
        "https://claude.com/changelog/b",
      ],
    }),
    makeMulti("Claude", 3),
    makeMulti("top-3", 2),
    makeMulti("top-4", 2),
    makeMulti("top-5", 2),
    makeMulti("top-6", 2),
  ];
  const out = html(WeekContent, {
    archive: { items: [] },
    edition: { ...edition, rising: [], discussed: [], digest },
  });

  // Busiest tool appears before smaller ones and promotes repo name above owner/repo
  assert.ok(out.indexOf("claude-code") < out.indexOf("Claude"));
  assert.ok(out.indexOf("Claude") < out.indexOf("mid/tool-a"));
  assert.ok(out.indexOf("mid/tool-a") < out.indexOf("single-0"));
  assert.match(out, /<span class="digest-name"><strong>claude-code<\/strong><span class="digest-repo">anthropics\/claude-code<\/span><\/span>/);
  assert.match(out, /<span class="digest-name"><strong>Claude<\/strong><\/span>/);

  // Spotlight card previews 3 lines and folds remaining changes, deduplicates links, and labels AI summary
  assert.match(out, /변경 5건/);
  assert.match(out, /AI 판단.*주요 기능과 안정성 개선이 함께 나왔다/);
  assert.match(out, /나머지 2건 더 보기/);
  assert.match(out, /v2\.1\.0/);
  assert.match(out, /class="digest-link" href="https:\/\/example\.com\/0"/);
  assert.match(out, /<details class="digest-sources"><summary>원문 3개<\/summary>/);
  assert.equal(out.match(/href="https:\/\/github.com\/anthropics\/claude-code\/releases\/tag\/v2.1.0"/g)?.length, 1);
  for (const path of ["a", "b"]) {
    assert.ok(out.includes(`href="https://claude.com/changelog/${path}"`));
    assert.ok(out.includes(`</span> /changelog/${path}`));
  }
  assert.doesNotMatch(out, /claude\.com \(\d+\)/);
  assert.doesNotMatch(out, /javascript:/);

  // Remaining multi-change and 1-change items fold excess rows under "N개 더 보기"
  assert.match(out, /변경이 많은 도구.*6/);
  assert.match(out, /그 밖의 여러 건 변경.*7/);
  assert.match(out, /여러 건 변경 1개 더 보기/);
  assert.match(out, /한 건씩 바뀐 도구.*12/);
  assert.match(out, /한 건 변경 2개 더 보기/);
});

test("the weekly page separates loading, failure, no edition yet and an unknown week", () => {
  const page = (index: unknown, week: string | null = null) => html(WeekPage, { index, week, retry() {} });
  const published = { data: { manifest: { files: {
    "editorial/weekly/2026-W49.json": "a", "editorial/weekly/2026-W50.json": "b", "editorial/exposure.json": "c",
  } }, archive: weekArchive } };
  assert.match(page(null), /불러오는 중/);
  assert.match(page({ error: new Error() }), /다시 시도/);
  assert.match(page({ data: null }), /아직 발행된 이번 주 호가 없습니다/);
  assert.match(page(published, "nope"), /그 주의 호가 없습니다/);
  assert.match(page(published), /2026-W50/);
  assert.match(page(published), /href="#week\/2026-W49" aria-label="이전 호"/);
  const list = html(WeekArchive, { index: published, retry() {} });
  assert.ok(list.indexOf("2026-W50") < list.indexOf("2026-W49"));
});

test("other news leaves out shown events and weekly-lane cards", () => {
  const card = (id: string, lane?: string) => ({ card_id: id, event_id: id, title_ko: `제목 ${id}`, lane, tier: "worth_trying", sources: [] });
  const out = html(OtherNews, { cards: [card("shown"), card("rest"), card("week", "weekly")], shown: [card("shown")], items: new Map() });
  assert.ok(out.includes("제목 rest") && !out.includes("제목 shown") && !out.includes("제목 week"));
});

test("the more page lists cards Today does not show, with safe source and tech links", () => {
  const card = (id: string, extra: object = {}) => ({ card_id: id, event_id: id, title_ko: `제목 ${id}`,
    sources: [{ url: `https://example.org/${id}`, title: "t" }], ...extra });
  const weekly = { lane: "weekly" };
  const cards = [card("shown"), card("listed"), card("rest", weekly), card("week", weekly), card("act", weekly),
    card("twin", { ...weekly, event_id: "listed" }),
    card("bad", { ...weekly, sources: [{ url: "javascript:alert(1)", title: "t" }] })];
  const split = splitToday(cards, [card("shown")], ["act"]);
  assert.deepEqual(split.other.map((c: any) => c.card_id), ["listed"]);
  const rest = split.more;
  assert.deepEqual(rest.map((c: any) => c.card_id), ["rest", "week", "bad"]);
  const today = html(OtherNews, { cards, shown: [card("shown")], items: new Map() });
  assert.ok(today.includes("제목 listed") && !today.includes("제목 week"));
  const out = html(MoreNews, { date: "2026-12-17", cards: rest, items: new Map([["rest", { detail_key: "gh-org-rest" }]]) });
  assert.match(out, /class="row-title" href="https:\/\/example.org\/rest"[^>]*>제목 rest/);
  assert.ok(!out.includes("제목 shown") && !out.includes("제목 listed") && !out.includes("javascript:"));
  for (const text of ["제목 rest", "제목 week", "제목 bad", "example.org", 'href="https://example.org/rest"', "#tech/gh-org-rest", 'href="#today"']) {
    assert.ok(out.includes(text), text);
  }
  assert.match(html(MoreLink, { count: 3 }), /href="#today\/more">더 보기 · 오늘 화면에 없는 소식 3건/);
  assert.equal(html(MoreLink, { count: 0 }), "");
  assert.match(html(MoreNews, { date: "2026-12-17", cards: [], items: new Map() }), /더 볼 소식이 없어요/);
});

test("Explore renders the interactive radar map with category counts and active category state", () => {
  const archive = {
    items: [
      { ...technology, item_id: "i1", category: "MCP·도구 연결", briefing_date: "2026-12-16", coverage_count: 2, coverage_relation: "update", headline: "MCP 서버" },
      { ...technology, item_id: "i2", category: "AI 코딩 도구", briefing_date: "2026-12-01", coverage_count: 1, headline: "코딩 에이전트" },
      { ...technology, item_id: "i3", category: "보안·운영", briefing_date: "2026-11-01", coverage_count: 1, headline: "보안 스캐너" },
    ],
  };
  const baseOut = html(Explore, {
    result: { data: { archive } },
    filters: { q: "", cat: "", sort: "latest" },
    onFilters() {},
    retry() {},
  });
  assert.match(baseOut, /explore-radar-card/);
  assert.match(baseOut, /분야 × 최신성 레이더/);
  assert.match(baseOut, /기준 2026-12-16 · 3건/);
  assert.match(baseOut, /MCP·도구 연결 총 1건 \(최근 7일 1건, 최근 30일 0건, 30일 이전 0건\)/);
  assert.match(baseOut, /최근 7일.*1.*최근 30일.*1.*30일 이전.*1/);

  const activeOut = html(Explore, {
    result: { data: { archive } },
    filters: { q: "", cat: "MCP·도구 연결", sort: "latest" },
    onFilters() {},
    retry() {},
  });
  assert.match(activeOut, /class="radar-sector is-selected"[^>]*aria-pressed="true" aria-label="MCP·도구 연결 총 1건/);
  assert.match(activeOut, /<strong>MCP·도구 연결<\/strong> · 총 1건 \(최근 7일 1 · 30일 0 · 이전 0\) · 업데이트·재소개 1건/);

  const queryOut = html(Explore, {
    result: { data: { archive } },
    filters: { q: "코딩", cat: "", sort: "latest" },
    onFilters() {},
    retry() {},
  });
  assert.match(queryOut, /검색 일치 분포.*총 1건/);
  assert.match(queryOut, /AI 코딩 도구 총 1건/);
  assert.match(queryOut, /보안·운영 총 0건/);
});
