# Dental Clinic Booking Kit

**A multilingual website and Telegram booking bot for dental clinics, driven by one JSON file.**

English · Русский · Türkmençe

> **Demo project** by BotForge Studio. "BrightSmile Dental", its doctors, address, phone and prices are fictional examples. Replace them with your own clinic's details.

**Live demo website:** https://eliotlastdance00-art.github.io/dental-clinic-booking-kit/

---

## What it does

Patients find the clinic online, tap **Book on Telegram**, and pick a free time in about 30 seconds. The clinic gets every booking in Telegram right away, and patients get reminders before their visit.

### Website (`site/`)
- One-page site: services and prices, doctors, opening hours, contact details and FAQ
- Language switcher (EN / RU / TK) that remembers the visitor's choice
- "Book on Telegram" buttons that open the bot straight in the booking flow
- Works on phones, has a dark mode, and needs no build tools or framework
- Hosted free on GitHub Pages

### Telegram bot (`bot/`)
- **Booking flow:** service → doctor → day → free time → name → phone → confirm
- **Real availability:** only free slots are shown, using opening hours, a lunch break, service length and a minimum notice period
- **No double booking:** an atomic database check stops two patients from taking the same time
- **Reminders** 24 hours and 2 hours before the visit (both configurable)
- **My appointments:** patients can see and cancel their upcoming visits
- **Urgent help:** shows the clinic phone and lets a patient ask for a call back. The clinic gets an URGENT alert. The bot never gives medical advice.
- **For the clinic:** instant alerts for new and cancelled bookings, plus `/today` and `/tomorrow` schedules
- Three languages, picked automatically from the patient's Telegram settings and changeable at any time

## One config for everything

Everything specific to a clinic lives in [`config/clinic.json`](config/clinic.json):

| Section | What you set |
|---|---|
| `name`, `phone`, `address`, `tagline` | Clinic details (translated per language) |
| `languages`, `default_language`, `owner_language` | Which languages to offer, and the language for clinic alerts |
| `hours`, `breaks`, `timezone` | Opening hours per weekday (`null` = closed) and breaks |
| `booking` | Slot size, how many days ahead, minimum notice, reminder times |
| `services` | Id, duration (minutes), price, name and description |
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
The tests cover config validation, matching keys and placeholders in all three languages, slot calculation (hours, breaks, notice, overlaps), double-booking protection, cancellation rules and reminder timing.

## Project layout
```
config/clinic.json     clinic data shared by the website and the bot
locales/*.json         interface texts (site + bot) for EN / RU / TK
bot/                   Telegram bot (python-telegram-bot 22)
site/                  static website (HTML, CSS, vanilla JS)
scripts/build_site.sh  copies site + config + locales into _site/
tests/                 pytest suite
```

## Roadmap
- Google Sheets export of bookings
- Admin commands to block days or slots (holidays, doctor leave)
- Patients reschedule in one step
- Deployment guide for a free cloud VM

## License
MIT. See [LICENSE](LICENSE).

Built by **BotForge Studio**. Need this for your clinic? Get in touch on Fiverr.
