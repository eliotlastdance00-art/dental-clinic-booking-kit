// Used by tests/test_webchat_widget.py: the browser's ChatClient against the real Python server.
//   node tests/js/live_client.mjs http://127.0.0.1:PORT/chat/api
// Books a visit like a patient tapping the widget, prints "booked", then prints every later message it receives
// as JSON lines until it has two (or 15 s pass).
import { ChatClient } from "../../site/js/chat/client.js";

const base = process.argv[2];
const m = new Map();
const storage = { get: (k) => (m.has(k) ? m.get(k) : null), set: (k, v) => m.set(k, v) };
const got = [];
const states = new Set();
const client = new ChatClient({
  base, fetch, storage, lang: () => "en",
  onMessage: (msg) => { got.push(msg); console.log(JSON.stringify({ message: msg })); if (got.length >= 2) done(0); },
  onState: (s) => states.add(s),
});
function done(code) {
  client.stop();
  console.log(JSON.stringify({ states: [...states], token: storage.get("chat.token") }));
  process.exit(code);
}
setTimeout(() => done(1), 15000);

const steps = [{ action: "lang:en" }, { action: "svc:consult" }, { action: "early:2030-01-07T10:00" }, { text: "Ann Smith" },
  { text: "+993 61 234567" }, { action: "confirm" }];
let last;
for (const body of steps) {
  last = await client.send(body);
  if (last.error) { console.log(JSON.stringify({ error: last.error, body })); done(2); }
}
console.log(JSON.stringify({ booked: last.replies.map((r) => r.html) }));
