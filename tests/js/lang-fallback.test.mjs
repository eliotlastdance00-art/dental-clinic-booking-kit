// #52: a text left empty in a language shows the main language on the website.
import assert from "node:assert/strict";
import { test } from "node:test";
import { pick } from "../../site/js/i18n.js";
import { page } from "../../site/js/ui/page.js";
import { buildView, initialState } from "../../site/js/view-model.js";
import { loadClinic, loadLocale } from "./helpers.mjs";

const names = { en: "English", ru: "Русский", tk: "Türkmençe" };

test("an empty translation falls back to the main language", () => {
  assert.equal(pick({ en: "Hello", ru: "" }, "ru", "en"), "Hello");
  const clinic = loadClinic();
  const en = clinic.services[0].name.en;
  clinic.services[0].name.ru = "";
  const html = page(buildView({ clinic, locale: loadLocale("ru"), languageNames: names,
    state: { ...initialState(clinic), lang: "ru" }, now: null }));
  assert.ok(html.includes(en));
});
