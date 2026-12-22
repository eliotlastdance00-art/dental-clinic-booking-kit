// Server-Sent Events parser for a fetch() stream (EventSource cannot send the X-Chat-Token header).
// Pure: push text chunks in any sizes, get complete events out. Follows the WHATWG event-stream format.
export function sseParser(onEvent) {
  let buffer = "";
  let ev = { id: null, event: "message", data: [] };
  const line = (l) => {
    if (l === "") {
      if (ev.data.length) onEvent({ id: ev.id, event: ev.event, data: ev.data.join("\n") });
      ev = { id: ev.id, event: "message", data: [] };   // the id stays, as in EventSource
      return;
    }
    if (l.startsWith(":")) return;                       // comment / keep-alive
    const i = l.indexOf(":");
    const field = i < 0 ? l : l.slice(0, i);
    const value = i < 0 ? "" : l.slice(i + 1).replace(/^ /, "");
    if (field === "data") ev.data.push(value);
    else if (field === "event") ev.event = value;
    else if (field === "id" && !value.includes("\0")) ev.id = value;
  };
  return {
    push(chunk) {
      buffer += chunk;
      // a chunk may end between "\r" and "\n": keep a trailing "\r" until the next chunk shows what follows it
      const hold = buffer.endsWith("\r") ? "\r" : "";
      const lines = (hold ? buffer.slice(0, -1) : buffer).split(/\r\n|\r|\n/);
      buffer = lines.pop() + hold;                       // the last piece may be incomplete
      lines.forEach(line);
    },
  };
}
