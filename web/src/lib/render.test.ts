import assert from "node:assert/strict";
import test, { after, before } from "node:test";
import { fileURLToPath } from "node:url";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer, type ViteDevServer } from "vite";

// Components are TSX, so they are loaded through the Vite already used to build.
let server: ViteDevServer;
let SavedPage: any, SavedContext: any;
let Edition: any, Blocks: any, TechContent: any, TechMissing: any, resolveTechnology: any, replaceTechnologyRoute: any;
before(async () => {
  server = await createServer({
    root: fileURLToPath(new URL("../..", import.meta.url)),
    server: { middlewareMode: true, hmr: false, ws: false },
    appType: "custom", logLevel: "error",
  });
  ({ SavedPage, SavedContext } = await server.ssrLoadModule("/src/saved-page.tsx"));
  ({ Edition } = await server.ssrLoadModule("/src/briefing.tsx"));
  ({ TechContent, TechMissing } = await server.ssrLoadModule("/src/tech-page.tsx"));
  ({ resolveTechnology, replaceTechnologyRoute } = await server.ssrLoadModule("/src/lib/editorial-data.ts"));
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
