// Renders the clinic website from data/clinic.json and data/locales/<lang>.json.
// Features: language + currency switchers, symptom helper, price estimate, Telegram deep links.
(function () {
  "use strict";
  var DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
  var SYMBOLS = { USD: "${n}", EUR: "€{n}", TMT: "{n} TMT", RUB: "{n} ₽", TRY: "{n} ₺" };
  var clinic = null, locale = null, lang = "en", currency = "TMT";
  var symptom = null, estimate = [];
  var cache = {}, langNames = {};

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
    try {
      if (value === undefined) return localStorage.getItem(key);
      localStorage.setItem(key, value);
    } catch (e) { return null; }
  }
  function fetchJSON(url) {
    if (!cache[url]) cache[url] = fetch(url).then(function (r) {
      if (!r.ok) throw new Error(url + " " + r.status);
      return r.json();
    });
    return cache[url];
  }

  // ---------- money (same rules as bot/money.py) ----------
  function convert(amount, code) {
    var cur = clinic.currency;
    return code === cur.base ? amount : amount / cur.rates[code];
  }
  function fmt(amount, code) {
    var n = String(Math.round(amount)).replace(/\B(?=(\d{3})+(?!\d))/g, " ");
    return (SYMBOLS[code] || "{n} " + code).replace("{n}", n);
  }
  function price(amount) {
    if (amount === 0) return T("price_free");
    var s = fmt(convert(amount, currency), currency);
    return currency === clinic.currency.base ? s : "≈ " + s;
  }

  // ---------- Telegram ----------
  function botUser() { return (clinic.telegram_bot_username || "").replace(/^@/, ""); }
  function bookUrl(serviceId) {
    var u = botUser();
    return u ? "https://t.me/" + encodeURIComponent(u) + "?start=" + (serviceId ? "book_" + serviceId : "book") : null;
  }
  function bookButton(a, serviceId, label) {
    var url = bookUrl(serviceId);
    a.className = a.className || "btn btn-primary";
    if (url) {
      a.href = url; a.target = "_blank"; a.rel = "noopener";
      a.removeAttribute("aria-disabled");
      a.textContent = label || T("book_telegram");
    } else {
      a.removeAttribute("href");
      a.setAttribute("aria-disabled", "true");
      a.textContent = label ? label : T("bot_soon");
      if (label) a.title = T("bot_soon");
    }
    return a;
  }

  // ---------- preferences ----------
  function chooseFrom(list, candidates) {
    return candidates.filter(function (x) { return x && list.indexOf(x) >= 0; })[0] || list[0];
  }
  function chooseLang() {
    var q = new URLSearchParams(location.search);
    return chooseFrom(clinic.languages, [q.get("lang"), store("lang"), (navigator.language || "").slice(0, 2).toLowerCase(), clinic.default_language]);
  }
  function chooseCurrency() {
    var q = new URLSearchParams(location.search);
    var list = clinic.currency.display || [clinic.currency.base];
    return chooseFrom(list, [(q.get("currency") || "").toUpperCase(), store("currency"), clinic.currency.base]);
  }
  function loadEstimate() {
    try { estimate = JSON.parse(store("estimate") || "[]").filter(function (id) { return serviceById(id); }); }
    catch (e) { estimate = []; }
  }
  function saveEstimate() { store("estimate", JSON.stringify(estimate)); }
  function serviceById(id) { return clinic.services.filter(function (s) { return s.id === id; })[0]; }

  function switcher(boxId, items, active, label, onPick) {
    var box = $(boxId);
    box.textContent = "";
    if (items.length < 2) { box.hidden = true; return; }
    items.forEach(function (code) {
      var b = el("button", null, label(code));
      b.type = "button";
      b.setAttribute("aria-pressed", String(code === active));
      b.addEventListener("click", function () { onPick(code); });
      box.appendChild(b);
    });
  }

  // ---------- header: language menu + mobile navigation ----------
  function renderLangMenu() {
    var list = $("langList");
    $("langMenu").hidden = clinic.languages.length < 2;
    $("langCurrent").textContent = locale.language_name;
    $("langLabel").textContent = T("language_label") + ": " + locale.language_name;
    list.textContent = "";
    clinic.languages.forEach(function (code) {
      var li = el("li"), b = el("button", null, "");
      b.type = "button"; b.lang = code;
      b.setAttribute("aria-current", String(code === lang));
      b.textContent = langNames[code] || code.toUpperCase();
      b.addEventListener("click", function () { closeLangMenu(); if (code !== lang) setLang(code); $("langBtn").focus(); });
      li.appendChild(b); list.appendChild(li);
    });
  }
  function closeLangMenu() { $("langList").hidden = true; $("langBtn").setAttribute("aria-expanded", "false"); }
  function closeNav() { $("nav").classList.remove("open"); $("menuBtn").setAttribute("aria-expanded", "false"); }
  function wireHeader() {
    $("langBtn").addEventListener("click", function () {
      var open = $("langList").hidden;
      $("langList").hidden = !open; $("langBtn").setAttribute("aria-expanded", String(open));
      if (open) { closeNav(); var cur = $("langList").querySelector("[aria-current=true]"); if (cur) cur.focus(); }
    });
    $("menuBtn").addEventListener("click", function () {
      var open = !$("nav").classList.contains("open");
      $("nav").classList.toggle("open", open); $("menuBtn").setAttribute("aria-expanded", String(open));
      if (open) closeLangMenu();
    });
    $("nav").addEventListener("click", function (e) { if (e.target.closest("a")) closeNav(); });
    document.addEventListener("click", function (e) {
      if (!e.target.closest("#langMenu")) closeLangMenu();
      if (!e.target.closest("#nav") && !e.target.closest("#menuBtn")) closeNav();
    });
    document.addEventListener("keydown", function (e) {
      if (e.key !== "Escape") return;
      if (!$("langList").hidden) { closeLangMenu(); $("langBtn").focus(); }
      if ($("nav").classList.contains("open")) { closeNav(); $("menuBtn").focus(); }
    });
  }
  // language names are shown in their own language ("Русский", "Türkmençe"), so load each locale's name once
  function loadLanguageNames() {
    return Promise.all(clinic.languages.map(function (code) {
      return fetchJSON("data/locales/" + code + ".json").then(function (d) { langNames[code] = d.language_name; });
    }));
  }

  // ---------- rendering ----------
  function serviceCard(s, withEstimate) {
    var c = el("article", "card");
    c.appendChild(el("h3", null, pick(s.name)));
    c.appendChild(el("p", null, pick(s.description)));
    var meta = el("div", "meta");
    meta.appendChild(el("span", "price", price(s.price)));
    meta.appendChild(el("span", "dur", T("duration_min").replace("{n}", s.duration)));
    c.appendChild(meta);
    var actions = el("div", "card-actions");
    actions.appendChild(bookButton(el("a", "btn btn-primary small"), s.id, T("book_this")));
    if (withEstimate) {
      var on = estimate.indexOf(s.id) >= 0;
      var add = el("button", "btn btn-secondary small", on ? T("estimate_added") : T("estimate_add"));
      add.type = "button";
      add.setAttribute("aria-pressed", String(on));
      add.addEventListener("click", function () {
        var i = estimate.indexOf(s.id);
        if (i >= 0) estimate.splice(i, 1); else estimate.push(s.id);
        saveEstimate(); renderServices(); renderEstimate();
      });
      actions.appendChild(add);
    }
    c.appendChild(actions);
    return c;
  }

  function renderServices() {
    var box = $("servicesList");
    box.textContent = "";
    clinic.services.forEach(function (s) { box.appendChild(serviceCard(s, true)); });
    $("ratesNote").hidden = (clinic.currency.display || []).length < 2;
  }

  function renderEstimate() {
    var bar = $("estimate");
    if (!estimate.length) { bar.hidden = true; return; }
    var total = estimate.reduce(function (sum, id) { return sum + serviceById(id).price; }, 0);
    $("estimateCount").textContent = T("estimate_items").replace("{n}", estimate.length);
    $("estimateTotal").textContent = price(total);
    bar.hidden = false;
  }

  function renderSymptoms() {
    var list = clinic.symptoms || [];
    $("helper").hidden = !list.length;
    var chips = $("symptomChips");
    chips.textContent = "";
    list.forEach(function (sym) {
      var b = el("button", "chip", pick(sym.label));
      b.type = "button";
      b.setAttribute("aria-pressed", String(symptom === sym.id));
      b.addEventListener("click", function () { symptom = symptom === sym.id ? null : sym.id; renderSymptoms(); });
      chips.appendChild(b);
    });
    var current = list.filter(function (s) { return s.id === symptom; })[0];
    $("symptomResult").hidden = !current;
    if (!current) return;
    $("symptomUrgent").hidden = !current.urgent;
    var box = $("symptomServices");
    box.textContent = "";
    current.services.forEach(function (id) { var s = serviceById(id); if (s) box.appendChild(serviceCard(s, false)); });
  }

  // ---------- holidays (same rules as bot/holidays.py) ----------
  function iso(d) { return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0"); }
  function addDays(d, n) { var x = new Date(d.getFullYear(), d.getMonth(), d.getDate()); x.setDate(x.getDate() + n); return x; }
  function closedDays(fromYear, toYear) {
    var days = {};
    for (var y = fromYear - 1; y <= toYear + 1; y++) {
      (clinic.holidays || []).forEach(function (h) {
        var mmdd = typeof h === "string" ? h : h.date;
        days[y + "-" + mmdd] = { id: mmdd, name: typeof h === "string" ? null : h.name };
      });
    }
    (clinic.holidays_dated || []).forEach(function (h) { days[h.date] = { id: h.id || h.date, name: h.name }; });
    if (clinic.holiday_sunday_transfer) {
      var extra = {};
      Object.keys(days).sort().forEach(function (key) {
        var p = key.split("-"), start = new Date(+p[0], +p[1] - 1, +p[2]);
        if (days[iso(addDays(start, -1))]) return;
        var end = start, hasSunday = start.getDay() === 0;
        while (days[iso(addDays(end, 1))]) { end = addDays(end, 1); if (end.getDay() === 0) hasSunday = true; }
        if (!hasSunday) return;
        var nxt = addDays(end, 1);
        while (nxt.getDay() === 0 || days[iso(nxt)] || extra[iso(nxt)]) nxt = addDays(nxt, 1);
        extra[iso(nxt)] = { id: days[key].id, name: days[key].name, moved: true };
      });
      Object.keys(extra).forEach(function (k) { days[k] = extra[k]; });
    }
    return days;
  }
  function upcomingClosures(today, within) {
    var end = addDays(today, within), days = closedDays(today.getFullYear(), end.getFullYear()), out = [];
    for (var d = today; d <= end; d = addDays(d, 1)) if (days[iso(d)]) out.push([d, days[iso(d)]]);
    return out;
  }
  function renderClosures() {
    var list = $("closuresList"), items = upcomingClosures(new Date(), 60);
    list.textContent = "";
    $("closures").hidden = !items.length;
    items.forEach(function (it) {
      var d = it[0], li = el("li");
      li.appendChild(el("span", "closure-date", d.getDate() + " " + locale.months_short[d.getMonth()] + ", " + locale.weekdays_short[(d.getDay() + 6) % 7]));
      li.appendChild(el("span", "closure-name", (pick(it[1].name) || T("holiday")) + (it[1].moved ? " · " + T("holiday_moved") : "")));
      list.appendChild(li);
    });
  }

  function render() {
    document.documentElement.lang = lang;
    document.title = clinic.name + (clinic.demo ? " · Demo" : "");
    document.querySelectorAll("[data-i18n]").forEach(function (n) { n.textContent = T(n.getAttribute("data-i18n")); });
    renderLangMenu();
    switcher("currencies", clinic.currency.display || [clinic.currency.base], currency, function (c) { return c; },
      function (c) { currency = c; store("currency", c); render(); });
    $("currencies").setAttribute("aria-label", T("currency_label"));

    $("clinicName").textContent = clinic.name;
    $("footName").textContent = clinic.name;
    $("year").textContent = new Date().getFullYear();
    $("demoBanner").hidden = !clinic.demo;
    $("tagline").textContent = pick(clinic.tagline);
    $("heroAddress").textContent = "📍 " + pick(clinic.address);
    $("address").textContent = pick(clinic.address);
    $("holidaysNote").hidden = !(clinic.holidays || []).length && !(clinic.holidays_dated || []).length;
    renderClosures();

    var tel = "tel:" + (clinic.phone || "").replace(/[^\d+]/g, "");
    document.querySelectorAll(".phoneLink").forEach(function (a) { a.textContent = clinic.phone || ""; a.href = tel; });
    $("callLink").href = tel;

    document.querySelectorAll(".bookLink").forEach(function (a) {
      var label = a.querySelector(".book-label");
      var url = bookUrl(null);
      if (url) { a.href = url; a.target = "_blank"; a.rel = "noopener"; a.removeAttribute("aria-disabled"); label.textContent = T("book_telegram"); }
      else { a.removeAttribute("href"); a.setAttribute("aria-disabled", "true"); label.textContent = T("bot_soon"); }
    });

    renderSymptoms();
    renderServices();
    renderEstimate();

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

  $("estimateClear").addEventListener("click", function () { estimate = []; saveEstimate(); renderServices(); renderEstimate(); });

  fetchJSON("data/clinic.json")
    .then(function (data) {
      clinic = data;
      currency = chooseCurrency();
      loadEstimate();
      wireHeader();
      return loadLanguageNames().then(function () { return setLang(chooseLang()); });
    })
    .catch(function (err) {
      document.querySelector("main").innerHTML = "<section><div class='wrap'><h2>Could not load clinic data</h2><p>Run scripts/build_site.sh and open _site/index.html through a local server.</p></div></section>";
      console.error(err);
    });
})();
