// Molecules: small groups of atoms with one interaction pattern each.
import { avatar, button, chip, icon, price, safeHref, statusDot, tooth } from "./atoms.js";
import { richText } from "../chat/richtext.js";
import { archGeometry } from "./arch.js";
import { attrs, esc, join } from "./html.js";

const GEOMETRY = archGeometry();   // computed once; pure geometry of the drawing

/** Language menu built on <details>: works without JavaScript (links carry ?lang=). */
export const langMenu = ({ label, current, items }) => `
  <details class="lang-menu">
    <summary class="lang-menu__button" aria-label="${esc(label)}: ${esc(current)}">${icon("globe")}<span class="lang-menu__current">${esc(current)}</span>${icon("chevron")}</summary>
    <ul class="lang-menu__list">${items.map((it) =>
      `<li><a${attrs({ href: it.href, lang: it.code, hreflang: it.code, "data-action": "lang", "data-value": it.code, "aria-current": it.active ? "true" : null })}>${esc(it.name)}</a></li>`).join("")}</ul>
  </details>`;

export const statusPill = ({ state, text }) =>
  `<p class="status status--${esc(state)}" role="status">${statusDot(state)}<span>${esc(text)}</span></p>`;

export const ctaGroup = ({ primary, secondary }) =>
  `<div class="cta">${button(primary)}${secondary ? button({ ...secondary, variant: "secondary" }) : ""}</div>`;

/** The tooth chart. `intro` plays the one-time assembly animation (only on the first render of a visit). */
export const toothArch = ({ selected, label, intro, geometry = GEOMETRY }) => `
  <svg class="arch${intro ? " arch--intro" : ""}" viewBox="${geometry.viewBox}" role="img" aria-label="${esc(label)}">
    <path class="arch__gum" d="${geometry.gumUpper}"/><path class="arch__gum" d="${geometry.gumLower}"/>
    ${[...geometry.upper, ...geometry.lower].map((t) =>
      `<g class="tooth-g" style="--i:${t.order}">${tooth({ ...t, selected: t.number === selected })}</g>`).join("")}
  </svg>`;

export const chipGroup = ({ items, label }) =>
  `<div class="chips" role="group" aria-label="${esc(label)}">${items.map(chip).join("")}</div>`;

export const alertBox = ({ text, action }) =>
  `<div class="alert" role="alert">${icon("alert")}<div><p>${esc(text)}</p>${action ? button({ ...action, variant: "danger", size: "small" }) : ""}</div></div>`;

export const currencySwitch = ({ label, items }) => `
  <div class="currency"><span class="currency__label" id="currency-label">${esc(label)}</span>
    <div class="segmented" role="group" aria-labelledby="currency-label">${items.map((it) =>
      `<button${attrs({ type: "button", "data-action": "currency", "data-value": it.code, "aria-pressed": String(it.active) })}>${esc(it.code)}</button>`).join("")}</div>
  </div>`;

/** One service as an expandable row: summary shows name, duration and price; details add the description and actions. */
export const serviceRow = ({ id, name, duration, priceView, description, book, estimate, open }) => `
  <details class="service"${attrs({ "data-id": id, open: !!open })}>
    <summary class="service__summary">
      <span class="service__name">${esc(name)}</span>
      <span class="service__duration">${esc(duration)}</span>
      ${price(priceView)}
      ${icon("chevron")}
    </summary>
    <div class="service__body">
      <p>${esc(description)}</p>
      <div class="service__actions">${button({ ...book, size: "small" })}${estimate ? `
        <label class="check"><input${attrs({ type: "checkbox", "data-action": "estimate", "data-value": id, checked: estimate.checked })}><span>${esc(estimate.label)}</span></label>` : ""}</div>
    </div>
  </details>`;

export const timeline = ({ items }) =>
  `<ol class="timeline">${items.map((it) => `<li><span class="timeline__year">${esc(it.year)}</span><span>${esc(it.text)}</span></li>`).join("")}</ol>`;

/** The doctor's photo, or a video that loads only after a tap (saves data on slow networks). */
export const portrait = ({ photo, initials, alt, video, playLabel }) => join([
  `<div class="portrait">`,
  avatar({ photo, initials, alt }),
  video ? `<button${attrs({ type: "button", class: "portrait__play", "data-action": "video", "data-value": video })}>${icon("play")}<span>${esc(playLabel)}</span></button>` : "",
  `</div>`,
]);

export const hoursTable = ({ caption, rows }) => `
  <table class="hours"><caption class="sr-only">${esc(caption)}</caption><tbody>${rows.map((r) =>
    `<tr${attrs({ class: r.today ? "is-today" : null, "aria-current": r.today ? "date" : null })}><th scope="row">${esc(r.day)}${r.today ? ` <span class="tag">${esc(r.todayTag)}</span>` : ""}</th><td${attrs({ class: r.closed ? "is-closed" : null })}>${esc(r.text)}</td></tr>`).join("")}</tbody></table>`;

export const closureList = ({ title, items }) => items.length ? `
  <div class="closures"><h3>${esc(title)}</h3><ul>${items.map((it) =>
    `<li><span class="closures__date">${esc(it.date)}</span><span>${esc(it.name)}</span></li>`).join("")}</ul></div>` : "";

export const faqItem = ({ q, a }) =>
  `<details class="faq__item"><summary>${esc(q)}${icon("chevron")}</summary><p>${esc(a)}</p></details>`;

export const estimateSummary = ({ title, count, total, clear }) => `
  <div class="estimate__text"><strong>${esc(title)}</strong><span class="estimate__count">${esc(count)}</span></div>
  <div class="estimate__actions">${price(total)}${button({ ...clear, variant: "secondary", size: "small" })}</div>`;

// ---------- website chat ----------
/** One message. Server messages (the bot, or the doctor answering from Telegram) use the engine's <b>/<i> subset
 * through richText; the patient's own words are plain text. The doctor's answer looks like a server message with a mark. */
export const chatBubble = ({ from, html, text, who }) => {
  const server = from === "bot" || from === "doctor";
  const kind = from === "me" ? "me" : from === "note" ? "note" : from === "doctor" ? "bot bubble--doctor" : "bot";
  return `
  <div class="bubble bubble--${kind}">${who ? `<span class="sr-only">${esc(who)}: </span>` : ""}${server ? richText(html) : esc(text)}</div>`;
};

/** Buttons under the newest bot message. Actions go back to the engine; links open web pages or the phone. */
export const quickReplies = ({ rows, label }) => rows.length ? `
  <div class="replies" role="group" aria-label="${esc(label)}">${rows.map((row) => `<div class="replies__row">${row.map((b) => {
    if (b.action) return `<button${attrs({ type: "button", class: "reply", "data-chat": "reply", "data-value": b.action })}>${esc(b.label)}</button>`;
    const href = safeHref(b.url);
    return href ? `<a${attrs({ class: "reply reply--link", href, target: href.startsWith("http") ? "_blank" : null, rel: href.startsWith("http") ? "noopener" : null })}>${esc(b.label)}</a>` : "";
  }).join("")}</div>`).join("")}</div>` : "";

/** Text field + send button. When the engine asks for a phone number the field becomes a phone field. */
export const chatComposer = ({ label, phoneLabel, sendLabel, phone, busy }) => `
  <form class="composer" data-chat="form" novalidate>
    <label class="sr-only" for="chat-input">${esc(phone ? phoneLabel : label)}</label>
    <input${attrs({ id: "chat-input", class: "composer__input", name: "text", type: phone ? "tel" : "text", inputmode: phone ? "tel" : null,
      autocomplete: phone ? "tel" : "off", maxlength: 500, enterkeyhint: "send", placeholder: phone ? phoneLabel : label, "aria-busy": busy ? "true" : null })}>
    <button${attrs({ type: "submit", class: "composer__send", "aria-label": sendLabel, title: sendLabel, disabled: !!busy })}>${icon("send")}</button>
  </form>`;
