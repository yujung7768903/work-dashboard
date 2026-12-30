// 진행 지도 배치·표시 검사 — 열·위부터 채움·카드 나눔·화살표 방향과 중복 제거·상태 배지
// 실행: node tests/progress_map_check.mjs (tests/test_progress_map_ui.py 가 부른다)
import assert from "node:assert/strict";
import { bootKorean } from "./i18n_boot.mjs";

await bootKorean();
const { layoutMap, cardHeight, ARROW, CARD_GAP, CARD_W, COL_GAP, MARGIN, startLeft } = await import("../static/js/progress-map-layout.js");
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

const byKey = (layout, key) => layout.cards.find((c) => c.key === key);
const xs = (d) => [...d.matchAll(/(-?[\d.]+) (-?[\d.]+)/g)].map((m) => Number(m[1]));
const ys = (d) => [...d.matchAll(/(-?[\d.]+) (-?[\d.]+)/g)].map((m) => Number(m[2]));
const rising = (list) => list.every((x, i) => !i || x >= list[i - 1]);

{
  const layout = layoutMap(payload);
  assert.equal(byKey(layout, "1:0").x, MARGIN);
  assert.equal(byKey(layout, "2:0").x, MARGIN + CARD_W + COL_GAP);
  assert.equal(byKey(layout, "1:0").h, cardHeight(2));
  // 열마다 맨 위부터 — 실행 주체가 달라도 빈 자리를 두고 내려가지 않음
  assert.equal(byKey(layout, "2:0").y, MARGIN);
  assert.equal(byKey(layout, "3:0").y, MARGIN);
  assert.equal(byKey(layout, "3:1").y, MARGIN + cardHeight(1) + CARD_GAP);
  assert.equal(byKey(layout, "4:0").y, MARGIN + cardHeight(2) + CARD_GAP);
  // 카드 화살표: 1·2 → 3 은 카드 하나로
  assert.equal(layout.cardEdges.length, 3);
  assert.equal(layout.itemEdges.length, 4);
  assert.equal(layout.width, MARGIN * 2 + 3 * CARD_W + 2 * COL_GAP);
}

{
  // 선은 화살촉 밑변에서 수평으로 끝남
  const layout = layoutMap(payload);
  const { d } = layout.cardEdges[0];
  assert.equal(xs(d).at(-1), byKey(layout, "2:0").x - ARROW);
  assert.equal(ys(d).at(-1), ys(d).at(-2));
}

{
  // 같은 카드 안 선행은 항목 화살표만
  const layout = layoutMap({ stages: [{ id: 1, category: "build", progress: {}, cards: [card(null, null, [item(1, 0), item(2, 1)])] }], edges: [[1, 2]] });
  assert.equal(layout.cardEdges.length, 0);
  assert.equal(layout.itemEdges.length, 1);
  assert.equal(layoutMap({ stages: [], edges: [] }).height, 0);
}

{
  // 카드 안 첫 항목이 이른 열이어도 카드는 모든 선행 카드보다 오른쪽 — X(1) → Y(2) → Z(3@1, 4)
  const layout = layoutMap({ stages: [
    { id: 3, category: "design", progress: {}, cards: [card("session", 7, [item(3, 1), item(4, 3)])] },
    { id: 1, category: "plan", progress: {}, cards: [card("session", 7, [item(1, 0)])] },
    { id: 2, category: "build", progress: {}, cards: [card("session", 7, [item(2, 1), item(5, 2)])] },
  ], edges: [[1, 2], [1, 3], [2, 5], [5, 4], [3, 4]] });
  assert.deepEqual(["1:0", "2:0", "3:0"].map((key) => byKey(layout, key).slot), [0, 1, 2]);
  // 1→2→3 으로 이미 이어진 1→3 은 카드 화살표로 안 그림
  assert.deepEqual(layout.cardEdges.map((edge) => edge.key), ["1:0>2:0", "2:0>3:0"]);
  // 항목 화살표 1→3 은 사이 카드 아래로 지나감
  const skip = layout.itemEdges.find((edge) => edge.key === "1-3");
  assert.ok(skip.track > byKey(layout, "2:0").y + byKey(layout, "2:0").h);
  assert.ok(rising(xs(skip.d)), skip.d);
  assert.ok(layout.height > skip.track);
}

for (const edges of [[[1, 2], [2, 3]], [[1, 2], [4, 3]]]) {
  // 카드끼리 서로 기다림(X→Y→X) — 카드를 시간 순으로 나눠 왼쪽으로 가는 화살표가 없음
  const layout = layoutMap({ stages: [
    { id: 1, category: "build", progress: {}, cards: [card("session", 7, [item(1, 0), item(3, edges[1][0])])] },
    { id: 2, category: "qa", progress: {}, cards: [card(null, null, [item(4, 0), item(2, 1)])] },
  ], edges });
  assert.deepEqual(layout.cards.flatMap((c) => c.items.map((i) => i.id)).sort(), [1, 2, 3, 4], "항목은 한 번씩만");
  assert.equal(new Set(layout.cards.map((c) => c.key)).size, layout.cards.length);
  assert.equal(layout.cards.length, 3);
  [...layout.cardEdges, ...layout.itemEdges].forEach((edge) => assert.ok(rising(xs(edge.d)), edge.d));
}

{
  // 처음 위치 — 진행 중 카드 왼쪽에 앞 카드가 반쯤. 진행 중이 없으면 안 끝난 첫 카드, 다 끝났으면 맨 앞
  const at = (...statuses) => startLeft(statuses.map((status, slot) => ({
    x: MARGIN + slot * (CARD_W + COL_GAP), items: [item(slot, slot, { status })],
  })));
  const before = (slot) => MARGIN + slot * (CARD_W + COL_GAP) - COL_GAP - CARD_W / 2;
  assert.equal(at("done", "todo", "doing", "doing"), before(2));
  assert.equal(at("done", "skipped", "pending_decision", "todo"), before(2));
  assert.equal(at("doing", "todo"), 0);
  assert.equal(at("done", "done", "done"), 0);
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
  const failed = itemView(item(1, 0, { status: "failed", reason: "403 차단", target_count: 3, done_count: 1 }));
  assert.equal(failed.badge, "실패");
  assert.equal(failed.sub, "1/3건 · 403 차단");
  assert.deepEqual(failed.marks, []);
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
