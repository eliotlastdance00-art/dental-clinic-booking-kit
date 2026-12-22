// The website chat in the browser: mounts the panel, sends what the patient types or taps, shows the answers.
// Loaded only when a patient opens the chat, so the page itself stays as light as before.
import { chatBubble, chatComposer, quickReplies } from "../ui/molecules.js";
import { chatPanel } from "../ui/organisms.js";
import { button } from "../ui/atoms.js";
import { ChatClient } from "./client.js";

const LOG_KEY = "chat.log";
const MAX_LOG = 80;
const MAX_TEXT = 500;

const local = {
  get(k) { try { return JSON.parse(localStorage.getItem(k)); } catch { return null; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* private mode */ } },
};
const session = {   // the conversation itself stays in this tab only
  get(k) { try { return JSON.parse(sessionStorage.getItem(k)); } catch { return null; } },
  set(k, v) { try { sessionStorage.setItem(k, JSON.stringify(v)); } catch { /* private mode */ } },
};

export function createChat({ view, lang, campaign = () => null }) {
  let v = view;                         // vm.chat: texts, endpoint, fallback
  let opener = null;
  let busy = false;
  let lastBody = null;
  const saved = session.get(LOG_KEY) || { items: [], replies: [], phone: false };

  document.body.insertAdjacentHTML("beforeend",
    chatPanel({ title: v.texts.title, closeLabel: v.texts.close, logLabel: v.texts.log, composer: composerView() }));
  const panel = document.getElementById("chat");
  const q = (name) => panel.querySelector(`[data-chat="${name}"]`);
  const log = q("log");

  const client = new ChatClient({
    base: v.endpoint, fetch: (...a) => fetch(...a), storage: local, lang, campaign,
    onMessage: (m) => { receive([m]); },
    onState: (s) => status(s === "reconnecting" ? v.texts.reconnecting : ""),
  });

  function composerView() {
    return { label: v.texts.input, phoneLabel: v.texts.phone, sendLabel: v.texts.send, phone: saved.phone, busy };
  }
  function renderComposer(keepFocus) {
    const had = keepFocus && document.activeElement && document.activeElement.id === "chat-input";
    const value = had ? document.activeElement.value : "";
    q("composer").innerHTML = chatComposer(composerView());
    if (had) { const input = q("composer").querySelector("input"); input.value = value; input.focus(); }
  }
  const status = (text) => { q("status").textContent = text; };
  const persist = () => {
    saved.items = saved.items.slice(-MAX_LOG);
    session.set(LOG_KEY, saved);
  };
  const scroll = () => { log.scrollTop = log.scrollHeight; };

  function bubbleHtml(item) {
    const who = { me: v.texts.you, bot: v.texts.bot, doctor: v.texts.doctor }[item.from] || "";
    return chatBubble({ ...item, who });
  }
  function renderReplies() {
    const old = log.querySelector(".replies");
    if (old) old.remove();
    log.insertAdjacentHTML("beforeend", quickReplies({ rows: saved.replies, label: v.texts.replies }));
  }
  function add(item, { save = true } = {}) {
    const old = log.querySelector(".replies");
    if (old) old.remove();                                      // old buttons are answered or out of date
    log.insertAdjacentHTML("beforeend", bubbleHtml(item));
    if (save && item.from !== "note") { saved.items.push(item); persist(); }
  }
  function note(text, extraHtml = "") {
    add({ from: "note", text });
    if (extraHtml) log.lastElementChild.insertAdjacentHTML("beforeend", extraHtml);
    scroll();
  }

  /** Engine replies (from a send, or later from the stream). */
  function receive(replies, { focus = false } = {}) {
    if (!replies.length) return;
    for (const r of replies) add({ from: r.from === "doctor" ? "doctor" : "bot", html: r.html });   // "doctor": answered from Telegram
    const last = replies[replies.length - 1];
    saved.replies = last.buttons || [];
    saved.phone = !!last.ask_phone;
    persist();
    renderReplies();
    renderComposer(true);
    scroll();
    if (focus) {
      const first = log.querySelector(".replies .reply");
      (first || q("composer").querySelector("input")).focus({ preventScroll: true });
    }
  }

  async function send(body, echo, { focus = false } = {}) {
    if (busy) return;
    busy = true;
    lastBody = { body, focus };
    if (echo) add({ from: "me", text: echo });
    scroll();
    log.setAttribute("aria-busy", "true");
    renderComposer(true);
    const res = await client.send(body);
    busy = false;
    log.removeAttribute("aria-busy");
    renderComposer(true);
    if (res.error) {
      const t = v.texts;
      if (res.error === "offline") note(t.offline, button({ label: t.retry, action: null, variant: "secondary", size: "small", extra: { "data-chat": "retry" } }));
      else if (res.error === "slow") note(t.slow);
      else if (res.error === "too_long") note(t.tooLong);
      else if (res.error === "off") note(t.off, button({ ...v.fallback, size: "small" }));
      else note(t.error, button({ label: t.retry, action: null, variant: "secondary", size: "small", extra: { "data-chat": "retry" } }));
      return;
    }
    if (res.closeKeyboard) saved.phone = false;
    receive(res.replies, { focus });
  }

  function restore() {
    for (const item of saved.items) log.insertAdjacentHTML("beforeend", bubbleHtml(item));
    renderReplies();
    scroll();
  }

  function open(serviceId, from) {
    opener = from || document.activeElement;
    panel.hidden = false;
    document.body.classList.add("has-chat");
    client.start();
    const started = saved.items.length > 0;
    if (serviceId) send({ text: `/start book_${serviceId}` }, null, { focus: true });
    else if (!started) send({ action: `lang:${lang()}` }, null, { focus: true });
    else {
      const first = log.querySelector(".replies .reply");
      (first || q("composer").querySelector("input")).focus({ preventScroll: true });
    }
  }

  function close() {
    panel.hidden = true;
    document.body.classList.remove("has-chat");
    client.stop();                       // later messages wait in the outbox until the chat is opened again
    if (opener && document.contains(opener)) opener.focus({ preventScroll: true });
  }

  panel.addEventListener("click", (ev) => {
    const el = ev.target.closest("[data-chat]");
    if (!el) return;
    const what = el.dataset.chat;
    if (what === "close") close();
    else if (what === "reply" && !busy) send({ action: el.dataset.value }, el.textContent, { focus: true });
    else if (what === "retry" && lastBody && !busy) { el.closest(".bubble").remove(); send(lastBody.body, null, { focus: lastBody.focus }); }
  });
  panel.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const input = ev.target.querySelector("input");
    const text = input.value.trim();
    if (!text || busy) return;
    if (text.length > MAX_TEXT) { note(v.texts.tooLong); return; }
    input.value = "";
    // after typing, focus follows the answer too: its first button (e.g. Confirm), or back to the field if it asks for text
    send({ text }, text, { focus: true });
  });
  panel.addEventListener("keydown", (ev) => { if (ev.key === "Escape") { ev.stopPropagation(); close(); } });

  restore();

  return {
    open,
    close,
    get isOpen() { return !panel.hidden; },
    /** The page language changed: new labels for the panel (the conversation keeps its language). */
    relabel(next) {
      if (!next) return;
      v = next;
      q("log").setAttribute("aria-label", v.texts.log);
      panel.querySelector("#chat-title").textContent = v.texts.title;
      const x = q("close");
      x.setAttribute("aria-label", v.texts.close);
      x.title = v.texts.close;
      renderComposer(true);
      const r = log.querySelector(".replies");
      if (r) r.setAttribute("aria-label", v.texts.replies);
    },
  };
}

