// Admin panel, optional: language tabs show one language of a form at a time. Without this script every language
// stays visible and the form works the same (all fields are always posted).
for (const bar of document.querySelectorAll("[data-ltabs]")) {
  const form = bar.closest("form");
  const show = (lang) => {
    for (const row of form.querySelectorAll("[data-lang]")) row.hidden = row.dataset.lang !== lang;
    for (const tab of bar.querySelectorAll("[data-tab]")) tab.setAttribute("aria-pressed", String(tab.dataset.tab === lang));
    for (const btn of bar.querySelectorAll("[data-copy]")) btn.hidden = btn.dataset.copy !== lang;
  };
  for (const tab of bar.querySelectorAll("[data-tab]")) tab.addEventListener("click", () => show(tab.dataset.tab));
  // a field with an error is never hidden: open its language first
  const bad = form.querySelector('[data-lang] [aria-invalid="true"]');
  show(bad ? bad.closest("[data-lang]").dataset.lang : bar.dataset.active || bar.dataset.main);
}
