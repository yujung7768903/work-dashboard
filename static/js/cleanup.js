// 매니저 탭 '청소' — 매니저 CLAUDE.md·전역 AGENTS.md·매니저 메모리 항목의 발화·추가일과 이슈·권장 (app/services/cleanup.py).
// 취합은 하루 한 번(크론 dash.py cleanup-build) — 화면은 그 결과를 읽고, 고른 답만 서버에 보낸다.
// 기본 필터는 봐야 할 이슈(답하지 않은 것). 줄을 누르면 원문·짝 문장·답 버튼이 펼쳐진다
// 왼쪽 체크로 여러 항목 고름 → 선택 바에서 같은 답 한 번에, 개선은 항목마다 문장이 달라 제외
import * as api from "./api.js";
import { fromKorean, t } from "./i18n.js";
import { CHEVRON_SVG, REFRESH_SVG } from "./icons.js";

const PAGE_SIZE = 20;
const BUILD_POLL_MS = 15000;
const VERDICTS = ["keep", "edit", "delete", "move", "hold"];
const BULK_VERDICTS = ["keep", "delete", "move", "hold"];
const COLS = 6;
// 이슈 종류 → 칩 색. 키를 문자열 그대로 둔다 — 사전 점검(tests/test_language.py)이 코드에서 키를 찾는다
const ISSUE = {
  conflict: ["permission", () => t("cleanup.issue.conflict")],
  duplicate: ["waiting", () => t("cleanup.issue.duplicate")],
  meaningless: ["", () => t("cleanup.issue.meaningless")],
  stale: ["prereq", () => t("cleanup.issue.stale")],
  move: ["working", () => t("cleanup.issue.move")],
};
const VERDICT_LABEL = {
  keep: () => t("cleanup.verdict.keep"),
  edit: () => t("cleanup.verdict.edit"),
  delete: () => t("cleanup.verdict.delete"),
  move: () => t("cleanup.verdict.move"),
  hold: () => t("cleanup.verdict.hold"),
};
const VERDICT_HINT = {
  keep: () => t("cleanup.verdictHint.keep"),
  edit: () => t("cleanup.verdictHint.edit"),
  delete: () => t("cleanup.verdictHint.delete"),
  move: () => t("cleanup.verdictHint.move"),
  hold: () => t("cleanup.verdictHint.hold"),
};
const FILTERS = {
  open: () => t("cleanup.filter.open"),
  conflict: () => t("cleanup.issue.conflict"),
  duplicate: () => t("cleanup.issue.duplicate"),
  meaningless: () => t("cleanup.issue.meaningless"),
  stale: () => t("cleanup.issue.stale"),
  move: () => t("cleanup.issue.move"),
  answered: () => t("cleanup.filter.answered"),
  all: () => t("cleanup.filter.all"),
};

let bound = false;
let data = null;
let filter = "open";
let page = 0;
let pollTimer = null;
const opened = new Set();
// 고른 항목 키, 지금 필터에 보이는 것만 유지 → 안 보이는 항목에 답이 가지 않게
const picked = new Set();

export async function renderCleanup() {
  bind();
  // 고칠 문장 입력 중 → 1분 폴링 재렌더가 입력을 지우지 않게 건너뜀
  if (document.activeElement?.classList?.contains("cleanup-edit")) return;
  try {
    data = await api.getCleanup();
  } catch (error) {
    document.getElementById("mgr-cleanup-items").replaceChildren(
      wideRow("mgr-error", t("manager.partFailed", { error: error.message }))
    );
    return;
  }
  draw();
  schedulePoll();
}

function bind() {
  if (bound) return;
  bound = true;
  const refresh = document.getElementById("mgr-cleanup-refresh");
  refresh.innerHTML = REFRESH_SVG;
  refresh.addEventListener("click", async () => {
    if (refresh.disabled) return;
    refresh.disabled = true;
    try {
      await renderCleanup();
    } finally {
      refresh.disabled = false;
    }
  });
  document.getElementById("cleanup-build").addEventListener("click", () =>
    act("cleanup-build", () => api.startCleanupBuild(), t("cleanup.buildStarted"))
  );
  document.getElementById("cleanup-apply").addEventListener("click", () =>
    act("cleanup-apply", () => api.applyCleanupRules(), t("cleanup.applyStarted"))
  );
  document.getElementById("cleanup-pick-all").addEventListener("change", (event) => {
    pageItems().forEach((item) => (event.target.checked ? picked.add(item.key) : picked.delete(item.key)));
    draw();
  });
  const bulk = document.getElementById("cleanup-bulk-actions");
  BULK_VERDICTS.forEach((verdict) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "mgr-perm-btn";
    button.dataset.verdict = verdict;
    button.textContent = VERDICT_LABEL[verdict]();
    button.title = VERDICT_HINT[verdict]();
    button.addEventListener("click", () => sendMany(verdict));
    bulk.append(button);
  });
  document.getElementById("cleanup-pick-clear").addEventListener("click", () => {
    picked.clear();
    draw();
  });
}

// 취합 중이면 끝날 때까지 다시 받는다 — 모델 판정에 수 분
function schedulePoll() {
  clearTimeout(pollTimer);
  if (data?.building) pollTimer = setTimeout(renderCleanup, BUILD_POLL_MS);
}

async function act(id, call, done) {
  const button = document.getElementById(id);
  if (button.disabled) return;
  button.disabled = true;
  try {
    await call();
    showNote(done);
    await renderCleanup();
  } catch (error) {
    showNote(fromKorean(error.message), true);
  } finally {
    button.disabled = false;
  }
}

function showNote(text, failed = false) {
  const line = document.getElementById("cleanup-note");
  line.hidden = false;
  line.className = failed ? "retro-form-note mgr-error" : "retro-form-note";
  line.textContent = text;
}

// ── 그리기 ────────────────────────────────────────────────────────────────

function draw() {
  drawHint();
  drawFilters();
  drawPending();
  const items = filtered();
  const visible = new Set(items.map((item) => item.key));
  [...picked].forEach((key) => visible.has(key) || picked.delete(key));
  document.getElementById("mgr-cleanup-count").textContent = String(data.items.filter((it) => it.open).length);
  const total = Math.max(1, Math.ceil(items.length / PAGE_SIZE));
  page = Math.min(page, total - 1);
  const body = document.getElementById("mgr-cleanup-items");
  if (!data.built_at) {
    body.replaceChildren(wideRow("mgr-empty", t("cleanup.notBuilt")));
  } else if (!items.length) {
    body.replaceChildren(wideRow("mgr-empty", t("cleanup.empty")));
  } else {
    const rows = [];
    pageItems().forEach((item) => {
      rows.push(itemRow(item));
      if (opened.has(item.key)) rows.push(detailRow(item));
    });
    body.replaceChildren(...rows);
  }
  drawPager(total);
  drawPicked();
}

function pageItems() {
  return filtered().slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE);
}

// 머리 체크(이 쪽 전체)·선택 바, 고른 것 없으면 바 숨김
function drawPicked() {
  const onPage = pageItems().filter((item) => picked.has(item.key)).length;
  const all = document.getElementById("cleanup-pick-all");
  const size = pageItems().length;
  all.disabled = !size;
  all.checked = size > 0 && onPage === size;
  all.indeterminate = onPage > 0 && onPage < size;
  const bar = document.getElementById("cleanup-bulk");
  bar.hidden = !picked.size;
  document.getElementById("cleanup-bulk-count").textContent = t("cleanup.picked", { count: picked.size });
}

function drawHint() {
  const parts = [];
  if (data.built_at) parts.push(t("cleanup.builtAt", { at: data.built_at.slice(5, 16).replace("T", " ") }));
  if (data.log_days != null) {
    parts.push(
      data.log_days < data.stale_from_days
        ? t("cleanup.logDaysEarly", { days: data.log_days, from: data.stale_from_days })
        : t("cleanup.logDays", { days: data.log_days })
    );
  }
  parts.push(data.mode === "inject" ? t("cleanup.injectOn") : t("cleanup.injectOff"));
  if (data.building) parts.push(t("cleanup.building"));
  if (data.errors?.length) parts.push(t("cleanup.judgeFailed", { count: data.errors.length }));
  document.getElementById("cleanup-hint").textContent = parts.join(" · ");
  document.getElementById("cleanup-build").disabled = Boolean(data.building);
}

function drawFilters() {
  const box = document.getElementById("cleanup-filters");
  const chips = Object.keys(FILTERS).map((key) => {
    const count = countFor(key);
    const button = document.createElement("button");
    button.type = "button";
    button.className = `mgr-cat${key === filter ? " on" : ""}`;
    button.textContent = `${FILTERS[key]()} ${count}`;
    button.addEventListener("click", () => {
      filter = key;
      page = 0;
      draw();
    });
    return button;
  });
  box.replaceChildren(...chips);
}

function drawPending() {
  const { rules = 0, round_rules: roundRules = 0, moves = 0 } = data.pending || {};
  const apply = document.getElementById("cleanup-apply");
  apply.hidden = !rules;
  apply.textContent = t("cleanup.applyRules", { count: rules });
  const parts = [];
  if (roundRules) parts.push(t("cleanup.pendingRound", { count: roundRules }));
  if (moves) parts.push(t("cleanup.pendingMoves", { count: moves }));
  document.getElementById("cleanup-pending").textContent = parts.join(" · ");
}

function countFor(key) {
  return matching(key).length;
}

function matching(key) {
  const items = data.items;
  if (key === "all") return items;
  if (key === "answered") return items.filter((it) => it.answer);
  if (key === "open") return items.filter((it) => it.open);
  return items.filter((it) => it.open && it.issues.some((issue) => issue.type === key));
}

function filtered() {
  return matching(filter);
}

// 표 여섯 칸 — 고르기 · 이슈 · 항목(요약·위치·매니저 의견) · 발화 · 추가일 · 권장
function itemRow(item) {
  const row = document.createElement("tr");
  row.className = `cleanup-row${picked.has(item.key) ? " picked" : ""}`;
  row.addEventListener("click", () => {
    if (opened.has(item.key)) opened.delete(item.key);
    else opened.add(item.key);
    draw();
  });
  const pick = cell("cleanup-col-pick");
  const box = document.createElement("input");
  box.type = "checkbox";
  box.checked = picked.has(item.key);
  box.setAttribute("aria-label", t("cleanup.pick", { text: item.text }));
  box.addEventListener("click", (event) => event.stopPropagation());
  box.addEventListener("change", () => {
    if (box.checked) picked.add(item.key);
    else picked.delete(item.key);
    row.classList.toggle("picked", box.checked);
    drawPicked();
  });
  pick.append(box);
  // 체크 칸 여백 클릭 → 줄 펼침 대신 고르기
  pick.addEventListener("click", (event) => {
    event.stopPropagation();
    if (event.target !== box) box.click();
  });
  const issues = cell("cleanup-col-issue");
  item.issues.forEach((issue) => issues.append(chip(...issueChip(issue.type))));
  const main = cell("cleanup-text");
  const title = document.createElement("div");
  title.textContent = item.text;
  const where = document.createElement("div");
  where.className = "cleanup-where";
  where.textContent = `${item.file}:${item.line_no}`;
  main.append(title, where);
  if (item.reason) {
    const reason = document.createElement("div");
    reason.className = "cleanup-reason";
    reason.textContent = t("cleanup.opinion", { reason: item.reason });
    main.append(reason);
  }
  const hits = cell("cleanup-col-num");
  hits.textContent = t("cleanup.hits", { top3: item.hits3, top10: item.hits10 });
  if (item.last_hit) hits.title = t("cleanup.lastHit", { at: item.last_hit.replace("T", " ") });
  const added = cell("cleanup-col-num");
  added.textContent = item.added || "-";
  const recommend = cell("cleanup-col-issue");
  if (item.answer) {
    recommend.append(chip("confirm", t("cleanup.answered", { verdict: VERDICT_LABEL[item.answer.verdict]?.() ?? "" })));
  } else if (item.recommend) {
    recommend.append(chip("", VERDICT_LABEL[item.recommend]()));
  }
  row.append(pick, issues, main, hits, added, recommend);
  return row;
}

function issueChip(type) {
  const [tone, label] = ISSUE[type] ?? ["", () => type];
  return [tone, label()];
}

// 펼침 — 원문 전체, 짝 문장(중복·충돌), 고칠 문장 입력, 답 버튼(권장은 강조)
function detailRow(item) {
  const row = document.createElement("tr");
  row.className = "retro-feedback-detail";
  const td = document.createElement("td");
  td.colSpan = COLS;
  const quote = document.createElement("pre");
  quote.className = "cleanup-quote";
  quote.textContent = item.quote;
  td.append(quote);
  item.issues
    .filter((issue) => issue.partner)
    .forEach((issue) => {
      const partner = data.items.find((it) => it.key === issue.partner);
      if (!partner) return;
      const line = document.createElement("p");
      line.className = "cleanup-partner";
      line.textContent = t("cleanup.partner", { file: `${partner.file}:${partner.line_no}`, text: partner.text });
      td.append(line);
    });
  if (item.answer?.note) {
    const note = document.createElement("p");
    note.className = "retro-note";
    note.textContent = fromKorean(item.answer.note);
    td.append(note);
  }
  const input = document.createElement("textarea");
  input.className = "cleanup-edit";
  input.rows = 2;
  input.value = item.issues.find((issue) => issue.edit)?.edit || item.text;
  input.setAttribute("aria-label", t("cleanup.editLabel"));
  const status = document.createElement("p");
  status.className = "retro-form-note";
  const actions = document.createElement("div");
  actions.className = "mgr-perm-actions cleanup-actions";
  VERDICTS.forEach((verdict) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `mgr-perm-btn${verdict === item.recommend ? " perm-yes" : ""}`;
    button.textContent = VERDICT_LABEL[verdict]();
    button.title = VERDICT_HINT[verdict]();
    button.addEventListener("click", () => send(item, verdict, input.value, actions, status));
    actions.append(button);
  });
  td.append(input, actions, status);
  td.addEventListener("click", (event) => event.stopPropagation());
  row.append(td);
  return row;
}

async function send(item, verdict, text, actions, status) {
  const buttons = [...actions.querySelectorAll("button")];
  buttons.forEach((button) => (button.disabled = true));
  status.className = "retro-form-note";
  status.textContent = t("cleanup.sending");
  try {
    const result = await api.answerCleanup(item.key, verdict, verdict === "edit" ? text : "");
    item.answer = { verdict, note: result.note };
    item.open = false;
    opened.delete(item.key);
    showNote(t("cleanup.done", { verdict: VERDICT_LABEL[verdict]() }) + (result.note ? ` — ${fromKorean(result.note)}` : ""));
    await renderCleanup();
  } catch (error) {
    status.className = "retro-form-note mgr-error";
    status.textContent = fromKorean(error.message);
    buttons.forEach((button) => (button.disabled = false));
  }
}

// 고른 항목에 같은 답, 제거는 되돌리기 어려워 확인창, 실패 항목은 고른 채 유지
async function sendMany(verdict) {
  const keys = [...picked];
  if (!keys.length) return;
  if (verdict === "delete" && !window.confirm(t("cleanup.confirmDeleteMany", { count: keys.length }))) return;
  const buttons = [...document.querySelectorAll("#cleanup-bulk button")];
  buttons.forEach((button) => (button.disabled = true));
  showNote(t("cleanup.sending"));
  try {
    const result = await api.answerCleanupMany(keys, verdict);
    result.done.forEach((key) => {
      picked.delete(key);
      opened.delete(key);
    });
    const parts = [t("cleanup.doneMany", { verdict: VERDICT_LABEL[verdict](), count: result.done.length })];
    result.notes.forEach((note) => parts.push(fromKorean(note)));
    if (result.failed.length) {
      parts.push(t("cleanup.failedMany", { count: result.failed.length, error: fromKorean(result.failed[0].error) }));
    }
    showNote(parts.join(" — "), result.failed.length > 0);
    await renderCleanup();
  } catch (error) {
    showNote(fromKorean(error.message), true);
  } finally {
    buttons.forEach((button) => (button.disabled = false));
  }
}

function drawPager(total) {
  const pager = document.getElementById("mgr-cleanup-pager");
  pager.hidden = total <= 1;
  if (pager.hidden) return pager.replaceChildren();
  const go = (index) => {
    page = index;
    draw();
  };
  const buttons = [arrow("prev", t("manager.pagePrev"), page === 0, () => go(page - 1))];
  for (let index = 0; index < total; index += 1) {
    const number = pagerButton(`mgr-page${index === page ? " on" : ""}`, false, () => go(index));
    number.textContent = String(index + 1);
    buttons.push(number);
  }
  buttons.push(arrow("next", t("manager.pageNext"), page === total - 1, () => go(page + 1)));
  pager.replaceChildren(...buttons);
}

function arrow(side, label, disabled, onClick) {
  const button = pagerButton(`mgr-page mgr-arrow ${side}`, disabled, onClick);
  button.innerHTML = CHEVRON_SVG;
  button.title = label;
  button.setAttribute("aria-label", label);
  return button;
}

function pagerButton(className, disabled, onClick) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = className;
  button.disabled = disabled;
  button.addEventListener("click", onClick);
  return button;
}

function cell(className) {
  const td = document.createElement("td");
  td.className = className;
  return td;
}

function chip(tone, text) {
  const span = document.createElement("span");
  span.className = `mgr-chip${tone ? ` ${tone}` : ""}`;
  span.textContent = text;
  return span;
}

function wideRow(className, text) {
  const row = document.createElement("tr");
  const td = document.createElement("td");
  td.colSpan = COLS;
  td.className = className;
  td.textContent = text;
  row.append(td);
  return row;
}
