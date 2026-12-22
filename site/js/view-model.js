// Application layer: turns the doctor's config + a locale + UI state into the data the components render.
// Pure: no DOM, no storage, no network. `now` is null at build time (live parts are filled in the browser).
import { DAYS, openStatus, today as todayInfo, upcomingClosures } from "./domain/calendar.js";
import { displayCurrencies, priceLabel } from "./domain/money.js";
import { clean, total } from "./domain/estimate.js";
import { pick, shortDate, translator } from "./i18n.js";

const SOURCE = "https://github.com/eliotlastdance00-art/dental-clinic-booking-kit";

export const has = (clinic, feature) => !clinic.features || clinic.features[feature] !== false;

export function initialState(clinic) {
  // interacted: after the first action the tooth chart no longer replays its intro animation
  return { lang: clinic.default_language, currency: clinic.currency.base, estimate: [], tooth: null, symptom: null, open: [], interacted: false,
           campaign: null };
}

/** The website chat runs only on the bot's own server (it writes `chat_endpoint`) and when the plan includes it.
 * On GitHub Pages or any static host there is no endpoint, so booking stays a Telegram link or a phone call. */
export const chatOn = (clinic) => has(clinic, "web_chat") && !!clinic.chat_endpoint && (clinic.web_chat || {}).enabled !== false;

/** An ad campaign code from the page address (`?c=spring`), if the doctor created it; anything else is ignored. */
export function campaignFrom(clinic, search) {
  const code = new URLSearchParams(search).get("c");
  return (clinic.campaigns || []).find((x) => x.code === code) || null;
}

function booking(clinic, t, campaign) {
  const tel = "tel:" + String(clinic.phone || "").replace(/[^\d+]/g, "");
  const bot = String(clinic.telegram_bot_username || "").replace(/^@/, "");
  // the code rides along in Telegram's start parameter: book_<service>-c-<code> (letters, digits, _ and -, at most 64)
  const tag = campaign ? `-c-${campaign.code}` : "";
  const url = (sid) => (bot ? `https://t.me/${encodeURIComponent(bot)}?start=${sid ? "book_" + sid : "book"}${tag}` : tel);
  const chat = chatOn(clinic);
  // with the chat, every book button opens it; the link underneath still works without JavaScript
  const opens = (sid) => (chat ? { "data-action": "chat-open", "data-value": sid || null } : {});
  const first = campaign && campaign.service ? campaign.service : undefined;   // an ad for one service opens it straight away
  const main = chat ? { label: t("book_cta"), href: url(first), iconName: "chat", extra: opens(first) }
    : bot ? { label: t("book_cta"), href: url(first), iconName: "telegram", external: true }
    : { label: t("call_to_book"), href: tel, iconName: "phone" };
  return { tel, bot, url, main, chat, opens };
}

const SCENE = { orthodontist: "ortho", implantologist: "implant", pediatric: "kids" };

export function buildView({ clinic, locale, languageNames, state, now }) {
  const t = translator(locale);
  const lang = state.lang;
  const p = (obj) => pick(obj, lang, clinic.default_language);
  const doctor = clinic.doctor;
  const name = p(doctor.name);
  const book = booking(clinic, t, state.campaign);
  const cur = clinic.currency;
  const money = (amount) => (amount === 0 ? { main: t("price_free"), base: null } : priceLabel(amount, state.currency, cur));
  const services = clinic.services;
  const estimate = clean(state.estimate, services);
  const symptoms = has(clinic, "symptom_helper") ? clinic.symptoms || [] : [];
  const symptom = symptoms.find((s) => s.id === state.symptom);
  const dayWord = (d) => (d === "today" ? t("day_today") : d === "tomorrow" ? t("day_tomorrow") : locale.weekdays_short[d]);
  const st = now ? openStatus(clinic, now) : null;
  const statusText = (s) => s.state === "open" ? t("status_open", { t: s.until })
    : s.state === "break" ? t("status_break", { t: s.until })
    : s.holiday ? t("status_holiday", { day: dayWord(s.opensDay), t: s.opensAt, name: p(s.holiday.name) || t("holiday") })
    : t("status_opens", { day: dayWord(s.opensDay), t: s.opensAt });
  const td = now ? todayInfo(clinic, now) : null;
  // Breaks: one note under the table when every open day has the same ones, otherwise each day's in its row.
  const dayBreaks = (d) => (clinic.breaks_by_day && Object.prototype.hasOwnProperty.call(clinic.breaks_by_day, d)
    ? clinic.breaks_by_day[d] || [] : clinic.breaks || []);
  const openDays = DAYS.filter((d) => clinic.hours[d]);
  const perDayBreaks = new Set(openDays.map((d) => JSON.stringify(dayBreaks(d)))).size > 1;
  const commonBreaks = openDays.length ? dayBreaks(openDays[0]) : [];

  return {
    skip: t("skip"),
    demo: { text: clinic.demo ? t("demo_banner") : "" },
    header: {
      name,
      nav: { label: t("nav_label"), items: [["#about", "nav_about"], ["#services", "nav_services"], ["#hours", "nav_hours"], ["#faq", "nav_faq"]]
        .map(([href, key]) => ({ href, label: t(key) })) },
      lang: clinic.languages.length > 1 ? {
        label: t("language_label"), current: locale.language_name,
        items: clinic.languages.map((code) => ({ code, name: languageNames[code] || code, active: code === lang,
          href: `?lang=${code}${state.campaign ? "&c=" + state.campaign.code : ""}` })),
      } : null,
    },
    hero: {
      doctorName: name,
      doctorTitle: p(doctor.title),
      status: st ? { state: st.state, text: statusText(st) } : null,
      tagline: p(clinic.tagline),
      subtitle: p(clinic.subtitle),
      arch: { selected: state.tooth, label: t("arch_label"), intro: !state.interacted,
              prompt: state.tooth ? t("arch_selected", { n: state.tooth }) : t("arch_prompt") },
      helperView: symptoms.length ? {
        heading: t(state.tooth ? "helper_tooth" : "helper_heading"),
        chips: { label: t("helper_heading"), items: symptoms.map((s) => ({ label: p(s.label), action: "symptom", value: s.id, pressed: s.id === state.symptom })) },
        result: symptom ? {
          urgent: symptom.urgent ? { text: t("symptom_urgent"), action: { label: `${t("call_now")} ${clinic.phone || ""}`, href: book.tel, iconName: "phone" } } : null,
          title: t("symptom_suggest"),
          services: symptom.services.map((sid) => services.find((s) => s.id === sid)).filter(Boolean)
            .map((s) => ({ label: p(s.name), price: money(s.price).main,
              book: { href: book.url(s.id), external: !!book.bot && !book.chat, extra: book.opens(s.id) } })),
          disclaimer: t("symptom_disclaimer"),
        } : null,
      } : null,
      cta: { primary: book.main, secondary: book.bot || book.chat ? { label: clinic.phone, href: book.tel, iconName: "phone" } : { label: t("see_services"), href: "#services" } },
    },
    about: {
      title: t("about_title"),
      portraitView: { photo: doctor.photo || null, alt: name, video: has(clinic, "video") && doctor.video ? doctor.video : null, playLabel: t("video_play"),
                      initials: name.replace(/^(Dr\.?|Д-р|Doktor)\s+/i, "").split(/\s+/).map((w) => w.charAt(0)).join("").slice(0, 2) },
      name, titleLine: p(doctor.title),
      since: doctor.practising_since ? t("experience", { year: doctor.practising_since }) : "",
      bio: p(doctor.bio), educationTitle: t("education_title"),
      education: (doctor.education || []).map((e) => ({ year: e.year, text: p(e.text) })),
    },
    journey: clinic.journey ? {
      title: p(clinic.journey.title), scene: SCENE[clinic.specialty] || "general",
      steps: clinic.journey.steps.map((st) => ({ title: p(st.title), text: p(st.text) })),
    } : null,
    services: {
      title: t("services_title"), lead: t(has(clinic, "price_estimate") ? "services_lead" : "services_lead_short"),
      currency: displayCurrencies(cur).length > 1 ? { label: t("currency_label"), items: displayCurrencies(cur).map((code) => ({ code, active: code === state.currency })) } : null,
      rows: services.map((s) => ({
        id: s.id, name: p(s.name), duration: t("duration_min", { n: s.duration }), priceView: money(s.price), description: p(s.description),
        book: { label: t("book_this"), href: book.url(s.id), iconName: book.chat ? "chat" : book.bot ? "telegram" : "phone",
                external: !!book.bot && !book.chat, extra: book.opens(s.id) },
        estimate: has(clinic, "price_estimate") ? { checked: estimate.includes(s.id), label: t("estimate_add") } : null,
        open: state.open.includes(s.id),
      })),
      ratesNote: displayCurrencies(cur).length > 1
        ? (cur.rates && cur.rates.USD ? t("rates_note", { base: cur.base, usd: cur.rates.USD }) : t("rates_note_generic", { base: cur.base })) : "",
    },
    hours: {
      hoursTitle: t("hours_title"),
      table: { caption: t("hours_title"), rows: DAYS.map((d, i) => {
        const h = clinic.hours[d];
        const isToday = !!td && td.weekday === i;
        const holiday = isToday && td.holiday;
        const br = perDayBreaks && h ? dayBreaks(d).map((b) => b.join("–")).join(", ") : "";
        return { day: locale.weekdays_short[i], today: isToday, todayTag: t("today_tag"), closed: !h || !!holiday,
                 text: holiday ? `${t("closed")} (${p(holiday.name) || t(holiday.off ? "day_off" : "holiday")})`
                   : h ? `${h[0]} – ${h[1]}` + (br ? ` (${t("break_short", { t: br })})` : "") : t("closed") };
      }) },
      breakNote: !perDayBreaks && commonBreaks.length ? t("break_note", { t: commonBreaks.map((b) => b.join("–")).join(", ") }) : "",
      closures: { title: t("closures_title"), items: now ? upcomingClosures(clinic, now.day, 60).map((c) => ({
        date: shortDate(locale, c.date), name: (p(c.name) || t(c.off ? "day_off" : "holiday")) + (c.moved ? ` (${t("holiday_moved")})` : "") })) : [] },
      contactTitle: t("contact_title"), address: p(clinic.address),
      phone: { href: book.tel, label: clinic.phone || "" },
      map: clinic.map_url ? { label: t("open_map"), href: clinic.map_url } : null,
      book: book.main,
    },
    faq: { title: t("faq_title"), items: (clinic.faq || []).map((f) => ({ q: p(f.q), a: p(f.a) })) },
    footer: { name, note: t("footer_note"), source: { href: SOURCE, label: t("footer_source") } },
    estimate: estimate.length ? {
      title: t("estimate_title"), count: t("estimate_items", { n: estimate.length }), total: money(total(estimate, services)),
      clear: { label: t("estimate_clear"), action: "estimate-clear" },
    } : null,
    actionBar: { call: book.bot || book.chat ? { label: t("call"), href: book.tel, iconName: "phone" } : null, book: book.main },
    chat: book.chat ? {
      endpoint: clinic.chat_endpoint,
      launcher: { label: t("chat_open"), href: book.url() },
      fallback: book.bot ? { label: t("book_cta"), href: book.url(), iconName: "telegram", external: true }
        : { label: t("call_to_book"), href: book.tel, iconName: "phone" },
      texts: {
        title: t("chat_title"), close: t("chat_close"), log: t("chat_log"), input: t("chat_input"), phone: t("chat_input_phone"),
        send: t("chat_send"), you: t("chat_you"), bot: t("chat_bot"), replies: t("chat_replies"), connecting: t("chat_connecting"),
        reconnecting: t("chat_reconnecting"), offline: t("chat_offline"), retry: t("chat_retry"), slow: t("chat_slow"),
        off: t("chat_unavailable"), error: t("chat_error"), tooLong: t("chat_too_long"),
      },
    } : null,
  };
}
