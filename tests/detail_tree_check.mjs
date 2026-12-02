// 할일 상세 팝업 하나 검사 — 세션·할일·대상 없는 일 어디서 열어도 트리 탭이 있고, 대상 할일 id 로 트리를 찾는지,
// 단계 할일이면 상위 카드 안 그 단계 점·제목을 강조하는지
// 실행: node tests/detail_tree_check.mjs (tests/test_detail_tree.py 가 부른다)
import assert from "node:assert/strict";
import { bootKorean } from "./i18n_boot.mjs";

const node = (tag) => {
  const self = {
    tag, className: "", textContent: "", title: "", children: [], listeners: {}, hidden: false,
    dataset: {}, style: { setProperty() {} },
    classList: {
      toggle(name, on) {
        const names = new Set(self.className.split(" ").filter(Boolean));
        if (on) names.add(name);
        else names.delete(name);
        self.className = [...names].join(" ");
      },
      add(name) { self.classList.toggle(name, true); },
      remove(name) { self.classList.toggle(name, false); },
    },
    addEventListener(type, fn) { self.listeners[type] = fn; },
    setAttribute() {},
    showModal() { self.open = true; },
    append(...kids) { self.children.push(...kids); },
    appendChild(kid) { self.children.push(kid); return kid; },
    add(kid) { self.children.push(kid); },
    replaceChildren(...kids) { self.children = kids; },
  };
  return self;
};
const elements = {};
globalThis.document = {
  createElement: node,
  createTextNode: (text) => ({ textContent: text }),
  getElementById: (id) => (elements[id] ??= node("div")),
};

// 세션 탭 분류 선택이 new Option 을 쓴다
globalThis.Option = class {
  constructor(text, value) {
    Object.assign(this, node("option"), { textContent: text, value });
  }
};

const fetched = [];
const SESSION_TODO = { id: 41, title: "세션이 잡은 할일", status: "doing", labels: [], precondition_items: [] };
globalThis.fetch = async (url) => {
  fetched.push(url);
  const reply = (body) => ({ ok: true, status: 200, json: async () => body });
  if (url === "/api/categories") return reply([]);
  if (url === "/api/todo-trees") return reply({ trees: [], links: [] });
  if (url.startsWith("/api/sessions/")) {
    return reply({ session: { id: "s1", name: "세션", state: "idle" }, messages: [], todos: [SESSION_TODO], worktrees: [] });
  }
  if (url.startsWith("/api/todos/")) {
    const id = Number(url.split("/").at(-1));
    return reply({ todo: { id, title: `할일 ${id}`, status: "todo", labels: [], precondition_items: [] }, sessions: [], worktrees: [] });
  }
  return reply({});
};

await bootKorean();
const { openDetail } = await import("../static/js/sessions.js");
const { stepStrip } = await import("../static/js/tree-map.js");

const settle = async () => {
  for (let i = 0; i < 30; i += 1) await new Promise((resolve) => setTimeout(resolve, 0));
};
const kids = () => elements["session-modal-body"].children;
const bar = () => kids().find((kid) => kid.className === "dlg-tabs");
const tabs = () => bar().children.map((button) => button.textContent);
const pane = (tab) => kids().find((kid) => kid.dataset?.tab === tab);
const openTab = async (tab) => {
  bar().children.find((button) => button.dataset.tab === tab).listeners.click();
  await settle();
};
const soloNote = () => pane("tree").children[0].children[1].textContent;
const soloHead = () => pane("tree").children[0].children[0].children[0].children.map((kid) => kid.textContent);

// 세션에서 열기(사용량 레일) — 세션 탭이 먼저, 트리 탭은 세션이 잡은 할일로 찾는다
openDetail({ session: { id: "s1" } });
await settle();
assert.deepEqual(tabs(), ["개요", "세션", "워크트리", "트리"], "트리 탭은 늘 있다, 상세 탭은 매니저 줄에서만");
assert.equal(bar().children.find((button) => button.className.includes("active")).dataset.tab, "session");
assert.notEqual(pane("session").textContent, "Option is not defined");
fetched.length = 0;
await openTab("tree");
assert.deepEqual(fetched, ["/api/todo-trees"], "트리는 탭을 열 때 받는다");
assert.deepEqual(soloHead(), ["진행중", "#41"], "트리에 없으면 세션 할일 카드 한 장");
assert.equal(soloNote(), "트리에 그려지지 않는 기록이라 카드 한 장만 보입니다");
assert.equal(pane("tree").hidden, false);
assert.equal(pane("overview").hidden, true);

// 할일에서 열기(보드·트리·자율 수행·워크트리) — 개요가 먼저, 트리 탭은 그 할일 id
openDetail({ todo: { id: 77 } });
await settle();
assert.deepEqual(tabs(), ["개요", "세션", "워크트리", "트리"]);
assert.equal(pane("overview").hidden, false);
await openTab("tree");
assert.deepEqual(soloHead(), ["대기", "#77"]);

// 대시보드 할일 없는 일(카드 없는 보조 세션 등) — 상세 탭 + 줄 표기 카드, 할일을 받지 않는다
fetched.length = 0;
const detailNode = node("section");
openDetail({ todo: null, detail: { title: "보조1 | 일", nodes: [detailNode] }, solo: { title: "보조1 | 일", status: "doing", label: "작업 중" } });
assert.deepEqual(tabs(), ["상세", "개요", "세션", "워크트리", "트리"]);
assert.equal(kids()[0].children[0].textContent, "보조1 | 일", "상세 탭이 있으면 그 일 제목을 머리에");
assert.equal(pane("detail").children[0], detailNode);
assert.equal(pane("detail").hidden, false);
await openTab("tree");
assert.deepEqual(fetched, [], "할일 없음 → 아무것도 받지 않음");
assert.equal(soloNote(), "대시보드 할일과 연결되지 않은 일입니다");
assert.doesNotMatch(elements["session-modal"].className, /\bwide\b/, "카드 한 장이면 넓히지 않는다");

// 단계 강조 — 그 점에 data-focus, 글자는 지금 단계 대신 그 단계 제목
const steps = [
  { id: 1, title: "조사", status: "done" },
  { id: 2, title: "선택지 결정", status: "doing", waiting: true },
  { id: 3, title: "PR", status: "todo" },
];
const plain = stepStrip(steps);
assert.equal(plain.children[1].textContent, "선택지 결정");
assert.ok(plain.children[0].children.every((dot) => !("focus" in dot.dataset)));
const focused = stepStrip(steps, 3);
assert.deepEqual(focused.children[0].children.map((dot) => "focus" in dot.dataset), [false, false, true]);
assert.equal(focused.children[1].textContent, "PR");
assert.match(focused.children[1].className, /\btm-step-focus\b/);

console.log("detail tree ok");
