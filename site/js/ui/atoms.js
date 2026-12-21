// Atoms: single visual elements. Visual values come from CSS tokens only.
import { attrs, esc } from "./html.js";

const ICONS = {
  phone: '<path d="M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2z"/>',
  telegram: '<path d="M21 4 3 11l6 2 2 6 3-4 5 4 2-15zM9 13l9-6-7 8"/>',
  globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.5 2.7 3.8 5.7 3.8 9s-1.3 6.3-3.8 9c-2.5-2.7-3.8-5.7-3.8-9S9.5 5.7 12 3z"/>',
  chevron: '<path d="M6 9l6 6 6-6"/>',
  play: '<path d="M8 5v14l11-7z"/>',
  pin: '<path d="M12 21s-7-6.2-7-11.5A7 7 0 0 1 19 9.5C19 14.8 12 21 12 21z"/><circle cx="12" cy="9.5" r="2.5"/>',
  alert: '<path d="M12 3 2 20h20L12 3z"/><path d="M12 10v4M12 17.5v.5"/>',
  chat: '<path d="M4 5h16v11H9l-5 4V5z"/>',
  close: '<path d="M6 6l12 12M18 6 6 18"/>',
  send: '<path d="M4 12 20 4l-6 16-3-7-7-1z"/>',
};

export const icon = (name) =>
  `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">${ICONS[name] || ""}</svg>`;

/** A link when `href` is given, otherwise a button that reports `action`. */
export function button({ label, href, action, value, variant = "primary", size, iconName, external, extra = {} }) {
  const cls = ["btn", `btn--${variant}`, size && `btn--${size}`].filter(Boolean).join(" ");
  const inner = (iconName ? icon(iconName) : "") + `<span>${esc(label)}</span>`;
  if (href) {
    return `<a${attrs({ class: cls, href, target: external ? "_blank" : null, rel: external ? "noopener" : null, ...extra })}>${inner}</a>`;
  }
  return `<button${attrs({ type: "button", class: cls, "data-action": action, "data-value": value, ...extra })}>${inner}</button>`;
}

export const chip = ({ label, action, value, pressed }) =>
  `<button${attrs({ type: "button", class: "chip", "data-action": action, "data-value": value, "aria-pressed": String(!!pressed) })}>${esc(label)}</button>`;

export const statusDot = (state) => `<span class="dot dot--${esc(state)}" aria-hidden="true"></span>`;

export const price = ({ main, base }) =>
  `<span class="price"><span class="price__main">${esc(main)}</span>${base ? `<span class="price__base">${esc(base)}</span>` : ""}</span>`;

export const avatar = ({ initials, photo, alt }) =>
  photo
    ? `<img class="avatar" src="${esc(photo)}" alt="${esc(alt)}" width="160" height="160" loading="lazy" decoding="async">`
    : `<span class="avatar avatar--initials" aria-hidden="true">${esc(initials)}</span>`;

/** One tooth of the arch, already positioned by the arch geometry. */
export const tooth = ({ number, x, y, w, h, angle, selected }) =>
  `<rect${attrs({ class: "tooth" + (selected ? " is-selected" : ""), "data-action": "tooth", "data-value": number,
    x: (x - w / 2).toFixed(1), y: (y - h / 2).toFixed(1), width: w, height: h, rx: (w * 0.42).toFixed(1),
    transform: `rotate(${angle.toFixed(1)} ${x.toFixed(1)} ${y.toFixed(1)})` })}><title>${esc(number)}</title></rect>`;

/** Only these link targets may come from the chat: web pages and phone numbers. */
export const safeHref = (href) => (/^(https?:\/\/|tel:\+?[\d\s()-]+$)/i.test(String(href || "")) ? String(href) : null);

/** Small square button with an icon only; the label is for screen readers and the tooltip. */
export const iconButton = ({ name, label, action, extra = {} }) =>
  `<button${attrs({ type: "button", class: "icon-btn", "data-action": action, "aria-label": label, title: label, ...extra })}>${icon(name)}</button>`;
