# Dental Clinic Booking Kit

**A personal website and Telegram booking bot for one dentist, set up from a specialty preset.**

One dentist = one site + one bot + their own patients. Pick a specialty (general dentist, orthodontist, implantologist, pediatric dentist, oral surgeon) and the services, symptom helper, FAQ and texts are filled in for you in three languages; change only what is different in your practice.

English · Русский · Türkmençe

> **Demo project** by BotForge Studio. "Dr. Leyla Karayeva", her education, address, phone and prices are fictional examples. Replace them with your own details.

**Live demo website:** https://eliotlastdance00-art.github.io/dental-clinic-booking-kit/

---

## What it does

Patients find the doctor online, tap **Book**, and pick a free time in about 30 seconds. The doctor gets every booking in Telegram right away, and patients get reminders before their visit.

### Website (`site/`)
- One-page site: about the doctor, services and prices, opening hours, contact details and FAQ
- **Language switcher** (EN / RU / TK) and **currency switcher** (TMT / USD / EUR), both remembered per visitor
- **Symptom helper:** the visitor picks what bothers them ("toothache", "bleeding gums"…) and gets suggested services. Urgent symptoms show the phone first. It is a booking helper, not a diagnosis.
- **Price estimate:** add services to an estimate and see the total in the chosen currency
- **Book** buttons open the Telegram bot with that service already selected (`?start=book_<service>`)
- Works on phones, has a dark mode, and needs no build tools or framework. Hosted free on GitHub Pages.

### Telegram bot (`bot/`)
**Smart booking**
- **⚡ Earliest available:** after choosing a service, one tap takes the first free time; or choose another day
- **Symptom helper** inside the bot, with a call-back button for urgent cases
- **Real availability:** only free slots are shown, using opening hours, breaks, public holidays, blocked days, service length and a minimum notice period
- **No double booking:** an atomic database check stops two patients from taking the same time

**Fewer no-shows, more returning patients**
- **Reminders** 24 h and 2 h before the visit. The 24 h reminder asks **"Will you come?"** with *I'll come / Cancel* buttons.
- **Waiting list:** when a day is full, patients can ask to be notified. When someone cancels, everyone waiting for that day gets a message and the first to book gets the slot.
- **Feedback after the visit** (1–5 stars). High ratings are invited to leave a Google review. Low ratings go privately to the doctor.
- **Recall:** e.g. 6 months after a check-up or cleaning, the patient is invited to book again (skipped if they already came back)

**For the doctor**
- Instant alerts for new and cancelled bookings, urgent call-back requests and low ratings
- `/today`, `/tomorrow`: schedule with attendance status (✅ confirmed / ❔ not yet)
- `/block 2030-01-15`, `/unblock …`, `/blocks`: close a day (vacation, conference, sick day)
- `/stats [days]`: bookings, cancellation rate, confirmations, revenue, top services, busiest day, average rating
- `/export`: all appointments as a CSV file that opens in Excel
- A morning summary of the day's appointments

**Patients:** "My appointments" to see and cancel visits, urgent help with a call-back request, and three languages picked automatically from Telegram settings.

**Prices** are kept in manat (TMT) and also shown in USD and EUR using rates from the config.

## One config for everything

Everything specific to a doctor lives in [`config/clinic.json`](config/clinic.json). The `specialty` preset in [`presets/dental/`](presets/dental) brings default services (with durations and starting prices), symptoms, FAQ, tagline and theme; any of these set in the config replaces the preset.

| Section | What you set |
|---|---|
| `plan`, `features` | `standard`, `pro` or `ultra`, plus optional per-feature switches (see Plans) |
| `specialty` | `general`, `orthodontist`, `implantologist`, `pediatric` or `surgeon` (`profession` is `dental` by default; the folder layout leaves room for other professions) |
| `doctor` | Name, optional title (defaults to the specialty), `practising_since`, `bio`, `education`, `photo`, `video` |
| `phone`, `address`, `tagline`, `subtitle` | Contact details and headline (translated per language; tagline/subtitle come from the preset if not set) |
| `currency` | Base currency for prices (e.g. `TMT`), extra display currencies and their rates |
| `holidays` | Yearly closed dates: `{"date": "MM-DD", "name": {...}}` (Turkmenistan public holidays by default) |
| `movable_holidays`, `holidays_dated` | Lunar-calendar holidays (Oraza and Gurban Bayram) and their exact dates, see below |
| `holiday_sunday_transfer` | `true`: when a holiday falls on Sunday, the next working day is also closed (Turkmen Labour Code) |
| `symptoms` | Symptom helper entries: label, suggested services, `urgent` flag |
| `feedback` | Feedback request delay and your Google review link |
| `languages`, `default_language`, `owner_language` | Which languages to offer, and the language for the doctor's alerts |
| `hours`, `breaks`, `timezone` | Opening hours per weekday (`null` = closed) and breaks |
| `booking` | Slot size, days ahead, minimum notice, reminder times, attendance reminder, waiting list, morning summary time |
| `services` | Optional: your own list (id, duration in minutes, price, name, description, `recall_months`); otherwise the preset's |
| `faq` | Optional: your own questions and answers; otherwise the preset's plus common booking questions |
| `telegram_bot_username` | Your bot's username, used by the website buttons |

The bot checks the config at start-up and gives a clear error if something is missing, for example a missing translation, an unknown specialty or a symptom that points to a service that does not exist.

Interface texts live in `locales/en.json`, `locales/ru.json` and `locales/tk.json`. To add a language, add a locale file and add the language code and translations to `clinic.json`.

## Quick start

### 1. Run the bot
```bash
python3 -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                 # add TELEGRAM_BOT_TOKEN and OWNER_CHAT_ID
python -m bot
```
- `TELEGRAM_BOT_TOKEN`: create a bot with [@BotFather](https://t.me/BotFather) (`/newbot`)
- `OWNER_CHAT_ID`: the doctor's Telegram chat id, from [@userinfobot](https://t.me/userinfobot)

Bookings are stored in SQLite (`data/clinic.db`).

### 2. Preview the website
```bash
./scripts/build_site.sh
python3 -m http.server 8000 -d _site   # open http://localhost:8000
```

### 3. Publish the website
Push to `main`. The **Deploy website** workflow builds `_site/` and publishes it to GitHub Pages. In the repository settings, Pages must use **GitHub Actions** as its source.

## Tests
```bash
pip install -r requirements-dev.txt
pytest
```
The tests cover config validation, matching keys and placeholders in all three languages, currency conversion, slot calculation (hours, breaks, holidays, notice, overlaps), earliest free time, all five specialty presets in three languages, the booking flow without a doctor step, databases from the earlier multi-doctor version, double-booking protection, waiting list, attendance confirmation, feedback and recall timing, statistics, CSV export, and the background job that sends reminders, feedback requests and recall messages.

## Project layout
```
config/clinic.json     the doctor's settings, shared by the website and the bot
locales/*.json         interface texts (site + bot) for EN / RU / TK
bot/core/engine.py     the booking assistant, independent of any messenger (conversation state in SQLite)
bot/channels/          channel adapters: telegram.py (python-telegram-bot 22); website chat and WhatsApp come next
bot/slots.py           availability and earliest free time (pure functions)
presets/dental/        specialty presets: services, symptoms, FAQ, texts, theme
bot/storage.py         SQLite: patients (channel:id), conversations, appointments, waiting list, closed days, ratings
bot/stats.py, money.py statistics, CSV export, currency formatting
site/                  static website (HTML, CSS, vanilla JS)
scripts/build_site.sh  copies site + config + locales into _site/
tests/                 pytest suite
```

## Plans

Each installation has a `plan` in the config; it switches features on for both the bot and the website. Single features can be turned on or off with `"features": {"whatsapp": false}`.

| | Standard | Pro | Ultra |
|---|---|---|---|
| Website, 3 languages, Telegram booking, reminders, symptom helper, price estimate | ✅ | ✅ | ✅ |
| Website chat, WhatsApp, waiting list, feedback, stats and export, video, themes, SEO | | ✅ | ✅ |
| AI assistant, group chats, recall campaigns, marketing tools, Instagram, custom domain, analytics | | | ✅ |

Features marked for later steps (website chat, WhatsApp, AI assistant, marketing ...) are switched by the plan already, so an installation does not need to change when they arrive.

## Health check and monitoring

- `python -m bot health` prints the installation's state and exits with 1 when something is wrong.
- With `HEALTH_PORT` set, the bot also serves it at `GET /health` (HTTP 200 when ok, 503 otherwise).
- With `MONITOR_URL` set, the bot posts the same report every few minutes (`HEARTBEAT_MINUTES`, default 5) to a central panel, so a provider can watch all installations.

The report contains:
- status and the list of problems;
- version, plan, enabled features and instance id;
- database check;
- time since the reminder job last ran;
- overdue reminders;
- bookings today;
- recent errors.

## Oraza and Gurban Bayram dates

These holidays follow the lunar Hijri calendar, so their date moves every year. The kit ships with dates for 2026–2030 and a script that fetches more from the free [Aladhan API](https://aladhan.com/islamic-calendar-api):

```bash
python scripts/update_holidays.py             # this year + 4 years
python scripts/update_holidays.py --dry-run   # only print the dates
```

It uses the Umm al-Qura calendar, which matched every official Turkmen decree we checked (Oraza 2023–2025, Gurban 2023–2025). The official date is confirmed by decree a few days before the holiday. If it differs, edit that entry in `holidays_dated` and delete its `"source"` field: manual entries are never overwritten. The bot does not offer these days, and the website lists the closures coming up in the next 60 days.

## Roadmap
- Google Sheets sync of bookings
- Patients reschedule in one step
- Web admin dashboard
- Deployment guide for a free cloud VM

## License
MIT. See [LICENSE](LICENSE).

Built by **BotForge Studio**. Need this for your practice? Get in touch on Fiverr.
