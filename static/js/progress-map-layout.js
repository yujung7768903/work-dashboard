// 진행 지도 배치 — 카드 좌표·화살표. DOM 을 모르는 순수 함수 (tests/progress_map_check.mjs)

export const CARD_W = 156;
export const HEAD_H = 36; // 카드 머리
export const ROW_H = 44; // 항목 줄 — 제목 한 줄 + 보조 한 줄
export const ROW_GAP = 4;
export const PAD = 8; // 카드 아래·좌우 여백
export const COL_GAP = 36; // 곡선 + 화살촉 자리
export const CARD_GAP = 24; // 같은 열 위아래 카드 사이
export const ARROW = 9; // 화살촉 길이 — 선은 화살촉 밑변에서 끝남
const STUB = 3; // 화살촉 앞 곧은 구간
const BEND = 20; // 같은 카드 안 곡선이 왼쪽으로 휘는 폭
const TRACK_GAP = 8; // 카드 아래로 지나는 선끼리 간격
export const MARGIN = BEND; // 맨 왼쪽 열 안쪽 곡선 자리
const FINISHED = ["done", "failed", "skipped"];

/**
 * payload: map_payload. 반환 { cards, cardEdges, itemEdges, width, height }
 * 열 = 카드끼리 선행의 가장 긴 경로 — 화살표는 항상 오른쪽으로만 감. 열마다 위에서부터 채움
 */
export function layoutMap(payload) {
  const pairs = payload?.edges ?? [];
  const cards = splitCards(baseCards(payload?.stages ?? []), pairs);
  if (!cards.length) return { cards, cardEdges: [], itemEdges: [], width: 0, height: 0 };
  const { where, cardPairs, befores } = links(cards, pairs);
  cards.forEach((c) => { // splitCards 가 선행 카드를 앞에 둠
    c.slot = 1 + Math.max(-1, ...[...befores.get(c)].map((before) => before.slot));
  });
  const columns = placeColumns(cards, befores);
  const cardEdges = routeEdges(cardPairs.map(([a, b]) => ({
    key: `${a.key}>${b.key}`, a, y1: a.y + a.h / 2, b, y2: b.y + b.h / 2,
  })), columns);
  const itemEdges = routeEdges(pairs.filter(([a, b]) => where.has(a) && where.has(b)).map(([before, after]) => ({
    key: `${before}-${after}`,
    a: where.get(before), y1: rowY(where.get(before), before),
    b: where.get(after), y2: rowY(where.get(after), after),
  })), columns);
  return {
    cards,
    cardEdges,
    itemEdges,
    width: MARGIN * 2 + columns.length * (CARD_W + COL_GAP) - COL_GAP,
    height: Math.max(...cards.map(bottomOf), ...[...cardEdges, ...itemEdges].map((edge) => edge.track ?? 0)) + MARGIN,
  };
}

/**
 * 처음 보일 가로 위치 — 진행 중 카드(없으면 안 끝난 첫 카드) 왼쪽에 앞 카드가 반쯤 보이게
 * 다 끝났으면 맨 앞. 맨 끝 카드에서 넘치는 값은 브라우저가 스크롤 끝으로 맞춤
 */
export function startLeft(cards) {
  const leftmost = (test) => cards
    .filter((c) => c.items.some((item) => test(item.status)))
    .sort((a, b) => a.x - b.x)[0];
  const focus = leftmost((status) => status === "doing") ?? leftmost((status) => !FINISHED.includes(status));
  return focus ? Math.max(0, focus.x - COL_GAP - CARD_W / 2) : 0;
}

export function cardHeight(count) {
  return HEAD_H + count * ROW_H + Math.max(0, count - 1) * ROW_GAP + PAD;
}

function baseCards(stages) {
  return stages.flatMap((stage) => stage.cards.map((card, index) => ({
    key: `${stage.id}:${index}`, stage, card, items: [...card.items].sort((a, b) => a.col - b.col),
  })));
}

/**
 * 선행 카드가 앞에 오는 순서로 늘어놓음. 카드끼리 서로 기다리면(A→B→A) 시작 가능한 항목까지만
 * 한 카드로 끊고 나머지는 뒤 카드로 — 되돌아가는 화살표가 생기지 않게
 */
function splitCards(bases, pairs) {
  const befores = new Map(bases.flatMap((base) => base.items.map((item) => [item.id, []])));
  pairs.forEach(([before, after]) => {
    if (befores.has(before)) befores.get(after)?.push(before);
  });
  const placed = new Set();
  const parts = new Map();
  const result = [];
  let left = bases;
  while (left.length) {
    const choices = left.map((base) => ({ base, items: readyItems(base.items, befores, placed) }));
    const pick = choices.find(({ base, items }) => items.length === base.items.length)
      ?? choices.filter(({ items }) => items.length).sort((a, b) => a.items[0].col - b.items[0].col)[0];
    if (!pick) throw new Error("진행 지도 선행 관계 순환");
    const { base, items } = pick;
    items.forEach((item) => placed.add(item.id));
    const part = parts.get(base.key) ?? 0;
    parts.set(base.key, part + 1);
    result.push({ ...base, key: part ? `${base.key}.${part}` : base.key, items, w: CARD_W, h: cardHeight(items.length) });
    left = left
      .map((other) => (other === base ? { ...base, items: base.items.filter((item) => !placed.has(item.id)) } : other))
      .filter((other) => other.items.length);
  }
  return result;
}

// 앞서 놓인 항목과 이 카드 안 선행만으로 시작할 수 있는 항목. items 는 col 순이라 한 번만 훑음
function readyItems(items, befores, placed) {
  const ready = new Set();
  return items.filter((item) => {
    const ok = befores.get(item.id).every((before) => placed.has(before) || ready.has(before));
    if (ok) ready.add(item.id);
    return ok;
  });
}

// 항목 → 카드, 카드 → 바로 앞 카드들, 화살표로 그릴 카드 쌍(다른 카드를 거쳐 이미 이어진 쌍은 뺌)
function links(cards, pairs) {
  const where = new Map(cards.flatMap((c) => c.items.map((item) => [item.id, c])));
  const befores = new Map(cards.map((c) => [c, new Set()]));
  pairs.forEach(([before, after]) => {
    const a = where.get(before);
    const b = where.get(after);
    if (a && b && a !== b) befores.get(b).add(a);
  });
  const ancestors = new Map();
  cards.forEach((c) => {
    ancestors.set(c, new Set([...befores.get(c)].flatMap((before) => [before, ...ancestors.get(before)])));
  });
  const cardPairs = cards.flatMap((c) => {
    const direct = [...befores.get(c)];
    return direct.filter((a) => !direct.some((other) => ancestors.get(other).has(a))).map((a) => [a, c]);
  });
  return { where, cardPairs, befores };
}

// 열마다 위에서부터 — 앞 카드가 위에 있는 카드 먼저. 반환: 열별 카드 목록
function placeColumns(cards, befores) {
  const columns = [];
  cards.forEach((c) => (columns[c.slot] ??= []).push(c));
  const pull = (c) => {
    const ys = [...befores.get(c)].map((before) => before.y + before.h / 2);
    return ys.length ? ys.reduce((sum, y) => sum + y, 0) / ys.length : 0;
  };
  columns.forEach((column, slot) => {
    let y = MARGIN;
    column.sort((a, b) => pull(a) - pull(b)).forEach((c) => {
      c.x = MARGIN + slot * (CARD_W + COL_GAP);
      c.y = y;
      y += c.h + CARD_GAP;
    });
  });
  return columns;
}

// 옆 열은 바로 잇고, 열을 건너뛰는 선은 사이 카드들 아래 길(track)로 — 카드 뒤로 지나가지 않게
function routeEdges(list, columns) {
  const tracks = [];
  return list.map(({ key, a, y1, b, y2 }) => {
    if (a === b) return { key, d: bend(a.x, y1, y2) };
    const x1 = a.x + a.w;
    if (b.slot - a.slot === 1) return { key, d: arrowPath(x1, y1, b.x, y2) };
    const track = freeTrack(tracks, a.slot, b.slot, columns);
    return { key, track, d: trackPath(x1, y1, b.x, y2, track) };
  });
}

function freeTrack(tracks, from, to, columns) {
  let y = Math.max(...columns.slice(from + 1, to).flat().map(bottomOf)) + CARD_GAP / 2;
  const hit = (used) => used.from < to && from < used.to && Math.abs(used.y - y) < TRACK_GAP;
  for (let used = tracks.find(hit); used; used = tracks.find(hit)) y = used.y + TRACK_GAP;
  tracks.push({ from, to, y });
  return y;
}

function bottomOf(c) {
  return c.y + c.h;
}

function rowY(c, id) {
  return c.y + HEAD_H + c.items.findIndex((item) => item.id === id) * (ROW_H + ROW_GAP) + ROW_H / 2;
}

function wave(x1, y1, x2, y2) {
  const mid = (x1 + x2) / 2;
  return `C${mid} ${y1}, ${mid} ${y2}, ${x2} ${y2}`;
}

// 카드 오른쪽 끝 → 다음 카드 왼쪽 끝. 끝은 화살촉 밑변까지 곧게
function arrowPath(x1, y1, x2, y2) {
  const end = x2 - ARROW;
  return `M${x1} ${y1} ${wave(x1, y1, end - STUB, y2)} L${end} ${y2}`;
}

function trackPath(x1, y1, x2, y2, y) {
  const end = x2 - ARROW;
  return `M${x1} ${y1} ${wave(x1, y1, x1 + COL_GAP, y)} L${x2 - COL_GAP} ${y}`
    + ` ${wave(x2 - COL_GAP, y, end - STUB, y2)} L${end} ${y2}`;
}

// 같은 카드 안 — 왼쪽으로 휘었다 돌아옴
function bend(x, y1, y2) {
  return `M${x} ${y1} C${x - BEND} ${y1}, ${x - BEND} ${y2}, ${x - ARROW} ${y2}`;
}
