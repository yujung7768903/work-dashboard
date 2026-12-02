// 할일 상세 팝업의 트리 탭 — 여는 경로(보드·트리·매니저·자율 수행·사용량 레일·워크트리)와 무관하게 같은 판
// 할일 → 그 카드의 트리, 단계(role=step) → 그 단계를 품은 상위 카드의 트리 + 단계 강조 (tree-todos.locateTodo)
// 트리 열쇠는 할일 id 하나 → 세션 연결 없어도 그림
// 트리 없음 → 카드 한 장: 트리에 없는 기록은 그 할일 카드, 대시보드 할일 없는 일은 줄 표기(solo)
// 맵은 탭을 열 때 그림 — 숨긴 칸에서 그리면 크기 0
import * as api from "./api.js";
import { t } from "./i18n.js";
import { createTreeMap, soloCard } from "./tree-map.js";
import { locateTodo } from "./tree-todos.js";

const MODAL_ID = "session-modal";
export const TREE_TAB = "tree";

/**
 * 트리 탭 칸
 *   setTarget({ todoId, todo, solo }) — 대상 확정. 세션에서 열면 세션 상세를 받은 뒤라 늦게 옴
 *   onShow(on) — 탭 표시 여부. 처음 보일 때 한 번 그림
 */
export function treePane() {
  const pane = element("div", "dlg-pane tm-host dlg-tree", t("common.loading"));
  pane.dataset.tab = TREE_TAB;
  let target = null;
  let drawn = false;
  let mapped = false;
  let visible = false;

  async function draw() {
    if (drawn || !target || !visible) return;
    drawn = true;
    if (target.todoId == null) {
      drawSolo(pane, target.solo, t("manager.soloUnlinked"));
      return;
    }
    try {
      const { trees, links } = await api.getTodoTrees();
      const spot = locateTodo(trees, target.todoId);
      if (!spot) {
        drawSolo(pane, soloOf(target), t("manager.soloNotInTree"));
        return;
      }
      mapped = true;
      pane.classList.toggle("solo", false);
      widen(visible);
      const map = createTreeMap(pane, {
        focusId: spot.focusId,
        focusStepId: spot.stepId,
        onChange: async () => {
          const again = await api.getTodoTrees();
          const next = locateTodo(again.trees, target.todoId);
          if (next) map.render([next.tree], { hideDone: true, links: again.links });
        },
      });
      map.render([spot.tree], { hideDone: true, links });
    } catch (error) {
      drawn = false;
      pane.replaceChildren(element("p", "muted", error.message));
    }
  }

  pane.setTarget = (next) => {
    target = next;
    draw();
  };
  pane.onShow = (on) => {
    visible = on;
    // 맵을 그린 판만 넓힘, 카드 한 장은 그대로
    widen(on && mapped);
    draw();
  };
  return pane;
}

// 트리에 없는 할일 — 번호·제목은 받은 할일, 상태 칩·대기 표시는 줄 표기(solo) 우선
function soloOf(target) {
  const todo = target.todo;
  if (!todo) return target.solo;
  return {
    id: todo.id,
    title: todo.title,
    status: target.solo?.status ?? todo.status,
    label: target.solo?.label,
    waiting: target.solo?.waiting ?? null,
  };
}

function drawSolo(pane, solo, why) {
  pane.classList.toggle("solo", true);
  widen(false);
  const board = element("div", "tm-viewport mgr-solo");
  board.append(soloCard(solo ?? { title: "-", status: "todo" }), element("p", "mgr-solo-note", why));
  pane.replaceChildren(board);
}

function widen(on) {
  document.getElementById(MODAL_ID).classList.toggle("wide", on);
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
