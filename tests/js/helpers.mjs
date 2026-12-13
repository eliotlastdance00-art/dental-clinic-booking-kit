// Loads the doctor's config resolved by the Python loader, so JS and Python always test the same data.
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";

const PY = process.env.PYTHON || (process.platform === "win32" ? "python" : "python3");
let cache;
export function loadClinic() {
  cache ??= JSON.parse(execFileSync(PY, ["-c",
    "import json,sys; sys.path.insert(0,'.'); from bot.config import load_clinic; print(json.dumps(load_clinic()))"], { encoding: "utf8" }));
  return structuredClone(cache);
}
export const loadLocale = (lang) => JSON.parse(readFileSync(`locales/${lang}.json`, "utf8"));
