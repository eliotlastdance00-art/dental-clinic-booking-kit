// Components render from the view model: escaping, plans, booking links, regions.
import assert from "node:assert/strict";
import { test } from "node:test";
import { page, regions } from "../../site/js/ui/page.js";
import { buildView, initialState } from "../../site/js/view-model.js";
import { loadClinic, loadLocale } from "./helpers.mjs";

const names = { en: "English", ru: "Русский", tk: "Türkmençe" };
const view = (clinic, state = {}, lang = "en", now = null) =>
  buildView({ clinic, locale: loadLocale(lang), languageNames: names, state: { ...initialState(clinic), lang, ...state }, now });

test("the whole page renders in every language without missing texts", () => {
  const clinic = loadClinic();
  for (const lang of clinic.languages) {
    const html = page(view(clinic, {}, lang));
    assert.ok(html.includes('data-region="hero"') && html.includes('data-region="services"'));
    assert.equal((html.match(/data-action="tooth"/g) || []).length, 32);
    const visible = html.replace(/<[^>]*>/g, " ");
    const keys = Object.keys(loadLocale("en").site).filter((k) => k.includes("_"));
    assert.deepEqual(keys.filter((k) => new RegExp(`\\b${k}\\b`).test(visible)), [], `untranslated keys in ${lang}`);
  }
});

test("text from the config is escaped (doctors will type it in the admin panel)", () => {
  const clinic = loadClinic();
  clinic.doctor.name = { en: '<img src=x onerror=alert(1)>', ru: "x", tk: "x" };
  clinic.services[0].description.en = '"><script>bad()</script>';
  const html = page(view(clinic));
  assert.ok(!html.includes("<img src=x") && !html.includes("<script>bad"));
  assert.ok(html.includes("&lt;img src=x onerror=alert(1)&gt;"));
});

test("booking goes to Telegram when a bot is set, otherwise to the phone", () => {
  const clinic = loadClinic();
  assert.match(page(view(clinic)), /href="tel:/);
  clinic.telegram_bot_username = "@KarayevaBot";
  const html = page(view(clinic));
  assert.ok(html.includes("https://t.me/KarayevaBot?start=book_consult"));
});

test("plan features hide the estimate and the symptom helper", () => {
  const clinic = loadClinic();
  clinic.features = { ...clinic.features, price_estimate: false, symptom_helper: false };
  const html = page(view(clinic));
  assert.ok(!html.includes('data-action="estimate"') && !html.includes('data-action="symptom"'));
});

test("tooth + symptom open the helper; urgent symptoms show the call button", () => {
  const clinic = loadClinic();
  const vm = view(clinic, { tooth: 26, symptom: "bracket" });
  const hero = regions.hero(vm.hero);
  assert.ok(hero.includes("Tooth 26 selected") && hero.includes('class="tooth is-selected"'));
  assert.ok(hero.includes('role="alert"') && hero.includes("tel:"));
});

test("estimate bar and currency", () => {
  const clinic = loadClinic();
  const vm = view(clinic, { estimate: ["consult", "diagnostics"], currency: "USD" });
  const bar = regions.estimate(vm.estimate);
  assert.ok(bar.includes("2 selected") && bar.includes("≈ $114") && bar.includes("400 TMT"));
  assert.ok(regions.estimate(null).includes("hidden"));
});

test("live parts are empty at build time and filled when a time is given", () => {
  const clinic = loadClinic();
  assert.equal(view(clinic).hero.status, null);
  const live = view(clinic, {}, "tk", { day: new Date(2030, 0, 7), min: 600 });
  assert.equal(live.hero.status.text, "Häzir açyk, ýapylýan wagty 13:00");
  assert.ok(live.hours.table.rows[0].today);
});

test("tooth chart intro plays only until the first interaction; every specialty has a scene", () => {
  const clinic = loadClinic();
  assert.ok(page(view(clinic)).includes("arch--intro"));
  assert.ok(!regions.hero(view(clinic, { interacted: true, tooth: 11 }).hero).includes("arch--intro"));
  for (const [specialty, mark] of [["orthodontist", "s-crooked"], ["implantologist", "s-sink"], ["pediatric", "scene__smile"], ["general", "s-sweep"], ["surgeon", "s-sweep"]]) {
    const html = page(view({ ...clinic, specialty }));
    assert.ok(html.includes('data-region="journey"') && html.includes(mark), specialty);
  }
});
