// 진행 지도 그리기 — 할일 상세 개요 탭 맨 위. 배치는 progress-map-layout.js
import * as api from "./api.js";
import { t } from "./i18n.js";
import { ARROW, HEAD_H, ROW_GAP, ROW_H, layoutMap, startLeft } from "./progress-map-layout.js";

const SVG_NS = "http://www.w3.org/2000/svg";
const SESSION_KEY_CHARS = 8;
const CATEGORIES = {
  plan: t("progressMap.catPlan"),
  research: t("progressMap.catResearch"),
  analysis: t("progressMap.catAnalysis"),
  architecture: t("progressMap.catArchitecture"),
  design: t("progressMap.catDesign"),
  prep: t("progressMap.catPrep"),
  build: t("progressMap.catBuild"),
  debug: t("progressMap.catDebug"),
  qa: t("progressMap.catQa"),
  docs: t("progressMap.catDocs"),
};
const STATUSES = {
  todo: t("progressMap.todo"),
  doing: t("progressMap.doing"),
  done: t("progressMap.done"),
  failed: t("progressMap.failed"),
  skipped: t("progressMap.skipped"),
  pending_decision: t("progressMap.pendingDecision"),
  pending_confirm: t("progressMap.pendingConfirm"),
  waiting: t("progressMap.waiting"),
};
const PURPOSES = {
  primary: t("progressMap.purposePrimary"),
  cross_check: t("progressMap.purposeCrossCheck"),
  retry: t("progressMap.purposeRetry"),
};

const REFRESH_MS = 5000;

/**
 * 받은 지도를 place(칸)로 한 번 넘기고, live() 가 참인 동안 다시 읽어 같은 칸을 갱신
 * 내용이 그대로면 다시 그리지 않음 — 가로 스크롤·선택이 튀지 않게
 */
export function watchProgressMap(todoId, place, live) {
  const view = { itemLinks: false, left: null };
  let section = null;
  let shown = null;
  const tick = async () => {
    try {
      const payload = await api.getProgressMap(todoId);
      const latest = JSON.stringify(payload);
      if (latest !== shown) {
        shown = latest;
        const nodes = renderProgressMap(payload, todoId, view);
        if (section) section.replaceChildren(...nodes);
        else {
          section = element("div", "pm-section");
          section.append(...nodes);
          place(section);
        }
      }
    } catch (error) {
      if (error.status === 404) return;
      console.error(error);
    }
    if (live()) setTimeout(() => live() && tick(), REFRESH_MS);
  };
  tick();
}

// 머리(진행률·전환 버튼) + 지도. 단계가 없으면 제목과 미수립 표시만
// view: 다시 그려도 이어 갈 화면 선택 { itemLinks, left: 가로 스크롤(null 이면 아직 안 정함) }
export function renderProgressMap(payload, todoId, view = { itemLinks: false, left: null }) {
  if (!payload?.stages?.length) return [emptyHead()];
  const layout = layoutMap(payload);
  const canvas = element("div", "pm-canvas");
  canvas.style.width = `${layout.width}px`;
  canvas.style.height = `${layout.height}px`;
  const svg = edgeLayer(layout, `pm-arrow-${todoId}`);
  canvas.append(svg, ...layout.cards.map(cardNode));
  const scroller = element("div", "pm-scroll");
  scroller.append(canvas);
  // 오른쪽에 더 있으면 흐림
  const more = () =>
    scroller.classList.toggle("pm-more", scroller.scrollLeft + scroller.clientWidth < scroller.scrollWidth - 1);
  scroller.addEventListener("scroll", () => {
    view.left = scroller.scrollLeft;
    more();
  });
  // 폭이 생기는 때(처음 붙음·다시 그림·숨었다 나옴)마다 위치를 맞춤 — 폭이 없으면 scrollLeft 가 안 먹음
  let shown = false;
  const fit = () => {
    const visible = scroller.clientWidth > 0;
    if (visible && !shown) scroller.scrollLeft = view.left ?? startLeft(layout.cards);
    shown = visible;
    more();
  };
  if (globalThis.ResizeObserver) new ResizeObserver(fit).observe(scroller);
  return [head(payload, svg, view), scroller];
}

function emptyHead() {
  const row = element("div", "pm-head");
  row.append(titleLabel(), element("span", "pm-progress", t("progressMap.empty")));
  return row;
}

function titleLabel() {
  return element("p", "label", t("progressMap.title"));
}

function head(payload, svg, view) {
  const { done, total, percent } = payload.progress;
  const row = element("div", "pm-head");
  const count = element("span", "pm-progress", t("progressMap.progress", { done, total, percent: percent ?? 0 }));
  const bar = element("span", "pm-bar");
  const fill = element("span", "pm-bar-fill");
  fill.style.width = `${percent ?? 0}%`;
  bar.append(fill);
  row.append(titleLabel(), count, bar);
  if (payload.needs_close) row.append(element("span", "pm-chip warn", t("progressMap.needsClose")));
  const toggle = element("button", "pm-toggle");
  toggle.type = "button";
  const applyLinks = () => {
    svg.classList.toggle("pm-items", view.itemLinks);
    toggle.textContent = view.itemLinks ? t("progressMap.cardLinks") : t("progressMap.itemLinks");
  };
  toggle.addEventListener("click", () => {
    view.itemLinks = !view.itemLinks;
    applyLinks();
  });
  applyLinks();
  row.append(toggle);
  return row;
}

function edgeLayer(layout, markerId) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("class", "pm-edges");
  svg.setAttribute("width", layout.width);
  svg.setAttribute("height", layout.height);
  const defs = document.createElementNS(SVG_NS, "defs");
  const marker = document.createElementNS(SVG_NS, "marker");
  // 선이 끝나는 곳이 화살촉 밑변(refX 0). 크기는 선 굵기와 무관하게 ARROW
  Object.entries({
    id: markerId, viewBox: "0 0 8 8", refX: "0", refY: "4",
    markerWidth: ARROW, markerHeight: ARROW, markerUnits: "userSpaceOnUse", orient: "auto",
  })
    .forEach(([key, value]) => marker.setAttribute(key, value));
  const tip = document.createElementNS(SVG_NS, "path");
  tip.setAttribute("d", "M0 0 8 4 0 8z");
  tip.setAttribute("class", "pm-arrow");
  marker.append(tip);
  defs.append(marker);
  svg.append(defs);
  const draw = (list, className) =>
    list.forEach((edge) => {
      const path = document.createElementNS(SVG_NS, "path");
      path.setAttribute("d", edge.d);
      path.setAttribute("class", className);
      path.setAttribute("marker-end", `url(#${markerId})`);
      svg.append(path);
    });
  draw(layout.cardEdges, "pm-edge pm-edge-card");
  draw(layout.itemEdges, "pm-edge pm-edge-item");
  return svg;
}

function cardNode(c) {
  const node = element("div", "pm-card");
  Object.assign(node.style, { left: `${c.x}px`, top: `${c.y}px`, width: `${c.w}px`, height: `${c.h}px` });
  const top = element("div", "pm-card-head");
  top.style.height = `${HEAD_H}px`;
  const category = CATEGORIES[c.stage.category] ?? c.stage.category;
  const name = element("span", "pm-cat", category);
  if (c.stage.title && c.stage.title !== category) name.title = c.stage.title;
  top.append(stageIcon(c.stage.progress), name, element("span", `pm-who ${c.card.executor ?? "none"}`, executorLabel(c.card)));
  node.append(top);
  c.items.forEach((item, index) => {
    const row = itemNode(itemView(item));
    row.style.height = `${ROW_H}px`;
    if (index) row.style.marginTop = `${ROW_GAP}px`;
    node.append(row);
  });
  return node;
}

// 단계 상태 점 — 다 끝남·진행 중·그 밖
function stageIcon(progress) {
  const finished = progress.total && progress.done === progress.total;
  return element("span", `pm-stage-dot${finished ? " done" : progress.done ? " started" : ""}`);
}

function itemNode(view) {
  const row = element("div", "pm-item");
  row.dataset.status = view.status;
  const line = element("div", "pm-item-line");
  const title = element("span", "pm-item-title", view.title);
  title.title = view.title;
  const badge = element("span", "pm-badge", view.badge);
  badge.dataset.status = view.status;
  line.append(title, badge);
  const sub = element("div", "pm-item-sub");
  view.marks.forEach((mark) => sub.append(element("span", "pm-chip warn", mark)));
  view.runs.forEach((run) => sub.append(element("span", `pm-run ${run.status}`, run.label)));
  if (view.sub) {
    const text = element("span", "pm-item-note", view.sub);
    text.title = view.sub;
    sub.append(text);
  }
  row.append(line, sub);
  return row;
}

// 카드 머리 실행 주체 — 세션 id 앞부분 / 서브에이전트 / 외부 도구·모델 / 미정
export function executorLabel(card) {
  if (card.executor === "session") {
    const key = card.claude_session_id ?? String(card.session_id ?? "");
    return t("progressMap.session", { id: key.slice(0, SESSION_KEY_CHARS) });
  }
  if (card.executor === "subagent") return t("progressMap.subagent");
  if (card.executor === "external") {
    return [card.provider, card.model].filter(Boolean).join(" ") || t("progressMap.external");
  }
  if (card.worker === "session") return t("progressMap.separateSession");
  return t("progressMap.unassigned");
}

// 항목 줄 내용 — 배지·보조 줄·표시·수행 칩
export function itemView(item) {
  const count = item.target_count != null
    ? t("progressMap.count", { done: item.done_count ?? 0, target: item.target_count })
    : null;
  const ask = (item.asks ?? []).find((a) => a.status === "open");
  const sub = [count, item.reason ?? ask?.question].filter(Boolean).join(" · ");
  const runs = (item.runs ?? []).filter((run) => run.status !== "cancelled");
  const multi = runs.length > 1 || runs.some((run) => run.purpose === "cross_check");
  return {
    title: item.title,
    status: item.status,
    badge: STATUSES[item.status] ?? item.status,
    sub,
    marks: item.interrupted ? [t("progressMap.interrupted")] : [],
    runs: multi ? runs.map((run) => ({ status: run.status, label: runLabel(run) })) : [],
  };
}

function runLabel(run) {
  const who = run.model || run.provider || (run.executor === "subagent" ? run.agent_ref : null);
  return [PURPOSES[run.purpose] ?? run.purpose, who].filter(Boolean).join(" · ");
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
