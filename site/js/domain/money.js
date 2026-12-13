// Prices: the clinic charges in its base currency; other currencies are shown as approximations.
// Same rules as bot/money.py.
const SYMBOLS = { USD: "${n}", EUR: "€{n}", TMT: "{n} TMT", RUB: "{n} ₽", TRY: "{n} ₺" };

export function convert(amount, code, currency) {
  return code === currency.base ? amount : amount / currency.rates[code];
}

export function formatMoney(amount, code) {
  const n = String(Math.round(amount)).replace(/\B(?=(\d{3})+(?!\d))/g, " ");
  return (SYMBOLS[code] || "{n} " + code).replace("{n}", n);
}

/** { main: "≈ $20", base: "70 TMT" } – base is null when the chosen currency is the base one. */
export function priceLabel(amount, code, currency) {
  const converted = code !== currency.base;
  const main = formatMoney(convert(amount, code, currency), code);
  return { main: converted ? "≈ " + main : main, base: converted ? formatMoney(amount, currency.base) : null };
}

export function displayCurrencies(currency) {
  return currency.display && currency.display.length ? currency.display : [currency.base];
}
