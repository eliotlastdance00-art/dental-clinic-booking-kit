"""Admin pages as pure functions: data in, escaped HTML out (no framework, no I/O).

Every page gets `t` (admin texts in the doctor's language), `csrf` and a `get(name, default)` reader for field
values, so a page re-rendered after a validation error shows what the doctor typed, with the errors next to it."""
from __future__ import annotations

from datetime import date, timedelta
from html import escape as _escape
from typing import Callable

from ..config import DAYS, list_specialties, load_preset
from ..admin.forms import THEMES
from ..core.plans import GRACE_DAYS

def e(value) -> str:
    """Escape any value (numbers included) for HTML text and attributes."""
    return _escape(str(value))


Get = Callable[[str, str], str]
Errors = dict[str, str]

CSS = """
/* One standard for every page:
   1. the label is always above its field, the hint and the error always below it (.field, .lang);
   2. only things you type in or press have a box; sections are a heading, space and a thin line (.card);
   3. a field is as wide as its content needs (.field--xs / --s / --m, otherwise the text column). */
:root{--bg:#fff;--tint:#F2F6F7;--ink:#17202B;--muted:#5B6878;--primary:#0E7C74;--primary-strong:#0A5F59;--primary-soft:#DDEFEC;--line:#DDE4E9;
--control:#6B7787;--danger:#B42318;--danger-soft:#FEF3F2;--ok:#067647;--ok-soft:#ECFDF3;--r:8px;--s:16px;--col:640px}
*{box-sizing:border-box}[hidden]{display:none!important}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
a{color:var(--primary)}:focus-visible{outline:3px solid var(--primary);outline-offset:2px}
h1{font-size:28px;line-height:1.2;margin:0 0 24px}h2{font-size:20px;line-height:1.3;margin:0 0 12px}h3{font-size:16px;margin:24px 0 8px}
p{margin:0 0 12px}.hint{color:var(--muted);font-size:14px}.err{color:var(--danger);font-size:14px;font-weight:600}
/* frame */
html{scroll-padding-top:80px}.top{position:sticky;top:0;z-index:5;height:65px;background:var(--bg);border-bottom:1px solid var(--line)}
.top__row{display:flex;align-items:center;gap:16px;padding:10px 24px}
.top__name{font-weight:700;margin-right:auto;min-width:0;overflow-wrap:anywhere}
.tools{display:flex;flex-wrap:wrap;align-items:center;gap:8px}.tools form{margin:0}
.langsw{display:flex;gap:4px;align-items:center}.langsw__label{font-size:14px;color:var(--muted);margin-right:4px}
.langsw button{min-height:44px;min-width:44px;padding:0 10px;border-radius:var(--r);border:1px solid transparent;background:none;color:var(--ink);font:600 15px system-ui,sans-serif;cursor:pointer}
.langsw button:hover{background:var(--tint)}.langsw button[aria-current=true]{background:var(--primary-soft);color:var(--primary-strong)}
.shell{display:grid;grid-template-columns:248px minmax(0,1fr)}
.side{position:sticky;top:65px;align-self:start;height:calc(100vh - 65px);overflow-y:auto;padding:20px 12px;background:var(--tint);border-right:1px solid var(--line)}
.nav__title{margin:20px 0 4px 12px;font-size:14px;color:var(--muted)}.nav__title:first-child{margin-top:0}
.nav ul{list-style:none;margin:0;padding:0;display:grid;gap:2px}
.nav a{display:flex;align-items:center;min-height:44px;padding:8px 12px;border-radius:var(--r);color:var(--ink);text-decoration:none}
.nav a:hover{background:#E4ECEE}.nav a[aria-current=page]{background:var(--primary-soft);color:var(--primary-strong);font-weight:700}
.mbar{display:none}
main{min-width:0;width:100%;max-width:calc(var(--col) + 96px);padding:32px 48px 48px}.wide{max-width:1056px}
@media (max-width:899.98px){
.top{display:none}.shell{display:block}.side{display:none}main,.wide{max-width:none;padding:20px var(--s) 32px}h1{font-size:24px}
.mbar{display:block;position:sticky;top:0;z-index:5;background:var(--bg);border-bottom:1px solid var(--line)}
.mbar details{margin:0}.mbar summary{display:flex;align-items:center;gap:12px;min-height:56px;padding:4px var(--s);cursor:pointer;list-style:none}
.mbar summary::-webkit-details-marker{display:none}
.mbar__here{font-weight:700;margin-right:auto;min-width:0;overflow-wrap:anywhere}
.mbar__btn{display:inline-flex;align-items:center;gap:8px;min-height:44px;padding:0 14px;border-radius:var(--r);border:1px solid var(--control);font-weight:600}
.mbar details[open] .mbar__btn{background:var(--ink);border-color:var(--ink);color:#fff}
.mbar__panel{padding:12px var(--s) 20px;max-height:calc(100vh - 56px);overflow-y:auto;border-top:1px solid var(--line)}
.mbar .tools{margin-top:16px;padding-top:16px;border-top:1px solid var(--line)}.mbar .langsw{flex-basis:100%}
}
/* fields */
.field,.lang{margin:0 0 24px;min-width:0;max-width:var(--col);border:0;padding:0}
.field>label:not(.check),.lang>label,.legend{display:block;padding:0;margin:0 0 6px;font-weight:600;font-size:15px;line-height:22px}
.lmark{margin-left:4px;color:var(--muted);font-weight:400}
.field>.hint,.field>.err,.lang>.hint,.lang>.err{display:block;margin:6px 0 0}
.field--m>input,.field--m>select{max-width:352px}.field--s>input{max-width:176px}.field--xs>input{max-width:112px}
.hint+.field{margin-top:24px}@media(max-width:480px){.field--m>input,.field--m>select{max-width:none}}
.fields{display:flex;flex-wrap:wrap;gap:0 16px;max-width:var(--col)}.fields>.field{flex:none}.fields>.field--s{width:176px}.fields>.field--xs{width:112px}
input[type=text],input[type=password],input[type=tel],input[type=url],input[type=number],input[type=date],input[type=file],select,textarea{display:block;width:100%;height:44px;padding:8px 12px;
border:1px solid var(--control);border-radius:var(--r);font:inherit;background:#fff;color:var(--ink);-webkit-appearance:none;appearance:none}
input[type=file]{height:auto;padding:9px 12px}textarea{height:auto;min-height:104px;resize:vertical}input[readonly]{background:var(--tint)}
input[type=number]{-moz-appearance:textfield}input::-webkit-inner-spin-button,input::-webkit-outer-spin-button{-webkit-appearance:none;margin:0}
select{padding-right:36px;background:#fff linear-gradient(45deg,transparent 50%,var(--muted) 50%) no-repeat right 18px center/6px 6px;
background-image:linear-gradient(45deg,transparent 50%,var(--muted) 50%),linear-gradient(-45deg,transparent 50%,var(--muted) 50%);background-position:right 19px center,right 13px center}
[aria-invalid=true]{border-color:var(--danger)!important;box-shadow:0 0 0 1px var(--danger)}
.check{display:flex;gap:10px;align-items:center;min-height:44px;font-weight:400;cursor:pointer}.check input{flex:none;width:20px;height:20px;margin:0;accent-color:var(--primary)}
/* buttons */
.btn{display:inline-flex;align-items:center;justify-content:center;min-height:44px;padding:0 18px;border-radius:var(--r);border:1px solid transparent;
font:600 16px system-ui,sans-serif;cursor:pointer;text-decoration:none}.btn--small{padding:0 14px;font-size:15px}
.btn--primary{background:var(--primary);color:#fff}.btn--primary:hover{background:var(--primary-strong)}
.btn--secondary{background:#fff;color:var(--ink);border-color:var(--control)}.btn--secondary:hover{background:var(--tint)}
.btn--danger{background:var(--danger);color:#fff}.btn--danger-soft{background:#fff;color:var(--danger);border-color:var(--danger)}.btn--danger-soft:hover{background:var(--danger-soft)}
.btn[disabled]{opacity:.45;cursor:not-allowed}.actions{display:flex;flex-wrap:wrap;gap:8px;align-items:center}.actions form{margin:0}
.sticky{position:sticky;bottom:0;z-index:4;max-width:var(--col);background:var(--bg);padding:12px 0;border-top:1px solid var(--line);display:flex;flex-wrap:wrap;gap:8px 16px;align-items:center}
.card .sticky{position:static;border:0;padding:0}.save-note{font-weight:600;font-size:15px}.save-note--ok{color:var(--ok)}.save-note--error{color:var(--danger)}
/* sections and messages */
.card{max-width:var(--col);padding:24px 0;border-top:1px solid var(--line)}.wide .card{max-width:none}h1+.card,.flash+.card{border-top:0;padding-top:0}.card>:last-child{margin-bottom:0}
form>h2{padding-top:24px;border-top:1px solid var(--line);max-width:var(--col)}
.flash,.notice,.undo-bar{max-width:var(--col);padding:12px var(--s);border-radius:var(--r);margin-bottom:24px}.flash{font-weight:600}.wide .flash,.wide .notice{max-width:none}
.flash--ok,.undo-bar{background:var(--ok-soft);color:var(--ok)}.flash--error{background:var(--danger-soft);color:var(--danger)}.notice{background:#FFF6E0}.notice p{margin:0}
.outside{max-width:480px;margin:0 auto}.outside form{margin-bottom:24px}.outside .field{width:100%;max-width:none}
.undo-bar{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center;justify-content:space-between}
.vh{position:absolute!important;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap;border:0;padding:0}
.preview{max-width:160px;border-radius:var(--r);display:block;margin-bottom:16px}
/* language tabs */
.ltabs{max-width:var(--col);margin-bottom:24px}.ltabs__row{display:flex;gap:4px;border-bottom:1px solid var(--line);margin-bottom:10px}
.ltab{min-height:52px;padding:6px 14px;border:0;border-bottom:3px solid transparent;margin-bottom:-1px;background:none;color:var(--ink);font:inherit;cursor:pointer;text-align:left}
.ltab:hover{background:var(--tint)}.ltab__code{display:block;font-weight:700;font-size:15px;line-height:20px}.ltab__note{display:block;font-size:13px;line-height:18px;color:var(--muted)}
.ltab[aria-pressed=true]{border-bottom-color:var(--primary)}.ltab[aria-pressed=true] .ltab__code{color:var(--primary-strong)}
.ltabs__copy{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0}
/* editable lists */
.items{max-width:var(--col);border-bottom:1px solid var(--line);margin-bottom:var(--s)}details.item{border-top:1px solid var(--line)}
details.item>summary{display:flex;gap:16px;padding:10px 0;cursor:pointer;min-height:52px;align-items:center;list-style:none}
details.item>summary::-webkit-details-marker{display:none}.item__name{flex:1;min-width:0;font-weight:600;overflow-wrap:anywhere}details.item>summary:hover .item__name{color:var(--primary-strong)}
.item__meta{color:var(--muted);font-variant-numeric:tabular-nums;white-space:nowrap}
details.item>summary::after{content:"";width:9px;height:9px;border-right:2px solid var(--muted);border-bottom:2px solid var(--muted);
transform:rotate(45deg);margin:-4px 6px 0 0;flex:none}details.item[open]>summary::after{transform:rotate(-135deg);margin-top:4px}
.item__body{padding:8px 0 24px}.item__tools{display:flex;flex-wrap:wrap;gap:8px}.item__add{gap:6px;margin-bottom:32px}
/* hours */
.hdays{max-width:var(--col);margin-bottom:12px}.hhead{display:none}
.hday{display:flex;flex-wrap:wrap;gap:8px 16px;padding:12px 0;border-top:1px solid var(--line)}
.hday__name{display:flex;flex:1 0 100%;align-items:center;gap:16px}.hday__name b{min-width:3.5em}
.hday__label{display:block;margin-bottom:6px;font-weight:600;font-size:15px;line-height:22px}
.hrange{display:flex;align-items:center;gap:6px}input.hm{width:72px;padding:8px 4px;text-align:center;font-variant-numeric:tabular-nums}.hday>.err{flex-basis:100%}
@media(min-width:700px){.hhead,.hday{display:grid;grid-template-columns:240px 164px 164px;gap:0 24px;align-items:center;padding:8px 0}
.hhead{font-weight:600;font-size:15px;border:0}.hday .hday__label{display:none}.hday>.err{grid-column:2/-1;padding-top:6px}}
.hday:has(.hclosed input:checked) .hday__times{display:none}.hday:has(.hclosed input:checked) b{color:var(--muted)}
form:has(#break_same:checked) .hbreak{display:none}form:has(#break_same:not(:checked)) .hsame{display:none}
.hsame{margin-top:8px}.hsame .hint{margin-top:8px}.hbreaks{max-width:var(--col);margin-bottom:24px}
.hoffs{max-width:var(--col);margin-bottom:12px}.hoff{display:grid;grid-template-columns:1fr 1fr;gap:12px 16px;padding:16px 0;border-top:1px solid var(--line)}
.hoff .field{margin:0}.hoff__note,.hoff>.check,.hoff>.err{grid-column:1/-1}
@media(min-width:700px){.hoff{grid-template-columns:148px 148px 1fr 96px}.hoff__note,.hoff>.check{grid-column:auto}.hoff>.check{margin-top:28px}}
/* overview */
.ov__grid{display:grid}@media(min-width:1100px){.ov__grid{grid-template-columns:1fr 1fr;gap:56px}.ov__grid .card{border-top:0;padding-top:0}}
.ov__list,.bk__list,.bk__log{list-style:none;margin:0;padding:0}.ov__list li{display:grid;grid-template-columns:3.4em 1fr;gap:4px 12px;align-items:baseline;padding:10px 0;border-top:1px solid var(--line)}
.ov__list li:first-child{border-top:0;padding-top:0}.ov__time{font-variant-numeric:tabular-nums}.ov__list .hint{display:block}
.ov__list--q li{display:block}.ov__list--q p{margin:4px 0 0;overflow-wrap:anywhere}.ov__next{margin:16px 0 0}
.badge{display:inline-block;min-width:1.7em;padding:0 6px;border-radius:999px;background:var(--primary);color:#fff;font-size:14px;text-align:center;vertical-align:middle}
.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:16px 24px;margin-bottom:16px}.stat{display:flex;flex-direction:column;justify-content:space-between}.stat b{font-size:28px;line-height:1.3;font-variant-numeric:tabular-nums}
@media(max-width:560px){.stats{grid-template-columns:1fr 1fr}}
.ov__scroll{overflow-x:auto}.ov__table{border-collapse:collapse;width:100%}.ov__table th,.ov__table td{text-align:left;padding:10px 0 10px 12px;border-top:1px solid var(--line)}.ov__table th:first-child{padding-left:0}
.ov__table td,.ov__table thead th+th{text-align:right;font-variant-numeric:tabular-nums}.ov__table thead th{border-top:0;color:var(--muted);font-size:14px}
.ov__table tbody th{overflow-wrap:anywhere}.ov__table tbody th .hint{display:block;font-weight:400}
.ov__foot{display:flex;flex-wrap:wrap;gap:8px 16px;align-items:center;justify-content:space-between;padding-top:16px;border-top:1px solid var(--line)}.ov__foot p,.ov__foot form{margin:0}
/* bookings */
.bk__add{margin:0 0 24px}.bk__when{align-items:flex-end}.bk__back{margin:12px 0 0}.bk__back a{display:inline-block;padding:10px 0}.bk__full{margin:0 0 12px}
.slots{display:flex;flex-wrap:wrap;gap:8px}.slot{position:relative}.slot input{position:absolute;inset:0;width:100%;height:100%;margin:0;opacity:0;cursor:pointer}
.slot span{display:flex;align-items:center;justify-content:center;min-width:72px;min-height:44px;border:1px solid var(--control);border-radius:var(--r);font-variant-numeric:tabular-nums}
.slot input:checked+span{background:var(--primary);border-color:var(--primary);color:#fff;font-weight:600}.slot input:focus-visible+span{outline:3px solid var(--primary);outline-offset:2px}.slot input:not(:checked):hover+span{background:var(--tint)}
.bk__nav{display:flex;flex-wrap:wrap;gap:8px;align-items:flex-end;margin-bottom:32px}.bk__nav .field{margin:0;width:160px}
.bk__day h2{margin-bottom:4px}.bk__day--empty{display:flex;flex-wrap:wrap;gap:4px 16px;align-items:baseline;padding:14px 0}.bk__day--empty h2{margin:0;font-size:16px}.bk__day--empty p{margin:0}
.bk{display:grid;align-items:start;gap:8px 24px;padding:16px 0;border-top:1px solid var(--line)}.bk:first-child{border-top:0}.bk p{margin:0}
.bk__head{display:flex;flex-wrap:wrap;gap:6px 10px;align-items:center}
@media(min-width:900px){.bk{grid-template-columns:112px minmax(0,1fr) auto}.bk__head{flex-direction:column;align-items:flex-start}.bk:has(.bk__cancel[open]) .actions{grid-column:2/-1}}
.bk--cancelled .bk__who,.bk--cancelled .bk__what{text-decoration:line-through;color:var(--muted)}
.st{display:inline-block;padding:2px 8px;border-radius:999px;font-size:13px;font-weight:600;background:var(--tint)}
.st--confirmed,.st--visited{background:#DDEFEC;color:#0A5F59}.st--cancelled,.st--no_show{background:#FBEAEA;color:#8A1C1C}.st--no_chat,.st--site_only,.st--not_delivered,.st--reopened{background:#FBEAEA;color:#8A1C1C}.st--to_mark,.st--not_confirmed,.st--not_told{background:#FFF1CC;color:#6B4A00}
.bk__cancel summary{list-style:none;display:inline-flex}.bk__cancel summary::-webkit-details-marker{display:none}
.bk__cancel[open]{flex-basis:100%}.bk__cancel form{margin-top:16px}.bk__cancel .field{margin-bottom:12px}
.bk__log li{display:flex;flex-wrap:wrap;gap:6px 16px;align-items:center;justify-content:space-between;padding:10px 0;border-top:1px solid var(--line)}.bk__log form{margin:0}
.cl__head{display:flex;flex-wrap:wrap;gap:8px 16px;align-items:center;justify-content:space-between;margin:16px 0 8px}.cl__head h3,.cl__head form{margin:0}
.cl a{display:inline-block;padding:3px 0}.cl .st{border-radius:var(--r)}.cl__what{margin:16px 0}
"""

# The side menu: group titles without nesting, so every page stays one click away.
NAV_GROUPS = [("nav_group_work", ["dashboard", "bookings", "chat", "campaigns"]),
              ("nav_group_site", ["profile", "contacts", "hours", "services", "media"]),
              ("nav_group_settings", ["appearance", "prices", "password"])]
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


def control(label: str, for_: str, tag: str, *, size: str = "", hint: str | None = None, err: str = "") -> str:
    """The one way a field looks on every page: label above, then the field, then the hint and the error.
    size: "" (the text column), "m" (a phone, a choice), "s" (a date, a price), "xs" (a year, minutes)."""
    return (f'<div class="field{f" field--{size}" if size else ""}"><label for="{e(for_)}">{e(label)}</label>{tag}'
            f'{f"<span class=hint>{e(hint)}</span>" if hint else ""}{err}</div>')


def field(t, name: str, label: str, value: str, errors: Errors, kind: str = "text", hint: str | None = None, extra: str = "",
          size: str = "") -> str:
    tag = (f'<textarea id="{e(name)}" name="{e(name)}"{_attr_err(name, errors)}{extra}>{e(value)}</textarea>' if kind == "textarea"
           else f'<input type="{kind}" id="{e(name)}" name="{e(name)}" value="{e(value)}"{_attr_err(name, errors)}{extra}>')
    return control(label, name, tag, size=size, hint=hint, err=_err(name, errors, t))


def lang_field(lang: str, label: str, for_: str, tag: str, hint: str | None = None, err: str = "") -> str:
    """The same field in one language; the language is part of the label. admin.js shows one language at a time."""
    return (f'<div class="lang" data-lang="{lang}"><label for="{e(for_)}">{e(label)} <span class="lmark">{lang.upper()}</span></label>{tag}'
            f'{f"<span class=hint>{e(hint)}</span>" if hint else ""}{err}</div>')


def tri(t, prefix: str, label: str, langs: list[str], get: Get, errors: Errors, textarea: bool = False, hint: str | None = None) -> str:
    rows = []
    for lang in langs:
        name = f"{prefix}_{lang}"
        tag = (f'<textarea id="{name}" name="{name}"{_attr_err(name, errors)}>{e(get(name, ""))}</textarea>' if textarea
               else f'<input type="text" id="{name}" name="{name}" value="{e(get(name, ""))}"{_attr_err(name, errors)}>')
        rows.append(lang_field(lang, label, name, tag, hint, _err(name, errors, t)))
    return "".join(rows)


def choices(label: str, boxes: str, err: str = "") -> str:
    """A group of checkboxes or radio buttons under one label."""
    return f'<fieldset class="field"><legend class="legend">{e(label)}</legend>{boxes}{err}</fieldset>'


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
           langs: list[tuple[str, str]] | None = None, title: str | None = None) -> str:
    """Header (doctor, panel language, site, log out) and the grouped menu in a side bar from 900 px; below that one
    sticky "Menu" bar holds both and opens without JavaScript. Then the page."""
    msg, body = flash_message(flash, body)
    here = e(t("nav_" + active))
    tools = (f'<div class="tools">{lang_switch(t, langs=langs or [], current=lang, here=href(active), csrf=csrf)}'
             f'<a class="btn btn--secondary btn--small" href="/" target="_blank" rel="noopener">{e(t("view_site"))}</a>'
             f'<form method="post" action="/admin/logout"><input type="hidden" name="csrf" value="{e(csrf)}">'
             f'<button class="btn btn--secondary btn--small">{e(t("logout"))}</button></form></div>')
    wide = ' class="wide"' if active in ("dashboard", "bookings") and not title else ""      # lists use the room; forms keep one text column
    return f"""<!doctype html><html lang="{e(lang)}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>{e(t("title"))}: {here}</title><style>{CSS}</style>
<script src="/admin/admin.js" defer></script><script src="/admin/dirty.js" defer></script></head><body>
<header class="top"><div class="top__row"><span class="top__name">{e(doctor)}</span>{tools}</div></header>
<div class="mbar"><details><summary><span class="mbar__here">{here}</span><span class="mbar__btn">{MENU_ICON}{e(t("menu"))}</span></summary>
<div class="mbar__panel">{nav(t, active, "m")}{tools}</div></details></div>
<div class="shell"><aside class="side">{nav(t, active, "s")}</aside>
<main{wide}><h1>{e(title) if title else here}</h1>{msg}{body}</main></div></body></html>"""


def outside_page(t, title: str, body: str, lang: str = "en") -> str:
    """A page for someone who is not logged in: no menu, one column."""
    return f"""<!doctype html><html lang="{e(lang)}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>{e(t("title"))}: {e(title)}</title><style>{CSS}</style></head><body><main class="outside"><h1>{e(title)}</h1>{body}</main></body></html>"""


# ---------- login and password (bot/web/access.py) ----------
# Password managers file the password under a user name; there is only one, so it is sent hidden.
USERNAME = '<input type="text" name="username" value="admin" autocomplete="username" hidden>'


def _password(t, name: str, label: str, errors: Errors, hint: str | None = None) -> str:
    """A password field. It never comes back filled in after an error."""
    kind = "current-password" if name in ("password", "current") else "new-password"
    return field(t, name, t(label), "", errors, "password", hint, f' autocomplete="{kind}" required', "m")


def login_form(t) -> str:
    return (f'<form method="post" action="/admin/login">{USERNAME}{_password(t, "password", "password", {})}'
            f'<button class="btn btn--primary" type="submit">{e(t("login_button"))}</button></form><p class="hint">{e(t("login_forgot"))}</p>')


def _new_fields(t, errors: Errors) -> str:
    return _password(t, "new", "pw_new", errors, t("pw_hint")) + _password(t, "repeat", "pw_repeat", errors)


def new_password_form(t, action: str, token: str, errors: Errors) -> str:
    return (f'<form method="post" action="{e(action)}"><input type="hidden" name="t" value="{e(token)}">{USERNAME}{_new_fields(t, errors)}'
            f'<button class="btn btn--primary" type="submit">{e(t("pw_start_button"))}</button></form>')


def password_page(t, csrf: str, errors: Errors, *, current: bool, exists: bool) -> str:
    intro = t("pw_intro_change" if exists else "pw_intro_new")
    now = _password(t, "current", "pw_current", errors) if current else ""
    return f'<p>{e(intro)}</p>' + form("/admin/password", csrf, now + _new_fields(t, errors), t)


def password_notice(t) -> str:
    return f'<div class="notice"><p>{e(t("pw_notice"))} <a href="/admin/password">{e(t("pw_notice_link"))}</a></p></div>'


# ---------- pages ----------
QUESTION_CHARS = 220


def _day(d, weekdays: list[str]) -> str:
    return f"{weekdays[d.weekday()]} {d:%d.%m}"


def dashboard(t, data: dict, *, plan: str, health: dict | None, versions: int, csrf: str, now, weekdays: list[str], bot: str = "",
              plan_info: dict | None = None, ads_in_plan: bool = True) -> str:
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
        if not ads_in_plan:
            last += f'<p class="ov__empty">{e(t("ads_not_in_plan"))}</p>'
        elif data["ads"]:
            rows = "".join(f'<tr><th scope="row">{e(a["name"])} <span class="hint">{e(a["code"])}</span></th><td>{a["chats"]}</td>'
                           f'<td>{a["bookings"]}</td><td>{a["visits"]}</td></tr>' for a in data["ads"])
            last += (f'<h3>{e(t("ov_by_ad"))}</h3><div class="ov__scroll"><table class="ov__table"><thead><tr><th scope="col">{e(t("ov_ad"))}</th>'
                     f'<th scope="col">{e(t("ov_chats"))}</th><th scope="col">{e(t("ov_bookings"))}</th><th scope="col">{e(t("ov_visits"))}</th>'
                     f'</tr></thead><tbody>{rows}</tbody></table></div>')
        else:
            last += f'<p class="ov__empty">{e(t("ov_no_ads"))} <a href="/admin/campaigns">{e(t("ov_make_ad"))}</a></p>'
    sec_last = (f'<section class="card ov" aria-labelledby="ov-last"><h2 id="ov-last">{e(t("ov_last").replace("{n}", str(p["days"])))}</h2>{last}</section>')
    # ---- the plan's use, month by month ----
    use = data.get("usage")
    if use and (use["previous"] or any(use["current"].values())):      # nothing counted yet: no empty table
        old, months = use["previous"] or {}, [f"{m[5:]}.{m[:4]}" for m in (use["month"], use["previous_month"])]
        rows = "".join(f'<tr><th scope="row">{e(t("use_" + k))}</th><td>{n}</td><td>{old.get(k, "—")}</td></tr>' for k, n in use["current"].items())
        sec_last += (f'<section class="card ov" aria-labelledby="ov-use"><h2 id="ov-use">{e(t("use_title"))}</h2><div class="ov__scroll">'
                     f'<table class="ov__table"><thead><tr><th scope="col"></th>'
                     + "".join(f'<th scope="col">{m}</th>' for m in months)
                     + f'</tr></thead><tbody>{rows}</tbody></table></div><p class="hint">{e(t("use_hint"))}</p></section>')
    # ---- plan and versions, small ----
    facts = [(t("plan_label"), plan.capitalize())]
    info = plan_info or {}
    if info.get("package_until"):
        end = date.fromisoformat(info["package_until"])
        if info["package_state"] == "grace":
            end += timedelta(days=GRACE_DAYS)
        key = {"active": "plan_until", "grace": "plan_grace", "ended": "plan_ended"}[info["package_state"]]
        facts.append((t(key).replace("{plan}", info["package_paid"].capitalize()), end.strftime("%d.%m.%Y")))
    if health:
        facts.append((t("status_label"), str(health.get("status", "?"))))
    facts.append((t("versions"), str(versions)))
    small = " · ".join(f'{e(k)}: <b>{e(v)}</b>' for k, v in facts)
    undo = (f'<form method="post" action="/admin/undo"><input type="hidden" name="csrf" value="{e(csrf)}">'
            f'<button class="btn btn--secondary btn--small" {"disabled" if not versions else ""}>{e(t("undo"))}</button></form>')
    foot = f'<footer class="ov__foot"><p class="hint">{small}</p>{undo}</footer>'
    return f'<div class="ov__grid">{sec_today}{sec_wait}</div>{sec_last}{foot}'


def _case_list(t, items: list[dict], link: str = "", silent: str = "") -> str:
    """Patients booked on a closed day, each with what is known about them. `link`: the page where the booking can be
    changed. `silent`: a state that goes without saying."""
    out = []
    for r in items:
        name = f'<a href="{e(link)}#b{r["id"]}">{e(r["name"])}</a>' if link else e(r["name"])
        phone = f' · <a href="tel:{e(r["phone"])}">{e(r["phone"])}</a>' if r["phone"] else ""
        out.append(f'<li><div><b class="ov__time">{e(r["time"])}</b> <b>{name}</b>{phone}<br><span class="hint">{e(r["service"])}</span></div>'
                   + (f'<span class="st st--{r["state"]}">{e(t("cl_" + r["state"]))}</span>' if r["state"] != silent else "") + "</li>")
    return f'<ul class="bk__log">{"".join(out)}</ul>'


def closed_days(t, days: list[dict], *, csrf: str, can_tell: bool, weekdays: list[str]) -> str:
    """The top of the Bookings page: bookings on days that were closed, whichever way, until each patient has answered."""
    out = []
    for d in days:
        iso = d["day"].isoformat()
        tell = (f'<form method="post" action="/admin/bookings/tell"><input type="hidden" name="csrf" value="{e(csrf)}">'
                f'<input type="hidden" name="day" value="{iso}"><button class="btn btn--primary btn--small">'
                f'{e(t("cl_tell").replace("{n}", str(d["untold"])))}</button></form>') if d["untold"] and can_tell else ""
        out.append(f'<div class="cl__head"><h3>{e(_day(d["day"], weekdays))}</h3>{tell}</div>'
                   + _case_list(t, d["items"], f"/admin/bookings?from={iso}"))
    return f'<section class="card cl"><h2>{e(t("cl_title"))}</h2><p class="hint">{e(t("cl_hint"))}</p>{"".join(out)}</section>'


def hours_closing(t, days: list[dict], fields: list[tuple[str, str]], *, can_tell: bool, weekdays: list[str], csrf: str) -> str:
    """Before the Hours page closes days that have bookings: who is booked, and what to do. `fields`: the form as it was
    typed, sent again with the answer."""
    chat = any(d["untold"] for d in days)
    answers = ([("tell", "primary", "cl_close_tell")] if chat and can_tell else []) + [
        ("only", "secondary" if chat and can_tell else "primary", "cl_close_only" if chat else "cl_close"), ("back", "secondary", "cl_back")]
    kept = "".join(f'<input type="hidden" name="{e(k)}" value="{e(v)}">' for k, v in [("csrf", csrf)] + fields)
    lists = "".join(f'<div class="cl__head"><h3>{e(_day(d["day"], weekdays))}</h3></div>' + _case_list(t, d["items"], silent="not_told") for d in days)
    return (f'<section class="card cl"><p class="field">{e(t("cl_ask"))}</p>{lists}'
            f'<p class="hint cl__what">{e(t(("cl_ask_tell" if can_tell else "cl_no_bot") if chat else "cl_ask_call"))}</p>'
            f'<form method="post" action="/admin/hours">{kept}<div class="actions">'
            + "".join(f'<button class="btn btn--{style}" name="closing" value="{value}">{e(t(key))}</button>' for value, style, key in answers)
            + "</div></form></section>")


def bookings(t, days: list[dict], changes: list[dict], closed: list[dict] = (), *, first, today, csrf: str, weekdays: list[str], has_db: bool,
             can_edit: bool, reason_max: int) -> str:
    """The Bookings page: days from `first` (today and the next 7 by default), the doctor's actions, recent changes."""
    prev_, next_ = first - timedelta(days=7), first + timedelta(days=7)
    nav = (f'<form class="bk__nav" method="get" action="/admin/bookings">'
           + control(t("bk_from"), "from", f'<input type="date" id="from" name="from" value="{first.isoformat()}">')
           + f'<button class="btn btn--secondary btn--small">{e(t("bk_show"))}</button>'
           + f'<div class="actions"><a class="btn btn--secondary btn--small" href="/admin/bookings?from={prev_.isoformat()}">{e(t("bk_prev"))}</a>'
           + (f'<a class="btn btn--secondary btn--small" href="/admin/bookings">{e(t("bk_today"))}</a>' if first != today else "")
           + f'<a class="btn btn--secondary btn--small" href="/admin/bookings?from={next_.isoformat()}">{e(t("bk_next"))}</a></div></form>')
    if not has_db:
        return nav + f'<p class="card hint">{e(t("ov_no_db"))}</p>'
    link = "/admin/bookings/new" + (f"?day={first.isoformat()}" if first > today else "")
    out = [f'<p class="bk__add"><a class="btn btn--primary" href="{link}">{e(t("add_title"))}</a></p>' if can_edit else "", nav]
    if not can_edit:
        out.append(f'<p class="notice" role="note">{e(t("bk_read_only"))}</p>')
    if closed:
        out.insert(0, closed_days(t, closed, csrf=csrf, can_tell=can_edit, weekdays=weekdays))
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
            src = e(t("ov_ch_" + r["channel"]) if r["channel"] in ("telegram", "webchat", "panel") else (r["channel"] or "—"))
            if r["campaign"]:
                src += f' · {e(t("bk_ad"))} <b>{e(r["campaign"])}</b>'
            acts = []
            for a in r["actions"]:
                hidden = f'{back}<input type="hidden" name="appt" value="{r["id"]}"><input type="hidden" name="do" value="{a}">'
                if a == "cancel" and not r["chat"]:
                    acts.append(f'<details class="bk__cancel"><summary class="btn btn--secondary btn--small">{e(t("bk_cancel"))}</summary>'
                                f'<form method="post" action="/admin/bookings/action">{hidden}<p class="field">{e(t("bk_cancel_call"))}</p>'
                                f'<button class="btn btn--danger btn--small">{e(t("bk_cancel_only"))}</button></form></details>')
                elif a == "cancel":
                    acts.append(f'<details class="bk__cancel"><summary class="btn btn--secondary btn--small">{e(t("bk_cancel"))}</summary>'
                                f'<form method="post" action="/admin/bookings/action">{hidden}'
                                + control(t("bk_reason"), f'reason-{r["id"]}', f'<input type="text" id="reason-{r["id"]}" name="reason" maxlength="{reason_max}" '
                                          f'placeholder="{e(t("bk_reason_example"))}">', hint=t("bk_reason_hint")) +
                                f'<button class="btn btn--danger btn--small">{e(t("bk_cancel_send"))}</button></form></details>')
                else:
                    style = "primary" if a == "confirm" else "secondary"
                    acts.append(f'<form method="post" action="/admin/bookings/action">{hidden}'
                                f'<button class="btn btn--{style} btn--small">{e(t("bk_do_" + a))}</button></form>')
            phone = f' · <a href="tel:{e(r["phone"])}">{e(r["phone"])}</a>' if r["phone"] else ""
            items.append(f'<li class="bk bk--{r["status"]}" id="b{r["id"]}"><div class="bk__head"><b class="ov__time">{e(r["time"])}–{e(r["end"])}</b>'
                         f'<span class="st st--{r["status"]}">{e(t("bk_st_" + r["status"]))}</span></div>'
                         f'<div class="bk__main"><p class="bk__who"><b>{e(r["name"])}</b>{phone}</p><p class="bk__what">{e(r["service"])}</p>'
                         f'<p class="hint">{e(t("bk_source"))}: {src}</p></div>'
                         + (f'<div class="actions">{"".join(acts)}</div>' if acts else "") + "</li>")
        out.append(f'<section class="card bk__day">{head}<ul class="bk__list">{"".join(items)}</ul></section>')
    if changes:
        rows = []
        for ch in changes:
            was = f'{_day(ch["was"].date(), weekdays)} {ch["was"]:%H:%M} → ' if ch["was"] else ""
            what = f'{was}{_day(ch["start"].date(), weekdays)} {ch["start"]:%H:%M} · {ch["name"]} · {ch["service"]}'
            reason = f'<br><span class="hint">{e(t("bk_reason"))}: {e(ch["reason"])}</span>' if ch["reason"] else ""
            state = (f'<span class="hint">{e(t("bk_undone"))}</span>' if ch["undone"] else
                     f'<form method="post" action="/admin/bookings/undo">{back}<input type="hidden" name="change" value="{ch["id"]}">'
                     f'<button class="btn btn--secondary btn--small">{e(t("bk_undo"))}</button></form>' if ch["can_undo"] else "")
            rows.append(f'<li><div><span class="hint">{e(_day(ch["at"].date(), weekdays))} {ch["at"]:%H:%M}</span> '
                        f'<b>{e(t("bk_did_" + ch["action"]))}</b>: {e(what)}{reason}</div>{state}</li>')
        out.append(f'<section class="card"><h2>{e(t("bk_changes"))}</h2><p class="hint">{e(t("bk_changes_hint"))}</p>'
                   f'<ul class="bk__log">{"".join(rows)}</ul></section>')
    return "".join(out)


def booking_new(t, services: list[tuple[str, str]], draft: dict[str, str], errors: Errors, *, day, free: list, today, weekdays: list[str],
                next_day, csrf: str) -> str:
    """Add a booking for a patient who called: service and day, one of the free times, name and phone."""
    options = "".join(f'<option value="{e(sid)}"{" selected" if sid == draft["service"] else ""}>{e(name)}</option>' for sid, name in services)
    when = (control(t("add_service"), "service", f'<select id="service" name="service"{_attr_err("service", errors)}>{options}</select>',
                    err=_err("service", errors, t))
            + '<div class="fields bk__when">'
            + control(t("add_day"), "day", f'<input type="date" id="day" name="day" value="{day.isoformat()}" min="{today.isoformat()}">', size="s")
            + f'<p class="field"><button class="btn btn--secondary" type="submit" name="op" value="times" formnovalidate>{e(t("add_show"))}</button></p></div>')
    label = t("add_times").replace("{day}", _day(day, weekdays))
    if free:
        times = '<div class="slots">' + "".join(
            f'<label class="slot"><input type="radio" id="t{x:%H%M}" name="time" value="{x:%H:%M}"{" checked" if draft["time"] == f"{x:%H:%M}" else ""}>'
            f'<span>{x:%H:%M}</span></label>' for x in free) + "</div>"
    else:
        times = f'<p class="hint bk__full">{e(t("add_no_times"))}</p>'
        if next_day:
            times += (f'<button class="btn btn--secondary" type="submit" name="op" value="day:{next_day.isoformat()}" formnovalidate>'
                      f'{e(t("add_next_day").replace("{day}", _day(next_day, weekdays)))}</button>')
    who = (field(t, "name", t("add_name"), draft["name"], errors, extra=' maxlength="60" autocomplete="off"', size="m")
           + field(t, "phone", t("add_phone"), draft["phone"], errors, "tel", extra=' autocomplete="off"', size="m"))
    fields = when + choices(label, times, _err("time", errors, t)) + who
    return (f'<section class="card"><p class="field">{e(t("add_intro"))}</p>' + form("/admin/bookings/new", csrf, fields, t, submit=t("add_button"))
            + f'<p class="bk__back"><a href="/admin/bookings">{e(t("add_back"))}</a></p></section>')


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
        texts_ = "".join(lang_field(lang, t("edu_text"), f"edu-text-{i}-{lang}", f'<input type="text" id="edu-text-{i}-{lang}" '
                                    f'name="edu_text_{lang}" value="{e(row[lang])}">') for lang in langs)
        body = (texts_ + _err(f"edu_text_{i}", errors, t)
                + control(t("edu_year"), f"edu-year-{i}", f'<input type="number" id="edu-year-{i}" name="edu_year" value="{e(y)}" '
                          f'min="1950" max="2100"{_attr_err(f"edu_year_{i}", errors)}>', size="xs", err=_err(f"edu_year_{i}", errors, t)))
        new = add and i == n - 1
        mine = f"edu_year_{i}" in errors or f"edu_text_{i}" in errors
        edu.append(list_item(t, i=i, n=n, anchor=f"edu-{i}", title=_first(row, langs) or t("edu_new"), meta=str(y or ""),
                             body=body, open_=new or mine or opened == i))
    body = (tri(t, "name", t("name"), langs, get, errors)
            + tri(t, "title", t("title_field"), langs, get, errors, hint=t("title_hint"))
            + field(t, "since", t("since"), get("since", ""), errors, kind="number", extra=' min="1950" max="2100"', size="xs")
            + tri(t, "bio", t("bio"), langs, get, errors, textarea=True)
            + f'<h2>{e(t("education"))}</h2>'
            + (f'<div class="items">{"".join(edu)}</div>' if edu else f'<p class="hint">{e(t("edu_none"))}</p>')
            + add_button(t("edu_add")))
    return form("/admin/profile", csrf, body, t, tabs=tabs)


def contacts(t, langs: list[str], get: Get, errors: Errors, csrf: str, tabs: str = "") -> str:
    body = (field(t, "phone", t("phone"), get("phone", ""), errors, kind="tel", size="m")
            + tri(t, "address", t("address"), langs, get, errors)
            + field(t, "map_url", t("map_url"), get("map_url", ""), errors, kind="url")
            + field(t, "telegram_bot_username", t("bot_username"), get("telegram_bot_username", ""), errors, hint=t("bot_hint"), size="m"))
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
            f'<div class="hday__times"><span class="hday__label">{e(t("hours_label"))}</span><div class="hrange">'
            + hm_input(f"{d}_open", get(f"{d}_open", ""), f"{name} {t('open')}", errors) + '<span aria-hidden="true">–</span>'
            + hm_input(f"{d}_close", get(f"{d}_close", ""), f"{name} {t('close')}", errors, f"{d}_open") + "</div></div>"
            f'<div class="hday__times hbreak"><span class="hday__label">{e(t("break_label"))}</span><div class="hrange">'
            + hm_input(f"{d}_break_start", get(f"{d}_break_start", ""), f"{name} {t('break_title')} {t('break_start')}", errors)
            + '<span aria-hidden="true">–</span>'
            + hm_input(f"{d}_break_end", get(f"{d}_break_end", ""), f"{name} {t('break_title')} {t('break_end')}", errors, f"{d}_break_start")
            + f"</div></div>{_err(f'{d}_open', errors, t)}{_err(f'{d}_break_start', errors, t)}</div>")
    same_box = (f'<label class="check"><input type="checkbox" id="break_same" name="break_same"{" checked" if same else ""}>'
                f'{e(t("break_same"))}</label>'
                f'<div class="hsame"><div class="hday__times"><span class="hday__label">{e(t("break_label"))}</span><div class="hrange">'
                + hm_input("break_start", get("break_start", ""), f"{t('break_title')} {t('break_start')}", errors)
                + '<span aria-hidden="true">–</span>'
                + hm_input("break_end", get("break_end", ""), f"{t('break_title')} {t('break_end')}", errors, "break_start")
                + f'</div></div>{_err("break_start", errors, t)}<p class="hint">{e(t("break_same_hint"))}</p></div>')
    head = (f'<div class="hhead" aria-hidden="true"><span></span><span>{e(t("hours_label"))}</span>'
            f'<span class="hbreak">{e(t("break_label"))}</span></div>')          # a wide screen names the columns once
    rows = list(days_off or [])
    offs = []
    for i, r in enumerate(rows + [{"from": "", "to": "", "note": "", "remove": False}]):
        new = i == len(rows)
        offs.append(
            '<div class="hoff">'
            + control(t("off_from"), f"off-from-{i}", f'<input type="date" id="off-from-{i}" name="off_from" value="{e(r["from"])}"'
                      f'{_attr_err(f"off_{i}", errors)}>')
            + control(t("off_to"), f"off-to-{i}", f'<input type="date" id="off-to-{i}" name="off_to" value="{e(r["to"])}">')
            + '<div class="hoff__note">' + control(t("off_note"), f"off-note-{i}", f'<input type="text" id="off-note-{i}" name="off_note" '
                                                   f'maxlength="80" value="{e(r["note"])}" placeholder="{e(t("off_note_example"))}">') + "</div>"
            + ("" if new else f'<label class="check"><input type="checkbox" name="off_remove" value="{i}"{" checked" if r.get("remove") else ""}>'
                              f'{e(t("off_remove"))}</label>')
            + f'{_err(f"off_{i}", errors, t)}</div>')
    body = (f'<p class="hint">{e(t("hours_hint"))}</p><div class="hdays">{head}{"".join(days)}</div>'
            f'<h2>{e(t("break_title"))}</h2><div class="hbreaks">{same_box}</div>'
            f'<h2>{e(t("days_off"))}</h2><p class="hint">{e(t("days_off_hint"))}</p><div class="hoffs">{"".join(offs)}</div>')
    return form("/admin/hours", csrf, body, t)


def services(t, langs: list[str], rows: list[dict], base_currency: str, errors: Errors, csrf: str, tabs: str = "",
             add: bool = False, opened: int | None = None) -> str:
    """rows: [{id, price, duration, name: {lang}, description: {lang}, open: bool}]; `add` shows one empty row at the end."""
    rows = rows + ([{"id": "", "price": "", "duration": "30", "name": {}, "description": {}, "open": True}] if add else [])
    out = []
    for i, r in enumerate(rows):
        row_errors = [k for k in errors if k.endswith(f"_{i}")]
        err = lambda k: _err(f"{k}_{i}", errors, t)  # noqa: E731,B023
        names = "".join(lang_field(lang, t("service_name"), f"svc-name-{i}-{lang}", f'<input type="text" id="svc-name-{i}-{lang}" '
                                   f'name="name_{lang}" value="{e(r["name"].get(lang, ""))}">') for lang in langs)
        descs = "".join(lang_field(lang, t("description"), f"svc-desc-{i}-{lang}", f'<textarea id="svc-desc-{i}-{lang}" '
                                   f'name="desc_{lang}">{e(r["description"].get(lang, ""))}</textarea>') for lang in langs)
        body = (names + err("name") + descs + err("desc") + '<div class="fields">'
                + control(f'{t("price")} ({base_currency})', f"svc-price-{i}", f'<input type="text" inputmode="decimal" id="svc-price-{i}" '
                          f'name="price" value="{e(r["price"])}"{_attr_err(f"price_{i}", errors)}>', size="s", err=err("price"))
                + control(t("duration"), f"svc-min-{i}", f'<input type="number" step="5" min="5" max="600" id="svc-min-{i}" name="duration" '
                          f'value="{e(r["duration"])}"{_attr_err(f"duration_{i}", errors)}>', size="xs", err=err("duration"))
                + control(t("service_id"), f"svc-id-{i}", f'<input type="text" id="svc-id-{i}" name="service_id" value="{e(r["id"])}"'
                          f'{_attr_err(f"service_id_{i}", errors)}>', size="s", err=err("service_id")) + "</div>")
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
    def select(name: str, options: str, hint: str | None = None) -> str:
        return control(t(name), name, f'<select id="{name}" name="{name}"{_attr_err(name, errors)}>{options}</select>', size="m", hint=hint,
                       err=_err(name, errors, t))
    body = (select("specialty", specs, t("specialty_hint")) + choices(t("theme"), themes, _err("theme", errors, t))
            + choices(t("languages"), lang_boxes, _err("languages", errors, t)) + select("default_language", defaults)
            + select("owner_language", owners))
    return form("/admin/appearance", csrf, body, t)


def prices(t, *, base: str, codes: list[str], get: Get, errors: Errors, csrf: str) -> str:
    body = f'<p class="hint">{e(t("rates_title").replace("{base}", base))}</p>' + "".join(
        field(t, f"rate_{c}", t("rate_hint").replace("{base}", base).replace("{code}", c), get(f"rate_{c}", ""), errors,
              extra=' inputmode="decimal"', size="s") for c in codes)
    return form("/admin/prices", csrf, body, t)


def _not_in_plan(t, key: str) -> str:
    return f'<div class="flash flash--error" role="status">{e(t(key))}</div>'


def media(t, *, photo: str | None, video: str | None, errors: Errors, csrf: str, video_in_plan: bool = True) -> str:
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
                      control(t(kind), f"file-{kind}", f'<input type="file" id="file-{kind}" name="file" accept="{accept}" required'
                              f'{_attr_err(kind, errors)}>', hint=t(kind + "_hint"), err=_err(kind, errors, t)),
                      t, multipart=True, submit=t("upload"))
        if kind == "video" and not video_in_plan:
            return f'<div class="card"><h2>{e(t("video"))}</h2>{_not_in_plan(t, "video_not_in_plan")}{preview}{remove}</div>'
        return f'<div class="card">{preview}{upload}{remove}</div>'
    return block("photo", photo, "image/jpeg,image/png,image/webp") + block("video", video, "video/mp4")


def chat(t, langs: list[str], get: Get, errors: Errors, csrf: str, *, in_plan: bool, tabs: str = "") -> str:
    """Website chat: switch and greeting. The plan note explains why the switch may have no effect."""
    note = "" if in_plan else _not_in_plan(t, "chat_not_in_plan")
    checked = " checked" if get("enabled", "") else ""
    body = (note +
            f'<div class="field"><label class="check"><input type="checkbox" name="enabled" value="on"{checked}>{e(t("chat_enabled"))}</label>'
            f'<span class="hint">{e(t("chat_enabled_hint"))}</span></div>' +
            tri(t, "greeting", t("chat_greeting"), langs, get, errors, textarea=True, hint=t("chat_greeting_hint")))
    return form("/admin/chat", csrf, body, t, tabs=tabs)


def campaigns(t, rows: list[dict], services: list[tuple[str, str]], get: Get, errors: Errors, csrf: str,
              in_plan: bool = True) -> str:
    """Ad links: one row per campaign with its website and Telegram links (read-only fields to select and copy; the
    admin page runs no scripts), a remove button, and a form to add one.
    rows: [{code, name, service_name, site, bot}] where bot is None without a Telegram bot."""
    out = [f'<p class="hint">{e(t("camp_intro"))}</p>']
    if not rows:
        out.append(f'<p>{e(t("camp_none"))}</p>')
    for r in rows:
        def link(label: str, url: str, key: str) -> str:
            return control(label, key, f'<input type="text" id="{e(key)}" value="{e(url)}" readonly>', hint=t("camp_copy_hint"))
        links = link(t("camp_site_link"), r["site"], f'site-{r["code"]}')
        links += link(t("camp_bot_link"), r["bot"], f'bot-{r["code"]}') if r["bot"] else f'<p class="hint">{e(t("camp_no_bot"))}</p>'
        out.append(
            f'<div class="card"><h2>{e(r["name"])} <small>[{e(r["code"])}]</small></h2>'
            + (f'<p class="hint">{e(t("camp_service"))}: {e(r["service_name"])}</p>' if r["service_name"] else "")
            + links +
            f'<form method="post" action="/admin/campaigns"><input type="hidden" name="csrf" value="{e(csrf)}">'
            f'<input type="hidden" name="remove" value="{e(r["code"])}">'
            f'<button class="btn btn--danger-soft btn--small">{e(t("camp_remove"))}</button></form></div>')
    if not in_plan:             # links already given out keep working, so they stay visible; new ones need the plan
        return _not_in_plan(t, "ads_not_in_plan") + "".join(out)
    options = f'<option value="">{e(t("camp_service_any"))}</option>' + "".join(
        f'<option value="{e(sid)}"{" selected" if get("service") == sid else ""}>{e(name)}</option>' for sid, name in services)
    add = (field(t, "code", t("camp_code"), get("code", ""), errors, hint=t("camp_code_hint"), extra=' maxlength="16" autocomplete="off"', size="m")
           + field(t, "name", t("camp_name"), get("name", ""), errors, hint=t("camp_name_hint"), extra=' maxlength="60"')
           + control(t("camp_service"), "service", f'<select id="service" name="service">{options}</select>', size="m",
                     hint=t("camp_service_hint"), err=_err("service", errors, t)))
    return "".join(out) + f'<section class="card"><h2>{e(t("camp_add"))}</h2>' + form("/admin/campaigns", csrf, add, t, submit=t("camp_add")) + "</section>"
