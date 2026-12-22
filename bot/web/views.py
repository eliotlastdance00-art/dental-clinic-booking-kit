"""Admin pages as pure functions: data in, escaped HTML out (no framework, no I/O).

Every page gets `t` (admin texts in the doctor's language), `csrf` and a `get(name, default)` reader for field
values, so a page re-rendered after a validation error shows what the doctor typed, with the errors next to it."""
from __future__ import annotations

from datetime import timedelta
from html import escape as _escape
from typing import Callable

from ..config import DAYS, list_specialties, load_preset
from ..admin.forms import THEMES

def e(value) -> str:
    """Escape any value (numbers included) for HTML text and attributes."""
    return _escape(str(value))


Get = Callable[[str, str], str]
Errors = dict[str, str]

CSS = """
:root{--bg:#F7F9FA;--surface:#fff;--ink:#17202B;--muted:#5B6878;--primary:#0E7C74;--primary-strong:#0A5F59;--line:#DDE4E9;
--control:#6B7787;--danger:#B42318;--danger-soft:#FEF3F2;--ok:#067647;--ok-soft:#ECFDF3;--r:12px;--s:16px}
*{box-sizing:border-box}[hidden]{display:none!important}body{margin:0;background:var(--bg);color:var(--ink);font:17px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
a{color:var(--primary)}:focus-visible{outline:3px solid var(--primary);outline-offset:2px}
.top{background:var(--surface);border-bottom:1px solid var(--line)}
.top__row{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px;max-width:1200px;margin:0 auto;padding:10px var(--s)}
.top__name{font-weight:700;margin-right:auto;min-width:0;overflow-wrap:anywhere}
.top__tools{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
.langsw{display:flex;gap:4px;align-items:center;margin:0}.langsw__label{font-size:14px;color:var(--muted);margin-right:2px}
.langsw button{min-height:40px;min-width:44px;padding:0 10px;border-radius:8px;border:1px solid var(--control);background:#fff;color:var(--ink);font:600 15px system-ui,sans-serif;cursor:pointer}
.langsw button[aria-current=true]{background:var(--primary);border-color:var(--primary);color:#fff}
.shell{display:grid;grid-template-columns:250px minmax(0,1fr);gap:24px;max-width:1200px;margin:0 auto;padding:0 var(--s)}
.side{position:sticky;top:0;align-self:start;max-height:100vh;overflow-y:auto;padding:var(--s) 0}
.nav__title{margin:18px 0 6px 12px;font-size:13px;font-weight:700;letter-spacing:.04em;text-transform:uppercase;color:var(--muted)}
.nav__title:first-child{margin-top:4px}
.nav ul{list-style:none;margin:0;padding:0;display:grid;gap:2px}
.nav a{display:flex;align-items:center;min-height:44px;padding:8px 12px;border-radius:8px;color:var(--ink);text-decoration:none;font-size:16px}
.nav a:hover{background:#EEF3F5}.nav a[aria-current=page]{background:var(--primary);color:#fff;font-weight:600}
.mbar{display:none}
.ltabs{background:var(--surface);border:1px solid var(--line);border-radius:var(--r);padding:12px;margin-bottom:var(--s)}
.ltabs__row{display:flex;flex-wrap:wrap;gap:6px}.ltabs .hint{margin:8px 0 0}
.ltab{display:inline-flex;flex-direction:column;align-items:flex-start;min-height:48px;min-width:88px;padding:6px 12px;border-radius:8px;
border:1px solid var(--control);background:#fff;color:var(--ink);font:inherit;cursor:pointer;text-align:left}
.ltab__code{font-weight:700;font-size:15px}.ltab__note{font-size:13px;color:var(--muted)}
.ltab[aria-pressed=true]{background:var(--primary);border-color:var(--primary);color:#fff}.ltab[aria-pressed=true] .ltab__note{color:#fff}
.ltabs__copy{display:flex;flex-wrap:wrap;gap:8px;margin-top:10px}
main{min-width:0;padding:var(--s) 0 calc(var(--s)*2)}
@media (max-width:899.98px){
.shell{display:block;padding:0}.side{display:none}main{padding:var(--s)}
.mbar{display:block;position:sticky;top:0;z-index:5;background:var(--surface);border-bottom:1px solid var(--line)}
.mbar details{margin:0}.mbar summary{display:flex;align-items:center;gap:12px;min-height:56px;padding:6px var(--s);cursor:pointer;list-style:none}
.mbar summary::-webkit-details-marker{display:none}
.mbar__here{font-weight:700;margin-right:auto;min-width:0;overflow-wrap:anywhere}
.mbar__btn{display:inline-flex;align-items:center;gap:8px;min-height:48px;padding:0 16px;border-radius:8px;border:1px solid var(--control);font-weight:600;background:#fff}
.mbar details[open] .mbar__btn{background:var(--ink);border-color:var(--ink);color:#fff}
.mbar .nav{padding:0 var(--s) var(--s);max-height:calc(100vh - 56px);overflow-y:auto;border-top:1px solid var(--line)}
}
h1{font-size:26px;margin:8px 0 16px}h2{font-size:19px;margin:24px 0 8px}
.card{background:var(--surface);border:1px solid var(--line);border-radius:var(--r);padding:var(--s);margin-bottom:var(--s)}
.flash{padding:12px var(--s);border-radius:var(--r);margin-bottom:var(--s);font-weight:600}
.flash--ok{background:var(--ok-soft);color:var(--ok)}.flash--error{background:var(--danger-soft);color:var(--danger)}
.field{display:grid;gap:4px;margin-bottom:14px}.field label,.legend{font-weight:600;font-size:15px}
.hint{color:var(--muted);font-size:14px}.err{color:var(--danger);font-size:14px;font-weight:600}
input[type=text],input[type=tel],input[type=url],input[type=number],input[type=time],input[type=date],input[type=file],select,textarea{width:100%;min-height:44px;padding:8px 10px;
border:1px solid var(--control);border-radius:8px;font:inherit;background:#fff;color:var(--ink)}textarea{min-height:84px}
[aria-invalid=true]{border-color:var(--danger);border-width:2px}
.langs{display:grid;gap:8px}.langs .lang{display:grid;grid-template-columns:2.5em 1fr;gap:8px;align-items:start}.lang span{padding-top:10px;color:var(--muted);font-weight:600}
.row{display:grid;grid-template-columns:1fr 1fr;gap:10px}.row3{display:grid;grid-template-columns:1.3fr 1fr 1fr;gap:10px}
.btn{display:inline-flex;align-items:center;justify-content:center;min-height:48px;padding:0 20px;border-radius:8px;border:1px solid transparent;
font:600 17px system-ui,sans-serif;cursor:pointer;text-decoration:none}.btn--primary{background:var(--primary);color:#fff}.btn--secondary{background:#fff;color:var(--ink);border-color:var(--control)}
.btn--small{min-height:44px;padding:0 14px;font-size:15px}.top .btn--small{white-space:nowrap;padding:0 10px;font-size:14px}
.btn[disabled]{opacity:.45;cursor:not-allowed}.actions{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin-top:8px}
.sticky{position:sticky;bottom:0;z-index:4;background:var(--bg);padding:10px 0;border-top:1px solid var(--line);display:flex;flex-wrap:wrap;
gap:8px 14px;align-items:center}.card .sticky{position:static;background:transparent;padding-bottom:0}.save-note{font-weight:600;font-size:15px}
.save-note--ok{color:var(--ok)}.save-note--error{color:var(--danger)}
details.item{border:1px solid var(--line);border-radius:var(--r);background:#fff;margin-bottom:10px}
details.item>summary{display:flex;gap:12px;padding:12px var(--s);cursor:pointer;min-height:48px;align-items:center;list-style:none}
details.item>summary::-webkit-details-marker{display:none}.item__name{flex:1;font-weight:600;overflow-wrap:anywhere}
.item__meta{color:var(--muted);font-variant-numeric:tabular-nums;white-space:nowrap}
details.item>summary::after{content:"";width:9px;height:9px;border-right:2px solid var(--muted);border-bottom:2px solid var(--muted);
transform:rotate(45deg);margin:-4px 4px 0 2px;flex:none;transition:transform .15s}details.item[open]>summary::after{transform:rotate(-135deg);margin-top:4px}
.item__body{padding:0 var(--s) var(--s)}.item__tools{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px;padding-top:12px;border-top:1px solid var(--line)}
.item__add{margin:4px 0 var(--s);gap:6px}.btn--danger-soft{background:var(--danger-soft);color:var(--danger);border-color:#F4C7C3}
.undo-bar{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center;justify-content:space-between;background:var(--ok-soft);color:var(--ok);border-radius:var(--r);padding:8px 12px;margin-bottom:var(--s)}
.vh{position:absolute!important;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap;border:0;padding:0}.check{display:flex;gap:8px;align-items:center;min-height:44px}.check input{width:20px;height:20px}
.hours td,.hours th{padding:6px 4px;text-align:left}.hours{width:100%;border-collapse:collapse}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}.stat{background:#fff;border:1px solid var(--line);border-radius:var(--r);padding:12px}
.stat b{display:block;font-size:22px}
.ov h2{margin:0 0 10px;font-size:20px}.ov h3{margin:16px 0 8px;font-size:17px}.ov__grid{display:grid;gap:var(--s)}
@media(min-width:1100px){.ov__grid{grid-template-columns:1fr 1fr;align-items:start}.ov__grid .card{margin-bottom:0}.ov__grid{margin-bottom:var(--s)}}
.ov__list{list-style:none;margin:0;padding:0}.ov__list li{display:grid;grid-template-columns:3.4em 1fr;gap:4px 10px;align-items:baseline;padding:8px 0;border-top:1px solid var(--line)}
.ov__list li:first-child{border-top:0}.ov__time{font-variant-numeric:tabular-nums}
.ov__list--q li{display:block}.ov__list--q p{margin:4px 0 0;overflow-wrap:anywhere}
.ov__next{margin:12px 0 0}.ov__empty{margin:0}.badge{display:inline-block;min-width:1.6em;padding:0 6px;border-radius:999px;background:var(--primary);color:#fff;font-size:14px;text-align:center;vertical-align:middle}
.ov__scroll{overflow-x:auto}.ov__table{border-collapse:collapse;width:100%}.ov__table th,.ov__table td{text-align:left;padding:8px 6px;border-top:1px solid var(--line)}
.ov__table td,.ov__table thead th+th{text-align:right;font-variant-numeric:tabular-nums}.ov__table thead th{border-top:0;color:var(--muted);font-size:14px}
.ov__table tbody th{overflow-wrap:anywhere}.ov__table tbody th .hint{display:block;font-weight:400}
@media(max-width:480px){.ov__table{font-size:15px}.ov__table thead th{font-size:13px}}
.ov__foot{display:flex;flex-wrap:wrap;gap:8px 16px;align-items:center;justify-content:space-between;margin-top:8px;padding-top:12px;border-top:1px solid var(--line)}
.ov__foot form{margin:0}
.bk__nav{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:var(--s)}.bk__pick{display:flex;gap:6px;align-items:center;font-size:15px}
.bk__pick input{min-height:44px;width:auto}.bk__day h2{margin:0 0 8px;font-size:19px}.bk__day--empty{display:flex;flex-wrap:wrap;gap:4px 12px;align-items:baseline;padding:10px var(--s);margin-bottom:8px}.bk__day--empty h2{margin:0;font-size:17px}.bk__day--empty p{margin:0}.bk__list,.bk__log{list-style:none;margin:0;padding:0}
.bk{padding:10px 0;border-top:1px solid var(--line)}.bk:first-child{border-top:0}.bk p{margin:4px 0}.bk .actions{margin-top:6px}.bk form{margin:0}
.bk__head{display:flex;flex-wrap:wrap;gap:6px 10px;align-items:center}.bk--cancelled .bk__who,.bk--cancelled .bk__what{text-decoration:line-through;color:var(--muted)}
.st{display:inline-block;padding:2px 8px;border-radius:999px;font-size:13px;font-weight:600;border:1px solid var(--line);background:#fff;color:var(--ink)}
.st--confirmed,.st--visited{background:#E3F3EF;border-color:#9ED3C6;color:#0A5F59}.st--cancelled,.st--no_show{background:#FBEAEA;border-color:#E9B4B4;color:#8A1C1C}
.st--to_mark,.st--not_confirmed{background:#FFF6E0;border-color:#EBCF8A;color:#6B4A00}
.bk__cancel summary{list-style:none;display:inline-flex}.bk__cancel summary::-webkit-details-marker{display:none}
.bk__cancel[open]{flex-basis:100%}.bk__cancel form{margin-top:8px;display:grid;gap:6px;max-width:460px}.bk__cancel label{display:grid;gap:4px}
.btn--danger{background:var(--danger);color:#fff}.notice{background:#FFF6E0;border:1px solid #EBCF8A;border-radius:var(--r);padding:10px 12px}
.bk__log li{display:flex;flex-wrap:wrap;gap:6px 12px;align-items:center;justify-content:space-between;padding:8px 0;border-top:1px solid var(--line)}
.bk__log li:first-child{border-top:0}
.hdays{display:grid;gap:10px;margin-bottom:var(--s)}.hday{background:#fff;border:1px solid var(--line);border-radius:var(--r);padding:10px 12px;display:grid;gap:8px}
.hday__name{display:flex;justify-content:space-between;align-items:center;gap:10px}.hday__name .check{margin:0}
.hday__times{display:flex;flex-wrap:wrap;align-items:center;gap:8px}.hday__label{min-width:6.5em;color:var(--muted);font-size:15px}
input.hm{width:5.2em;text-align:center;font-variant-numeric:tabular-nums}
@media(min-width:900px){.hday{grid-template-columns:11em 1fr 1fr;align-items:center}.hday>.err{grid-column:1/-1}}
.hday:has(.hclosed input:checked) .hday__times{display:none}.hday:has(.hclosed input:checked){background:var(--bg)}
form:has(#break_same:checked) .hbreak{display:none}form:has(#break_same:not(:checked)) .hsame{display:none}
@media(min-width:900px){form:has(#break_same:checked) .hday{grid-template-columns:11em 1fr}}
.hsame{margin:8px 0 0}.hoffs{display:grid;gap:10px}.hoff{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:end;background:#fff;
border:1px solid var(--line);border-radius:var(--r);padding:10px 12px}.hoff label{display:grid;gap:4px;font-size:15px}.hoff input[type=date]{width:auto}
.hoff__note{flex:1 1 14em}.hoff--new{border-style:dashed}.hoff .err{flex-basis:100%}.btn--small{min-height:44px;padding:6px 14px;font-size:15px}.preview{max-width:160px;border-radius:var(--r);display:block;margin-bottom:8px}
"""

# The side menu: group titles without nesting, so every page stays one click away.
NAV_GROUPS = [("nav_group_work", ["dashboard", "bookings", "chat", "campaigns"]),
              ("nav_group_site", ["profile", "contacts", "hours", "services", "media"]),
              ("nav_group_settings", ["appearance", "prices"])]
SECTIONS = [s for _, items in NAV_GROUPS for s in items]
MENU_ICON = ('<svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M4 6h16M4 12h16M4 18h16" '
             'stroke="currentColor" stroke-width="2.2" stroke-linecap="round" fill="none"/></svg>')


def href(section: str) -> str:
    return "/admin/" if section == "dashboard" else f"/admin/{section}"


def nav(t, active: str, idp: str) -> str:
    """The grouped menu. `idp` keeps ids unique when the menu appears twice (side bar and phone menu)."""
    parts = []
    for key, items in NAV_GROUPS:
        links = "".join(f'<li><a href="{href(s)}"{" aria-current=page" if s == active else ""}>{e(t("nav_" + s))}</a></li>'
                        for s in items)
        parts.append(f'<p class="nav__title" id="{idp}-{key}">{e(t(key))}</p><ul aria-labelledby="{idp}-{key}">{links}</ul>')
    return f'<nav class="nav" aria-label="{e(t("menu_label"))}">{"".join(parts)}</nav>'


def lang_switch(t, *, langs: list[tuple[str, str]], current: str, here: str, csrf: str) -> str:
    """TK / RU / EN for the panel: a POST form (CSRF) that saves owner_language and comes back to this page."""
    if len(langs) < 2:
        return ""
    buttons = "".join(f'<button type="submit" name="lang" value="{e(code)}" lang="{e(code)}" aria-label="{e(name)}"'
                      f'{" aria-current=true" if code == current else ""}>{e(code.upper())}</button>' for code, name in langs)
    return (f'<form class="langsw" method="post" action="/admin/language" role="group" aria-label="{e(t("panel_language"))}">'
            f'<input type="hidden" name="csrf" value="{e(csrf)}"><input type="hidden" name="back" value="{e(here)}">'
            f'<span class="langsw__label" aria-hidden="true">{e(t("panel_language"))}</span>{buttons}</form>')


def _attr_err(name: str, errors: Errors) -> str:
    return f' aria-invalid="true" aria-describedby="err-{e(name)}"' if name in errors else ""


def _err(name: str, errors: Errors, t) -> str:
    return f'<span class="err" id="err-{e(name)}">{e(t("err_" + errors[name]))}</span>' if name in errors else ""


def field(t, name: str, label: str, value: str, errors: Errors, kind: str = "text", hint: str | None = None, extra: str = "") -> str:
    tag = (f'<textarea id="{e(name)}" name="{e(name)}"{_attr_err(name, errors)}{extra}>{e(value)}</textarea>' if kind == "textarea"
           else f'<input type="{kind}" id="{e(name)}" name="{e(name)}" value="{e(value)}"{_attr_err(name, errors)}{extra}>')
    return (f'<div class="field"><label for="{e(name)}">{e(label)}</label>{tag}'
            f'{f"<span class=hint>{e(hint)}</span>" if hint else ""}{_err(name, errors, t)}</div>')


def tri(t, prefix: str, label: str, langs: list[str], get: Get, errors: Errors, textarea: bool = False, hint: str | None = None) -> str:
    rows = []
    for lang in langs:
        name = f"{prefix}_{lang}"
        tag = (f'<textarea id="{name}" name="{name}"{_attr_err(name, errors)}>{e(get(name, ""))}</textarea>' if textarea
               else f'<input type="text" id="{name}" name="{name}" value="{e(get(name, ""))}"{_attr_err(name, errors)}>')
        rows.append(f'<div class="lang" data-lang="{lang}"><span>{lang.upper()}</span><div>{tag}{_err(name, errors, t)}</div></div>')
    return (f'<fieldset class="field" style="border:0;padding:0;margin:0 0 14px"><legend class="legend">{e(label)}</legend>'
            f'<div class="langs">{"".join(rows)}</div>{f"<span class=hint>{e(hint)}</span>" if hint else ""}</fieldset>')


SAVE_NOTE = "<!--save-note-->"      # layout() puts the page's saved / error message here too, next to the Save button


def form(action: str, csrf: str, body: str, t, multipart: bool = False, submit: str | None = None, tabs: str = "") -> str:
    enc = ' enctype="multipart/form-data"' if multipart else ""
    return (f'<form method="post" action="{e(action)}"{enc} data-dirty><input type="hidden" name="csrf" value="{e(csrf)}">'
            f'<button type="submit" class="vh" tabindex="-1" aria-hidden="true">{e(submit or t("save"))}</button>{tabs}{body}'
            f'<div class="sticky"><button class="btn btn--primary" type="submit">{e(submit or t("save"))}</button>{SAVE_NOTE}</div></form>')


def lang_tabs(t, langs: list[str], main: str, empty: dict[str, int], active: str | None = None) -> str:
    """One tab row above a form's translatable fields. Every language stays in the form, so it posts without JavaScript;
    admin.js only shows one language at a time (without it, all stay visible). Each tab says, in words, how many fields
    are still empty in that language; a non-main language can copy the main language into its empty fields."""
    if len(langs) < 2:
        return ""
    tabs, copies = [], []
    for lang in langs:
        n = empty.get(lang, 0)
        note = t("lang_main") if lang == main else (t("lang_empty").replace("{n}", str(n)) if n else t("lang_full"))
        tabs.append(f'<button type="button" class="ltab" data-tab="{e(lang)}" lang="{e(lang)}" aria-pressed="false">'
                    f'<span class="ltab__code">{e(lang.upper())}</span><span class="ltab__note">{e(note)}</span></button>')
        if lang != main and n:
            copies.append(f'<button type="submit" name="copy_lang" value="{e(lang)}" formnovalidate data-copy="{e(lang)}" '
                          f'class="btn btn--secondary btn--small">{e(t("lang_copy").replace("{lang}", lang.upper()).replace("{main}", main.upper()))}</button>')
    return (f'<div class="ltabs" data-ltabs data-main="{e(main)}" data-active="{e(active or main)}">'
            f'<div class="ltabs__row" role="group" aria-label="{e(t("lang_tabs"))}">{"".join(tabs)}</div>'
            f'{f"<div class=ltabs__copy>{chr(10).join(copies)}</div>" if copies else ""}'
            f'<p class="hint">{e(t("lang_hint").replace("{main}", main.upper()))}</p></div>')


def flash_message(flash: tuple[str, str] | None, body: str) -> tuple[str, str]:
    """The saved / error message at the top of the page (announced: role=status for "saved", role=alert for errors) and,
    silently, next to the Save button. On an error the first invalid field gets autofocus, so the cursor is there
    without any script."""
    body = body.replace(SAVE_NOTE, "", 1) if not flash else body
    if not flash:
        return "", body
    kind, text_ = flash
    role = "alert" if kind == "error" else "status"
    top = f'<div class="flash flash--{e(kind)}" role="{role}" id="flash">{e(text_)}</div>'
    body = body.replace(SAVE_NOTE, f'<span class="save-note save-note--{e(kind)}" aria-hidden="true">{e(text_)}</span>', 1)
    if kind == "error":
        body = body.replace(' aria-invalid="true"', ' aria-invalid="true" autofocus', 1)
    return top, body


def layout(t, *, doctor: str, active: str, body: str, csrf: str, flash: tuple[str, str] | None = None, lang: str = "en",
           langs: list[tuple[str, str]] | None = None) -> str:
    """Header (doctor, panel language, site, log out), the grouped menu (side bar from 900 px, a sticky "Menu" bar
    below that, which opens without JavaScript), and the page."""
    msg, body = flash_message(flash, body)
    here = e(t("nav_" + active))
    switch = lang_switch(t, langs=langs or [], current=lang, here=href(active), csrf=csrf)
    return f"""<!doctype html><html lang="{e(lang)}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>{e(t("title"))}: {here}</title><style>{CSS}</style>
<script src="/admin/admin.js" defer></script><script src="/admin/dirty.js" defer></script></head><body>
<header class="top"><div class="top__row"><span class="top__name">{e(doctor)}</span><div class="top__tools">{switch}
<a class="btn btn--secondary btn--small" href="/" target="_blank" rel="noopener">{e(t("view_site"))}</a>
<form method="post" action="/admin/logout"><input type="hidden" name="csrf" value="{e(csrf)}"><button class="btn btn--secondary btn--small">{e(t("logout"))}</button></form></div></div></header>
<div class="mbar"><details><summary><span class="mbar__here">{here}</span><span class="mbar__btn">{MENU_ICON}{e(t("menu"))}</span></summary>
{nav(t, active, "m")}</details></div>
<div class="shell"><aside class="side">{nav(t, active, "s")}</aside>
<main><h1>{here}</h1>{msg}{body}</main></div></body></html>"""


def message_page(t, text: str, lang: str = "en") -> str:
    return f"""<!doctype html><html lang="{e(lang)}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>{e(t("title"))}</title><style>{CSS}</style></head><body><main><div class="card"><p>{e(text)}</p></div></main></body></html>"""


# ---------- pages ----------
QUESTION_CHARS = 220


def _day(d, weekdays: list[str]) -> str:
    return f"{weekdays[d.weekday()]} {d:%d.%m}"


def dashboard(t, data: dict, *, plan: str, health: dict | None, versions: int, csrf: str, now, weekdays: list[str], bot: str = "") -> str:
    """The Overview: today, questions waiting for the doctor, the last 30 days, then plan and versions (small).
    `data` comes from bot.web.overview: numbers read from the database only."""
    camp = f'<a href="/admin/campaigns">{e(t("ov_share_ad"))}</a>'
    # ---- today ----
    if not data["has_db"]:
        today = f'<p class="hint">{e(t("ov_no_db"))}</p>'
    else:
        if data["today"]:
            rows = "".join(f'<li><b class="ov__time">{e(r["time"])}</b><span>{e(r["service"])} <span class="hint">{e(r["name"])}</span></span></li>'
                           for r in data["today"])
            today = f'<ul class="ov__list">{rows}</ul>'
        else:
            today = f'<p class="ov__empty">{e(t("ov_no_bookings"))} {camp}</p>'
        nf = data["next_free"]
        if nf:
            when = f'{_day(nf["at"], weekdays)}, {nf["at"]:%H:%M}' if nf["at"].date() != now.date() else f'{e(t("ov_today_word"))}, {nf["at"]:%H:%M}'
            today += f'<p class="ov__next">{e(t("ov_next_free"))} <b>{e(when)}</b> <span class="hint">({e(nf["service"])})</span></p>'
        else:
            today += f'<p class="ov__next">{e(t("ov_no_free"))} <a href="/admin/hours">{e(t("ov_check_hours"))}</a></p>'
    sec_today = (f'<section class="card ov" aria-labelledby="ov-today"><h2 id="ov-today">{e(t("ov_today"))}'
                 f' <span class="hint">{e(_day(now.date(), weekdays))}</span></h2>{today}</section>')
    # ---- waiting for you ----
    n = data["questions_total"]
    if not data["has_db"]:
        wait = f'<p class="hint">{e(t("ov_no_db"))}</p>'
    elif not n:
        wait = f'<p class="ov__empty">{e(t("ov_no_questions"))} <a href="/admin/chat">{e(t("ov_chat_settings"))}</a></p>'
    else:
        items = []
        for q in data["questions"]:
            txt = q["text"] if len(q["text"]) <= QUESTION_CHARS else q["text"][:QUESTION_CHARS].rstrip() + "…"
            phone = (f' · <a href="tel:{e(q["phone"])}">{e(q["phone"])}</a>' if q["phone"] else "")
            items.append(f'<li><span class="hint">{e(_day(q["at"].date(), weekdays))} {q["at"]:%H:%M} · '
                         f'{e(t("ov_ch_" + q["channel"]) if q["channel"] in ("telegram", "webchat") else q["channel"])}{phone}</span><p>{e(txt)}</p></li>')
        more = n - len(data["questions"])
        wait = f'<ul class="ov__list ov__list--q">{"".join(items)}</ul>'
        if more > 0:
            wait += f'<p class="hint">{e(t("ov_more").replace("{n}", str(more)))}</p>'
        answer = f'<a class="btn btn--primary" href="https://t.me/{e(bot)}" rel="noopener">{e(t("ov_answer_tg"))}</a>'
        wait += (f'<div class="actions">{answer}</div><p class="hint">{e(t("ov_answer_hint"))}</p>' if bot
                 else f'<p class="hint">{e(t("ov_answer_cmd"))}</p>')
    count = f' <span class="badge">{n}</span>' if n else ""
    sec_wait = (f'<section class="card ov" aria-labelledby="ov-wait"><h2 id="ov-wait">{e(t("ov_waiting"))}{count}</h2>{wait}</section>')
    # ---- last 30 days ----
    p = data["period"]
    if not data["has_db"]:
        last = f'<p class="hint">{e(t("ov_no_db"))}</p>'
    else:
        tiles = [(t("ov_web_chats"), p["visitors"]), (t("ov_questions"), p["questions"]), (t("ov_bookings"), p["bookings"]), (t("ov_visits"), p["visits"])]
        last = ('<div class="stats">' + "".join(f'<div class="stat"><span class="hint">{e(k)}</span><b>{v}</b></div>' for k, v in tiles)
                + f'</div><p class="hint">{e(t("ov_period_hint"))}</p>')
        if data["ads"]:
            rows = "".join(f'<tr><th scope="row">{e(a["name"])} <span class="hint">{e(a["code"])}</span></th><td>{a["chats"]}</td>'
                           f'<td>{a["bookings"]}</td><td>{a["visits"]}</td></tr>' for a in data["ads"])
            last += (f'<h3>{e(t("ov_by_ad"))}</h3><div class="ov__scroll"><table class="ov__table"><thead><tr><th scope="col">{e(t("ov_ad"))}</th>'
                     f'<th scope="col">{e(t("ov_chats"))}</th><th scope="col">{e(t("ov_bookings"))}</th><th scope="col">{e(t("ov_visits"))}</th>'
                     f'</tr></thead><tbody>{rows}</tbody></table></div>')
        else:
            last += f'<p class="ov__empty">{e(t("ov_no_ads"))} <a href="/admin/campaigns">{e(t("ov_make_ad"))}</a></p>'
    sec_last = (f'<section class="card ov" aria-labelledby="ov-last"><h2 id="ov-last">{e(t("ov_last").replace("{n}", str(p["days"])))}</h2>{last}</section>')
    # ---- plan and versions, small ----
    facts = [(t("plan_label"), plan.capitalize())]
    if health:
        facts.append((t("status_label"), str(health.get("status", "?"))))
    facts.append((t("versions"), str(versions)))
    small = " · ".join(f'{e(k)}: <b>{e(v)}</b>' for k, v in facts)
    undo = (f'<form method="post" action="/admin/undo"><input type="hidden" name="csrf" value="{e(csrf)}">'
            f'<button class="btn btn--secondary btn--small" {"disabled" if not versions else ""}>{e(t("undo"))}</button></form>')
    foot = f'<footer class="ov__foot"><p class="hint">{small}</p>{undo}</footer>'
    return f'<div class="ov__grid">{sec_today}{sec_wait}</div>{sec_last}{foot}'


def bookings(t, days: list[dict], changes: list[dict], *, first, today, csrf: str, weekdays: list[str], has_db: bool,
             can_edit: bool, reason_max: int) -> str:
    """The Bookings page: days from `first` (today and the next 7 by default), the doctor's actions, recent changes."""
    prev_, next_ = first - timedelta(days=7), first + timedelta(days=7)
    nav = (f'<form class="bk__nav" method="get" action="/admin/bookings">'
           f'<a class="btn btn--secondary btn--small" href="/admin/bookings?from={prev_.isoformat()}">{e(t("bk_prev"))}</a>'
           f'<label class="bk__pick">{e(t("bk_from"))} <input type="date" name="from" value="{first.isoformat()}"></label>'
           f'<button class="btn btn--secondary btn--small">{e(t("bk_show"))}</button>'
           + (f'<a class="btn btn--secondary btn--small" href="/admin/bookings">{e(t("bk_today"))}</a>' if first != today else "")
           + f'<a class="btn btn--secondary btn--small" href="/admin/bookings?from={next_.isoformat()}">{e(t("bk_next"))}</a></form>')
    if not has_db:
        return nav + f'<p class="card hint">{e(t("ov_no_db"))}</p>'
    out = [nav]
    if not can_edit:
        out.append(f'<p class="notice" role="note">{e(t("bk_read_only"))}</p>')
    back = f'<input type="hidden" name="csrf" value="{e(csrf)}"><input type="hidden" name="from" value="{first.isoformat()}">'
    for d in days:
        day = d["day"]
        label = _day(day, weekdays) + (f' · {t("bk_today_word")}' if day == today else "")
        head = f'<h2>{e(label)}' + (f' <span class="st st--cancelled">{e(t("bk_closed_day"))}</span>' if d["closed"] else "") + "</h2>"
        if not d["items"]:
            out.append(f'<section class="card bk__day bk__day--empty">{head}<p class="hint">{e(t("bk_none"))}</p></section>')
            continue
        items = []
        for r in d["items"]:
            src = e(t("ov_ch_" + r["channel"]) if r["channel"] in ("telegram", "webchat") else (r["channel"] or "—"))
            if r["campaign"]:
                src += f' · {e(t("bk_ad"))} <b>{e(r["campaign"])}</b>'
            acts = []
            for a in r["actions"]:
                hidden = f'{back}<input type="hidden" name="appt" value="{r["id"]}"><input type="hidden" name="do" value="{a}">'
                if a == "cancel":
                    acts.append(f'<details class="bk__cancel"><summary class="btn btn--secondary btn--small">{e(t("bk_cancel"))}</summary>'
                                f'<form method="post" action="/admin/bookings/action">{hidden}'
                                f'<label>{e(t("bk_reason"))}<input type="text" name="reason" maxlength="{reason_max}" '
                                f'placeholder="{e(t("bk_reason_example"))}"></label><p class="hint">{e(t("bk_reason_hint"))}</p>'
                                f'<button class="btn btn--danger btn--small">{e(t("bk_cancel_send"))}</button></form></details>')
                else:
                    style = "primary" if a in ("confirm", "visited") else "secondary"
                    acts.append(f'<form method="post" action="/admin/bookings/action">{hidden}'
                                f'<button class="btn btn--{style} btn--small">{e(t("bk_do_" + a))}</button></form>')
            phone = f' · <a href="tel:{e(r["phone"])}">{e(r["phone"])}</a>' if r["phone"] else ""
            items.append(f'<li class="bk bk--{r["status"]}" id="b{r["id"]}"><div class="bk__head"><b class="ov__time">{e(r["time"])}–{e(r["end"])}</b>'
                         f'<span class="st st--{r["status"]}">{e(t("bk_st_" + r["status"]))}</span></div>'
                         f'<p class="bk__who"><b>{e(r["name"])}</b>{phone}</p><p class="bk__what">{e(r["service"])}</p>'
                         f'<p class="hint">{e(t("bk_source"))}: {src}</p>'
                         + (f'<div class="actions">{"".join(acts)}</div>' if acts else "") + "</li>")
        out.append(f'<section class="card bk__day">{head}<ul class="bk__list">{"".join(items)}</ul></section>')
    if changes:
        rows = []
        for ch in changes:
            what = f'{_day(ch["start"].date(), weekdays)} {ch["start"]:%H:%M} · {ch["name"]} · {ch["service"]}'
            reason = f'<br><span class="hint">{e(t("bk_reason"))}: {e(ch["reason"])}</span>' if ch["reason"] else ""
            state = (f'<span class="hint">{e(t("bk_undone"))}</span>' if ch["undone"] else
                     f'<form method="post" action="/admin/bookings/undo">{back}<input type="hidden" name="change" value="{ch["id"]}">'
                     f'<button class="btn btn--secondary btn--small">{e(t("bk_undo"))}</button></form>' if ch["can_undo"] else "")
            rows.append(f'<li><div><span class="hint">{e(_day(ch["at"].date(), weekdays))} {ch["at"]:%H:%M}</span> '
                        f'<b>{e(t("bk_did_" + ch["action"]))}</b>: {e(what)}{reason}</div>{state}</li>')
        out.append(f'<section class="card"><h2>{e(t("bk_changes"))}</h2><p class="hint">{e(t("bk_changes_hint"))}</p>'
                   f'<ul class="bk__log">{"".join(rows)}</ul></section>')
    return "".join(out)


def list_item(t, *, i: int, n: int, anchor: str, title: str, meta: str, body: str, open_: bool) -> str:
    """One row of an editable list (services, education): collapsed it shows the name left, price or year right and
    the arrow at the end; open it has the fields and Move up / Move down / Remove. The buttons submit the page's own
    form, so they work without JavaScript and keep what was typed in the other rows."""
    def tool(kind: str, label: str, disabled: bool = False) -> str:
        return (f'<button class="btn btn--secondary btn--small" type="submit" name="list_op" value="{kind}:{i}" formnovalidate'
                f' aria-label="{e(label)}: {e(title)}"{" disabled" if disabled else ""}>{e(label)}</button>')
    tools = (tool("up", t("list_up"), i == 0) + tool("down", t("list_down"), i == n - 1)
             + tool("remove", t("list_remove")).replace("btn--secondary", "btn--danger-soft"))
    return (f'<details class="item" id="{e(anchor)}"{" open" if open_ else ""}><summary><span class="item__name">{e(title)}</span>'
            f'<span class="item__meta">{e(meta)}</span></summary><div class="item__body">{body}'
            f'<div class="item__tools" role="group" aria-label="{e(t("list_tools"))}">{tools}</div></div></details>')


def add_button(label: str) -> str:
    return (f'<button class="btn btn--secondary item__add" type="submit" name="list_op" value="add" formnovalidate>'
            f'<span aria-hidden="true">+</span> {e(label)}</button>')


def _first(texts: dict, langs: list[str]) -> str:
    return next((str(texts.get(x) or "").strip() for x in langs if str(texts.get(x) or "").strip()), "")


def profile(t, langs: list[str], get: Get, getall: Callable[[str], list], errors: Errors, csrf: str, tabs: str = "",
            add: bool = False, opened: int | None = None) -> str:
    years = getall("edu_year")
    texts = {lang: getall(f"edu_text_{lang}") for lang in langs}
    n = max([len(years)] + [len(v) for v in texts.values()])
    if add:
        n += 1
    edu = []
    for i in range(n):
        y = years[i] if i < len(years) else ""
        row = {lang: texts[lang][i] if i < len(texts[lang]) else "" for lang in langs}
        cells = "".join(f'<div class="lang" data-lang="{lang}"><span>{lang.upper()}</span><input type="text" name="edu_text_{lang}" '
                        f'value="{e(row[lang])}" aria-label="{e(t("edu_text"))} {lang}"></div>' for lang in langs)
        body = (f'<div class="field"><label>{e(t("edu_year"))}<input type="number" name="edu_year" value="{e(y)}" '
                f'min="1950" max="2100"{_attr_err(f"edu_year_{i}", errors)}></label>{_err(f"edu_year_{i}", errors, t)}</div>'
                f'<div class="langs">{cells}</div>{_err(f"edu_text_{i}", errors, t)}')
        new = add and i == n - 1
        mine = f"edu_year_{i}" in errors or f"edu_text_{i}" in errors
        edu.append(list_item(t, i=i, n=n, anchor=f"edu-{i}", title=_first(row, langs) or t("edu_new"), meta=str(y or ""),
                             body=body, open_=new or mine or opened == i))
    body = (tri(t, "name", t("name"), langs, get, errors)
            + tri(t, "title", t("title_field"), langs, get, errors, hint=t("title_hint"))
            + field(t, "since", t("since"), get("since", ""), errors, kind="number", extra=' min="1950" max="2100"')
            + tri(t, "bio", t("bio"), langs, get, errors, textarea=True)
            + f'<h2>{e(t("education"))}</h2>'
            + (f'<div class="items">{"".join(edu)}</div>' if edu else f'<p class="hint">{e(t("edu_none"))}</p>')
            + add_button(t("edu_add")))
    return form("/admin/profile", csrf, body, t, tabs=tabs)


def contacts(t, langs: list[str], get: Get, errors: Errors, csrf: str, tabs: str = "") -> str:
    body = (field(t, "phone", t("phone"), get("phone", ""), errors, kind="tel")
            + tri(t, "address", t("address"), langs, get, errors)
            + field(t, "map_url", t("map_url"), get("map_url", ""), errors, kind="url")
            + field(t, "telegram_bot_username", t("bot_username"), get("telegram_bot_username", ""), errors, hint=t("bot_hint")))
    return form("/admin/contacts", csrf, body, t, tabs=tabs)


HM_ATTRS = ' inputmode="numeric" pattern="([01]?[0-9]|2[0-3])[:.]?[0-5][0-9]" maxlength="5" placeholder="hh:mm" autocomplete="off"'


def hm_input(name: str, value: str, label: str, errors: Errors, err_key: str | None = None) -> str:
    """A 24-hour time as a text field: browsers never show AM/PM in it, whatever their locale (the server checks it)."""
    return (f'<input type="text" class="hm" name="{e(name)}" id="{e(name)}" value="{e(value)}" aria-label="{e(label)}"{HM_ATTRS}'
            f'{_attr_err(err_key or name, errors)}>')


def hours(t, weekdays: list[str], get: Get, errors: Errors, csrf: str, days_off: list[dict] | None = None) -> str:
    """Opening hours per day, breaks (one for every day or per day) and days off. Closed days and the per-day break
    fields are hidden with CSS (:has) only; without it everything stays visible and still works."""
    same = bool(get("break_same", ""))
    days = []
    for i, d in enumerate(DAYS):
        closed = bool(get(f"{d}_closed", ""))
        name = weekdays[i]
        days.append(
            f'<div class="hday"><div class="hday__name"><b>{e(name)}</b>'
            f'<label class="check hclosed"><input type="checkbox" name="{d}_closed"{" checked" if closed else ""}>{e(t("closed_day"))}</label></div>'
            f'<div class="hday__times"><span class="hday__label">{e(t("hours_label"))}</span>'
            + hm_input(f"{d}_open", get(f"{d}_open", ""), f"{name} {t('open')}", errors) + '<span aria-hidden="true">–</span>'
            + hm_input(f"{d}_close", get(f"{d}_close", ""), f"{name} {t('close')}", errors, f"{d}_open") + "</div>"
            f'<div class="hday__times hbreak"><span class="hday__label">{e(t("break_label"))}</span>'
            + hm_input(f"{d}_break_start", get(f"{d}_break_start", ""), f"{name} {t('break_title')} {t('break_start')}", errors)
            + '<span aria-hidden="true">–</span>'
            + hm_input(f"{d}_break_end", get(f"{d}_break_end", ""), f"{name} {t('break_title')} {t('break_end')}", errors, f"{d}_break_start")
            + f"</div>{_err(f'{d}_open', errors, t)}{_err(f'{d}_break_start', errors, t)}</div>")
    same_box = (f'<label class="check"><input type="checkbox" id="break_same" name="break_same"{" checked" if same else ""}>'
                f'{e(t("break_same"))}</label>'
                f'<div class="hsame"><div class="hday__times"><span class="hday__label">{e(t("break_label"))}</span>'
                + hm_input("break_start", get("break_start", ""), f"{t('break_title')} {t('break_start')}", errors)
                + '<span aria-hidden="true">–</span>'
                + hm_input("break_end", get("break_end", ""), f"{t('break_title')} {t('break_end')}", errors, "break_start")
                + f'</div>{_err("break_start", errors, t)}<p class="hint">{e(t("break_same_hint"))}</p></div>')
    rows = list(days_off or [])
    offs = []
    for i, r in enumerate(rows + [{"from": "", "to": "", "note": "", "remove": False}]):
        new = i == len(rows)
        offs.append(
            f'<div class="hoff{" hoff--new" if new else ""}"><label>{e(t("off_from"))}<input type="date" name="off_from" value="{e(r["from"])}"'
            f'{_attr_err(f"off_{i}", errors)}></label>'
            f'<label>{e(t("off_to"))}<input type="date" name="off_to" value="{e(r["to"])}"></label>'
            f'<label class="hoff__note">{e(t("off_note"))}<input type="text" name="off_note" maxlength="80" value="{e(r["note"])}" '
            f'placeholder="{e(t("off_note_example"))}"></label>'
            + ("" if new else f'<label class="check"><input type="checkbox" name="off_remove" value="{i}"{" checked" if r.get("remove") else ""}>'
                              f'{e(t("off_remove"))}</label>')
            + f'{_err(f"off_{i}", errors, t)}</div>')
    body = (f'<p class="hint">{e(t("hours_hint"))}</p><div class="hdays">{"".join(days)}</div>'
            f'<h2>{e(t("break_title"))}</h2>{same_box}'
            f'<h2>{e(t("days_off"))}</h2><p class="hint">{e(t("days_off_hint"))}</p><div class="hoffs">{"".join(offs)}</div>')
    return form("/admin/hours", csrf, body, t)


def services(t, langs: list[str], rows: list[dict], base_currency: str, errors: Errors, csrf: str, tabs: str = "",
             add: bool = False, opened: int | None = None) -> str:
    """rows: [{id, price, duration, name: {lang}, description: {lang}, open: bool}]; `add` shows one empty row at the end."""
    rows = rows + ([{"id": "", "price": "", "duration": "30", "name": {}, "description": {}, "open": True}] if add else [])
    out = []
    for i, r in enumerate(rows):
        row_errors = [k for k in errors if k.endswith(f"_{i}")]
        names = "".join(f'<div class="lang" data-lang="{lang}"><span>{lang.upper()}</span><input type="text" name="name_{lang}" value="{e(r["name"].get(lang, ""))}" '
                        f'aria-label="{e(t("service_name"))} {lang}"></div>' for lang in langs)
        descs = "".join(f'<div class="lang" data-lang="{lang}"><span>{lang.upper()}</span><textarea name="desc_{lang}" aria-label="{e(t("description"))} {lang}">'
                        f'{e(r["description"].get(lang, ""))}</textarea></div>' for lang in langs)
        body = (f'<div class="row3"><label class="field">{e(t("service_id"))}<input type="text" name="service_id" value="{e(r["id"])}"'
                f'{_attr_err(f"service_id_{i}", errors)}></label>'
                f'<label class="field">{e(t("price"))} ({e(base_currency)})<input type="text" inputmode="decimal" name="price" value="{e(r["price"])}"'
                f'{_attr_err(f"price_{i}", errors)}></label>'
                f'<label class="field">{e(t("duration"))}<input type="number" step="5" min="5" max="600" name="duration" value="{e(r["duration"])}"'
                f'{_attr_err(f"duration_{i}", errors)}></label></div>'
                + "".join(_err(k, errors, t) for k in row_errors)
                + f'<p class="legend">{e(t("service_name"))}</p><div class="langs">{names}</div>'
                f'<p class="legend">{e(t("description"))}</p><div class="langs">{descs}</div>')
        price = f'{r["price"]} {base_currency}' if str(r["price"]).strip() else ""
        out.append(list_item(t, i=i, n=len(rows), anchor=f"svc-{i}", title=_first(r["name"], langs) or r["id"] or t("add_service"),
                             meta=price, body=body, open_=bool(row_errors) or (add and i == len(rows) - 1) or opened == i))
    reset = (f'<form method="post" action="/admin/services"><input type="hidden" name="csrf" value="{e(csrf)}"><input type="hidden" name="reset" value="1">'
             f'<p class="hint">{e(t("reset_hint"))}</p><button class="btn btn--secondary btn--small">{e(t("reset_services"))}</button></form>')
    body = f'<div class="items">{"".join(out)}</div>' + add_button(t("svc_add"))
    return form("/admin/services", csrf, body, t, tabs=tabs) + f'<div class="card">{reset}</div>'


def appearance(t, *, profession: str, specialty: str, theme: str, langs: list[str], available: list[str],
               default_language: str, names: dict[str, str], owner_lang: str, errors: Errors, csrf: str) -> str:
    owners = "".join(f'<option value="{e(l)}"{" selected" if l == owner_lang else ""}>{e(names.get(l, l))}</option>' for l in available)
    specs = "".join(f'<option value="{e(s)}"{" selected" if s == specialty else ""}>{e(load_preset(profession, s)["title"].get(owner_lang, s))}</option>'
                    for s in list_specialties(profession))
    themes = "".join(f'<label class="check"><input type="radio" name="theme" value="{th}"{" checked" if th == theme else ""}>{e(t("theme_" + th))}</label>'
                     for th in THEMES)
    lang_boxes = "".join(f'<label class="check"><input type="checkbox" name="languages" value="{e(l)}"{" checked" if l in langs else ""}>{e(names.get(l, l))}</label>'
                         for l in available)
    defaults = "".join(f'<option value="{e(l)}"{" selected" if l == default_language else ""}>{e(names.get(l, l))}</option>' for l in available)
    body = (f'<div class="field"><label for="specialty">{e(t("specialty"))}</label><select id="specialty" name="specialty"{_attr_err("specialty", errors)}>{specs}</select>'
            f'<span class="hint">{e(t("specialty_hint"))}</span>{_err("specialty", errors, t)}</div>'
            f'<fieldset class="field" style="border:0;padding:0"><legend class="legend">{e(t("theme"))}</legend>{themes}{_err("theme", errors, t)}</fieldset>'
            f'<fieldset class="field" style="border:0;padding:0"><legend class="legend">{e(t("languages"))}</legend>{lang_boxes}{_err("languages", errors, t)}</fieldset>'
            f'<div class="field"><label for="default_language">{e(t("default_language"))}</label><select id="default_language" name="default_language">{defaults}</select>'
            f'{_err("default_language", errors, t)}</div>'
            f'<div class="field"><label for="owner_language">{e(t("owner_language"))}</label><select id="owner_language" name="owner_language">{owners}</select>'
            f'{_err("owner_language", errors, t)}</div>')
    return form("/admin/appearance", csrf, body, t)


def prices(t, *, base: str, codes: list[str], get: Get, errors: Errors, csrf: str) -> str:
    body = f'<p class="hint">{e(t("rates_title").replace("{base}", base))}</p>' + "".join(
        field(t, f"rate_{c}", t("rate_hint").replace("{base}", base).replace("{code}", c), get(f"rate_{c}", ""), errors,
              extra=' inputmode="decimal"') for c in codes)
    return form("/admin/prices", csrf, body, t)


def media(t, *, photo: str | None, video: str | None, errors: Errors, csrf: str) -> str:
    def block(kind: str, current: str | None, accept: str) -> str:
        preview = ""
        if current and kind == "photo":
            preview = f'<img class="preview" src="/{e(current)}" alt="">'
        elif current:
            preview = f'<p class="hint">{e(current)}</p>'
        remove = (f'<form method="post" action="/admin/media/remove"><input type="hidden" name="csrf" value="{e(csrf)}">'
                  f'<input type="hidden" name="kind" value="{kind}"><button class="btn btn--secondary btn--small">{e(t("remove_media"))}</button></form>'
                  if current else "")
        upload = form(f"/admin/media/{kind}", csrf,
                      f'<div class="field"><label for="file-{kind}">{e(t(kind))}</label><input type="file" id="file-{kind}" name="file" accept="{accept}" required'
                      f'{_attr_err(kind, errors)}><span class="hint">{e(t(kind + "_hint"))}</span>{_err(kind, errors, t)}</div>',
                      t, multipart=True, submit=t("upload"))
        return f'<div class="card">{preview}{upload}{remove}</div>'
    return block("photo", photo, "image/jpeg,image/png,image/webp") + block("video", video, "video/mp4")


def chat(t, langs: list[str], get: Get, errors: Errors, csrf: str, *, in_plan: bool, tabs: str = "") -> str:
    """Website chat: switch and greeting. The plan note explains why the switch may have no effect."""
    note = "" if in_plan else f'<div class="flash flash--error" role="status">{e(t("chat_not_in_plan"))}</div>'
    checked = " checked" if get("enabled", "") else ""
    body = (note +
            f'<div class="field"><label class="check"><input type="checkbox" name="enabled" value="on"{checked}>{e(t("chat_enabled"))}</label>'
            f'<span class="hint">{e(t("chat_enabled_hint"))}</span></div>' +
            tri(t, "greeting", t("chat_greeting"), langs, get, errors, textarea=True, hint=t("chat_greeting_hint")))
    return form("/admin/chat", csrf, body, t, tabs=tabs)


def campaigns(t, rows: list[dict], services: list[tuple[str, str]], get: Get, errors: Errors, csrf: str) -> str:
    """Ad links: one row per campaign with its website and Telegram links (read-only fields to select and copy; the
    admin page runs no scripts), a remove button, and a form to add one.
    rows: [{code, name, service_name, site, bot}] where bot is None without a Telegram bot."""
    out = [f'<p class="hint">{e(t("camp_intro"))}</p>']
    if not rows:
        out.append(f'<p>{e(t("camp_none"))}</p>')
    for r in rows:
        def link(label: str, url: str, key: str) -> str:
            return (f'<div class="field"><label for="{e(key)}">{e(label)}</label>'
                    f'<input type="text" id="{e(key)}" value="{e(url)}" readonly></div>')
        links = link(t("camp_site_link"), r["site"], f'site-{r["code"]}')
        links += link(t("camp_bot_link"), r["bot"], f'bot-{r["code"]}') if r["bot"] else f'<p class="hint">{e(t("camp_no_bot"))}</p>'
        out.append(
            f'<div class="card"><h2>{e(r["name"])} <small>[{e(r["code"])}]</small></h2>'
            + (f'<p class="hint">{e(t("camp_service"))}: {e(r["service_name"])}</p>' if r["service_name"] else "")
            + links + f'<p class="hint">{e(t("camp_copy_hint"))}</p>'
            f'<form method="post" action="/admin/campaigns"><input type="hidden" name="csrf" value="{e(csrf)}">'
            f'<input type="hidden" name="remove" value="{e(r["code"])}">'
            f'<button class="btn btn--secondary btn--small">{e(t("camp_remove"))}</button></form></div>')
    options = f'<option value="">{e(t("camp_service_any"))}</option>' + "".join(
        f'<option value="{e(sid)}"{" selected" if get("service") == sid else ""}>{e(name)}</option>' for sid, name in services)
    add = (field(t, "code", t("camp_code"), get("code", ""), errors, hint=t("camp_code_hint"), extra=' maxlength="16" autocomplete="off"')
           + field(t, "name", t("camp_name"), get("name", ""), errors, hint=t("camp_name_hint"), extra=' maxlength="60"')
           + f'<div class="field"><label for="service">{e(t("camp_service"))}</label><select id="service" name="service">{options}</select>'
           f'<span class="hint">{e(t("camp_service_hint"))}</span>{_err("service", errors, t)}</div>')
    return "".join(out) + f'<h2>{e(t("camp_add"))}</h2>' + form("/admin/campaigns", csrf, add, t, submit=t("camp_add"))
