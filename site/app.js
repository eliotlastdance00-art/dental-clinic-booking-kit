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
  function doctorUrl(doctorId) {
    var u = botUser();
    return u ? "https://t.me/" + encodeURIComponent(u) + "?start=doc_" + doctorId : null;
  }
  var ICON = {
    phone: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2z"/></svg>',
    telegram: '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M21.5 4.3 2.9 11.5c-1.3.5-1.2 1.3-.2 1.6l4.8 1.5 1.8 5.6c.2.6.4.8.9.8.4 0 .6-.2.9-.5l2.3-2.2 4.8 3.5c.9.5 1.5.2 1.7-.8l3.1-14.6c.3-1.3-.5-1.9-1.5-1.1zM9.6 14.3l-.4 4-1.4-4.6 10.4-6.6-8.6 7.2z"/></svg>'
  };
  function tel() { return "tel:" + (clinic.phone || "").replace(/[^\d+]/g, ""); }
  // Book button: opens the Telegram bot when configured, otherwise calls the clinic. Never a dead button.
  function bookButton(a, serviceId, label) {
    var url = bookUrl(serviceId);
    a.className = a.className || "btn btn-primary";
    if (url) {
      a.href = url; a.target = "_blank"; a.rel = "noopener";
      a.innerHTML = ICON.telegram;
      a.appendChild(document.createTextNode(label || T("book_cta")));
      a.title = T("book_in_telegram");
    } else {
      a.href = tel(); a.removeAttribute("target");
      a.innerHTML = ICON.phone;
      a.appendChild(document.createTextNode(label || T("call_to_book")));
      a.title = T("call_to_book");
    }
    return a;
  }

  // ---------- clinic clock: status is computed in the clinic's time zone, not the visitor's ----------
  function toMin(hm) { var p = hm.split(":"); return +p[0] * 60 + +p[1]; }
  function clinicNow() {
    var parts = {};
    try {
      new Intl.DateTimeFormat("en-GB", { timeZone: clinic.timezone, year: "numeric", month: "2-digit", day: "2-digit",
        hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).formatToParts(new Date())
        .forEach(function (p) { parts[p.type] = p.value; });
    } catch (e) { var n = new Date(); return { day: addDays(n, 0), min: n.getHours() * 60 + n.getMinutes() }; }
    return { day: new Date(+parts.year, +parts.month - 1, +parts.day), min: +parts.hour * 60 + +parts.minute };
  }
  function dayInfo(d, closed) {
    var hol = closed[iso(d)], h = clinic.hours[DAYS[(d.getDay() + 6) % 7]];
    return { holiday: hol || null, hours: hol ? null : h };
  }
  function openStatus() {
    var now = clinicNow(), closed = closedDays(now.day.getFullYear(), now.day.getFullYear() + 1);
    var today = dayInfo(now.day, closed), breaks = clinic.breaks || [];
    if (today.hours) {
      var open = toMin(today.hours[0]), close = toMin(today.hours[1]);
      // a break that runs until closing time simply ends the day early (e.g. Saturday 10-14 with lunch 13-14)
      breaks.forEach(function (br) { if (toMin(br[0]) < close && toMin(br[1]) >= close && toMin(br[0]) > open) close = toMin(br[0]); });
      if (now.min >= open && now.min < close) {
        for (var i = 0; i < breaks.length; i++) {
          if (now.min >= toMin(breaks[i][0]) && now.min < toMin(breaks[i][1])) return { state: "break", text: T("status_break").replace("{t}", breaks[i][1]) };
        }
        var until = close;
        breaks.forEach(function (br) { if (toMin(br[0]) > now.min && toMin(br[0]) < until) until = toMin(br[0]); });
        until = String(Math.floor(until / 60)).padStart(2, "0") + ":" + String(until % 60).padStart(2, "0");
        return { state: "open", text: T("status_open").replace("{t}", until) };
      }
      if (now.min < open) return { state: "closed", text: T("status_opens").replace("{day}", T("day_today")).replace("{t}", today.hours[0]) };
    }
    for (var k = 1; k <= 14; k++) {
      var d = addDays(now.day, k), info = dayInfo(d, closed);
      if (!info.hours) continue;
      var dayName = k === 1 ? T("day_tomorrow") : locale.weekdays_short[(d.getDay() + 6) % 7];
      var key = today.holiday ? "status_holiday" : "status_opens";
      return { state: "closed", text: T(key).replace("{name}", pick(today.holiday && today.holiday.name) || T("holiday"))
        .replace("{day}", dayName).replace("{t}", info.hours[0]) };
    }
    return null;
  }
  function todayHoursText() {
    var now = clinicNow(), info = dayInfo(now.day, closedDays(now.day.getFullYear(), now.day.getFullYear()));
    if (info.holiday) return T("closed") + " · " + (pick(info.holiday.name) || T("holiday"));
    return info.hours ? info.hours[0] + " – " + info.hours[1] : T("closed");
  }

  function renderHero() {
    var st = openStatus();
    $("status").hidden = !st;
    if (st) { $("status").className = "status " + st.state; $("statusText").textContent = st.text; }
    $("tagline").textContent = pick(clinic.tagline);
    $("subtitle").textContent = pick(clinic.subtitle);
    $("subtitle").hidden = !pick(clinic.subtitle);
    document.querySelectorAll(".bookMain").forEach(function (a) { bookButton(a, null); });
    var sec = $("heroSecondary");
    if (botUser()) { sec.href = tel(); sec.innerHTML = ICON.phone; sec.appendChild(document.createTextNode(clinic.phone)); }
    else { sec.href = "#services"; sec.textContent = T("see_services"); }
    document.querySelectorAll(".phoneBtn").forEach(function (a) { a.href = tel(); a.innerHTML = ICON.phone; a.appendChild(document.createTextNode(T("call"))); a.hidden = !botUser(); });

    var trust = $("trust");
    trust.textContent = "";
    [T("trust_doctors").replace("{n}", clinic.doctors.length), T("trust_prices"),
     botUser() ? T("trust_reminders") : T("trust_call")].forEach(function (t) { trust.appendChild(el("li", null, t)); });

    $("infoTitle").textContent = T("info_title");
    $("infoToday").textContent = todayHoursText();
    $("infoAddress").textContent = pick(clinic.address);
    $("mapLink").hidden = !clinic.map_url;
    if (clinic.map_url) $("mapLink").href = clinic.map_url;
    $("infoLangs").textContent = clinic.languages.map(function (c) { return langNames[c] || c; }).join(", ");
    $("how").hidden = !botUser();
  }

  // mobile action bar: appears once the hero buttons have scrolled out of view
  function wireActionBar() {
    var bar = $("actionbar"), cta = $("heroCta");
    if (!("IntersectionObserver" in window)) { bar.classList.add("show"); return; }
    new IntersectionObserver(function (entries) {
      var show = !entries[0].isIntersecting;
      bar.classList.toggle("show", show);
      bar.setAttribute("aria-hidden", String(!show));
      bar.querySelectorAll("a").forEach(function (a) { a.tabIndex = show ? 0 : -1; });
      document.body.classList.toggle("has-actionbar", show);
    }).observe(cta);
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
    var c = el("article", "card service");
    var head = el("div", "service-head");
    head.appendChild(el("h3", null, pick(s.name)));
    head.appendChild(el("span", "dur", T("duration_min").replace("{n}", s.duration)));
    c.appendChild(head);
    c.appendChild(el("p", "service-desc", pick(s.description)));
    var foot = el("div", "service-foot");
    var pr = el("div", "price-box");
    pr.appendChild(el("span", "price", price(s.price)));
    if (currency !== clinic.currency.base && s.price) pr.appendChild(el("span", "price-base", fmt(s.price, clinic.currency.base)));
    foot.appendChild(pr);
    foot.appendChild(bookButton(el("a", "btn btn-primary small"), s.id, T("book_this")));
    c.appendChild(foot);
    if (withEstimate) {
      var on = estimate.indexOf(s.id) >= 0;
      var lab = el("label", "check");
      var box = el("input"); box.type = "checkbox"; box.checked = on;
      box.addEventListener("change", function () {
        var i = estimate.indexOf(s.id);
        if (box.checked && i < 0) estimate.push(s.id);
        if (!box.checked && i >= 0) estimate.splice(i, 1);
        c.classList.toggle("selected", box.checked);
        saveEstimate(); renderEstimate();
      });
      lab.appendChild(box);
      lab.appendChild(el("span", null, T("estimate_add")));
      c.appendChild(lab);
      c.classList.toggle("selected", on);
    }
    return c;
  }

  function renderServices() {
    var box = $("servicesList");
    box.textContent = "";
    clinic.services.forEach(function (s) { box.appendChild(serviceCard(s, true)); });
    var cur = clinic.currency, multi = (cur.display || []).length > 1;
    $("currencyPick").hidden = !multi;
    $("ratesNote").hidden = !multi;
    if (multi) {
      var usd = cur.rates && cur.rates.USD;
      $("ratesNote").textContent = (usd ? T("rates_note").replace("{usd}", usd) : T("rates_note_generic")).split("{base}").join(cur.base);
    }
  }

  function renderEstimate() {
    var bar = $("estimate");
    if (!estimate.length) { bar.hidden = true; return; }
    var total = estimate.reduce(function (sum, id) { return sum + serviceById(id).price; }, 0);
    $("estimateCount").textContent = T("estimate_items").replace("{n}", estimate.length);
    var tot = $("estimateTotal");
    tot.textContent = price(total);
    if (currency !== clinic.currency.base) tot.appendChild(el("small", null, fmt(total, clinic.currency.base)));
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
    $("symptomBody").hidden = !current;
    if (!current) return;
    $("symptomUrgent").hidden = !current.urgent;
    document.querySelectorAll(".phoneBtnUrgent").forEach(function (a) { a.href = tel(); a.innerHTML = ICON.phone; a.appendChild(document.createTextNode(T("call_now") + " · " + clinic.phone)); });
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
    document.title = clinic.name + (pick(clinic.tagline) ? " · " + pick(clinic.tagline) : "");
    document.querySelectorAll("[data-i18n]").forEach(function (n) { n.textContent = T(n.getAttribute("data-i18n")); });
    var rh = (clinic.booking && clinic.booking.reminder_hours) || [];
    $("how").querySelector("[data-i18n=step3_text]").textContent =
      T("step3_text").replace("{hours}", rh.slice(0, -1).join(", ") + (rh.length > 1 ? T("and") : "") + rh.slice(-1));
    renderLangMenu();
    switcher("currencies", clinic.currency.display || [clinic.currency.base], currency, function (c) { return c; },
      function (c) { currency = c; store("currency", c); render(); });
    $("currencies").setAttribute("aria-label", T("currency_label"));

    $("clinicName").textContent = clinic.name;
    $("footName").textContent = clinic.name;
    $("year").textContent = new Date().getFullYear();
    $("demoBanner").hidden = !clinic.demo;
    $("address").textContent = pick(clinic.address);
    $("holidaysNote").hidden = !(clinic.holidays || []).length && !(clinic.holidays_dated || []).length;
    renderClosures();

    document.querySelectorAll(".phoneLink").forEach(function (a) { a.textContent = clinic.phone || ""; a.href = tel(); });
    renderHero();

    renderSymptoms();
    renderServices();
    renderEstimate();

    var doctors = $("doctorsList");
    doctors.textContent = "";
    clinic.doctors.forEach(function (d) {
      var c = el("article", "card doctor");
      c.appendChild(el("div", "avatar", d.initials || pick(d.name).slice(0, 2)));
      var info = el("div");
      info.appendChild(el("h3", null, pick(d.name)));
      info.appendChild(el("p", null, pick(d.role)));
      var tags = el("ul", "tags");
      (d.services || []).forEach(function (id) { var sv = serviceById(id); if (sv) tags.appendChild(el("li", null, pick(sv.name))); });
      info.appendChild(tags);
      var url = doctorUrl(d.id);
      if (url) {   // without a bot a per-doctor "call" button adds nothing, so it is left out
        var b = el("a", "btn btn-secondary small doctor-book");
        b.href = url; b.target = "_blank"; b.rel = "noopener"; b.title = T("book_in_telegram");
        b.innerHTML = ICON.telegram;
        b.appendChild(document.createTextNode(T("book_with_doctor")));
        info.appendChild(b);
      }
      c.appendChild(info);
      doctors.appendChild(c);
    });

    var body = $("hoursBody"), now = clinicNow();
    var todayIdx = (now.day.getDay() + 6) % 7, todayHol = closedDays(now.day.getFullYear(), now.day.getFullYear())[iso(now.day)];
    body.textContent = "";
    DAYS.forEach(function (d, i) {
      var h = clinic.hours[d], isToday = i === todayIdx;
      var tr = el("tr", isToday ? "today" : null);
      var th = el("th", null, locale.weekdays_short[i]);
      th.scope = "row";
      if (isToday) { th.appendChild(el("span", "today-tag", T("today_tag"))); tr.setAttribute("aria-current", "date"); }
      tr.appendChild(th);
      var txt = h ? h[0] + " – " + h[1] : T("closed");
      if (isToday && todayHol) txt = T("closed") + " · " + (pick(todayHol.name) || T("holiday"));
      tr.appendChild(el("td", h && !(isToday && todayHol) ? null : "closed", txt));
      body.appendChild(tr);
    });
    var br = (clinic.breaks || []).map(function (b) { return b[0] + "–" + b[1]; }).join(", ");
    $("breakNote").hidden = !br;
    $("breakNote").textContent = br ? T("break_note").replace("{t}", br) : "";
    $("mapBtn").hidden = !clinic.map_url;
    if (clinic.map_url) $("mapBtn").href = clinic.map_url;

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

  $("estimateClear").addEventListener("click", function () {
    estimate = []; saveEstimate(); renderServices(); renderEstimate();
    var first = document.querySelector("#servicesList input[type=checkbox]"); if (first) first.focus();
  });

  fetchJSON("data/clinic.json")
    .then(function (data) {
      clinic = data;
      currency = chooseCurrency();
      loadEstimate();
      wireHeader();
      wireActionBar();
      return loadLanguageNames().then(function () { return setLang(chooseLang()); });
    })
    .catch(function (err) {
      document.querySelector("main").innerHTML = "<section><div class='wrap'><h2>Could not load clinic data</h2><p>Run scripts/build_site.sh and open _site/index.html through a local server.</p></div></section>";
      console.error(err);
    });
})();
