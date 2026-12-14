// 매니저 탭 목록 줄 케밥 — 줄마다 그 목록에 맞는 항목(완료·피드백·삭제 등)과 우선순위 조정
// 줄 클릭(상세 팝업)과 분리 → 케밥 안 클릭·키 입력은 줄로 번지지 않게 차단
// 생김새는 할일·워크트리 케밥(.ws-menu)과 같음
import { t } from "./i18n.js";

const PRIORITY_STEP = 1;
const PRIORITY_FLOOR = 1;

/**
 * entries: [{label, run, confirm?, danger?}] — confirm 이 있으면 누른 뒤 한 번 되물음
 * priority: {value, max?, set(next)} — 있으면 메뉴 맨 아래 '우선순위 − N +'
 */
export function rowKebab({ entries = [], priority = null, label = t("mgrMenu.label") }) {
  const wrapper = element("div", "ws-menu mgr-kebab");
  const toggle = element("button", "kebab", "⋮");
  toggle.type = "button";
  toggle.title = label;
  toggle.setAttribute?.("aria-label", label);
  const items = element("div", "ws-menu-items");
  items.hidden = true;
  const close = () => (items.hidden = true);
  const busy = async (work) => {
    close();
    toggle.disabled = true;
    toggle.classList.toggle("busy", true);
    try {
      await work();
    } catch {
      // 실패는 api.request 가 알림(POST)
    } finally {
      toggle.disabled = false;
      toggle.classList.toggle("busy", false);
    }
  };
  for (const entry of entries) {
    const button = element("button", entry.danger ? "danger" : "", entry.label);
    button.type = "button";
    button.addEventListener("click", (event) => {
      event.stopPropagation();
      if (entry.confirm && !globalThis.confirm?.(entry.confirm)) return close();
      // 팝업을 여는 항목은 잠글 필요 없음
      if (entry.instant) {
        close();
        entry.run();
        return;
      }
      busy(entry.run);
    });
    items.append(button);
  }
  if (priority) items.append(priorityStepper(priority, busy));
  toggle.addEventListener("click", (event) => {
    event.stopPropagation();
    items.hidden = !items.hidden;
    if (!items.hidden) document.addEventListener?.("click", close, { once: true });
  });
  // 메뉴 안 빈 곳 클릭 → 메뉴 유지, 줄 팝업 차단
  items.addEventListener("click", (event) => event.stopPropagation());
  wrapper.addEventListener("keydown", (event) => event.stopPropagation());
  wrapper.append(toggle, items);
  return wrapper;
}

/** 대시보드 할일 케밥 — 완료(끝난 할일엔 없음)·우선순위. update(fields) 는 할일 PATCH 후 화면 갱신 */
export function todoKebab(todo, update) {
  return rowKebab({
    entries: todo.status === "done" ? [] : [{ label: t("mgrMenu.done"), run: () => update({ status: "done" }) }],
    priority: { value: todo.priority ?? null, set: (priority) => update({ priority }) },
  });
}

// '우선순위 − 2 +' — 누를 때마다 바로 저장, 저장 중엔 케밥 잠금
function priorityStepper({ value, set }, busy) {
  const line = element("div", "mgr-prio");
  line.append(element("span", "mgr-prio-label", t("mgrMenu.priority")));
  const down = element("button", "mgr-prio-btn", "−");
  const shown = element("span", "mgr-prio-value", value == null ? "-" : String(value));
  const up = element("button", "mgr-prio-btn", "+");
  down.type = up.type = "button";
  down.title = t("mgrMenu.priorityDown");
  up.title = t("mgrMenu.priorityUp");
  down.disabled = value == null || value <= PRIORITY_FLOOR;
  down.addEventListener("click", () => busy(() => set(value - PRIORITY_STEP)));
  up.addEventListener("click", () => busy(() => set(value == null ? PRIORITY_FLOOR : value + PRIORITY_STEP)));
  line.append(down, shown, up);
  return line;
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
