// Domain rules of the website (pure functions): node --test tests/js
import assert from "node:assert/strict";
import { test } from "node:test";
import { closedDays, openStatus, today, upcomingClosures } from "../../site/js/domain/calendar.js";
import { clean, toggle, total } from "../../site/js/domain/estimate.js";
import { formatMoney, priceLabel } from "../../site/js/domain/money.js";
import { loadClinic } from "./helpers.mjs";

const clinic = loadClinic();
const at = (y, m, d, hh, mm) => ({ day: new Date(y, m - 1, d), min: hh * 60 + mm });

test("money: base currency, conversion and thousands", () => {
  assert.equal(formatMoney(3500, "TMT"), "3 500 TMT");
  assert.deepEqual(priceLabel(70, "TMT", clinic.currency), { main: "70 TMT", base: null });
  assert.deepEqual(priceLabel(70, "USD", clinic.currency), { main: "≈ $20", base: "70 TMT" });
});

test("estimate: toggle, total, unknown ids dropped", () => {
  assert.deepEqual(toggle(toggle([], "consult"), "consult"), []);
  assert.equal(total(["consult", "diagnostics"], clinic.services), 400);
  assert.deepEqual(clean(["consult", "gone", "consult"], clinic.services), ["consult"]);
});

test("opening status follows hours, lunch break and Saturday's early close", () => {
  assert.deepEqual(openStatus(clinic, at(2030, 1, 7, 10, 0)), { state: "open", until: "13:00" });
  assert.equal(openStatus(clinic, at(2030, 1, 7, 13, 30)).state, "break");
  assert.deepEqual(openStatus(clinic, at(2030, 1, 7, 19, 0)), { state: "closed", opensDay: "tomorrow", opensAt: "09:00", holiday: null });
  assert.equal(openStatus(clinic, at(2030, 1, 12, 13, 15)).state, "closed");       // Sat 10-14, lunch 13-14 ends the day
  assert.deepEqual(openStatus(clinic, at(2030, 1, 7, 8, 0)), { state: "closed", opensDay: "today", opensAt: "09:00", holiday: null });
});

test("holidays: fixed, Oraza/Gurban from the config, moved day off", () => {
  const s = openStatus(clinic, at(2026, 12, 12, 11, 0));                            // Neutrality Day, Saturday
  assert.equal(s.holiday.name.en, "International Neutrality Day");
  assert.equal(s.opensDay, 0);                                                        // Monday
  assert.ok(closedDays(clinic, 2026, 2026)["2026-05-27"]);                         // Gurban 2026
  assert.equal(closedDays(clinic, 2026, 2026)["2026-03-23"].moved, true);           // Nowruz on Sunday -> Monday off
  assert.equal(today(clinic, at(2026, 12, 12, 9, 0)).hours, null);
  assert.deepEqual(upcomingClosures(clinic, new Date(2026, 11, 1), 40).map((c) => c.date.getDate()), [12, 1]);
});

test("status is computed in the clinic's time zone, not the visitor's", async () => {
  const { clinicNow } = await import("../../site/js/domain/calendar.js");
  const n = clinicNow("Asia/Ashgabat", new Date(Date.UTC(2030, 0, 7, 4, 30)));      // 04:30 UTC = 09:30 in Ashgabat
  assert.equal(n.min, 9 * 60 + 30);
  assert.equal(n.day.getDate(), 7);
});
