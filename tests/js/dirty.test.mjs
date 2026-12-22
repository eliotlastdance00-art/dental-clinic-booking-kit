// Admin v2.7 (issue #57): the unsaved-changes warning (bot/web/static/dirty.js), with a small fake DOM.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const SOURCE = readFileSync(new URL("../../bot/web/static/dirty.js", import.meta.url), "utf8");

function events() {
  const handlers = {};
  return {
    handlers,
    addEventListener: (type, fn) => { (handlers[type] ||= []).push(fn); },
    fire: (type, ev = {}) => (handlers[type] || []).map((fn) => fn(ev)),
  };
}

function fakeForm(elements) {
  return { elements, ...events(), matches: () => true };
}

const field = (name, value, type = "text", extra = {}) => ({ name, value, type, checked: false, disabled: false, ...extra });

function load(forms = []) {
  const win = { ...events(), document: { querySelectorAll: (sel) => (sel === "form[data-dirty]" ? forms : []) } };
  win.globalThis = win;
  vm.runInNewContext(SOURCE, win);
  return win;
}

function unload(win) {
  const ev = { prevented: false, returnValue: undefined, preventDefault() { this.prevented = true; } };
  win.fire("beforeunload", ev);
  return ev;
}

test("a clean form never warns", () => {
  const form = fakeForm([field("csrf", "t", "hidden"), field("phone", "+993")]);
  const win = load([form]);
  assert.equal(unload(win).prevented, false);
});

test("typing makes the form dirty, and leaving warns", () => {
  const phone = field("phone", "+993");
  const win = load([fakeForm([phone])]);
  phone.value = "+99361";
  const ev = unload(win);
  assert.equal(ev.prevented, true);
  assert.equal(ev.returnValue, "");
  phone.value = "+993";                                // typed back to what was saved: clean again
  assert.equal(unload(win).prevented, false);
});

test("ticking or unticking a box counts", () => {
  const box = field("sun_closed", "on", "checkbox", { checked: true });
  const win = load([fakeForm([box])]);
  box.checked = false;
  assert.equal(unload(win).prevented, true);
});

test("submitting (Save, Add, Move, Remove) never warns", () => {
  const name = field("name_en", "Dr");
  const form = fakeForm([name]);
  const win = load([form]);
  name.value = "Dr Demo";
  form.fire("submit");
  assert.equal(unload(win).prevented, false);
  win.fire("pageshow", { persisted: true });            // came back with the Back button: watching again
  assert.equal(unload(win).prevented, true);
});

test("buttons, the CSRF token, files and disabled fields are not part of the state", () => {
  const els = [field("csrf", "a", "hidden"), field("list_op", "add", "submit"), field("file", "", "file"),
    field("price", "100", "text", { disabled: true }), field("copy_lang", "ru", "submit")];
  const win = load([fakeForm(els)]);
  els[0].value = "b"; els[2].value = "C:\\photo.jpg"; els[3].value = "200";
  assert.equal(unload(win).prevented, false);
  assert.equal(win.AdminDirty.formState(fakeForm(els)), "");
});

test("only forms marked data-dirty are watched", () => {
  const win = load([]);
  assert.equal(win.handlers.beforeunload, undefined);
  const tracker = win.AdminDirty.track(fakeForm([field("a", "1")]), win);
  assert.equal(tracker.dirty(), false);
});
