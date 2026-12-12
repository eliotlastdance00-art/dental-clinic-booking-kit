// Renders the clinic website from data/clinic.json and data/locales/<lang>.json.
(function () {
  "use strict";
  var DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
  var clinic = null, locale = null, lang = "en";
  var cache = {};

  function $(id) { return document.getElementById(id); }
  function T(key) { return (locale && locale.site[key]) || key; }
  function pick(obj) {
    if (obj == null) return "";
    if (typeof obj === "string") return obj;
    return obj[lang] || obj[clinic.default_language] || obj.en || "";
  }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function store(key, value) {
    try { if (value === undefined) return localStorage.getItem(key); localStorage.setItem(key, value); } catch (e) { return null; }
  }
  function fetchJSON(url) {
    if (!cache[url]) cache[url] = fetch(url).then(function (r) {
      if (!r.ok) throw new Error(url + " " + r.status);
      return r.json();
    });
    return cache[url];
  }
  function price(svc) {
    return svc.price === 0 ? T("price_free") : (clinic.currency_symbol || "$") + svc.price;
  }

  function chooseLang() {
    var langs = clinic.languages;
    var fromUrl = new URLSearchParams(location.search).get("lang");
    var saved = store("lang");
    var browser = (navigator.language || "").slice(0, 2).toLowerCase();
    return [fromUrl, saved, browser, clinic.default_language].filter(function (x) { return x && langs.indexOf(x) >= 0; })[0];
  }

  function renderLangButtons() {
    var box = $("langs");
    box.textContent = "";
    clinic.languages.forEach(function (code) {
      var b = el("button", null, code.toUpperCase());
      b.type = "button";
      b.setAttribute("aria-pressed", String(code === lang));
      b.title = code;
      b.addEventListener("click", function () { setLang(code); });
      box.appendChild(b);
    });
  }

  function render() {
    document.documentElement.lang = lang;
    document.title = clinic.name + (clinic.demo ? " · Demo" : "");
    document.querySelectorAll("[data-i18n]").forEach(function (n) { n.textContent = T(n.getAttribute("data-i18n")); });
    renderLangButtons();

    $("clinicName").textContent = clinic.name;
    $("footName").textContent = clinic.name;
    $("year").textContent = new Date().getFullYear();
    $("demoBanner").hidden = !clinic.demo;
    $("tagline").textContent = pick(clinic.tagline);
    $("heroAddress").textContent = "📍 " + pick(clinic.address);
    $("address").textContent = pick(clinic.address);

    var tel = "tel:" + (clinic.phone || "").replace(/[^\d+]/g, "");
    $("phone").textContent = clinic.phone || "";
    $("phone").href = tel;
    $("callLink").href = tel;

    var bot = (clinic.telegram_bot_username || "").replace(/^@/, "");
    document.querySelectorAll(".bookLink").forEach(function (a) {
      if (bot) {
        a.href = "https://t.me/" + encodeURIComponent(bot) + "?start=book";
        a.target = "_blank"; a.rel = "noopener";
        a.removeAttribute("aria-disabled");
        a.querySelector(".book-label").textContent = T("book_telegram");
      } else {
        a.removeAttribute("href");
        a.setAttribute("aria-disabled", "true");
        a.querySelector(".book-label").textContent = T("bot_soon");
      }
    });

    var services = $("servicesList");
    services.textContent = "";
    clinic.services.forEach(function (s) {
      var c = el("article", "card");
      c.appendChild(el("h3", null, pick(s.name)));
      c.appendChild(el("p", null, pick(s.description)));
      var meta = el("div", "meta");
      meta.appendChild(el("span", "price", price(s)));
      meta.appendChild(el("span", "dur", T("duration_min").replace("{n}", s.duration)));
      c.appendChild(meta);
      services.appendChild(c);
    });

    var doctors = $("doctorsList");
    doctors.textContent = "";
    clinic.doctors.forEach(function (d) {
      var c = el("article", "card");
      c.appendChild(el("div", "avatar", d.initials || pick(d.name).slice(0, 2)));
      var info = el("div");
      info.appendChild(el("h3", null, pick(d.name)));
      info.appendChild(el("p", null, pick(d.role)));
      c.appendChild(info);
      doctors.appendChild(c);
    });

    var table = $("hoursTable");
    table.textContent = "";
    var todayIdx = (new Date().getDay() + 6) % 7;
    DAYS.forEach(function (d, i) {
      var h = clinic.hours[d];
      var tr = el("tr", i === todayIdx ? "today" : null);
      tr.appendChild(el("td", null, locale.weekdays_short[i]));
      tr.appendChild(el("td", h ? null : "closed", h ? h[0] + " – " + h[1] : T("closed")));
      table.appendChild(tr);
    });

    var faq = $("faqList");
    faq.textContent = "";
    (clinic.faq || []).forEach(function (f) {
      var det = el("details");
      det.appendChild(el("summary", null, pick(f.q)));
      det.appendChild(el("p", null, pick(f.a)));
      faq.appendChild(det);
    });
  }

  function setLang(code) {
    return fetchJSON("data/locales/" + code + ".json").then(function (data) {
      lang = code; locale = data;
      store("lang", code);
      render();
    });
  }

  fetchJSON("data/clinic.json")
    .then(function (data) { clinic = data; return setLang(chooseLang()); })
    .catch(function (err) {
      document.querySelector("main").innerHTML = "<section><div class='wrap'><h2>Could not load clinic data</h2><p>Run scripts/build_site.sh and open _site/index.html through a local server.</p></div></section>";
      console.error(err);
    });
})();
