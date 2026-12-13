// Tiny helpers for rendering HTML strings. Every value coming from data goes through esc().
const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
export const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ESC[c]);

/** Attribute list from an object; false/null/undefined are skipped, true renders a bare attribute. */
export function attrs(obj) {
  return Object.entries(obj)
    .filter(([, v]) => v !== false && v !== null && v !== undefined)
    .map(([k, v]) => (v === true ? ` ${k}` : ` ${k}="${esc(v)}"`))
    .join("");
}

export const join = (parts) => parts.filter(Boolean).join("");
