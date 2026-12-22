// Composition root (the only module that touches the browser): state, events, persistence, language loading.
// The page arrives pre-rendered; this script makes it live and re-renders single regions when state changes.
import { clinicNow } from "./domain/calendar.js";
import { clean, toggle } from "./domain/estimate.js";
import { displayCurrencies } from "./domain/money.js";
import { page, regions } from "./ui/page.js";
import { buildView, campaignFrom, initialState } from "./view-model.js";

const data = JSON.parse(document.getElementById("data").textContent);
const { clinic, languageNames } = data;
const locales = { [data.lang]: data.locale };
const app = document.getElementById("app");

const store = {
  get(key) { try { return JSON.parse(localStorage.getItem(key)); } catch { return null; } },
  set(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* private mode */ } },
};

const state = initialState(clinic);
state.campaign = campaignFrom(clinic, location.search);   // kept in the address only: no cookies, no storage
const wantedLang = new URLSearchParams(location.search).get("lang") || store.get("lang");
const savedCurrency = store.get("currency");
if (displayCurrencies(clinic.currency).includes(savedCurrency)) state.currency = savedCurrency;
state.estimate = clean(store.get("estimate") || [], clinic.services);

const view = () => buildView({ clinic, locale: locales[state.lang], languageNames, state, now: clinicNow(clinic.timezone, new Date()) });

// keep keyboard focus on "the same" control after a region is replaced
function focusKey() {
  const el = document.activeElement;
  return el && el.dataset && el.dataset.action ? `[data-action="${el.dataset.action}"][data-value="${el.dataset.value || ""}"]` : null;
}
function restoreFocus(key) {
  if (!key) return;
  const el = app.querySelector(key);
  if (el) el.focus({ preventScroll: true });
}

let chat = null;   // the website chat, loaded on first use

function renderAll() {
  const key = focusKey();
  const vm = view();
  app.innerHTML = page(vm);
  document.documentElement.lang = state.lang;
  if (chat) chat.relabel(vm.chat);
  restoreFocus(key);
}

async function openChat(serviceId, el) {
  try {
    if (!chat) {
      const { createChat } = await import("./chat/controller.js");
      chat = chat || createChat({ view: view().chat, lang: () => state.lang, campaign: () => state.campaign && state.campaign.code });
    }
    chat.open(serviceId, el);
  } catch {
    location.href = el.href;   // the chat could not load (offline): the link underneath is Telegram or the phone
  }
}

function renderRegions(...names) {
  const key = focusKey();
  const vm = view();
  for (const name of names) {
    const el = app.querySelector(`[data-region="${name}"]`);
    if (!el) continue;
    const tpl = document.createElement("template");
    tpl.innerHTML = regions[name](name === "status" ? vm.hero.status : vm[name]).trim();
    el.replaceWith(tpl.content.firstElementChild);
  }
  restoreFocus(key);
}


async function setLang(code) {
  if (!clinic.languages.includes(code)) return;
  if (!locales[code]) {
    const res = await fetch(`data/locales/${code}.json`);
    if (!res.ok) return;
    locales[code] = await res.json();
  }
  state.lang = code;
  store.set("lang", code);
  const url = new URL(location.href);
  url.searchParams.set("lang", code);
  history.replaceState(null, "", url);
  renderAll();
}

const actions = {
  lang: (code, ev) => { ev.preventDefault(); setLang(code); },
  currency: (code) => { state.currency = code; store.set("currency", code); renderRegions("services", "estimate"); },
  tooth: (n) => { const num = Number(n); state.tooth = state.tooth === num ? null : num; renderRegions("hero"); },
  symptom: (id) => { state.symptom = state.symptom === id ? null : id; renderRegions("hero"); },
  "estimate-clear": () => { state.estimate = []; store.set("estimate", []); renderRegions("services", "estimate"); },
  "chat-open": (serviceId, ev) => {
    const el = ev.target.closest("[data-action]");
    if (!view().chat || ev.ctrlKey || ev.metaKey || ev.shiftKey) return;   // no chat here, or "open in new tab"
    ev.preventDefault();
    openChat(serviceId, el);
  },
  video: (src, ev) => {
    const video = document.createElement("video");
    Object.assign(video, { src, controls: true, autoplay: true, playsInline: true, preload: "metadata" });
    ev.target.closest(".portrait").replaceChildren(video);
  },
};

app.addEventListener("click", (ev) => {
  const el = ev.target.closest("[data-action]");
  if (!el || el.matches("input")) return;
  const fn = actions[el.dataset.action];
  if (!fn) return;
  state.interacted = true;   // the intro has been seen; re-rendered regions must not replay it
  fn(el.dataset.value, ev);
});

app.addEventListener("change", (ev) => {
  const el = ev.target;
  if (el.dataset.action !== "estimate") return;
  state.estimate = toggle(state.estimate, el.dataset.value);
  store.set("estimate", state.estimate);
  renderRegions("estimate");
});

// remember which service rows are open, so a currency change does not close them
app.addEventListener("toggle", (ev) => {
  const row = ev.target;
  if (!row.matches || !row.matches(".service")) return;
  const id = row.dataset.id;
  state.open = row.open ? [...new Set([...state.open, id])] : state.open.filter((x) => x !== id);
}, true);

// the page was rendered at build time for the default language, base currency and an empty estimate:
// fill in what depends on this visitor and on the current time
if (wantedLang && wantedLang !== state.lang && clinic.languages.includes(wantedLang)) {
  setLang(wantedLang);
} else if (state.currency !== clinic.currency.base || state.estimate.length) {
  renderAll();
} else {
  renderRegions("status", "hours", "estimate");
}
setInterval(() => renderRegions("status"), 60_000);
