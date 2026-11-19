// 매니저 탭 회고 '대기 중인 피드백' — 끝난 것(반영됨·안 함)이 빠지는지, 상태 칸에 라벨 칩만 있는지
// (대기·결정 대기·반영중), 사유·커밋은 줄을 눌렀을 때만 펼쳐지는지.
// 실행: node tests/retro_queue_check.mjs (tests/test_retro_panel.py 가 부른다)
import assert from "node:assert/strict";
import { bootKorean } from "./i18n_boot.mjs";

function node(tag) {
  const self = {
    tagName: tag, className: "", textContent: "", title: "", colSpan: 1, tabIndex: -1, innerHTML: "",
    children: [], listeners: {}, attrs: {}, parentNode: null,
    get classList() {
      return { contains: (name) => self.className.split(" ").includes(name) };
    },
    get nextSibling() {
      const kids = self.parentNode?.children ?? [];
      return kids[kids.indexOf(self) + 1];
    },
    setAttribute(key, value) { self.attrs[key] = value; },
    addEventListener(type, handler) { self.listeners[type] = handler; },
    append(...kids) { kids.forEach((kid) => { kid.parentNode = self; }); self.children.push(...kids); },
    replaceChildren(...kids) { self.children = []; self.append(...kids); },
    insertBefore(kid, ref) {
      kid.parentNode = self;
      const at = ref ? self.children.indexOf(ref) : -1;
      if (at < 0) self.children.push(kid);
      else self.children.splice(at, 0, kid);
    },
    remove() {
      const kids = self.parentNode?.children;
      if (kids) kids.splice(kids.indexOf(self), 1);
    },
  };
  return self;
}
const byId = {};
globalThis.document = {
  createElement: node,
  createTextNode: (text) => ({ ...node("#text"), textContent: text }),
  getElementById: (id) => (byId[id] ??= node("div")),
};

const FEEDBACK = [
  { id: 5, text: "대기 건", status: "pending", label: "대기", created_at: "2026-11-19T10:00:00" },
  { id: 4, text: "결정 건", status: "asked", label: "대기", note: "결정 할일 #12 대기", created_at: "2026-11-19T09:00:00" },
  { id: 3, text: "반영 중 건", status: "doing", label: "반영 중", note: "보조2 가 반영 중 — 긴 완료 보고", commits: ["abc123"],
    created_at: "2026-11-18T09:00:00" },
  { id: 2, text: "반영된 건", status: "done", label: "반영됨", note: "완료 보고 본문", created_at: "2026-11-17T09:00:00" },
  { id: 1, text: "안 할 건", status: "skip", label: "안 함", created_at: "2026-11-16T09:00:00" },
];
globalThis.fetch = (url) => {
  const payload = url === "/api/manager-retro" ? { feedback: FEEDBACK, retros: [] } : {};
  return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(payload) });
};

await bootKorean();
const { renderRetro } = await import("../static/js/retro.js");
await renderRetro();

const text = (n) => (n.textContent || "") + (n.children || []).map(text).join("");
const body = byId["mgr-retro-feedback"];
const rows = body.children;
assert.deepEqual(rows.map((row) => text(row.children[1])), ["대기 건", "결정 건", "반영 중 건"], "끝난 것은 빠진다");
assert.equal(byId["mgr-retro-count"].textContent, "3");
assert.deepEqual(rows.map((row) => text(row.children[2])), ["대기", "결정 대기", "반영중"], "상태 칸은 라벨만");
assert.ok(!text(body).includes("완료 보고"), "사유는 처음에 안 보인다");

// 사유가 있는 줄만 눌러 펼친다 — 펼치면 아래 줄에 사유·커밋
assert.equal(rows[0].listeners.click, undefined);
rows[2].listeners.click();
assert.equal(body.children.length, 4);
assert.ok(body.children[3].className.includes("retro-feedback-detail"));
assert.ok(text(body.children[3]).includes("긴 완료 보고"));
assert.ok(text(body.children[3]).includes("abc123"));
assert.equal(text(body.children[2].children[2]), "반영중", "펼쳐도 상태 칸은 그대로");
rows[2].listeners.click();
assert.equal(body.children.length, 3);
console.log("ok");
