// Talks to the bot's chat API. No DOM: fetch, storage and timers are passed in, so tests can drive it.
//   send(body)  POST /chat/api/send, returns { replies, closeKeyboard } or { error }
//   start()     reads later messages (reminders ...) from the stream; falls back to polling the inbox
// Every later message has an outbox id. The client remembers the last id it showed, asks the server only for newer
// ones and ignores ids it has already seen, so reconnecting neither loses nor repeats a message.
import { sseParser } from "./sse.js";

const TOKEN = "chat.token";
const LAST = "chat.last";
const RETRY = [1000, 2000, 5000, 10000, 30000];
const POLL_EVERY = 15000;
const STREAM_FAILS_BEFORE_POLLING = 3;

export class ChatClient {
  constructor({ base = "chat/api", fetch, storage, onMessage = () => {}, onState = () => {}, lang = () => "en",
                campaign = () => null, setTimeout: st = globalThis.setTimeout, clearTimeout: ct = globalThis.clearTimeout }) {
    Object.assign(this, { base, fetch, storage, onMessage, onState, lang, campaign, st, ct });
    this.running = false;
    this.fails = 0;
    this.timer = null;
    this.abort = null;
  }

  get token() { return this.storage.get(TOKEN); }
  get lastId() { return Number(this.storage.get(LAST)) || 0; }

  headers(json) {
    const h = {};
    if (json) h["Content-Type"] = "application/json";
    if (this.token) h["X-Chat-Token"] = this.token;
    return h;
  }

  async send(body, retried = false) {
    let res;
    try {
      res = await this.fetch(`${this.base}/send`, { method: "POST", headers: this.headers(true),
        body: JSON.stringify({ ...body, lang: this.lang(), ...(this.campaign() ? { campaign: this.campaign() } : {}) }) });
    } catch {
      return { error: "offline" };
    }
    if (res.status === 401 && this.token && !retried) {     // the server forgot this visitor (new database): start over
      this.storage.set(TOKEN, null);
      this.storage.set(LAST, 0);
      return this.send(body, true);
    }
    if (!res.ok) {
      const code = await res.json().then((j) => j.error, () => null);
      return { error: res.status === 404 ? "off" : res.status === 429 ? "slow" : code || "error", status: res.status };
    }
    const data = await res.json();
    if (data.token && data.token !== this.token) {
      this.storage.set(TOKEN, data.token);
      this.storage.set(LAST, 0);
    }
    if (!this.running) this.start();
    return { replies: data.replies || [], closeKeyboard: !!data.close_keyboard };
  }

  /** Show a later message once. Returns true if it was new. */
  deliver(id, payload) {
    const n = Number(id);
    if (!Number.isSafeInteger(n) || n <= this.lastId) return false;
    this.storage.set(LAST, n);
    this.onMessage({ id: n, ...payload });
    return true;
  }

  start() {
    if (this.running || !this.token) return;
    this.running = true;
    this.loop();
  }

  stop() {
    this.running = false;
    if (this.timer) this.ct(this.timer);
    this.timer = null;
    if (this.abort) this.abort.abort();
    this.abort = null;
  }

  later(fn, ms) {
    if (!this.running) return;
    this.timer = this.st(() => { this.timer = null; if (this.running) fn(); }, ms);
  }

  async loop() {
    if (!this.running) return;
    if (this.fails >= STREAM_FAILS_BEFORE_POLLING) {
      await this.poll();
      // keep polling, and try the stream again every few polls
      this.fails = this.fails >= STREAM_FAILS_BEFORE_POLLING + 4 ? 0 : this.fails + 1;
      this.later(() => this.loop(), POLL_EVERY);
      return;
    }
    const ok = await this.stream();
    if (!this.running) return;
    if (ok) {
      this.fails = 0;
      this.later(() => this.loop(), 500);          // the server closes streams after a while: just reconnect
    } else {
      this.fails += 1;
      this.onState(this.fails >= STREAM_FAILS_BEFORE_POLLING ? "polling" : "reconnecting");
      this.later(() => this.loop(), RETRY[Math.min(this.fails - 1, RETRY.length - 1)]);
    }
  }

  /** One stream connection. Resolves true when it ended normally, false when it failed. */
  async stream() {
    const ctrl = typeof AbortController === "function" ? new AbortController() : null;
    this.abort = ctrl;
    try {
      const res = await this.fetch(`${this.base}/stream`, { headers: { ...this.headers(false), "Last-Event-ID": String(this.lastId) },
        signal: ctrl ? ctrl.signal : undefined });
      if (res.status === 401 || res.status === 404) {   // unknown visitor or chat switched off: retrying will not help
        this.stop();
        return false;
      }
      if (!res.ok || !res.body) return false;
      this.onState("live");
      const parser = sseParser((ev) => {
        if (ev.event !== "message") return;
        try { this.deliver(ev.id, JSON.parse(ev.data)); } catch { /* a broken event is skipped */ }
      });
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        parser.push(decoder.decode(value, { stream: true }));
      }
      return true;
    } catch {
      return false;
    } finally {
      if (this.abort === ctrl) this.abort = null;
    }
  }

  async poll() {
    try {
      const res = await this.fetch(`${this.base}/inbox?after=${this.lastId}`, { headers: this.headers(false) });
      if (!res.ok) return false;
      const { messages = [] } = await res.json();
      this.onState("polling");
      for (const { id, ...payload } of messages) this.deliver(id, payload);
      return true;
    } catch {
      return false;
    }
  }
}
