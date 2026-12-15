// 할일 트리 배치. 트리 맨 위 할일(상위 없는 할일·맥락)이 왼쪽, 자식이 오른쪽 열로 한 칸씩 나간다.
// 입력 자료(근거 문서)는 트리 맨 왼쪽 열 한 곳에 모이고 입력에서 할일로 선이 들어온다.
// 상위가 여럿인 할일은 서버가 고른 주 상위 밑에 한 번만 놓는다 — 다른 상위·선행 선은 tree-map.js 가 긋는다.
// 잎(보이는 자식이 없는 카드)이 위에서부터 한 줄씩 자리를 받고, 부모는 첫 자식과 마지막
// 자식의 가운데에 선다 — 자식이 하나면 일직선, 여럿이면 부채꼴로 퍼진다(참고 이미지의 노드 그래프).
// DOM 을 모르는 순수 함수라 node 로 바로 검사한다 (tests/tree_layout_check.mjs)

// 카드 한 장의 크기. 카드 안 줄(머리·제목 두 줄·꼬리)이 들어가는 높이로 고정한다 —
// 높이가 카드마다 다르면 형제 사이 간격이 들쭉날쭉해지고 선이 카드 가운데를 못 맞춘다
// 높이는 머리·제목 두 줄·관계 줄(근거 문서·다른 상위·선행 칩)·꼬리가 들어가는 만큼
export const CARD_W = 248;
export const CARD_H = 136;
export const COL_GAP = 72; // 열 사이. 곡선이 휘어 들어갈 자리
export const ROW_GAP = 16; // 형제 카드 사이
// 트리와 트리 사이. 트리마다 옅은 구획(레인)을 깔고 그 위쪽에 이름표를 얹으므로
// 이름표 자리(LANE_HEAD)와 구획 아래 여백(LANE_PAD)이 이 안에 들어간다
export const TREE_GAP = 64;
export const LANE_HEAD = 32;
export const LANE_PAD = 16;
const DONE = "done";
// 할일 하나 밑에 펼쳐 두는 결과물 카드 수. 넘으면 나머지를 '+N 더' 카드 한 장으로 접는다 —
// 한 세션이 문서 수십 건을 만들면 그 할일 가지가 판 높이를 다 먹는다. 누르면 그 할일만 다 펼친다
export const RESULT_SHOW = 3;
export const RESULT = "result";
export const MORE = "more";
export const INPUT = "input";

/**
 * trees: /api/todo-trees 의 trees. 반환은 그릴 카드(좌표 포함)·연결선·전체 크기.
 * hideDone 이면 끝난 가지를 뺀다. keep 은 숨김에서 빼 줄 할일 id —
 * 방금 완료로 바꾼 카드가 눌린 자리에서 바로 사라지지 않고 흐려진 채 남게 한다.
 * 할일의 docs(입력 자료)는 그 할일 왼쪽 열의 잎 카드, results(세션 결과물)는 하위 할일 다음에 오른쪽 열의 잎 카드가 된다.
 * openResults 는 결과물을 접지 않고 다 펼칠 할일 key
 */
export function layoutForest(trees, { hideDone = false, keep = new Set(), openResults = new Set() } = {}) {
  const cards = [];
  const edges = [];
  const lanes = [];
  const state = { cursor: LANE_HEAD, depth: 0 };
  const options = { hideDone, keep, openResults };
  let drawn = 0;
  for (const tree of trees) {
    if (hideDone && tree.complete && !hasKept(tree.children, keep)) continue;
    if (drawn) state.cursor += TREE_GAP - ROW_GAP;
    const top = state.cursor;
    // 입력 자료는 트리 맨 왼쪽 열 한 곳에 모은다 — 입력이 하나라도 있으면 트리 전체가 한 열 오른쪽으로 밀린다
    state.shift = tree.children.some((head) => hasInput(head, options)) ? 1 : 0;
    state.inputYs = [];
    // tree.children 은 맨 위 노드 하나다 — 그 카드가 곧 트리의 첫 카드(할일이면 할일 카드)
    tree.children.forEach((head) => place({ kind: head.kind ?? "todo", tree, data: head }, 0, null, state, options, cards, edges));
    lanes.push({ tree, top: top - LANE_HEAD, bottom: state.cursor - ROW_GAP + LANE_PAD });
    drawn += 1;
  }
  const columns = state.depth + 1;
  return {
    cards,
    edges,
    lanes,
    // 주 상위 밖의 연결(다른 상위·선행)을 그릴 때 양 끝 카드를 key 로 찾는다
    byKey: new Map(cards.map((card) => [card.key, card])),
    width: drawn ? columns * CARD_W + (columns - 1) * COL_GAP : 0,
    height: drawn ? state.cursor - ROW_GAP + LANE_PAD : 0,
  };
}

/** 그 노드를 그리는지. 끝났어도 아래에 안 끝난 할일이 있으면 남긴다 — 부모를 빼면 가지가 뜬다 */
export function isVisible(node, { hideDone = false, keep = new Set() } = {}) {
  if (!hideDone || node.status !== DONE || keep.has(node.id)) return true;
  return node.children.some((child) => isVisible(child, { hideDone, keep }));
}

/** 루트에서 그 할일까지 거치는 카드 key. 강조할 길을 고를 때 쓴다 */
export function pathKeys(layout, todoId) {
  const target = layout.cards.find((card) => card.kind === "todo" && card.data.id === todoId);
  const keys = new Set();
  for (let card = target; card; card = card.parent) keys.add(card.key);
  return keys;
}

// 할일·맥락은 서버가 준 key(t12·c3)
export function cardKey(kind, data) {
  return data.key ?? `t${data.id}`;
}

function place(item, depth, parent, state, options, cards, edges) {
  const inputs = inputItems(item.data);
  // 맨 위 카드만 트리 전체의 열 밀림(입력 열 자리)을 받고, 자식은 부모 depth + 1 로 따라간다
  if (!parent) depth += state.shift;
  const card = {
    key: cardKey(item.kind, item.data),
    kind: item.kind,
    tree: item.tree,
    data: item.data,
    parent,
    depth,
    x: depth * (CARD_W + COL_GAP),
    y: 0,
  };
  cards.push(card);
  state.depth = Math.max(state.depth, depth);
  const start = state.cursor;
  const kids = [
    ...item.data.children.filter((child) => isVisible(child, options)).map((child) => ({ kind: child.kind ?? "todo", data: child })),
    ...resultItems(item.data, options),
  ];
  const placed = kids.map((child) => {
    return place({ kind: child.kind, tree: item.tree, data: child.data }, depth + 1, card, state, options, cards, edges);
  });
  // 입력 카드가 자식 줄보다 많으면 그만큼 줄을 더 쓴다
  state.cursor = Math.max(state.cursor, start + Math.max(inputs.length, placed.length ? 0 : 1) * (CARD_H + ROW_GAP));
  const bottom = state.cursor - ROW_GAP;
  card.y = placed.length ? (placed[0].y + placed[placed.length - 1].y) / 2 : (start + bottom - CARD_H) / 2;
  const first = Math.max(start, card.y + CARD_H / 2 - (inputs.length * (CARD_H + ROW_GAP) - ROW_GAP) / 2);
  inputs.forEach((input, i) => {
    const y = freeInputRow(state, first + i * (CARD_H + ROW_GAP));
    const doc = { key: cardKey(input.kind, input.data), kind: input.kind, tree: item.tree, data: input.data, parent: card, depth: 0, x: 0, y };
    cards.push(doc);
    edges.push({ from: doc, to: card });
    state.cursor = Math.max(state.cursor, y + CARD_H + ROW_GAP);
  });
  placed.forEach((child) => edges.push({ from: card, to: child }));
  return card;
}

// 입력 열은 트리 전체가 같이 쓴다 — 다른 할일의 입력과 겹치면 겹치지 않는 가장 가까운 아래 칸으로 민다
function freeInputRow(state, wanted) {
  const step = CARD_H + ROW_GAP;
  let y = wanted;
  for (let hit = state.inputYs.find((used) => Math.abs(used - y) < step); hit !== undefined; hit = state.inputYs.find((used) => Math.abs(used - y) < step)) {
    y = hit + step;
  }
  state.inputYs.push(y);
  return y;
}

function hasInput(node, options) {
  return inputItems(node).length > 0 || node.children.some((child) => isVisible(child, options) && hasInput(child, options));
}

/** 할일의 입력 자료(근거 문서) 카드. 같은 문서가 그 할일의 결과물이면 결과물 쪽에만 둔다 */
export function inputItems(node) {
  const outputs = new Set((node.results ?? []).map((result) => result.ref));
  return (node.docs ?? [])
    .filter((doc) => !outputs.has(doc.ref))
    .map((doc) => ({ kind: INPUT, data: { ...doc, key: `${node.key}-in-${doc.ref}`, children: [] } }));
}

/** 할일 밑에 놓을 결과물 카드. 많으면 앞(서버가 최근 것부터 준다) RESULT_SHOW 장 + '+N 더' 한 장 */
export function resultItems(node, { openResults = new Set() } = {}) {
  const results = node.results ?? [];
  const items = results.map((result) => ({ kind: RESULT, data: result }));
  if (results.length <= RESULT_SHOW + 1 || openResults.has(node.key)) return items;
  const more = { key: `${node.key}-more`, owner: node.key, count: results.length - RESULT_SHOW, children: [] };
  return [...items.slice(0, RESULT_SHOW), { kind: MORE, data: more }];
}

function hasKept(nodes, keep) {
  return nodes.some((node) => keep.has(node.id) || hasKept(node.children, keep));
}
