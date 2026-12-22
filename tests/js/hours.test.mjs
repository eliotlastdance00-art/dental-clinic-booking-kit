// Admin v2.5 (issue #55): per-day breaks and the doctor's days off on the website. node --test tests/js
import assert from "node:assert/strict";
import { test } from "node:test";
import { breaksFor, closedDays, openStatus, upcomingClosures } from "../../site/js/domain/calendar.js";
import { buildView, initialState } from "../../site/js/view-model.js";
import { loadClinic, loadLocale } from "./helpers.mjs";

const at = (y, m, d, hh, mm) => ({ day: new Date(y, m - 1, d), min: hh * 60 + mm });
const view = (clinic, now = null) => buildView({ clinic, locale: loadLocale("en"), languageNames: { en: "English" },
  state: { ...initialState(clinic), lang: "en" }, now });

test("old configs with one break for all days keep working", () => {
  const clinic = loadClinic();
  delete clinic.breaks_by_day;
  assert.deepEqual(breaksFor(clinic, new Date(2030, 0, 7)), clinic.breaks);
  assert.equal(openStatus(clinic, at(2030, 1, 7, 13, 30)).state, "break");
  assert.match(view(clinic).hours.breakNote, /Lunch break every day/);
});

test("a break per day: Monday's lunch, none on Tuesday", () => {
  const clinic = { ...loadClinic(), breaks: [], breaks_by_day: { mon: [["13:00", "14:00"]], tue: [] } };
  assert.equal(openStatus(clinic, at(2030, 1, 7, 13, 30)).state, "break");          // Monday
  assert.deepEqual(openStatus(clinic, at(2030, 1, 8, 13, 30)), { state: "open", until: "18:00" });   // Tuesday
  const v = view(clinic);
  assert.equal(v.hours.breakNote, "");
  assert.equal(v.hours.table.rows[0].text, "09:00 – 18:00 (break 13:00–14:00)");
  assert.equal(v.hours.table.rows[1].text, "09:00 – 18:00");
});

test("the same break on every open day is still one note", () => {
  const clinic = loadClinic();
  const br = [["13:00", "14:00"]];
  clinic.breaks_by_day = Object.fromEntries(["mon", "tue", "wed", "thu", "fri", "sat", "sun"].map((d) => [d, d === "sun" ? [] : br]));
  clinic.breaks = [];
  const v = view(clinic);
  assert.match(v.hours.breakNote, /13:00–14:00/);
  assert.equal(v.hours.table.rows[0].text, "09:00 – 18:00");
});

test("days off close the site's days and show in upcoming closures", () => {
  const clinic = { ...loadClinic(), days_off: [{ from: "2030-01-08", to: "2030-01-10" }, { from: "2030-01-14" }] };
  const days = closedDays(clinic, 2030, 2030);
  assert.deepEqual(days["2030-01-09"], { id: "day_off", name: null, off: true });
  assert.ok(days["2030-01-14"] && !days["2030-01-11"] && !days["2030-01-15"]);      // never moved to the next day
  assert.deepEqual(openStatus(clinic, at(2030, 1, 7, 19, 0)), { state: "closed", opensDay: 4, opensAt: "09:00", holiday: null });   // Friday
  const names = view(clinic, at(2030, 1, 7, 10, 0)).hours.closures.items.filter((c) => c.name === "Day off");
  assert.equal(names.length, 4);
  assert.equal(upcomingClosures(clinic, new Date(2030, 0, 7), 3).length, 3);
  const today = view(clinic, at(2030, 1, 9, 10, 0)).hours.table.rows[2];
  assert.equal(today.text, "Closed (Day off)");
});
