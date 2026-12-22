// Screenshots of the admin panel for pull requests: 1280 px (side menu) and 390 px (menu closed and open), in every
// panel language, plus 1280 px at 200 % zoom. Runs in CI (.github/workflows/admin-screenshots.yml), where Playwright
// can install Chromium. Usage: node scripts/admin_screenshots.mjs <login-link-file> <out-dir> [page]
import { mkdirSync, readFileSync } from "node:fs";
import { chromium } from "playwright";

const [linkFile = "admin-login.txt", out = "admin-screenshots", path = "/admin/contacts"] = process.argv.slice(2);
mkdirSync(out, { recursive: true });
const link = readFileSync(linkFile, "utf8").trim();
const base = new URL(link).origin;

const browser = await chromium.launch();
const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
const page = await context.newPage();
await page.goto(link);                                   // the one-time login link sets the session cookie

const langs = await page.$$eval('.langsw button[name="lang"]', (bs) => bs.map((b) => b.value));
for (const lang of langs) {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto(base + path);
  await Promise.all([page.waitForNavigation(), page.click(`.langsw button[value="${lang}"]`)]);   // POST + CSRF, back here
  await page.waitForSelector(`html[lang="${lang}"]`);
  await page.screenshot({ path: `${out}/${lang}-1280.png` });

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(base + path);
  await page.screenshot({ path: `${out}/${lang}-390-menu-closed.png` });
  await page.click(".mbar summary");
  await page.screenshot({ path: `${out}/${lang}-390-menu-open.png` });
}

// 200 % zoom at 1280 px is a 640 px wide layout drawn twice as large
const zoom = await browser.newContext({ viewport: { width: 640, height: 450 }, deviceScaleFactor: 2,
  storageState: await context.storageState() });
const zp = await zoom.newPage();
await zp.goto(base + path);
await zp.screenshot({ path: `${out}/${langs.at(-1)}-1280-zoom200.png` });
await browser.close();
console.log(`Saved ${langs.length * 3 + 1} screenshots to ${out}/`);
