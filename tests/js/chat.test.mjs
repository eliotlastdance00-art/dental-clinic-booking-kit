// Website chat in the browser: safe text, the SSE parser, the API client (reconnect without losing or repeating
// messages), the components and the view model (Telegram link where there is no chat server).
import assert from "node:assert/strict";
import { test } from "node:test";
import { richText, plainText } from "../../site/js/chat/richtext.js";
import { sseParser } from "../../site/js/chat/sse.js";
import { ChatClient } from "../../site/js/chat/client.js";
import { chatBubble, chatComposer, quickReplies } from "../../site/js/ui/molecules.js";
import { chatLauncher, chatPanel } from "../../site/js/ui/organisms.js";
import { safeHref } from "../../site/js/ui/atoms.js";
import { page } from "../../site/js/ui/page.js";
import { buildView, chatOn, initialState } from "../../site/js/view-model.js";
import { loadClinic, loadLocale } from "./helpers.mjs";

// ---------- safe text ----------
test("only <b> and <i> become markup; everything else is shown as text", () => {
  assert.equal(richText("Hello <b>Dr. Ann</b>, <i>Orthodontist</i>"), "Hello <b>Dr. Ann</b>, <i>Orthodontist</i>");
  assert.equal(richText('<script>alert(1)</script><img src=x onerror=alert(1)>'),
    "&lt;script&gt;alert(1)&lt;/script&gt;&lt;img src=x onerror=alert(1)&gt;");
  assert.equal(richText('<b onclick="x">no</b>'), "&lt;b onclick=&quot;x&quot;&gt;no");   // a <b> with attributes is not a <b>
  assert.equal(richText("a\nb"), "a<br>b");
});

test("entities from the server are decoded once and escaped again, never turned into tags", () => {
  assert.equal(richText("&lt;img src=x&gt; &amp;lt; Tom &amp; Jerry"), "&lt;img src=x&gt; &amp;lt; Tom &amp; Jerry");
  assert.equal(plainText("<b>A</b> &amp; B"), "A & B");
});

test("unbalanced tags are closed, stray closing tags dropped", () => {
  assert.equal(richText("<b>bold <i>both"), "<b>bold <i>both</i></b>");
  assert.equal(richText("</b>x</i>"), "x");
  assert.equal(richText("<b>a<i>b</b>c</i>"), "<b>a<i>b</i></b>c");
});

// ---------- SSE ----------
test("SSE parser handles any chunking, comments, ids and multi-line data", () => {
  const stream = "retry: 3000\n\n: ping\n\nid: 7\nevent: message\ndata: {\"html\":\"a\"}\n\nid: 8\r\ndata: line1\r\ndata: line2\r\n\r\n";
  for (const size of [1, 2, 3, 5, 64]) {
    const got = [];
    const p = sseParser((e) => got.push(e));
    for (let i = 0; i < stream.length; i += size) p.push(stream.slice(i, i + size));
    assert.deepEqual(got, [{ id: "7", event: "message", data: '{"html":"a"}' }, { id: "8", event: "message", data: "line1\nline2" }], `chunk ${size}`);
  }
});

// ---------- client ----------
function fakeStorage() {
  const m = new Map();
  return { get: (k) => (m.has(k) ? m.get(k) : null), set: (k, v) => m.set(k, v), m };
}
const json = (status, body) => ({ status, ok: status < 300, json: async () => body, body: null });
function sseResponse(text, { error } = {}) {
  const bytes = new TextEncoder().encode(text);
  let sent = false;
  return { status: 200, ok: true, body: { getReader: () => ({
    read: async () => {
      if (!sent) { sent = true; return { done: false, value: bytes }; }
      if (error) throw new Error("connection lost");
      return { done: true };
    } }) } };
}
const event = (id, html) => `id: ${id}\nevent: message\ndata: ${JSON.stringify({ html, buttons: [], ask_phone: false })}\n\n`;

/** A client with scripted responses and manual timers. */
function rig(script) {
  const calls = [];
  const timers = [];
  const shown = [];
  const states = [];
  const storage = fakeStorage();
  const client = new ChatClient({
    storage, lang: () => "tk",
    fetch: async (url, opts = {}) => { calls.push({ url, opts }); const next = script(url, opts, calls.length); return typeof next === "function" ? next() : next; },
    onMessage: (m) => shown.push(m), onState: (s) => states.push(s),
    setTimeout: (fn, ms) => { timers.push({ fn, ms }); return timers.length; }, clearTimeout: () => {},
  });
  const tick = async () => { const t = timers.shift(); if (t) await t.fn(); await new Promise((r) => setImmediate(r)); return t; };
  return { client, calls, timers, shown, states, storage, tick };
}
const settle = () => new Promise((r) => setImmediate(r));

test("the first message gets a token, sends the page language, then the stream starts", async () => {
  const r = rig((url) => url.endsWith("/send") ? json(200, { token: "T".repeat(32), replies: [{ html: "Salam", buttons: [], ask_phone: false }], close_keyboard: false })
    : sseResponse(event(1, "reminder")));
  const res = await r.client.send({ action: "lang:tk" });
  assert.deepEqual(res.replies.map((x) => x.html), ["Salam"]);
  assert.equal(r.calls[0].opts.headers["X-Chat-Token"], undefined);
  assert.deepEqual(JSON.parse(r.calls[0].opts.body), { action: "lang:tk", lang: "tk" });
  assert.equal(r.storage.get("chat.token"), "T".repeat(32));
  await settle();
  assert.equal(r.calls[1].opts.headers["X-Chat-Token"], "T".repeat(32));
  assert.equal(r.calls[1].opts.headers["Last-Event-ID"], "0");
  assert.deepEqual(r.shown.map((m) => [m.id, m.html]), [[1, "reminder"]]);
  r.client.stop();
});

test("reconnecting neither loses nor repeats messages", async () => {
  let n = 0;
  const r = rig((url, opts) => {
    if (url.endsWith("/send")) return json(200, { token: "T".repeat(32), replies: [] });
    n += 1;
    // the server answers from Last-Event-ID; the first connection drops in the middle, a later one repeats id 2
    if (n === 1) return sseResponse(event(1, "a") + event(2, "b"), { error: true });
    if (n === 2) return sseResponse(event(2, "b") + event(3, "c"));
    return sseResponse("");
  });
  await r.client.send({ text: "hi" });
  await settle();
  assert.equal(r.states.at(-1), "reconnecting");
  await r.tick();                                                    // retry after a short wait
  await settle();
  assert.deepEqual(r.shown.map((m) => m.id), [1, 2, 3]);
  assert.equal(r.calls[2].opts.headers["Last-Event-ID"], "2");     // asked only for what came after the last shown id
  assert.equal(r.storage.get("chat.last"), 3);
  r.client.stop();
});

test("when the stream keeps failing the client polls the inbox, still without repeats", async () => {
  const inbox = [];
  const r = rig((url) => {
    if (url.endsWith("/send")) return json(200, { token: "T".repeat(32), replies: [] });
    if (url.includes("/stream")) return () => Promise.reject(new TypeError("blocked by proxy"));
    inbox.push(url);
    return json(200, { messages: [{ id: 4, html: "x", buttons: [] }, { id: 5, html: "y", buttons: [] }] });
  });
  await r.client.send({ text: "hi" });
  await settle();
  for (let i = 0; i < 3; i++) await r.tick();                         // three failed streams, then polling
  assert.equal(r.states.at(-1), "polling");
  assert.ok(inbox[0].endsWith("/inbox?after=0"));
  await r.tick();
  assert.ok(inbox[1].endsWith("/inbox?after=5"));
  assert.deepEqual(r.shown.map((m) => m.id), [4, 5]);
  r.client.stop();
});

test("a forgotten token is replaced once; errors are reported, not thrown", async () => {
  let sends = 0;
  const r = rig((url, opts) => {
    if (!url.endsWith("/send")) return sseResponse("");
    sends += 1;
    if (sends === 1) return json(401, { error: "unknown_token" });
    return json(200, { token: "N".repeat(32), replies: [] });
  });
  r.storage.set("chat.token", "O".repeat(32));
  r.storage.set("chat.last", 9);
  await r.client.send({ text: "hi" });
  assert.equal(sends, 2);
  assert.equal(r.calls[1].opts.headers["X-Chat-Token"], undefined);
  assert.equal(r.storage.get("chat.token"), "N".repeat(32));
  assert.equal(r.storage.get("chat.last"), 0);
  r.client.stop();

  for (const [status, expected] of [[404, "off"], [429, "slow"], [413, "too_long"], [500, "error"]]) {
    const e = rig(() => json(status, status === 413 ? { error: "too_long" } : {}));
    assert.equal((await e.client.send({ text: "x" })).error, expected);
  }
  const off = rig(() => () => Promise.reject(new TypeError("offline")));
  assert.equal((await off.client.send({ text: "x" })).error, "offline");
});

test("the stream stops for an unknown visitor or a switched-off chat", async () => {
  const r = rig((url) => url.endsWith("/send") ? json(200, { token: "T".repeat(32), replies: [] }) : json(404, { error: "off" }));
  await r.client.send({ text: "hi" });
  await settle();
  assert.equal(r.client.running, false);
  assert.equal(r.timers.length, 0);
});

// ---------- components ----------
test("bubbles: the patient's words are text, the bot's are the safe subset; screen readers hear who speaks", () => {
  const me = chatBubble({ from: "me", text: "<b>Ann</b>", who: "You" });
  assert.ok(me.includes("&lt;b&gt;Ann&lt;/b&gt;") && me.includes('class="sr-only">You: '));
  const bot = chatBubble({ from: "bot", html: "<b>Booked</b><script>x</script>", who: "Assistant" });
  assert.ok(bot.includes("<b>Booked</b>") && bot.includes("&lt;script&gt;"));
});

test("the doctor's own answer is marked as the doctor's, with the same safe text as the bot's", () => {
  const doc = chatBubble({ from: "doctor", html: "Dr. Leyla: <b>Yes</b><img src=x onerror=alert(1)>", who: "Doctor" });
  assert.match(doc, /class="bubble bubble--bot bubble--doctor"/);
  assert.match(doc, /<span class="sr-only">Doctor: <\/span>Dr\. Leyla: <b>Yes<\/b>&lt;img/);
  assert.doesNotMatch(chatBubble({ from: "bot", html: "x", who: "Assistant" }), /bubble--doctor/);
  for (const lang of ["en", "ru", "tk"]) assert.ok(loadLocale(lang).site.chat_doctor, lang);
});

test("answer buttons: actions stay in the chat, only web and phone links are allowed", () => {
  const html = quickReplies({ label: "Choose", rows: [[{ label: "Tomorrow 10:30", action: "early:2030-01-08T10:30" }],
    [{ label: "Map", url: "https://maps.example/x" }, { label: "Bad", url: "javascript:alert(1)" }, { label: "Call", url: "tel:+99312345678" }]] });
  assert.ok(html.includes('role="group"') && html.includes('aria-label="Choose"'));
  assert.ok(html.includes('data-chat="reply"') && html.includes('data-value="early:2030-01-08T10:30"'));
  assert.ok(html.includes('href="https://maps.example/x"') && html.includes('rel="noopener"') && html.includes('href="tel:+99312345678"'));
  assert.ok(!html.includes("javascript:") && !html.includes(">Bad<"));
  assert.equal(quickReplies({ label: "x", rows: [] }), "");
  assert.equal(safeHref("data:text/html,x"), null);
});

test("composer: a labelled text field; a phone field when the bot asks for the number", () => {
  const text = chatComposer({ label: "Type", phoneLabel: "Phone", sendLabel: "Send", phone: false });
  assert.ok(text.includes('<label class="sr-only" for="chat-input">Type</label>') && text.includes('type="text"') && text.includes('maxlength="500"'));
  const phone = chatComposer({ label: "Type", phoneLabel: "Phone", sendLabel: "Send", phone: true });
  assert.ok(phone.includes('type="tel"') && phone.includes('autocomplete="tel"') && phone.includes('inputmode="tel"'));
  assert.ok(chatComposer({ label: "a", phoneLabel: "b", sendLabel: "Send", busy: true }).includes(" disabled"));
});

test("panel: a labelled dialog with a live log; the launcher is a real link without JavaScript", () => {
  const panel = chatPanel({ title: "Booking chat", closeLabel: "Close", logLabel: "Conversation",
    composer: { label: "Type", phoneLabel: "Phone", sendLabel: "Send" } });
  assert.ok(panel.includes('role="dialog"') && panel.includes('aria-labelledby="chat-title"') && panel.includes(" hidden"));
  assert.ok(panel.includes('role="log"') && panel.includes('aria-live="polite"') && panel.includes('aria-label="Close"'));
  const launcher = chatLauncher({ label: "Book on this site", href: "https://t.me/Bot?start=book" });
  assert.ok(launcher.includes('<a class="chat-launcher" href="https://t.me/Bot?start=book" data-action="chat-open"'));
  assert.equal(chatLauncher(null), "");
});

// ---------- view model ----------
const names = { en: "English", ru: "Русский", tk: "Türkmençe" };
const view = (clinic, lang = "en") => buildView({ clinic, locale: loadLocale(lang), languageNames: names, state: { ...initialState(clinic), lang }, now: null });

test("without the bot's server (GitHub Pages) there is no chat: booking stays Telegram or the phone", () => {
  const clinic = loadClinic();
  clinic.telegram_bot_username = "KarayevaBot";
  assert.ok(clinic.features.web_chat !== false && !chatOn(clinic));
  const html = page(view(clinic));
  assert.ok(!html.includes("chat-open") && !html.includes("chat-launcher"));
  assert.ok(html.includes("https://t.me/KarayevaBot?start=book_consult"));
});

test("on the bot's server every book button opens the chat; the link underneath is the fallback", () => {
  const clinic = { ...loadClinic(), chat_endpoint: "chat/api", telegram_bot_username: "KarayevaBot" };
  const vm = view(clinic);
  const html = page(vm);
  assert.ok(chatOn(clinic) && vm.chat.endpoint === "chat/api");
  assert.match(html, /<a class="btn btn--primary" href="https:\/\/t\.me\/KarayevaBot\?start=book" data-action="chat-open">/);
  assert.ok(html.includes('href="https://t.me/KarayevaBot?start=book_consult" data-action="chat-open" data-value="consult"'));
  assert.ok(html.includes('class="chat-launcher"'));
  assert.ok(vm.actionBar.call && vm.actionBar.book.extra["data-action"] === "chat-open");   // phones: call + book stay
  assert.deepEqual(vm.chat.fallback, { label: "Book a visit", href: "https://t.me/KarayevaBot?start=book", iconName: "telegram", external: true });
  const noBot = view({ ...clinic, telegram_bot_username: "" });
  assert.match(noBot.chat.fallback.href, /^tel:/);
});

test("the doctor's switch in the admin panel turns the chat off; book buttons go back to links", () => {
  const clinic = { ...loadClinic(), chat_endpoint: "chat/api", web_chat: { enabled: false } };
  assert.ok(!chatOn(clinic) && !page(view(clinic)).includes("chat-open"));
  assert.ok(chatOn({ ...clinic, web_chat: { enabled: true, greeting: { en: "Hi" } } }));
});

test("the plan can switch the chat off even on the bot's server", () => {
  const clinic = loadClinic();
  clinic.chat_endpoint = "chat/api";
  clinic.features = { ...clinic.features, web_chat: false };
  assert.ok(!page(view(clinic)).includes("chat-open"));
});

test("chat texts exist in every language", () => {
  const clinic = { ...loadClinic(), chat_endpoint: "chat/api" };
  for (const lang of clinic.languages) {
    const texts = view(clinic, lang).chat.texts;
    for (const [key, value] of Object.entries(texts)) assert.ok(value && !value.startsWith("chat_"), `${lang}.${key}`);
  }
  assert.equal(view(clinic, "tk").chat.texts.title, "Ýazylyş çaty");
});
