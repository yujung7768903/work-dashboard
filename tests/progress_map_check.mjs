// 진행 지도 배치·표시 검사 — 레인·열·충돌 줄·카드 화살표 중복 제거·상태 배지·병렬 가능 표시
// 실행: node tests/progress_map_check.mjs (tests/test_progress_map_ui.py 가 부른다)
import assert from "node:assert/strict";
import { bootKorean } from "./i18n_boot.mjs";

await bootKorean();
const { layoutMap, cardHeight, CARD_W, COL_GAP, MARGIN } = await import("../static/js/progress-map-layout.js");
const { executorLabel, itemView, renderProgressMap, watchProgressMap } = await import("../static/js/progress-map.js");

const item = (id, col, extra = {}) => ({ id, title: `항목 ${id}`, status: "todo", col, runs: [], asks: [], ...extra });
const card = (executor, session_id, items, extra = {}) => ({ executor, session_id, agent_ref: null, items, ...extra });
const payload = {
  progress: { done: 1, total: 5, percent: 20 },
  stages: [
    { id: 1, category: "research", title: "조사", progress: {}, cards: [card("session", 7, [item(1, 0), item(2, 0)])] },
    { id: 2, category: "build", title: "제작", progress: {}, cards: [card("session", 7, [item(3, 1)])] },
    { id: 3, category: "qa", title: "QA", progress: {}, cards: [
      card("session", 7, [item(4, 2)]),
      card("subagent", null, [item(5, 2)], { agent_ref: "a1" }),
    ] },
    { id: 4, category: "docs", title: "문서", progress: {}, cards: [card("session", 7, [item(6, 0)])] },
  ],
  edges: [[1, 3], [2, 3], [3, 4], [3, 5]],
  missed_parallel: [[1, 2]],
  needs_close: false,
};

{
  // 계획이 없어도 제목은 남고 미수립으로 보임
  const node = (tag) => ({ tag, children: [], append(...kids) { this.children.push(...kids); } });
  globalThis.document = { ...globalThis.document, createElement: node };
  const nodes = renderProgressMap({ stages: [], edges: [], progress: { done: 0, total: 0, percent: null } }, 1);
  assert.equal(nodes.length, 1);
  assert.deepEqual(nodes[0].children.map((child) => child.textContent), ["진행 지도", "미수립"]);
}

{
  const layout = layoutMap(payload);
  const at = (key) => layout.cards.find((c) => c.key === key);
  // 열 = 카드 col 순위, 같은 실행 주체는 위 레인
  assert.equal(at("1:0").x, MARGIN);
  assert.equal(at("2:0").x, MARGIN + CARD_W + COL_GAP);
  assert.equal(at("1:0").y, MARGIN);
  assert.equal(at("2:0").y, MARGIN);
  assert.equal(at("1:0").h, cardHeight(2));
  // 같은 레인·같은 열 충돌 → 레인 안 아래 줄
  assert.ok(at("4:0").y > at("1:0").y);
  assert.equal(at("4:0").x, at("1:0").x);
  // 독립 실행 주체 → 세션 레인 아래
  assert.ok(at("3:1").y > at("4:0").y, "서브에이전트 레인은 세션 레인 전부 아래");
  // 카드 화살표: 1·2 → 3 은 카드 하나로
  assert.equal(layout.cardEdges.length, 3);
  assert.equal(layout.itemEdges.length, 4);
  assert.equal(layout.width, MARGIN * 2 + 3 * CARD_W + 2 * COL_GAP);
}

{
  // 같은 카드 안 선행은 항목 화살표만
  const layout = layoutMap({ stages: [{ id: 1, category: "build", progress: {}, cards: [card(null, null, [item(1, 0), item(2, 1)])] }], edges: [[1, 2]] });
  assert.equal(layout.cardEdges.length, 0);
  assert.equal(layout.itemEdges.length, 1);
  assert.equal(layoutMap({ stages: [], edges: [] }).height, 0);
}

{
  // 거꾸로 가는 선 — X(1@0, 3@2) · Y(2@1), 1→2→3. 카드를 가로지르지 않고 모든 카드 아래로 우회
  const layout = layoutMap({ stages: [
    { id: 1, category: "build", progress: {}, cards: [card("session", 7, [item(1, 0), item(3, 2)])] },
    { id: 2, category: "qa", progress: {}, cards: [card(null, null, [item(2, 1)])] },
  ], edges: [[1, 2], [2, 3]] });
  const bottom = Math.max(...layout.cards.map((c) => c.y + c.h));
  const low = (d) => Math.max(...d.match(/-?\d+(\.\d+)?/g).filter((_, i) => i % 2 === 1).map(Number));
  for (const edges of [layout.itemEdges, layout.cardEdges]) {
    const [forward, back] = edges;
    assert.equal(forward.back, false);
    assert.equal(back.back, true);
    assert.ok(low(back.d) > bottom, `우회선이 카드 아래로: ${back.d}`);
    assert.ok(Math.min(...back.d.match(/-?\d+(\.\d+)?/g).filter((_, i) => i % 2 === 0).map(Number)) >= 0, "왼쪽 밖으로 안 나감");
  }
  assert.ok(layout.height >= low(layout.itemEdges[1].d), "우회선이 캔버스 안");
}

{
  // 외부 도구는 provider 가 다르면 레인도 따로
  const layout = layoutMap({ stages: [{ id: 1, category: "qa", progress: {}, cards: [
    card("external", null, [item(1, 0)], { provider: "codex" }),
    card("external", null, [item(2, 0)], { provider: "gemini" }),
  ] }], edges: [] });
  assert.notEqual(layout.cards[0].lane, layout.cards[1].lane);
  assert.ok(layout.cards[1].y > layout.cards[0].y);
}

{
  // 3열이 상세 창(약 580px) 안에
  assert.ok(MARGIN * 2 + 3 * CARD_W + 2 * COL_GAP <= 580);
}

{
  assert.equal(executorLabel(card("session", 7, [], { claude_session_id: "abcdef0123456789" })), "세션 abcdef01");
  assert.equal(executorLabel(card("subagent", null, [])), "서브에이전트");
  assert.equal(executorLabel(card(null, null, [])), "미정");
  assert.equal(executorLabel(card(null, null, [], { worker: "session" })), "별도 세션");
  assert.equal(executorLabel(card("external", null, [], { provider: "codex", model: "gpt-5" })), "codex gpt-5");
  assert.equal(executorLabel(card("external", null, [item(1, 0)])), "외부 도구");
}

{
  const failed = itemView(item(1, 0, { status: "failed", reason: "403 차단", target_count: 3, done_count: 1 }), new Set([1]));
  assert.equal(failed.badge, "실패");
  assert.equal(failed.sub, "1/3건 · 403 차단");
  assert.deepEqual(failed.marks, ["병렬 가능했음"]);
  const waiting = itemView(item(2, 0, { status: "pending_decision", asks: [{ status: "open", question: "어느 쪽?" }] }));
  assert.equal(waiting.badge, "결정 대기");
  assert.equal(waiting.sub, "어느 쪽?");
  assert.equal(itemView(item(3, 0, { status: "skipped", reason: "불필요" })).badge, "건너뜀");
  // 교차 검증 — 수행마다 칩
  const cross = itemView(item(4, 0, { status: "done", runs: [
    { purpose: "primary", status: "done", executor: "session" },
    { purpose: "cross_check", status: "running", executor: "external", model: "gpt-5" },
  ] }));
  assert.deepEqual(cross.runs.map((run) => run.label), ["수행", "교차 검증 · gpt-5"]);
  assert.deepEqual(itemView(item(5, 0, { runs: [{ purpose: "primary", status: "planned" }] })).runs, []);
}

// 아직 안 뜬 별도 세션 카드 둘은 같은 열이어도 각자 레인 — 제작에서 화살표가 둘로 갈라져 들어감
{
  const payload = { stages: [{ id: 1, category: "qa", cards: [
    card(null, null, [item(10, 1)], { worker: "session" }),
    card(null, null, [item(11, 1)], { worker: "session" }),
  ] }], edges: [] };
  const { cards } = layoutMap(payload);
  assert.notEqual(cards[0].lane, cards[1].lane);
}

{
  // 열려 있는 동안만 다시 읽고, 내용이 바뀔 때만 다시 그림
  const node = (tag) => ({
    tag, children: [], draws: 0,
    append(...kids) { this.children.push(...kids); },
    replaceChildren(...kids) { this.children = kids; this.draws += 1; },
    querySelector: () => null,
  });
  globalThis.document = { ...globalThis.document, createElement: node };
  const pending = [];
  const realTimeout = globalThis.setTimeout;
  globalThis.setTimeout = (fn, ms) => pending.push({ fn, ms });
  const settle = () => new Promise((done) => realTimeout(done, 0));
  let reads = 0;
  let mark = 1;
  globalThis.fetch = async () => {
    reads += 1;
    return { ok: true, status: 200, json: async () => ({ stages: [], mark }) };
  };
  const step = async () => { pending.shift().fn(); await settle(); };
  let open = true;
  const placed = [];
  watchProgressMap(1, (section) => placed.push(section), () => open);
  await settle();
  assert.equal(placed.length, 1);
  assert.equal(pending[0].ms, 5000);
  await step();
  assert.deepEqual([reads, placed[0].draws], [2, 0], "같은 내용이면 다시 그리지 않음");
  mark = 2;
  await step();
  assert.deepEqual([reads, placed[0].draws, placed.length], [3, 1, 1], "바뀌면 같은 칸을 다시 그림");
  open = false;
  await step();
  assert.deepEqual([reads, pending.length], [3, 0], "닫히면 읽지 않고 멈춤");
  globalThis.setTimeout = realTimeout;
}

console.log("progress map ok");
