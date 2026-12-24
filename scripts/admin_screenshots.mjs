// Screenshots of the admin panel for pull requests: 1280 px (side menu) and 390 px (menu closed and open; whole page
// except the open menu), in every
// panel language, plus 1280 px at 200 % zoom. Runs in CI (.github/workflows/admin-screenshots.yml), where Playwright
// can install Chromium. Usage: node scripts/admin_screenshots.mjs <login-link-file> <out-dir> [page,page,...]
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { chromium } from "playwright";

const [linkFile = "admin-login.txt", out = "admin-screenshots", list = "/admin/contacts"] = process.argv.slice(2);
const paths = list.split(",");
const slug = (p) => p.replace(/^\/admin\/?/, "").replaceAll("/", "-") || "overview";
mkdirSync(out, { recursive: true });
const link = readFileSync(linkFile, "utf8").trim();
const base = new URL(link).origin;

const browser = await chromium.launch();
const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
const page = await context.newPage();
await page.goto(link);                                   // the one-time login link sets the session cookie

// in an editable list (services, education) the first row is opened, so its Move up / Move down / Remove show
async function openFirstItem() {
  const first = await page.$("details.item:not([open]) > summary");
  if (first) {
    await first.click();
    await page.waitForTimeout(300);                         // let the arrow finish turning
    await page.evaluate(() => window.scrollTo(0, 0));
  }
}

// Checks for the final mobile pass: sideways scrolling, things sticking out of the screen, and tap targets smaller than
// 24 x 24 CSS px (WCAG 2.2, 2.5.8; links inside running text are an exception there, so they are skipped).
const audit = [];
async function check(where) {
  const found = await page.evaluate(() => {
    const out = [];
    const vw = document.documentElement.clientWidth;
    if (document.documentElement.scrollWidth > vw + 1) out.push({ kind: "page scrolls sideways", px: document.documentElement.scrollWidth - vw });
    const label = (el) => (el.getAttribute("aria-label") || el.textContent || el.name || el.tagName).trim().replace(/\s+/g, " ").slice(0, 40);
    for (const el of document.querySelectorAll("main *, header *, .mbar *")) {
      const r = el.getBoundingClientRect();
      if (!r.width || !r.height || getComputedStyle(el).visibility === "hidden" || el.closest(".vh")) continue;
      if (r.right > vw + 1 && !el.closest(".ov__scroll")) out.push({ kind: "sticks out", what: label(el), px: Math.round(r.right - vw) });
    }
    for (const el of document.querySelectorAll("a[href], button, input:not([type=hidden]), select, textarea, summary")) {
      const r = el.getBoundingClientRect();
      if (!r.width || !r.height || el.closest(".vh")) continue;
      const inText = el.tagName === "A" && el.closest("p, li, .hint, td") && (el.closest("p, li, .hint, td").textContent.trim() !== el.textContent.trim());
      const box = el.type === "checkbox" || el.type === "radio" ? (el.closest("label") || el).getBoundingClientRect() : r;
      if (!inText && (box.width < 24 || box.height < 24)) out.push({ kind: "small target", what: label(el), w: Math.round(box.width), h: Math.round(box.height) });
    }
    return out;
  });
  for (const f of found) audit.push({ where, ...f });
}

const langs = await page.$$eval('.langsw button[name="lang"]', (bs) => bs.map((b) => b.value));
for (const lang of langs) {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto(base + paths[0]);
  await Promise.all([page.waitForNavigation(), page.click(`.langsw button[value="${lang}"]`)]);   // POST + CSRF, back here
  await page.waitForSelector(`html[lang="${lang}"]`);
  for (const path of paths) {
    const name = `${out}/${lang}-${slug(path)}`;
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.goto(base + path);
    await page.addStyleTag({ content: ".sticky,.mbar{position:static!important}" });   // a whole-page picture would show it mid-page
    await openFirstItem();
    await check(`${lang} ${path} 1280`);
    await page.screenshot({ path: `${name}-1280.png`, fullPage: true });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(base + path);
    await page.addStyleTag({ content: ".sticky,.mbar{position:static!important}" });
    await openFirstItem();
    await check(`${lang} ${path} 390`);
    await page.screenshot({ path: `${name}-390-menu-closed.png`, fullPage: true });
    await page.click(".mbar summary");
    await page.screenshot({ path: `${name}-390-menu-open.png` });
  }
}

// 200 % zoom at 1280 px is a 640 px wide layout drawn twice as large
const zoom = await browser.newContext({ viewport: { width: 640, height: 450 }, deviceScaleFactor: 2,
  storageState: await context.storageState() });
const zp = await zoom.newPage();
await zp.goto(base + paths[0]);
await zp.screenshot({ path: `${out}/${langs.at(-1)}-${slug(paths[0])}-1280-zoom200.png` });
await browser.close();
writeFileSync(`${out}/audit.json`, JSON.stringify(audit, null, 1));
console.log(audit.length ? `Audit: ${audit.length} findings, see ${out}/audit.json` : "Audit: nothing found");
console.log(`Saved ${langs.length * paths.length * 3 + 1} screenshots to ${out}/`);
