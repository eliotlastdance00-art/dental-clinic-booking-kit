// The README pictures in docs/screenshots/, taken from the demo settings in a headless Chromium (any OS).
// Runs in CI (.github/workflows/docs-screenshots.yml). Usage:
//   node scripts/docs_screenshots.mjs <site-url> <admin-login-link-file> <setup-link-file> <out-dir>
// The site is the built _site/ (scripts/build_site.sh) served over HTTP, the admin panel is scripts/admin_demo.py and
// the setup page is scripts/setup_demo.py. Nothing here shows a link, a token or a phone number of a real person:
// the login and setup links are only opened, never drawn, and the demo config has the placeholder phone number.
import { mkdirSync, readFileSync, readdirSync, renameSync } from "node:fs";
import { chromium } from "playwright";

const [site = "http://127.0.0.1:8097/", adminFile = "admin-login.txt", setupFile = "setup-link.txt", out = "docs-screenshots"] =
  process.argv.slice(2);
mkdirSync(out, { recursive: true });
const browser = await chromium.launch();
const still = { reducedMotion: "reduce" };      // motion shows its finished state, so every picture is the same each run
const phone = { viewport: { width: 390, height: 844 }, deviceScaleFactor: 1.5, isMobile: true, hasTouch: true };
const saved = [];
async function shot(page, name, options = {}) {
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({ path: `${out}/${name}`, ...options });
  saved.push(name);
}

// Website at 1280 px: the first screen with the tooth chart
{
  const page = await (await browser.newContext({ ...still, viewport: { width: 1280, height: 900 } })).newPage();
  await page.goto(new URL("?lang=en", site).href);
  await shot(page, "desktop.png");
  // one treatment scene ("How treatment works"), in its finished state
  await page.evaluate(() => document.fonts.ready);
  await page.locator("#journey").screenshot({ path: `${out}/motion-scenes.png` });
  saved.push("motion-scenes.png");
  await page.context().close();
}

// Website at 390 px: the first screen, then a tapped tooth with a symptom and its suggestion
{
  const page = await (await browser.newContext({ ...still, ...phone })).newPage();
  await page.goto(new URL("?lang=en", site).href);
  await shot(page, "mobile.png");
  await page.click('[data-action="tooth"][data-value="11"]');
  await page.click('[data-action="symptom"] >> nth=0');
  await page.waitForSelector(".helper__result");
  await page.locator(".helper").evaluate((el) => el.scrollIntoView({ block: "center" }));
  await shot(page, "mobile-helper.png");
  await page.context().close();
}

// Admin panel at 390 px: services (English) and opening hours (Turkmen)
{
  const page = await (await browser.newContext({ ...still, ...phone })).newPage();
  await page.goto(readFileSync(adminFile, "utf8").trim());      // the one-time login link sets the session cookie
  const admin = new URL(page.url()).origin;
  await page.goto(`${admin}/admin/services`);
  await shot(page, "admin-services.png");
  await page.click(".mbar summary");                         // on a phone the language switch is in the menu
  await Promise.all([page.waitForNavigation(), page.click('.mbar .langsw button[value="tk"]')]);
  await page.goto(`${admin}/admin/hours`);
  await page.waitForSelector('html[lang="tk"]');
  await shot(page, "admin-hours-tk.png");
  await page.context().close();
}

// First-run setup page at 390 px (the bot token field is empty)
{
  const page = await (await browser.newContext({ ...still, ...phone })).newPage();
  await page.goto(readFileSync(setupFile, "utf8").trim());
  await shot(page, "setup.png");
  await page.context().close();
}

// A short screen recording of the website on a phone: the tooth chart, the symptom helper, then a scroll down the page
{
  const context = await browser.newContext({ ...phone, deviceScaleFactor: 1, recordVideo: { dir: `${out}/video`, size: { width: 390, height: 844 } } });
  const page = await context.newPage();
  await page.goto(new URL("?lang=en", site).href);
  await page.waitForTimeout(1500);                // the chart assembles
  await page.click('[data-action="tooth"][data-value="11"]');
  await page.waitForTimeout(700);
  await page.click('[data-action="symptom"] >> nth=0');
  await page.waitForTimeout(1500);
  for (let y = 0; y < 14; y++) {                  // about 6 s of scrolling, so the treatment scene plays
    await page.mouse.wheel(0, 420);
    await page.waitForTimeout(450);
  }
  await page.waitForTimeout(800);
  await context.close();
  const [file] = readdirSync(`${out}/video`);
  renameSync(`${out}/video/${file}`, `${out}/site.webm`);
  saved.push("site.webm");
}

await browser.close();
console.log(`Saved ${saved.length} files to ${out}/: ${saved.join(", ")}`);

