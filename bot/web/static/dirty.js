// Admin panel, optional: warn before leaving a page whose form has unsaved changes. Only forms marked data-dirty
// (the page's own settings form) are watched. Submitting the form (Save, Add, Move, Remove, Copy) never warns, and
// after a save the page is loaded fresh, so it starts clean again. Without this script nothing warns; nothing breaks.
(function (root) {
  const SKIP = new Set(["csrf", "list_op", "copy_lang"]);

  /** The form's values as one string: what a submit would send, plus unticked boxes (so unticking counts). */
  function formState(form) {
    const out = [];
    for (const el of form.elements) {
      if (!el.name || SKIP.has(el.name) || el.disabled) continue;
      const type = (el.type || "").toLowerCase();
      if (["submit", "button", "reset", "image", "file"].includes(type)) continue;
      if (type === "checkbox" || type === "radio") out.push(`${el.name}=${el.value}:${el.checked ? 1 : 0}`);
      else if (type === "select-multiple") out.push(`${el.name}=${[...el.options].filter((o) => o.selected).map((o) => o.value).join("|")}`);
      else out.push(`${el.name}=${el.value}`);
    }
    return out.join("\n");
  }

  /** Watch one form. Returns { dirty() } for tests. */
  function track(form, win) {
    const start = formState(form);
    let submitting = false;
    const dirty = () => !submitting && formState(form) !== start;
    form.addEventListener("submit", () => { submitting = true; });
    win.addEventListener("pageshow", (ev) => { if (ev && ev.persisted) submitting = false; });   // back from the next page
    win.addEventListener("beforeunload", (ev) => {
      if (!dirty()) return undefined;
      ev.preventDefault();
      ev.returnValue = "";          // browsers show their own text; older ones need returnValue set
      return "";
    });
    return { dirty };
  }

  root.AdminDirty = { formState, track };
  if (root.document) for (const form of root.document.querySelectorAll("form[data-dirty]")) track(form, root);
})(globalThis);
