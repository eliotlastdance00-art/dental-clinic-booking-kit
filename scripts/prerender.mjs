#!/usr/bin/env node
// Build step: render the page for the default language into _site/index.html, with CSS and data inlined.
// The visitor gets readable content before any script runs, and no extra request is needed to start.
//   node scripts/prerender.mjs [_site]
import { readFileSync, readdirSync, rmSync, statSync, writeFileSync } from "node:fs";
import { join, relative } from "node:path";
import { pathToFileURL } from "node:url";

const out = process.argv[2] || "_site";
const site = (p) => join(out, p);
const { page } = await import(pathToFileURL(site("js/ui/page.js")));
const { buildView, initialState } = await import(pathToFileURL(site("js/view-model.js")));
const { pick } = await import(pathToFileURL(site("js/i18n.js")));

const clinic = JSON.parse(readFileSync(site("data/clinic.json"), "utf8"));
const lang = clinic.default_language;
const locales = Object.fromEntries(clinic.languages.map((l) => [l, JSON.parse(readFileSync(site(`data/locales/${l}.json`), "utf8"))]));
const languageNames = Object.fromEntries(clinic.languages.map((l) => [l, locales[l].language_name]));

const app = page(buildView({ clinic, locale: locales[lang], languageNames, state: initialState(clinic), now: null }));

const CSS_ORDER = ["tokens", "base", "atoms", "molecules", "organisms", "motion"];
const css = CSS_ORDER.map((n) => readFileSync(site(`css/${n}.css`), "utf8")).join("\n")
  .replace(/\/\*[\s\S]*?\*\//g, "").replace(/\n\s*\n/g, "\n").replace(/url\("fonts\//g, 'url("fonts/');

const modules = [];
(function walk(dir) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) walk(p);
    // the chat's client and controller load only when a patient opens the chat: no preload on slow networks
    else if (name.endsWith(".js") && name !== "app.js" && !["client.js", "controller.js", "sse.js"].includes(name)) modules.push(relative(out, p));
  }
})(site("js"));

const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const data = JSON.stringify({ clinic, lang, locale: locales[lang], languageNames }).replace(/</g, "\\u003c");
const doctor = pick(clinic.doctor.name, lang), title = pick(clinic.doctor.title, lang);
const fill = {
  LANG: lang,
  THEME: clinic.theme || "clinical",
  TITLE: esc(`${doctor}, ${title}`),
  DESCRIPTION: esc(pick(clinic.subtitle || clinic.tagline, lang)),
  MODULEPRELOAD: modules.sort().map((m) => `  <link rel="modulepreload" href="${m}">`).join("\n"),
  CSS: css,
  APP: app,
  DATA: data,
};
const html = readFileSync(site("index.html"), "utf8").replace(/\{\{(\w+)\}\}/g, (m, k) => (k in fill ? fill[k] : m));
writeFileSync(site("index.html"), html);
rmSync(site("css"), { recursive: true, force: true });   // inlined
console.log(`Pre-rendered ${lang}: ${(html.length / 1024).toFixed(1)} KB HTML (CSS + data inlined), ${modules.length + 1} JS modules.`);
