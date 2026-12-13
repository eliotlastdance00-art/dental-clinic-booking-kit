// Translation helpers. A locale is data/locales/<lang>.json; texts may contain {placeholders}.
export function translator(locale) {
  const site = locale.site || {};
  return (key, vars = {}) => {
    const s = site[key] ?? key;
    return s.replace(/\{(\w+)\}/g, (m, k) => (k in vars ? String(vars[k]) : m));
  };
}

/** Pick the text for `lang` from a {"en": ..., "ru": ...} object (strings pass through). */
export function pick(obj, lang, fallback = "en") {
  if (obj == null) return "";
  if (typeof obj === "string") return obj;
  return obj[lang] || obj[fallback] || Object.values(obj)[0] || "";
}

export const shortDate = (locale, d) =>
  `${d.getDate()} ${locale.months_short[d.getMonth()]}, ${locale.weekdays_short[(d.getDay() + 6) % 7]}`;
