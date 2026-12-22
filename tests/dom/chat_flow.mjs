// Drives the real page, built with the chat, in jsdom against the real Python server (tests/test_webchat_dom.py).
// Keyboard only: every step presses the control that has focus (what Enter or Space does) or types into the field
// that has focus. jsdom has no layout, so this checks behaviour and focus, not how the page looks at 320 px.
//   npm install --no-save jsdom && node tests/dom/chat_flow.mjs http://127.0.0.1:PORT
import { JSDOM } from "jsdom";
import { fileURLToPath, pathToFileURL } from "node:url";

const repo = fileURLToPath(new URL("../..", import.meta.url));
const [base] = process.argv.slice(2);
const html = await (await fetch(base + "/")).text();
const dom = new JSDOM(html, { url: base + "/", pretendToBeVisual: true });
const w = dom.window;
for (const k of ["window", "document", "localStorage", "sessionStorage", "location", "history", "HTMLElement", "Node", "KeyboardEvent", "Event", "MouseEvent"])
  globalThis[k] = w[k];
const realFetch = globalThis.fetch;
let offline = 0;
globalThis.fetch = w.fetch = (url, opts) => {
  if (offline > 0 && String(url).includes("/send")) { offline--; return Promise.reject(new TypeError("Failed to fetch")); }
  return realFetch(new URL(url, base + "/").href, opts);
};
const log = (...a) => console.log(JSON.stringify(a));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function until(fn, what, ms = 4000) {
  const end = Date.now() + ms;
  while (Date.now() < end) { const v = fn(); if (v) return v; await sleep(25); }
  throw new Error("timeout: " + what);
}
const active = () => document.activeElement;
const desc = (el) => el ? `${el.tagName.toLowerCase()}${el.id ? "#" + el.id : ""}${el.className ? "." + String(el.className).split(" ").join(".") : ""}[${(el.textContent || el.getAttribute("aria-label") || "").trim().slice(0, 40)}]` : "none";

await import(pathToFileURL(repo + "site/js/app.js").href);
const opener = document.querySelector('.hero [data-action="chat-open"]');
log("opener", desc(opener), opener.getAttribute("href"));
opener.focus();
opener.dispatchEvent(new w.MouseEvent("click", { bubbles: true, cancelable: true }));
const panel = await until(() => { const p = document.getElementById("chat"); return p && !p.hidden && p; }, "panel open");
await until(() => document.querySelector("#chat .reply"), "first answers");
log("after open focus", desc(active()));

// keyboard-only: each step presses the focused control (what Enter/Space does) or types into the focused field
const steps = [];
async function pressFocused(expect) {
  const el = active();
  if (!el || !el.matches(".reply")) throw new Error(`expected focus on an answer button for ${expect}, got ${desc(el)}`);
  steps.push(desc(el));
  const before = document.querySelectorAll("#chat .bubble").length;
  el.click();
  await until(() => document.querySelectorAll("#chat .bubble--bot").length > 0 && document.querySelectorAll("#chat .bubble").length > before + 1 && !panel.querySelector('[aria-busy="true"]'), "answer to " + expect);
}
async function typeFocused(text, expectType) {
  const el = active();
  if (!el || el.id !== "chat-input") throw new Error(`expected focus in the text field, got ${desc(el)}`);
  if (expectType && el.type !== expectType) throw new Error(`field type ${el.type}, expected ${expectType}`);
  steps.push(`type ${el.type}: ${text}`);
  el.value = text;
  const before = document.querySelectorAll("#chat .bubble").length;
  el.form.requestSubmit();
  await until(() => document.querySelectorAll("#chat .bubble").length > before + 1 && !panel.querySelector('[aria-busy="true"]'), "answer to " + text);
}
// the welcome menu: first answer is "Book"
await pressFocused("book");
log("services shown", [...document.querySelectorAll("#chat .reply")].map((b) => b.textContent).slice(0, 3));
await pressFocused("first service");
log("times shown", [...document.querySelectorAll("#chat .reply")].map((b) => b.textContent).slice(0, 2));
await pressFocused("earliest time");
log("after time focus", desc(active()));
// name: no buttons, so focus must be in the field
await typeFocused("Ann Smith-Longname-" + "x".repeat(60), "text");
log("phone prompt: field", document.getElementById("chat-input").type, document.getElementById("chat-input").getAttribute("autocomplete"), "focus", desc(active()));
await typeFocused("+993 61 234567", "tel");
log("summary focus", desc(active()));
await pressFocused("confirm");
const lastBot = [...document.querySelectorAll("#chat .bubble--bot")].at(-1);
log("final bot message", lastBot.textContent.trim().slice(0, 120));

// a lost connection: the next send fails, a Try again button appears, and it works
offline = 1;
document.getElementById("chat-input").focus();
document.getElementById("chat-input").value = "hello";
document.getElementById("chat-input").form.requestSubmit();
const retry = await until(() => document.querySelector('#chat [data-chat="retry"]'), "retry button");
log("offline note", retry.closest(".bubble").textContent.trim().slice(0, 80));
retry.click();
await until(() => !document.querySelector('#chat [data-chat="retry"]') && !panel.querySelector('[aria-busy="true"]'), "retry done");
log("after retry last bot", [...document.querySelectorAll("#chat .bubble--bot")].at(-1).textContent.trim().slice(0, 60));

// Escape closes and returns focus to the button that opened the chat
panel.dispatchEvent(new w.KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
log("after escape hidden", panel.hidden, "focus back on opener", active() === opener);
if (!panel.hidden || active() !== opener) throw new Error("Escape must close the chat and return focus to the book button");

// reopen keeps the conversation
opener.dispatchEvent(new w.MouseEvent("click", { bubbles: true, cancelable: true }));
await sleep(50);
log("reopened", !panel.hidden, "bubbles kept", document.querySelectorAll("#chat .bubble").length);
log("a11y", panel.getAttribute("role"), panel.getAttribute("aria-labelledby"), document.querySelector('#chat [role="log"]').getAttribute("aria-live"),
  document.querySelector('label[for="chat-input"]') !== null, document.querySelectorAll("#chat .sr-only").length > 0);
log("token stored", typeof localStorage.getItem("chat.token"), "log in sessionStorage", !!sessionStorage.getItem("chat.log"));
console.log(JSON.stringify({ result: { steps, focusBack: true } }));
process.exit(0);
