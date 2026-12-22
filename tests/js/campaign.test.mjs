// Ad links (#37): the code from the page address goes into every Telegram link and the website chat; unknown codes are
// ignored. Nothing is stored in the browser.
import assert from "node:assert/strict";
import { test } from "node:test";
import { ChatClient } from "../../site/js/chat/client.js";
import { page } from "../../site/js/ui/page.js";
import { buildView, campaignFrom, initialState } from "../../site/js/view-model.js";
import { loadClinic, loadLocale } from "./helpers.mjs";

const names = { en: "English", ru: "Русский", tk: "Türkmençe" };
const view = (clinic, state = {}) =>
  buildView({ clinic, locale: loadLocale("en"), languageNames: names, state: { ...initialState(clinic), lang: "en", ...state }, now: null });
const withAds = () => ({ ...loadClinic(), telegram_bot_username: "DemoClinicBot",
  campaigns: [{ code: "insta1", service: "consult" }, { code: "flyer" }] });

test("only codes the doctor created are taken from the address", () => {
  const clinic = withAds();
  assert.deepEqual(campaignFrom(clinic, "?c=insta1&lang=ru"), { code: "insta1", service: "consult" });
  for (const bad of ["", "?c=", "?c=nope", "?c=INSTA1", "?c=insta1%22%3E", "?lang=ru"]) assert.equal(campaignFrom(clinic, bad), null);
  assert.equal(campaignFrom(loadClinic(), "?c=insta1"), null);
});

test("every Telegram link carries the code, and an ad for one service opens it", () => {
  const clinic = withAds();
  const html = page(view(clinic, { campaign: campaignFrom(clinic, "?c=insta1") }));
  const starts = [...html.matchAll(/t\.me\/DemoClinicBot\?start=([^"&]+)/g)].map((m) => m[1]);
  assert.ok(starts.length > 3 && starts.every((s) => s.endsWith("-c-insta1") && /^[A-Za-z0-9_-]{1,64}$/.test(s)), starts.join(" "));
  assert.ok(starts.includes("book_consult-c-insta1") && !starts.includes("book-c-insta1"));       // main button: the ad's service
  const flyer = page(view(clinic, { campaign: campaignFrom(clinic, "?c=flyer") }));
  assert.ok(flyer.includes("start=book-c-flyer") && flyer.includes("start=book_consult-c-flyer"));
  assert.ok(!page(view(clinic)).includes("-c-"));
});

test("switching the language keeps the code in the address", () => {
  const clinic = withAds();
  const html = page(view(clinic, { campaign: campaignFrom(clinic, "?c=flyer") }));
  assert.ok(html.includes('href="?lang=ru&amp;c=flyer"') || html.includes('href="?lang=ru&c=flyer"'));
});

test("the website chat sends the code with each message, and nothing without one", async () => {
  const bodies = [];
  const mk = (campaign) => new ChatClient({
    storage: { get: () => null, set: () => {} }, lang: () => "en", campaign,
    fetch: async (url, opts) => { bodies.push(JSON.parse(opts.body)); return { ok: true, status: 200, json: async () => ({ replies: [] }) }; },
  });
  const a = mk(() => "insta1");
  a.running = true;                     // do not start the stream in this test
  await a.send({ text: "/start" });
  const b = mk(undefined);
  b.running = true;
  await b.send({ text: "/start" });
  assert.deepEqual(bodies, [{ text: "/start", lang: "en", campaign: "insta1" }, { text: "/start", lang: "en" }]);
});
