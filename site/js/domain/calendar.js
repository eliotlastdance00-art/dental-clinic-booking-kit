// Opening status, public holidays (incl. Oraza / Gurban dates and moved days off) and upcoming closures.
// Mirrors bot/holidays.py and bot/slots.py. All dates are local dates of the clinic's time zone.
export const DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];

export const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
export const addDays = (d, n) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);
export const weekdayIndex = (d) => (d.getDay() + 6) % 7;   // Monday = 0
const toMin = (hm) => { const [h, m] = hm.split(":").map(Number); return h * 60 + m; };
const toHm = (min) => `${String(Math.floor(min / 60)).padStart(2, "0")}:${String(min % 60).padStart(2, "0")}`;

/** Local date and minute-of-day in the clinic's time zone (not the visitor's). */
export function clinicNow(timeZone, instant) {
  try {
    const p = {};
    new Intl.DateTimeFormat("en-GB", { timeZone, year: "numeric", month: "2-digit", day: "2-digit",
      hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).formatToParts(instant).forEach((x) => { p[x.type] = x.value; });
    return { day: new Date(+p.year, +p.month - 1, +p.day), min: +p.hour * 60 + +p.minute };
  } catch {
    return { day: addDays(instant, 0), min: instant.getHours() * 60 + instant.getMinutes() };
  }
}

/** The doctor's own days off (config days_off, set in the admin panel): never moved, never moving anything. */
function ownDaysOff(clinic) {
  const out = {};
  for (const r of clinic.days_off || []) {
    const [y, m, d] = r.from.split("-").map(Number);
    const last = r.to || r.from;
    for (let day = new Date(y, m - 1, d); iso(day) <= last; day = addDays(day, 1)) out[iso(day)] = { id: "day_off", name: null, off: true };
  }
  return out;
}

/** Breaks on a day: breaks_by_day[weekday] when set per day (an empty list = no break), else the one-for-all breaks. */
export function breaksFor(clinic, day) {
  const byDay = clinic.breaks_by_day, key = DAYS[weekdayIndex(day)];
  if (byDay && Object.prototype.hasOwnProperty.call(byDay, key)) return byDay[key] || [];
  return clinic.breaks || [];
}

/** { "YYYY-MM-DD": { id, name, moved?, off? } } for the given years (plus neighbours, for Sunday transfers at year edges). */
export function closedDays(clinic, fromYear, toYear) {
  const days = {};
  for (let y = fromYear - 1; y <= toYear + 1; y++) {
    for (const h of clinic.holidays || []) {
      const mmdd = typeof h === "string" ? h : h.date;
      days[`${y}-${mmdd}`] = { id: mmdd, name: typeof h === "string" ? null : h.name };
    }
  }
  for (const h of clinic.holidays_dated || []) days[h.date] = { id: h.id || h.date, name: h.name };
  if (clinic.holiday_sunday_transfer) {
    const extra = {};
    for (const key of Object.keys(days).sort()) {
      const [y, m, d] = key.split("-").map(Number);
      const start = new Date(y, m - 1, d);
      if (days[iso(addDays(start, -1))]) continue;            // not the first day of a block
      let end = start, sunday = start.getDay() === 0;
      while (days[iso(addDays(end, 1))]) { end = addDays(end, 1); if (end.getDay() === 0) sunday = true; }
      if (!sunday) continue;
      let next = addDays(end, 1);
      while (next.getDay() === 0 || days[iso(next)] || extra[iso(next)]) next = addDays(next, 1);
      extra[iso(next)] = { ...days[key], moved: true };
    }
    Object.assign(days, extra);
  }
  return { ...ownDaysOff(clinic), ...days };        // a public holiday on the same date keeps its name
}

function dayInfo(clinic, day, closed) {
  const holiday = closed[iso(day)] || null;
  return { holiday, hours: holiday ? null : clinic.hours[DAYS[weekdayIndex(day)]] };
}

/** Closing time of a day, shortened when a break runs into it (e.g. Saturday 10–14 with lunch 13–14). */
function effectiveClose(open, close, breaks) {
  for (const [a, b] of breaks) if (toMin(a) > open && toMin(a) < close && toMin(b) >= close) close = toMin(a);
  return close;
}

/**
 * Opening status as data (no texts):
 *  { state: "open", until } | { state: "break", until } | { state: "closed", opensDay, opensAt, holiday? }
 *  opensDay is "today", "tomorrow" or a weekday index (Monday = 0).
 */
export function openStatus(clinic, now) {
  const closed = closedDays(clinic, now.day.getFullYear(), now.day.getFullYear() + 1);
  const today = dayInfo(clinic, now.day, closed);
  const breaks = breaksFor(clinic, now.day);
  if (today.hours) {
    const open = toMin(today.hours[0]);
    const close = effectiveClose(open, toMin(today.hours[1]), breaks);
    if (now.min >= open && now.min < close) {
      const br = breaks.find(([a, b]) => now.min >= toMin(a) && now.min < toMin(b));
      if (br) return { state: "break", until: br[1] };
      let until = close;
      for (const [a] of breaks) if (toMin(a) > now.min && toMin(a) < until) until = toMin(a);
      return { state: "open", until: toHm(until) };
    }
    if (now.min < open) return { state: "closed", opensDay: "today", opensAt: today.hours[0], holiday: null };
  }
  for (let k = 1; k <= 14; k++) {
    const d = addDays(now.day, k), info = dayInfo(clinic, d, closed);
    if (!info.hours) continue;
    return { state: "closed", opensDay: k === 1 ? "tomorrow" : weekdayIndex(d), opensAt: info.hours[0], holiday: today.holiday };
  }
  return null;
}

/** What today looks like: { weekday, hours | null, holiday | null }. */
export function today(clinic, now) {
  const info = dayInfo(clinic, now.day, closedDays(clinic, now.day.getFullYear(), now.day.getFullYear()));
  return { weekday: weekdayIndex(now.day), ...info };
}

/** Days off in the next `within` days: [{ date, name, moved }]. */
export function upcomingClosures(clinic, fromDay, within = 60) {
  const end = addDays(fromDay, within);
  const days = closedDays(clinic, fromDay.getFullYear(), end.getFullYear());
  const out = [];
  for (let d = fromDay; d <= end; d = addDays(d, 1)) if (days[iso(d)]) out.push({ date: d, ...days[iso(d)] });
  return out;
}
