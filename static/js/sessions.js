// 세션·할일 상세 팝업. 사용량 레일·트리·매니저가 모두 이 팝업 하나를 쓴다
import * as api from "./api.js";
import { t } from "./i18n.js";
import { linkify } from "./linkify.js";
import { decisionCard, labelled } from "./decision-answer.js";
import { prereqChip, prereqList } from "./prereq.js";
import { stepList } from "./steps.js";
import { reportCard } from "./task-report.js";
import { permissionCard } from "./permission-answer.js";
import { todoActions, todoLabels, todoTags } from "./todo-actions.js";
import { TREE_TAB, treePane } from "./detail-tree.js";

const UNCLASSIFIED_LABEL = t("session.unclassified");
const ROLE_LABELS = { user: t("session.roleUser"), assistant: t("session.roleAssistant") };
// 상세 = 매니저 줄에서 열 때만(사용자 요청·결정·완료 보고 등 그 일의 기록), 트리 = 늘
const DETAIL_TAB = "detail";
const OVERVIEW_TAB = "overview";
const SESSION_TAB = "session";
const WORKTREE_TAB = "worktree";
const TABS = [
  [DETAIL_TAB, t("manager.popupTabDetail")],
  [OVERVIEW_TAB, t("session.tabOverview")],
  [SESSION_TAB, t("session.tabSession")],
  [WORKTREE_TAB, t("common.worktree")],
  [TREE_TAB, t("manager.popupTabTree")],
];
// 워크트리 상태 → (배지 글자, 설명). 병합·삭제된 워크트리도 이름과 상태로 남는다
const WORKTREE_STATES = {
  create: [t("worktree.stateCreated"), t("worktree.stateCreatedHint")],
  working: [t("worktree.stateWorking"), t("worktree.stateWorkingHint")],
  merged: [t("worktree.stateMerged"), t("worktree.stateMergedHint")],
  deleted: [t("worktree.stateDiscarded"), t("worktree.stateDiscardedHint")],
};
// 개요 History 의 이벤트. 실제 순서는 시각으로 정렬하므로 여기 순서는 라벨 짝짓기용일 뿐
const TIME_FIELDS = [
  ["created_at", t("history.created")],
  ["updated_at", t("history.updated")],
  ["completed_at", t("history.completed")],
];
// 워크트리 History 의 이벤트. 끝난 시각은 하나만 채워진다 —
// 병합됐으면 merged_at, 병합 없이 지웠으면 deleted_at
// 착수 조건 항목 표시. 판정 못 하는 항목(자유 문장·확인 명령)은 물음표로 남는다
const CONDITION_MARKS = { met: "✓", unmet: "✗", unknown: "?" };
const WORKTREE_TIME_FIELDS = [
  ["created_at", t("history.created")],
  ["merged_at", t("history.merged")],
  ["deleted_at", t("history.deleted")],
];

// 팝업 세션 탭의 답 기다리기 폴링. 첫 전송 뒤에만 돈다
let detailTimer = null;
const DETAIL_POLL_MS = 3000;
// 권한 답을 넘긴 뒤 칸을 다시 읽는 지연. 매니저 훅이 결정 파일을 1초마다 읽고 요청을 닫는다
const PERMISSION_RELOAD_MS = 1500;
// 매니저 할일의 권한 막힘 표시(tasks.blocked) — 할일 상세가 결정 대기·직접 할 일과 따로 '권한 대기'로 모은다
const PERMISSION_BLOCK = "permission";
const SENT_PREVIEW_CHARS = 60;
// 절대 시각 — 매니저 탭 최근 완료가 쓴다.
// 오늘 것은 시:분만, 날이 넘어간 것에만 날짜를 붙인다 (경과 칸이 어제인지 알려 준다)
export function formatClock(iso) {
  if (!iso) return "";
  const ms = Date.parse(iso);
  if (Number.isNaN(ms)) return "";
  const at = new Date(ms);
  const pad = (value) => String(value).padStart(2, "0");
  const clock = `${pad(at.getHours())}:${pad(at.getMinutes())}`;
  if (at.toDateString() === new Date().toDateString()) return clock;
  return `${pad(at.getMonth() + 1)}-${pad(at.getDate())} ${clock}`;
}

// 경과 시간 표기. usage.js 에도 같은 규칙의 구현이 따로 있다
export function formatAge(iso) {
  if (!iso) return "";
  const ms = Date.parse(iso);
  if (Number.isNaN(ms)) return "";
  const sec = Math.max(0, Math.floor((Date.now() - ms) / 1000));
  if (sec < 60) return `${sec}s`;
  if (sec < 3600) return `${Math.floor(sec / 60)}m`;
  if (sec < 86400) return `${Math.floor(sec / 3600)}h`;
  return `${Math.floor(sec / 86400)}d`;
}

// 할일 상세 팝업 하나 — 보드·트리·세션 줄·사용량 레일·워크트리·매니저 줄이 모두 이것을 연다
// 여는 경로는 첫 탭과 상세 탭 유무만 바꿈: 매니저 줄 → 상세, 세션 → 세션, 할일 → 개요
//   target.todo / target.session — 개요·세션·워크트리·트리의 대상. 둘 다 없으면 대시보드 할일 없는 일
//   target.detail — { title, nodes }: 상세 탭 내용(manager.js 가 만듦)
//   target.solo — 트리에 그릴 할일이 없을 때 카드 한 장의 줄 표기
let openSeq = 0;
// 분류 저장 뒤 같은 대상(상세 탭 포함)으로 다시 열기용
let openedTarget = null;

export function openDetail(target) {
  // 상세·트리 칸은 바로 그림, 개요·세션·워크트리는 받은 뒤 채움 → 상세 칸의 답 상자·입력은 다시 만들지 않음
  const dialog = document.getElementById("session-modal");
  const body = document.getElementById("session-modal-body");
  stopDetailPolling();
  dialog.addEventListener?.("close", stopDetailPolling, { once: true });
  const seq = (openSeq += 1);
  openedTarget = target;
  const tab = target.tab ?? (target.detail ? DETAIL_TAB : target.session ? SESSION_TAB : OVERVIEW_TAB);
  const panes = {};
  if (target.detail) panes[DETAIL_TAB] = detailPane(target.detail.nodes);
  [OVERVIEW_TAB, SESSION_TAB, WORKTREE_TAB].forEach((key) => {
    panes[key] = element("div", "dlg-pane", t("common.loading"));
    panes[key].dataset.tab = key;
  });
  const tree = treePane();
  panes[TREE_TAB] = tree;
  const head = target.detail ? [detailHead(target.detail.title)] : [];
  const bar = tabBar(panes, tab);
  const draw = () => body.replaceChildren(...head, bar, ...Object.values(panes));
  showPane(panes, tab);
  draw();
  // 하단 고정 바(확인 대기 완료·피드백) — 본문 스크롤 밖, 팝업 아래에 붙음. 다른 팝업을 열면 치움
  dialog.querySelector?.(".dlg-footer")?.remove();
  if (target.footer) dialog.append(target.footer);
  if (!dialog.open) dialog.showModal();
  if (!target.todo && !target.session) {
    fillPanes(panes, { session: null, messages: [], todos: [], worktrees: [], categories: [] }, target);
    draw();
    tree.setTarget({ todoId: null, solo: target.solo });
    return;
  }
  const failed = (error) => {
    [OVERVIEW_TAB, SESSION_TAB, WORKTREE_TAB].forEach((key) => {
      panes[key].textContent = error.message;
    });
  };
  loadContext(target).then(
    (context) => {
      if (seq !== openSeq) return;
      // 트리 대상 먼저 → 다른 칸 렌더 실패와 무관
      const todo = context.todos?.[0] ?? null;
      tree.setTarget({ todoId: target.todo?.id ?? todo?.id ?? null, todo, solo: target.solo });
      try {
        fillPanes(panes, context, target);
        draw();
      } catch (error) {
        failed(error);
      }
    },
    (error) => {
      if (seq !== openSeq) return;
      failed(error);
      tree.setTarget({ todoId: target.todo?.id ?? null, solo: target.solo });
    }
  );
}

// 받은 뒤 칸 교체 — 지금 보이는 탭은 그대로
function fillPanes(panes, context, target) {
  const built = {
    [OVERVIEW_TAB]: overviewPane(context.todos),
    [SESSION_TAB]: sessionPane({ ...context, notice: target.notice }),
    [WORKTREE_TAB]: worktreePane(context.worktrees),
  };
  Object.entries(built).forEach(([key, pane]) => {
    pane.dataset.tab = key;
    pane.hidden = panes[key].hidden;
    panes[key] = pane;
  });
}

// 두 갈래 입력을 같은 모양으로 맞춘다 — 이후 렌더는 어디서 열렸는지 모른다
async function loadContext(target) {
  const categories = await api.getCategories();
  const common = { categories };
  if (target.session) {
    const detail = await api.getSession(target.session.id);
    return { ...detail, ...common };
  }
  const { todo, sessions, worktrees } = await api.getTodo(target.todo.id);
  // 할일에서 열면 세션 탭은 그 할일을 마지막으로 잡은 세션을 보여준다
  const detail = sessions.length ? await api.getSession(sessions[0].id) : null;
  return {
    session: detail?.session ?? null,
    messages: detail?.messages ?? [],
    todos: [todo],
    worktrees,
    ...common,
    // 할일에서 열면 세션 탭 머리도 개요와 같은 할일 표기를 쓴다
    fromTodo: true,
  };
}

// 매니저 줄에서 연 일의 제목 — 할일 제목과 다를 수 있음(보조 세션 이름·권한 요청)
function detailHead(title) {
  const head = element("div", "dlg-head");
  head.append(element("p", "dlg-title", title));
  return head;
}

function detailPane(nodes) {
  const pane = element("div", "dlg-pane dlg-detail");
  pane.dataset.tab = DETAIL_TAB;
  pane.append(...nodes);
  return pane;
}

function showPane(panes, key) {
  Object.entries(panes).forEach(([paneKey, pane]) => {
    pane.hidden = paneKey !== key;
    pane.onShow?.(paneKey === key);
  });
}

function tabBar(panes, active) {
  const bar = element("div", "dlg-tabs");
  TABS.filter(([key]) => panes[key]).forEach(([key, label]) => {
    const button = element("button", null, label);
    button.type = "button";
    button.dataset.tab = key;
    button.classList.toggle("active", key === active);
    button.addEventListener("click", () => {
      Array.from(bar.children).forEach((node) => node.classList.remove("active"));
      button.classList.add("active");
      showPane(panes, key);
    });
    bar.appendChild(button);
  });
  return bar;
}

function overviewPane(todos) {
  const pane = element("div", "dlg-pane");
  if (!todos?.length) {
    pane.appendChild(element("p", "muted", t("session.noTodos")));
    return pane;
  }
  todos.forEach((todo) => pane.appendChild(todoBlock(todo)));
  return pane;
}

// 제목이 요약 안 된 자동 생성 할일 표시. 보드 줄과 팝업 개요가 같은 표시를 쓴다
export function rawTitleMark() {
  const mark = element("span", "raw-title", t("session.rawTitle"));
  mark.title = t(
    "session.rawTitleHint"
  );
  return mark;
}

function todoBlock(todo) {
  const block = element("div", "dlg-section");
  // 결정 칸은 팝업을 여는 동안 한 번 받아 둔다 — 수정했다 돌아와도 같은 칸(입력 중인 의견 포함)을 다시 끼운다
  block.decisionSlot = element("div", "dlg-decisions");
  block.decisionSlot.hidden = true;
  // 권한 요청 칸도 같은 이유로 한 번 받아 둔다. 결정보다 위 — 권한 창은 세션을 지금 멈춰 세우고, 매니저 훅은
  // 9분만 기다린 뒤 화면에서 닿지 않는 터미널 프롬프트로 넘긴다
  block.permissionSlot = element("div", "dlg-permissions");
  block.permissionSlot.hidden = true;
  fillTodoBlock(block, todo);
  loadPermissions(block.permissionSlot, todo.id);
  loadDecisions(block.decisionSlot, todo.id);
  return block;
}

// 그 할일을 잡은 세션이 기다리는 권한 — 도구·명령 전문·대상·기다린 시간. 세션 목록(claude agents)을 거쳐 와서
// 개요와 따로 받는다. 기다리는 권한이 없으면 칸을 숨긴 채 둔다
function loadPermissions(slot, todoId) {
  api
    .getTodoPermissions(todoId)
    .then((payload) => fillPermissions(slot, todoId, payload?.items))
    .catch((error) => {
      slot.hidden = false;
      slot.replaceChildren(element("p", "muted", t("permission.loadFailed", { error: error.message })));
    });
}

function fillPermissions(slot, todoId, items) {
  const list = Array.isArray(items) ? items : [];
  slot.hidden = !list.length;
  if (!list.length) {
    slot.replaceChildren();
    return;
  }
  const reload = () => loadPermissions(slot, todoId);
  const label = element("p", "label", t("permission.title"));
  label.append(element("span", "dlg-badge open", String(list.length)));
  // 칸은 팝업을 열 때 한 번 읽는다 — 그 뒤에 온 요청·닫힌 요청은 이 버튼으로 다시 읽는다
  const refresh = element("button", "perm-reload", t("permission.reload"));
  refresh.type = "button";
  refresh.addEventListener("click", reload);
  label.append(refresh);
  const onAnswered = () => setTimeout(reload, PERMISSION_RELOAD_MS);
  slot.replaceChildren(label, ...list.map((item) => permissionCard(item, { onAnswered })));
}

// 그 할일에 붙은 결정 — 사용자 답을 기다리는 것과 이미 답한 것(다시 답할 수 있다). 매니저 CLI 를 거쳐 와서
// 개요와 따로 받는다: 늦거나 실패해도 개요는 먼저 뜬다. 붙은 결정이 없거나 매니저가 없는 PC 면 칸을 숨긴 채 둔다.
// 제목 바로 아래에 둔다 — 이 할일에서 사람이 지금 해야 할 일이 그것이다.
// 같은 규칙으로 붙은 직접 할 일·확인 대기(reports)도 같은 응답에 실려 와 결정 아래에 그린다(static/js/task-report.js)
function loadDecisions(slot, todoId) {
  api
    .getTodoDecisions(todoId)
    .then((payload) =>
      fillDecisions(slot, payload?.items, payload?.reports, () => loadDecisions(slot, todoId), payload?.steps)
    )
    .catch((error) => {
      slot.hidden = false;
      slot.replaceChildren(element("p", "muted", t("decision.loadFailed", { error: error.message })));
    });
}

function fillDecisions(slot, items, reports, reload, steps) {
  const list = Array.isArray(items) ? items : [];
  const asks = Array.isArray(reports) ? reports : [];
  const timeline = Array.isArray(steps) ? steps : [];
  slot.hidden = !list.length && !asks.length && !timeline.length;
  if (slot.hidden) {
    slot.replaceChildren();
    return;
  }
  const options = {
    alive: () => document.getElementById("session-modal").open,
    renderText: (text) => linkify(text).map(notePart),
    reload,
  };
  // 선행 대기(다른 할일이 먼저 끝나야 함)는 결정·직접 할 일 어느 쪽이든 따로 모은다 — 지금 답할 것이 아니다
  const prereq = [...list, ...asks].filter((item) => item.prereq_waiting);
  // 권한 대기(ask --blocked permission — 권한·로그인 막힘)는 종류와 상관없이 맨 앞에 따로 — 고를 것이 있는 결정이 아니다.
  // 카드 모양은 종류대로: 예전 ask 가 결정으로 남긴 막힘은 답 칸, 직접 할 일로 남긴 막힘은 완료 칸
  const blocked = (item) => item.status === "open" && !item.prereq_waiting && item.blocked === PERMISSION_BLOCK;
  const permission = [...list, ...asks].filter(blocked);
  const waiting = list.filter((item) => item.status === "open" && !item.prereq_waiting && !blocked(item));
  const answered = list.filter((item) => item.status !== "open");
  const parts = [];
  // 진행 단계(단계 행) — 어디까지 왔고 어디서 멈췄는지. 멈춘 단계에 답할 결정·확인이 있으면 그 카드가 같은 목록을
  // 답하는 상자와 함께 그리므로 여기서는 빼고, 답할 것이 없는 동안(보조 세션이 일하는 중 등)에만 따로 둔다
  const stepAsked = [...list, ...asks].some((item) => item.task_id && ["open", "confirm"].includes(item.status));
  if (timeline.length && !stepAsked) parts.push(element("p", "label", t("steps.title")), stepList(timeline));
  if (permission.length) {
    const label = element("p", "label", t("permission.waitingTitle"));
    label.append(element("span", "dlg-badge open", String(permission.length)));
    parts.push(
      label,
      ...permission.map((item) => (list.includes(item) ? decisionCard(item, options) : reportCard(item, options)))
    );
  }
  if (waiting.length) {
    const label = element("p", "label", t("decision.waitingTitle"));
    label.append(element("span", "dlg-badge open", String(waiting.length)));
    parts.push(label, ...waiting.map((item) => decisionCard(item, options)));
  }
  if (answered.length) {
    // 답한 결정은 접어 둔다 — 다시 답할 때나 전달 결과를 볼 때만 편다
    const fold = element("details", "dec-done");
    fold.append(
      element("summary", null, t("decision.answeredTitle", { count: answered.length })),
      ...answered.map((item) => decisionCard(item, options))
    );
    parts.push(fold);
  }
  parts.push(...reportParts(asks.filter((item) => !item.prereq_waiting && !blocked(item)), options));
  if (prereq.length) {
    const label = element("p", "label", t("prereq.waitingTitle"));
    label.append(element("span", "dlg-badge", String(prereq.length)));
    parts.push(label, ...prereq.map((item) => prereqCard(item, options)));
  }
  slot.replaceChildren(...parts);
}

// 선행 대기 한 건 — 무엇을 기다리는지(사전 조건 할일, 누르면 그 할일 팝업)와 다음 단계. 답하는 칸은 없다
function prereqCard(item, options) {
  const card = element("div", "dec-card prereq-card");
  const line = element("p", "dec-head");
  line.append(element("span", "dec-title", `#${item.id} ${item.title}`), prereqChip());
  card.append(line, element("p", "dec-label", t("prereq.listTitle")), prereqList(item.after, { owner: item.id, onChange: options.reload }));
  if (item.steps?.length) card.append(element("p", "dec-label", t("steps.title")), stepList(item.steps));
  if (item.next_step) card.append(labelled(t("decision.nextStep"), item.next_step, options.renderText));
  return card;
}

// 직접 할 일·확인 대기 — 사용자가 완료·확인하거나 진행 상황·고칠 것을 알린다. 화면에서 알려 닫힌 것은 결과만 보게 접는다
function reportParts(reports, options) {
  const waiting = reports.filter((item) => item.status !== "done");
  const closed = reports.filter((item) => item.status === "done");
  const parts = [];
  if (waiting.length) {
    const label = element("p", "label", t("report.waitingTitle"));
    label.append(element("span", "dlg-badge open", String(waiting.length)));
    parts.push(label, ...waiting.map((item) => reportCard(item, options)));
  }
  if (closed.length) {
    const fold = element("details", "dec-done");
    fold.append(
      element("summary", null, t("report.closedTitle", { count: closed.length })),
      ...closed.map((item) => reportCard(item, options))
    );
    parts.push(fold);
  }
  return parts;
}

// 보기와 수정이 같은 자리를 번갈아 쓴다 — 고치려고 팝업을 닫고 다시 열지 않게
function fillTodoBlock(block, todo) {
  // 할일 번호를 제목 앞에 붙인다 — dash.py 명령에 넣을 id 를 팝업에서 바로 읽게
  const title = element("p", "dlg-title", `#${todo.id} | ${todo.title}`);
  if (todo.needs_title) title.append(rawTitleMark());
  title.append(editButton(block, todo));
  block.replaceChildren(
    title,
    // 붙은 라벨만 제목 바로 아래 한 줄로 — 별도 칸을 두지 않는다(사용자 지시 11-19). 켜고 끄기는 수정 화면에서
    ...todoTags(todo),
    ...(block.permissionSlot ? [block.permissionSlot] : []),
    // History 는 진행 단계(결정 칸 맨 앞) 위에 둔다(사용자 지시 11-19)
    historySection(events(todo, TIME_FIELDS)),
    ...(block.decisionSlot ? [block.decisionSlot] : []),
    conditionSection(todo),
    // 하위 할일·단계는 트리에서 펼쳐 보므로 여기서는 안 그린다
    ...textField("note", todo.note),
    // 시작·삭제 — 보드 케밥에 있던 것. 지우면 팝업을 닫는다(닫힘을 듣는 트리가 다시 받는다)
    todoActions(todo, { onDeleted: () => document.getElementById("session-modal").close() })
  );
}

function editButton(block, todo) {
  const button = element("button", "dlg-edit", t("common.edit"));
  button.type = "button";
  button.addEventListener("click", () => fillTodoEdit(block, todo));
  return button;
}

// 제목·우선순위·착수 조건·note 를 고친다. 라벨은 눌러서 바로 켜고 끈다(todo-actions.js) — 저장 버튼과 따로 PATCH 하므로
// 바꿀 때마다 다시 읽어 두어 취소로 돌아가도 제목 아래 태그가 맞는다. 시작·삭제 줄은 todo-actions.js, 상태는 트리 카드에 있다
function fillTodoEdit(block, todo) {
  const title = element("input");
  title.value = todo.title;
  // 비우면 '정하지 않음'. 서버가 빈 값을 NULL 로 받는다 (app/repositories/todos.py)
  const priority = element("input");
  priority.type = "number";
  priority.min = "1";
  priority.value = todo.priority ?? "";
  const precondition = element("textarea");
  precondition.value = todo.precondition ?? "";
  precondition.placeholder = t("common.preconditionExample");
  const note = element("textarea");
  note.value = todo.note ?? "";

  const status = element("p", "session-status", "");
  const save = element("button", null, t("common.save"));
  save.type = "button";
  const cancel = element("button", null, t("common.cancel"));
  cancel.type = "button";
  cancel.addEventListener("click", () => fillTodoBlock(block, todo));
  save.addEventListener("click", () => {
    save.disabled = true;
    status.textContent = "";
    api
      .updateTodo(todo.id, {
        title: title.value,
        priority: priority.value || null,
        precondition: precondition.value || null,
        note: note.value || null,
      })
      // 착수 조건 항목은 서버가 쪼개 주므로 저장 응답이 아니라 다시 읽은 것으로 그린다
      .then(() => api.getTodo(todo.id))
      .then((payload) => {
        fillTodoBlock(block, payload.todo);
      })
      .catch((error) => {
        save.disabled = false;
        status.textContent = error.message;
      });
  });

  const actions = element("div", "dlg-actions");
  actions.append(save, cancel);
  const [, labels] = todoLabels(todo, {
    onChange: () =>
      api.getTodo(todo.id).then((payload) => {
        todo.labels = payload.todo.labels;
      }),
  });
  block.replaceChildren(
    editField(t("common.title"), title),
    editField(t("todo.labelsTitle"), labels),
    editField(t("common.priority"), priority, t("common.priorityHint")),
    editField(t("common.precondition"), precondition, t("common.preconditionHint")),
    editField("note", note),
    actions,
    status
  );
  title.focus();
}

function editField(label, control, hint) {
  const field = element("div", "field");
  field.append(element("label", null, label));
  if (hint) field.append(element("p", "hint", hint));
  field.append(control);
  return field;
}

// 착수 조건은 원문 한 덩어리가 아니라 항목별 충족 여부로 본다 — 무엇이 안 풀렸는지는 항목 단위로만 알 수 있다.
// #id 는 서버가 할일 상태로 판정하고, '확인: <명령>' 은 버튼을 눌러야 돈다
function conditionSection(todo) {
  const block = element("div", "dlg-log");
  block.appendChild(element("p", "label", t("common.precondition")));
  const items = todo.precondition_items ?? [];
  if (!items.length) {
    block.appendChild(element("p", "muted", t("common.empty")));
    return block;
  }
  const list = element("ul", "cond-list");
  items.forEach((item, index) => list.appendChild(conditionRow(todo, item, index)));
  block.appendChild(list);
  return block;
}

function conditionRow(todo, item, index) {
  const row = document.createElement("li");
  row.className = `cond ${item.kind}`;
  row.append(
    element("span", `cond-mark ${metClass(item)}`, CONDITION_MARKS[metClass(item)]),
    element("span", "text", item.text)
  );
  if (item.command) row.append(checkButton(todo, item, index));
  return row;
}

function metClass(item) {
  if (item.met === true) return "met";
  if (item.met === false) return "unmet";
  return "unknown";
}

// 명령은 눌렀을 때만 돈다. 결과는 그 줄에 남겨 둔다 — 다시 누르면 덮어쓴다
function checkButton(todo, item, index) {
  const wrap = element("span", "cond-check");
  const button = element("button", "cond-run", t("common.conditionCheck"));
  button.type = "button";
  button.title = item.command;
  const output = element("span", "cond-out");
  button.addEventListener("click", () => {
    output.textContent = t("common.conditionChecking");
    api
      .checkPrecondition(todo.id, index)
      .then((result) => {
        wrap.className = `cond-check ${result.exit_code === 0 ? "met" : "unmet"}`;
        output.textContent = `exit ${result.exit_code ?? "-"} ${result.output}`.trim();
        output.title = result.output;
      })
      .catch((error) => {
        output.textContent = error.message;
      });
  });
  wrap.append(button, output);
  return wrap;
}

// note·착수 조건 둘 다 여러 줄이 오는 글이라 같은 라벨+본문 짝을 쓴다
function textField(label, value) {
  return [
    element("p", "label", label),
    value ? noteBody(value) : element("p", "muted", t("common.empty")),
  ];
}

// note 는 서식 없는 글이지만 안에 적어 둔 주소·경로는 눌러서 연다 — 옮겨 붙이는
// 수작업을 없애려는 것이라, 그 두 가지만 링크로 바꾸고 나머지는 글자 그대로 둔다
function noteBody(value) {
  const body = element("p", "note-body");
  body.append(...linkify(value).map(notePart));
  return body;
}

export function notePart({ type, value }) {
  if (type === "text") return document.createTextNode(value);
  if (type === "url") {
    const link = element("a", "note-link", value);
    link.href = value;
    link.target = "_blank";
    link.rel = "noreferrer";
    return link;
  }
  // 경로는 <a> 로 둘 수 없다 — 브라우저가 file:// 이동을 막는다. 서버가 탐색기를 띄운다
  const button = element("button", "note-link", value);
  button.type = "button";
  button.title = value;
  button.addEventListener("click", () => api.openPath(value).catch(() => {}));
  return button;
}

// 채워진 시각만 최근 순으로. 완료 시각 없는 할일, 아직 끝나지 않은 워크트리가 있어 빈 값은 뺀다
function events(source, fields) {
  return fields
    .filter(([key]) => source[key])
    .map(([key, label]) => ({ label, iso: source[key] }))
    .sort((a, b) => Date.parse(b.iso) - Date.parse(a.iso));
}

// 시각 + 이벤트 한 줄짜리 로그. 개요(생성·수정·완료)와 워크트리(생성·병합·삭제)가 같은 모양을 쓴다
function historySection(rows) {
  const block = element("div", "dlg-log");
  block.appendChild(element("p", "label", "History"));
  const list = element("ul", "log-list");
  rows.forEach(({ label, iso }) => {
    const item = document.createElement("li");
    item.append(
      element("span", "when", formatStamp(iso)),
      element("span", "text", label),
      element("span", "age", formatAge(iso))
    );
    list.appendChild(item);
  });
  block.appendChild(list);
  return block;
}

// 로그 파일과 같은 표기(로컬 시각). toLocaleString 은 '26. 8. 5. 오후 7:29' 라 로그와 안 맞는다
function formatStamp(iso) {
  const ms = Date.parse(iso);
  if (Number.isNaN(ms)) return iso;
  const at = new Date(ms);
  const pad = (value) => String(value).padStart(2, "0");
  return (
    `${at.getFullYear()}-${pad(at.getMonth() + 1)}-${pad(at.getDate())}` +
    ` ${pad(at.getHours())}:${pad(at.getMinutes())}:${pad(at.getSeconds())}`
  );
}

// 이 할일이 썼던 워크트리. 지금 살아 있는 것만이 아니라 병합·삭제로 끝난 것까지 남는다
function worktreePane(rows) {
  const pane = element("div", "dlg-pane");
  if (!rows?.length) {
    pane.appendChild(element("p", "muted", t("session.noWorktrees")));
    return pane;
  }
  rows.forEach((row) => pane.appendChild(worktreeBlock(row)));
  return pane;
}

function worktreeBlock(row) {
  const block = element("div", "dlg-section");
  const head = element("p", "dlg-wt-head");
  const name = element("span", "title", row.name);
  // 이름 칸은 좁으므로 브랜치·경로는 툴팁으로
  name.title = [row.branch, row.path].filter(Boolean).join("\n");
  head.append(name, stateBadge(row.state));
  block.append(head, historySection(events(row, WORKTREE_TIME_FIELDS)), commitSection(row));
  return block;
}

function stateBadge(state) {
  const [label, hint] = WORKTREE_STATES[state] ?? [state, ""];
  const badge = element("span", `dlg-badge wt-state ${state}`, label);
  badge.title = hint;
  return badge;
}

// 기준 브랜치와의 커밋 차이. 보드 워크트리 탭과 같은 ↑↓ 표기
function divergence(row) {
  const box = element("span", "wt-div");
  box.append(
    count("ahead", row.ahead, t("worktree.aheadHint", { base: row.base, count: row.ahead })),
    count("behind", row.behind, t("worktree.behindHint", { base: row.base, count: row.behind }))
  );
  return box;
}

function count(kind, value, title) {
  const node = element("span", kind);
  if (!value) return node;
  node.textContent = `${kind === "ahead" ? "↑" : "↓"}${value}`;
  node.title = title;
  return node;
}

function commitSection(row) {
  const block = element("div", "dlg-log");
  // 커밋 차이는 섹션 이름 오른쪽 — 이 목록이 기준 브랜치와 무엇이 다른지를 세는 값이다
  const heading = element("p", "label", "Commit");
  heading.appendChild(divergence(row));
  block.appendChild(heading);
  if (!row.commits.length) {
    // 병합 없이 지운 워크트리는 커밋이 브랜치와 함께 사라져 되짚을 자국이 없다.
    // 아직 살아 있는 워크트리면 그냥 커밋을 안 한 것이라 말이 달라야 한다
    const reason =
      row.state === "deleted"
        ? t("session.commitsGone")
        : t("session.noCommits");
    block.appendChild(element("p", "muted", reason));
    return block;
  }
  // git log 가 최신 순으로 주므로 그대로 쓴다 — History 와 같은 방향
  const list = element("ul", "log-list");
  row.commits.forEach((commit) => {
    const item = document.createElement("li");
    const subject = element("span", "text", commit.subject);
    subject.title = commit.subject; // 한 줄에 안 들어가면 잘리므로 전문은 툴팁으로
    item.append(
      element("span", "when", formatStamp(commit.at)),
      element("code", null, commit.hash),
      subject
    );
    list.appendChild(item);
  });
  block.appendChild(list);
  return block;
}

function sessionPane(context) {
  const pane = element("div", "dlg-pane");
  if (!context.session) {
    pane.appendChild(element("p", "muted", t("session.noSession")));
    return pane;
  }
  // 로그와 답변 대기 질문은 한 상자에 — 보낸 뒤 폴링이 이 상자만 다시 그리고 입력칸은 둔다
  const live = element("div", "session-live");
  const compose = composeSection(context.session, live);
  compose.render(context.messages, context.pending_question);
  pane.append(
    headBlock(context.session, context.categories, context.fromTodo ? context.todos[0] : null),
    classifyRow(context),
    live,
    compose.node
  );
  return pane;
}

function headBlock(session, categories, todo) {
  const head = element("div", "dlg-head");
  // 할일에서 열었으면 개요 탭과 같은 "#id | 제목". 세션에서 열었으면 그 세션 할일의 트리(맨 위 할일)+카테고리
  const title = element(
    "p",
    "dlg-title",
    todo ? `#${todo.id} | ${todo.title}` : session.root_title || UNCLASSIFIED_LABEL
  );
  const category = todo ? null : categories.find((item) => item.id === session.category_id);
  if (category) {
    const pill = element("span", "session-cat", category.name);
    // 색은 보드 라벨과 같은 --cat 규약. 없으면 CSS 기본 회색
    if (category.color) pill.style.setProperty("--cat", category.color);
    title.append(pill);
  }

  const idRow = element("div", "session-id");
  const code = element("code", null, session.claude_session_id);
  const copy = element("button", "copy", t("common.copy"));
  copy.addEventListener("click", () => {
    navigator.clipboard.writeText(session.claude_session_id);
    copy.textContent = t("common.copied");
  });
  idRow.append(code, copy);

  head.append(title, idRow, element("p", "session-meta", metaLine(session)));
  return head;
}

function metaLine(session) {
  return [session.cwd || t("session.noCwd"), session.git_branch || t("session.noBranch"), session.state].join(
    " · "
  );
}

function classifyRow(context) {
  const { session } = context;
  const row = element("div", "session-classify");
  const select = targetSelect(session, context.categories);
  // 방금 저장하고 다시 그린 팝업이면 끝났다는 안내를 이어서 보인다
  const status = element("p", "session-status", context.notice ?? "");

  const save = element("button", null, t("session.classifySave"));
  save.addEventListener("click", async () => {
    const fields = classifyFields(select.value);
    if (!fields) {
      status.textContent = t("session.classifyRequired");
      return;
    }
    try {
      status.textContent = t("session.classifying");
      save.disabled = true;
      await api.classifySession(session.id, fields);
      save.disabled = false;
      // 닫지 않고 같은 곳에서 다시 그린다 — 머리의 소속과 선택이 새 분류를 따라가고, 끝났다는 안내가 남는다
      openDetail({
        ...openedTarget,
        tab: SESSION_TAB,
        notice: t("session.classified"),
      });
    } catch (error) {
      save.disabled = false;
      status.textContent = error.message;
    }
  });
  row.append(select, save, status);
  return row;
}

function classifyFields(value) {
  const [kind, id] = value.split(":");
  if (kind === "c") return { category_id: Number(id) };
  return null;
}

// 세션 분류는 카테고리만이다 — 어느 트리 일인지는 세션이 잡은 할일이 정한다
function targetSelect(session, categories) {
  const select = element("select", "session-target");
  const placeholder = new Option(t("session.classifyPlaceholder"), "");
  placeholder.disabled = true;
  placeholder.selected = true;
  select.add(placeholder);
  categories.forEach((category) =>
    select.add(new Option(category.name, `c:${category.id}`, false, session.category_id === category.id))
  );
  return select;
}

// known 은 이미 보여준 발화의 열쇠 집합. 없으면(첫 그림) 새 줄 표시를 안 한다
function logSection(messages, known = null) {
  const section = element("div", "dlg-section");
  section.appendChild(element("p", "label", t("session.recentMessages")));
  if (!messages.length) {
    section.appendChild(element("p", "muted", t("session.noMessages")));
    return section;
  }
  const list = element("ul", "session-log");
  messages.forEach((message) => {
    const fresh = known && !known.has(messageKey(message));
    const item = element("li", fresh ? `${message.role} fresh` : message.role);
    item.title = message.text; // 목록에서는 몇 줄만 보이므로 전문은 툴팁으로
    item.append(
      element("span", "dlg-badge", ROLE_LABELS[message.role] ?? message.role),
      element("span", "text", message.text)
    );
    list.appendChild(item);
  });
  section.appendChild(list);
  return section;
}

// recent() 는 꼬리 10개라 개수로는 새 줄을 못 가른다 — 내용으로 가른다
function messageKey(message) {
  return `${message.role}\n${message.text}`;
}

// 답을 기다리는 선택창. CLI 와 같은 라벨·설명을 보이고, 누르면 answers 를 고쳐 입력칸을 채운다.
// 바로 보내지 않는다 — 질문이 여럿이면 다 고른 뒤 한 번에 나가야 하고, 선택창을 끊는 전송이라
// 보낼 문장을 눈으로 확인하고 보내는 게 맞다
function questionSection(question, answers, fill) {
  const section = element("div", "dlg-section dlg-log pending");
  const label = element("p", "label", t("session.pendingQuestion"));
  label.append(element("span", "dlg-badge open", t("session.questionOpen")));
  section.appendChild(label);
  (question.questions ?? []).forEach((item) => {
    const block = element("div", "question");
    const head = element("p", "q-head");
    if (item.header) head.append(element("span", "dlg-badge", item.header));
    head.append(element("span", "q-text", item.question));
    const list = element("ul", "choices");
    (item.options ?? []).forEach((option) => {
      list.appendChild(choiceItem(item, option, answers, fill, list));
    });
    block.append(head, list);
    section.appendChild(block);
  });
  return section;
}

function choiceItem(question, option, answers, fill, list) {
  const item = document.createElement("li");
  const button = element("button", question.multiSelect ? "choice multi" : "choice");
  button.type = "button";
  button.append(
    element("span", "mark", "✓"),
    element("span", "lbl", option.label),
    element("span", "desc", option.description ?? "")
  );
  button.classList.toggle("selected", (answers.get(question.question) ?? []).includes(option.label));
  button.addEventListener("click", () => {
    const current = answers.get(question.question) ?? [];
    // 단일 선택은 바꿔 끼우고, 복수 선택은 켜고 끈다
    const next = !question.multiSelect
      ? [option.label]
      : current.includes(option.label)
        ? current.filter((label) => label !== option.label)
        : [...current, option.label];
    answers.set(question.question, next);
    Array.from(list.children).forEach((row) => {
      const choice = row.children[0];
      choice.classList.toggle("selected", next.includes(choice.children[1].textContent));
    });
    fill();
  });
  item.appendChild(button);
  return item;
}

// 세션 탭 아래쪽 입력칸. 선택지로 채우든 직접 치든 같은 칸이고 보내기는 버튼(Ctrl+Enter) 한 번.
// 선택창이 열려 있으면 서버가 now 로 보내 그 선택창을 닫는다 — 어느 쪽인지 버튼 옆에 미리 보인다.
// 보낸 문장은 로그에 끼워 넣지 않는다: 세션 기록에 메타로 남아 recent() 에 안 잡히므로
// 폴링 첫 틱에 사라진다. 상태 줄에만 남긴다
function composeSection(session, live) {
  const node = element("div", "compose");
  const input = element("textarea");
  input.placeholder = t("session.sendPlaceholder");
  const hint = element("p", "hint", t("session.sendHint"));
  const actions = element("div", "compose-actions");
  const how = element("p", "how");
  const send = element("button", null, t("session.send"));
  send.type = "button";
  const status = element("p", "session-status", "");
  actions.append(how, send);
  node.append(input, hint, actions, status);

  let pending = null;
  let known = null;
  const answers = new Map(); // 질문 → 고른 라벨들

  const render = (messages, question) => {
    pending = question ?? null;
    live.replaceChildren(
      logSection(messages, known),
      ...(pending ? [questionSection(pending, answers, fill)] : [])
    );
    known = new Set(messages.map(messageKey));
    hint.textContent = pending ? t("session.choiceHint") : t("session.sendHint");
    send.textContent = pending ? t("session.sendAnswer") : t("session.send");
    how.replaceChildren(
      element("b", null, pending ? t("session.deliverNow") : t("session.deliverNext")),
      element("span", null, ` · ${pending ? t("session.deliverNowHint") : t("session.deliverNextHint")}`)
    );
  };
  // 질문 순서대로 "질문 - 라벨" 한 줄씩. 복수 선택은 ", " 로 잇는다 (CLI 가 답을 적는 형식과 같다)
  const fill = () => {
    input.value = (pending?.questions ?? [])
      .filter((item) => answers.get(item.question)?.length)
      .map((item) => `${item.question} - ${answers.get(item.question).join(", ")}`)
      .join("\n");
  };
  const submit = async () => {
    const text = input.value.trim();
    if (!text || send.disabled) return;
    send.disabled = true;
    status.className = "session-status";
    status.textContent = t("session.sending");
    try {
      const result = await api.sendSessionMessage(session.id, text);
      const oneLine = text.replace(/\s*\n\s*/g, " / ");
      const preview =
        oneLine.length > SENT_PREVIEW_CHARS ? `${oneLine.slice(0, SENT_PREVIEW_CHARS)}…` : oneLine;
      const resumed = result.delivered === "resumed";
      status.className = resumed ? "session-status info" : "session-status ok";
      status.textContent = resumed
        ? t("session.resumed", { job: result.job_id })
        : t("session.sent", { text: preview });
      input.value = "";
      answers.clear();
      startDetailPolling(session.id, render);
    } catch (error) {
      status.className = "session-status";
      status.textContent = error.message;
    } finally {
      send.disabled = false;
    }
  };
  send.addEventListener("click", submit);
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && event.ctrlKey) {
      event.preventDefault();
      submit();
    }
  });
  return { node, render };
}

// 보낸 뒤 답이 오는지 보는 폴링. 팝업이 열려 있는 동안만 돌고, 닫히면 openDetail 이 건 close
// 리스너가 멈춘다. 그리는 시점에 걸지 않는다 — node 렌더 검사가 끝나지 않는다
function startDetailPolling(sessionId, render) {
  stopDetailPolling();
  const dialog = document.getElementById("session-modal");
  if (!dialog.open) return;
  const tick = async () => {
    if (!dialog.open) {
      stopDetailPolling();
      return;
    }
    try {
      const detail = await api.getSession(sessionId);
      render(detail.messages, detail.pending_question);
    } catch {
      // 다음 틱에 다시 읽는다
    }
  };
  detailTimer = setInterval(tick, DETAIL_POLL_MS);
}

function stopDetailPolling() {
  if (detailTimer) clearInterval(detailTimer);
  detailTimer = null;
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
