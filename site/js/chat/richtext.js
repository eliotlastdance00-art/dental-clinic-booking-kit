// Turns the engine's text (a tiny HTML subset: <b>, <i>, entities, line breaks) into safe HTML.
// Pure function. Every other tag is shown as text, entities are decoded and escaped again, tags are balanced.
import { esc } from "../ui/html.js";

const ENTITIES = { amp: "&", lt: "<", gt: ">", quot: '"', "#39": "'", "#x27": "'", nbsp: "\u00a0" };
const decode = (s) => s.replace(/&(amp|lt|gt|quot|#39|#x27|nbsp);/g, (m, name) => ENTITIES[name]);

export function richText(html) {
  const out = [];
  const open = [];
  for (const part of String(html ?? "").split(/(<\/?[bi]>)/)) {
    const tag = /^<(\/?)([bi])>$/.exec(part);
    if (!tag) {
      out.push(esc(decode(part)).replace(/\r?\n/g, "<br>"));
    } else if (!tag[1]) {
      open.push(tag[2]);
      out.push(`<${tag[2]}>`);
    } else if (open.includes(tag[2])) {            // close everything opened after it, then it
      while (open.length) {
        const t = open.pop();
        out.push(`</${t}>`);
        if (t === tag[2]) break;
      }
    }                                              // a stray closing tag is dropped
  }
  while (open.length) out.push(`</${open.pop()}>`);
  return out.join("");
}

/** Plain text of a message, for places that cannot hold markup (aria labels, the patient's own echo). */
export const plainText = (html) => decode(String(html ?? "").replace(/<\/?[bi]>/g, ""));
