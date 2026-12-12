# Dental Clinic Booking Kit

**A multilingual website and Telegram booking bot for dental clinics, driven by one JSON file.**

English · Русский · Türkmençe

> **Demo project** by BotForge Studio. "BrightSmile Dental", its doctors, address, phone and prices are fictional examples. Replace them with your own clinic's details.

**Live demo website:** https://eliotlastdance00-art.github.io/dental-clinic-booking-kit/

<p>
  <img src="docs/screenshots/desktop.png" alt="Website on desktop: open/closed status, booking button and clinic info card" width="68%">
  <img src="docs/screenshots/mobile.png" alt="Website on a phone in Turkmen" width="27%">
</p>

---

## What it does

Patients find the clinic online, tap **Book on Telegram**, and pick a free time in about 30 seconds. The clinic gets every booking in Telegram right away, and patients get reminders before their visit.

### Website (`site/`)
- One-page site: services and prices, doctors, opening hours, contact details and FAQ
- **Live status:** "Open now · until 13:00", "Lunch break", "Closed today (holiday) · opens Mon at 09:00", calculated in the clinic's time zone
- **One clear action:** *Book an appointment* opens the Telegram bot with the service already selected (`?start=book_<service>`). Without a bot it becomes *Call to book*, so there is never a dead button.
- **Language menu** (English / Русский / Türkmençe) and **prices in TMT, USD or EUR**, both remembered per visitor. Converted prices also show the manat price.
- **Symptom helper:** the visitor picks what bothers them ("toothache", "bleeding gums"…) and gets suggested services. Urgent symptoms show a red alert with a call button. It is a booking helper, not a diagnosis.
- **Price estimate:** tick services and see the total
- **Book with a doctor:** each doctor card opens the bot with `?start=doc_<doctor>`; the patient sees only that doctor's services and times
- **Upcoming closures:** public holidays (including Oraza and Gurban Bayram) in the next 60 days
- **Search and link previews:** title, description, Open Graph image and schema.org `Dentist` data (address, phone, opening hours with lunch break, prices) are written into the HTML at build time, so Google and Telegram/WhatsApp previews see them without running JavaScript
- Mobile first: sticky Call / Book bar on phones, 44px touch targets, keyboard and screen-reader friendly, WCAG AA contrast. No build tools or framework. Hosted free on GitHub Pages.

### Telegram bot (`bot/`)
**Smart booking**
- **⚡ Earliest available:** one tap books the first free time across all suitable doctors
- **Any doctor:** shows every free time and assigns the doctor with the lighter schedule that day
- **Symptom helper** inside the bot, with a call-back button for urgent cases
- **Real availability:** only free slots are shown, using opening hours, breaks, public holidays, blocked days, service length and a minimum notice period
- **No double booking:** an atomic database check stops two patients from taking the same time

**Fewer no-shows, more returning patients**
- **Reminders** 24 h and 2 h before the visit. The 24 h reminder asks **"Will you come?"** with *I'll come / Cancel* buttons.
- **Waiting list:** when a day is full, patients can ask to be notified. When someone cancels, everyone waiting for that day gets a message and the first to book gets the slot.
- **Feedback after the visit** (1–5 stars). High ratings are invited to leave a Google review. Low ratings go privately to the clinic.
- **Recall:** e.g. 6 months after a check-up or cleaning, the patient is invited to book again (skipped if they already came back)

**For the clinic**
- Instant alerts for new and cancelled bookings, urgent call-back requests and low ratings
- `/today`, `/tomorrow`: schedule with attendance status (✅ confirmed / ❔ not yet)
- `/block 2030-01-15 [doctor_id]`, `/unblock …`, `/blocks`: close a day for the whole clinic or one doctor
- `/stats [days]`: bookings, cancellation rate, confirmations, revenue, top services, busiest day, average rating
- `/export`: all appointments as a CSV file that opens in Excel
- A morning summary of the day's appointments

**Patients:** "My appointments" to see and cancel visits, urgent help with a call-back request, and three languages picked automatically from Telegram settings.

**Prices** are kept in manat (TMT) and also shown in USD and EUR using rates from the config.

## One config for everything

Everything specific to a clinic lives in [`config/clinic.json`](config/clinic.json):

| Section | What you set |
|---|---|
| `name`, `phone`, `address`, `tagline` | Clinic details (translated per language) |
| `currency` | Base currency for prices (e.g. `TMT`), extra display currencies and their rates |
| `holidays` | Yearly closed dates: `{"date": "MM-DD", "name": {...}}` (Turkmenistan public holidays by default) |
| `movable_holidays`, `holidays_dated` | Lunar-calendar holidays (Oraza and Gurban Bayram) and their exact dates, see below |
| `holiday_sunday_transfer` | `true`: when a holiday falls on Sunday, the next working day is also closed (Turkmen Labour Code) |
| `symptoms` | Symptom helper entries: label, suggested services, `urgent` flag |
| `site_url`, `og_image` | Public address of the website and the link-preview image (used for SEO tags and Telegram/WhatsApp previews) |
| `feedback` | Feedback request delay and your Google review link |
| `languages`, `default_language`, `owner_language` | Which languages to offer, and the language for clinic alerts |
| `hours`, `breaks`, `timezone` | Opening hours per weekday (`null` = closed) and breaks |
| `booking` | Slot size, days ahead, minimum notice, reminder times, attendance reminder, waiting list, morning summary time |
| `services` | Id, duration (minutes), price, name, description, optional `recall_months` |
| `doctors` | Name, role, and which services each doctor provides |
| `faq` | Questions and answers |
| `telegram_bot_username` | Your bot's username, used by the website buttons |

The bot checks the config at start-up and gives a clear error if something is missing, for example a translation or a doctor who points to a service that does not exist.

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
- `OWNER_CHAT_ID`: the clinic's Telegram chat id, from [@userinfobot](https://t.me/userinfobot)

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
The tests cover config validation, matching keys and placeholders in all three languages, currency conversion, slot calculation (hours, breaks, holidays, notice, overlaps), earliest slot and any-doctor assignment, double-booking protection, waiting list, attendance confirmation, feedback and recall timing, statistics, CSV export, and the background job that sends reminders, feedback requests and recall messages.

## Project layout
```
config/clinic.json     clinic data shared by the website and the bot
locales/*.json         interface texts (site + bot) for EN / RU / TK
bot/app.py             Telegram handlers and background jobs (python-telegram-bot 22)
bot/slots.py           availability, earliest slot, any-doctor assignment (pure functions)
bot/storage.py         SQLite: appointments, waiting list, blocked days, ratings
bot/stats.py, money.py statistics, CSV export, currency formatting
site/                  static website (HTML, CSS, vanilla JS)
scripts/build_site.sh  copies site + config + locales into _site/
tests/                 pytest suite
```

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

Built by **BotForge Studio**. Need this for your clinic? Get in touch on Fiverr.
