// Organisms: the page's sections. Each one is a region that can be re-rendered on its own.
import { button, icon, iconButton } from "./atoms.js";
import { esc, join } from "./html.js";
import { scene } from "./scenes.js";
import { alertBox, chatComposer, chipGroup, closureList, ctaGroup, currencySwitch, estimateSummary, faqItem, hoursTable, langMenu,
  portrait, serviceRow, statusPill, timeline, toothArch } from "./molecules.js";

export const demoBanner = ({ text }) => text ? `<p class="demo" data-region="demo">${esc(text)}</p>` : "";

export const siteHeader = ({ name, nav, lang }) => `
  <header class="header" data-region="header">
    <div class="wrap header__row">
      <a class="header__name" href="#top">${esc(name)}</a>
      <nav class="header__nav" aria-label="${esc(nav.label)}">${nav.items.map((n) => `<a href="${esc(n.href)}">${esc(n.label)}</a>`).join("")}</nav>
      ${lang ? langMenu(lang) : ""}
    </div>
  </header>`;

/** Symptom helper inside the hero: chips, then suggestions (urgent cases first show the phone). */
export const helper = ({ heading, chips, result }) => join([
  `<div class="helper" data-region="helper" aria-live="polite">`,
  `<p class="helper__heading">${esc(heading)}</p>`,
  chipGroup(chips),
  result ? join([
    `<div class="helper__result">`,
    result.urgent ? alertBox(result.urgent) : "",
    `<p class="helper__suggest">${esc(result.title)}</p><ul class="helper__list">`,
    result.services.map((s) => `<li>${button({ ...s.book, variant: "link", size: "small", label: s.label })}<span>${esc(s.price)}</span></li>`).join(""),
    `</ul><p class="fine">${esc(result.disclaimer)}</p></div>`,
  ]) : "",
  `</div>`,
]);

export const heroStatus = (status) => `<div class="hero__status" data-region="status">${status ? statusPill(status) : ""}</div>`;

export const hero = ({ doctorName, doctorTitle, status, tagline, subtitle, arch, helperView, cta }) => `
  <section class="hero" data-region="hero" aria-labelledby="hero-title">
    <div class="wrap hero__grid">
      <div class="hero__text">
        <p class="hero__doctor"><strong>${esc(doctorName)}</strong><span>${esc(doctorTitle)}</span></p>
        ${heroStatus(status)}
        <h1 id="hero-title">${esc(tagline)}</h1>
        ${subtitle ? `<p class="lead">${esc(subtitle)}</p>` : ""}
        ${ctaGroup(cta)}
      </div>
      <div class="hero__arch">
        <p class="hero__prompt">${esc(arch.prompt)}</p>
        ${toothArch(arch)}
        ${helperView ? helper(helperView) : ""}
      </div>
    </div>
  </section>`;

export const about = ({ title, portraitView, name, titleLine, since, bio, educationTitle, education }) => `
  <section class="about" id="about" data-region="about" aria-labelledby="about-title">
    <div class="wrap about__grid">
      ${portrait(portraitView)}
      <div class="about__text">
        <h2 id="about-title">${esc(title)}</h2>
        <p class="about__name">${esc(name)}</p>
        <p class="about__meta"><span>${esc(titleLine)}</span>${since ? `<span>${esc(since)}</span>` : ""}</p>
        ${bio ? `<p class="about__bio">${esc(bio)}</p>` : ""}
        ${education.length ? `<h3>${esc(educationTitle)}</h3>${timeline({ items: education })}` : ""}
      </div>
    </div>
  </section>`;

/** "How treatment works": the specialty scene next to the real sequence of steps. */
export const journey = (view) => view ? `
  <section class="journey" id="journey" data-region="journey" aria-labelledby="journey-title">
    <div class="wrap journey__grid">
      <div class="journey__scene">${scene(view.scene)}</div>
      <div>
        <h2 id="journey-title">${esc(view.title)}</h2>
        <ol class="steps">${view.steps.map((st) => `<li><h3>${esc(st.title)}</h3><p>${esc(st.text)}</p></li>`).join("")}</ol>
      </div>
    </div>
  </section>` : "";

export const services = ({ title, lead, currency, rows, ratesNote }) => `
  <section class="services" id="services" data-region="services" aria-labelledby="services-title">
    <div class="wrap">
      <div class="section-head services__head">
        <div><h2 id="services-title">${esc(title)}</h2>${lead ? `<p class="lead">${esc(lead)}</p>` : ""}</div>
        ${currency ? currencySwitch(currency) : ""}
      </div>
      <div class="services__list">${rows.map(serviceRow).join("")}</div>
      ${ratesNote ? `<p class="fine">${esc(ratesNote)}</p>` : ""}
    </div>
  </section>`;

export const hoursContact = ({ hoursTitle, table, breakNote, closures, contactTitle, address, phone, map, book }) => `
  <section class="visit" id="hours" data-region="hours" aria-labelledby="hours-title">
    <div class="wrap visit__grid">
      <div>
        <h2 id="hours-title">${esc(hoursTitle)}</h2>
        ${hoursTable(table)}
        ${breakNote ? `<p class="fine">${esc(breakNote)}</p>` : ""}
        ${closureList(closures)}
      </div>
      <div class="visit__contact">
        <h2>${esc(contactTitle)}</h2>
        <p class="visit__line">${icon("pin")}<span>${esc(address)}</span></p>
        <p class="visit__line">${icon("phone")}<a href="${esc(phone.href)}">${esc(phone.label)}</a></p>
        <div class="cta">${button(book)}${map ? button({ ...map, variant: "secondary", external: true }) : ""}</div>
      </div>
    </div>
  </section>`;

export const faq = ({ title, items }) => items.length ? `
  <section class="faq" id="faq" data-region="faq" aria-labelledby="faq-title">
    <div class="wrap wrap--narrow"><h2 id="faq-title">${esc(title)}</h2>${items.map(faqItem).join("")}</div>
  </section>` : "";

export const footer = ({ name, note, source }) => `
  <footer class="footer" data-region="footer"><div class="wrap footer__row">
    <span>© ${esc(name)}</span><span>${esc(note)}. <a href="${esc(source.href)}">${esc(source.label)}</a></span>
  </div></footer>`;

export const estimateBar = (view) => `
  <div class="estimate" data-region="estimate"${view ? "" : " hidden"} role="region" aria-label="${esc(view ? view.title : "")}">
    ${view ? `<div class="wrap estimate__row">${estimateSummary(view)}</div>` : ""}
  </div>`;

export const actionBar = ({ call, book }) => `
  <div class="actionbar" data-region="actionbar">${call ? button({ ...call, variant: "secondary" }) : ""}${button(book)}</div>`;

// ---------- website chat ----------
/** Opens the chat (desktop; on phones the action bar's book button does it). Without JavaScript it is a plain link
 * to Telegram or the phone, so the page still works where the chat cannot. */
export const chatLauncher = (view) => view ? `
  <a class="chat-launcher" href="${esc(view.href)}" data-action="chat-open" data-region="chat-launcher">${icon("chat")}<span>${esc(view.label)}</span></a>` : "";

/** The chat panel. Lives outside #app, so re-rendering the page never touches the conversation. */
export const chatPanel = ({ title, closeLabel, logLabel, composer }) => `
  <section class="chat" id="chat" role="dialog" aria-modal="false" aria-labelledby="chat-title" hidden>
    <header class="chat__head">
      <h2 class="chat__title" id="chat-title">${esc(title)}</h2>
      ${iconButton({ name: "close", label: closeLabel, action: null, extra: { "data-chat": "close" } })}
    </header>
    <p class="chat__status" role="status" data-chat="status"></p>
    <div class="chat__log" role="log" aria-live="polite" aria-relevant="additions" aria-label="${esc(logLabel)}" tabindex="0" data-chat="log"></div>
    <div data-chat="composer">${chatComposer(composer)}</div>
  </section>`;
