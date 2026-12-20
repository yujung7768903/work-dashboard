// 진행 지도 배치 — 카드 좌표·레인·화살표. DOM 을 모르는 순수 함수 (tests/progress_map_check.mjs)

export const CARD_W = 208;
export const HEAD_H = 36; // 카드 머리
export const ROW_H = 44; // 항목 줄 — 제목 한 줄 + 보조 한 줄
export const ROW_GAP = 4;
export const PAD = 8; // 카드 아래·좌우 여백
export const COL_GAP = 48; // 곡선 자리
export const LANE_GAP = 24;
export const MARGIN = 16;
const BEND = 28; // 같은 카드 안 화살표가 왼쪽으로 휘는 폭

/**
 * payload: map_payload. 반환 { cards, cardEdges, itemEdges, width, height }
 * 카드 열 = 항목 col 최솟값, 레인 = 실행 주체(가장 이른 열부터 위로)
 */
export function layoutMap(payload) {
  const cards = [];
  (payload?.stages ?? []).forEach((stage) => {
    stage.cards.forEach((card, index) => {
      const items = [...card.items].sort((a, b) => a.col - b.col);
      cards.push({
        key: `${stage.id}:${index}`,
        stage,
        card,
        items,
        lane: laneKey(card),
        col: Math.min(...items.map((item) => item.col)),
        h: cardHeight(items.length),
      });
    });
  });
  const slots = [...new Set(cards.map((c) => c.col))].sort((a, b) => a - b);
  const lanes = laneOrder(cards);
  let y = MARGIN;
  lanes.forEach((key) => {
    const rows = []; // 레인 안 줄마다 쓰인 화면 열
    cards
      .filter((c) => c.lane === key)
      .sort((a, b) => a.col - b.col)
      .forEach((c) => {
        const slot = slots.indexOf(c.col);
        let row = rows.findIndex((used) => !used.has(slot));
        if (row < 0) row = rows.push(new Set()) - 1;
        rows[row].add(slot);
        c.slot = slot;
        c.row = row;
      });
    rows.forEach((_, row) => {
      const inRow = cards.filter((c) => c.lane === key && c.row === row);
      inRow.forEach((c) => {
        c.x = MARGIN + c.slot * (CARD_W + COL_GAP);
        c.y = y;
        c.w = CARD_W;
      });
      y += Math.max(...inRow.map((c) => c.h)) + LANE_GAP;
    });
  });
  const width = MARGIN * 2 + Math.max(0, slots.length * (CARD_W + COL_GAP) - COL_GAP);
  const height = cards.length ? y - LANE_GAP + MARGIN : 0;
  const { cardEdges, itemEdges } = edges(payload?.edges ?? [], cards);
  return { cards, cardEdges, itemEdges, width, height };
}

export function cardHeight(count) {
  return HEAD_H + count * ROW_H + Math.max(0, count - 1) * ROW_GAP + PAD;
}

// 레인 구분 — 실행 주체. 미정은 미정끼리
export function laneKey(card) {
  return [card.executor, card.session_id, card.agent_ref].join("|");
}

function laneOrder(cards) {
  const first = new Map();
  cards.forEach((c, index) => {
    const seen = first.get(c.lane);
    if (!seen || c.col < seen.col) first.set(c.lane, { col: c.col, index: seen?.index ?? index });
  });
  return [...first.entries()].sort(([, a], [, b]) => a.col - b.col || a.index - b.index).map(([key]) => key);
}

// 카드 단위 — 다른 카드 사이 선행이 하나라도 있으면 하나. 항목 단위 — 선행마다 하나
function edges(pairs, cards) {
  const where = new Map();
  cards.forEach((c) => c.items.forEach((item, i) => where.set(item.id, { c, i })));
  const seen = new Set();
  const cardEdges = [];
  const itemEdges = [];
  pairs.forEach(([before, after]) => {
    const a = where.get(before);
    const b = where.get(after);
    if (!a || !b) return;
    const rowY = (p) => p.c.y + HEAD_H + p.i * (ROW_H + ROW_GAP) + ROW_H / 2;
    if (a.c === b.c) {
      const x = a.c.x;
      itemEdges.push({ key: `${before}-${after}`, d: bend(x, rowY(a), x, rowY(b)) });
      return;
    }
    itemEdges.push({ key: `${before}-${after}`, d: curve(a.c.x + a.c.w, rowY(a), b.c.x, rowY(b)) });
    const key = `${a.c.key}>${b.c.key}`;
    if (seen.has(key)) return;
    seen.add(key);
    cardEdges.push({ key, d: curve(a.c.x + a.c.w, a.c.y + a.c.h / 2, b.c.x, b.c.y + b.c.h / 2) });
  });
  return { cardEdges, itemEdges };
}

// 오른쪽 끝 → 왼쪽 끝 부드러운 곡선
export function curve(x1, y1, x2, y2) {
  const dx = Math.max(BEND, Math.abs(x2 - x1) / 2);
  return `M${x1} ${y1} C${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
}

// 같은 카드 안 — 왼쪽으로 휘었다 돌아옴
function bend(x1, y1, x2, y2) {
  return `M${x1} ${y1} C${x1 - BEND} ${y1}, ${x2 - BEND} ${y2}, ${x2} ${y2}`;
}
