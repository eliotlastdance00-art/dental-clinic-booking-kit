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
<p>
  <img src="docs/screenshots/desktop.png" alt="Desktop: the doctor's page with the tooth chart" width="64%">
  <img src="docs/screenshots/mobile-helper.png" alt="Phone: a tapped tooth opens the symptom helper" width="30%">
</p>
<p>
  <img src="docs/screenshots/motion-scenes.png" alt="How treatment works: the specialty scene next to the steps" width="64%">
  <img src="docs/screenshots/mobile.png" alt="Phone: the first screen with the live status and the Book button" width="30%">
</p>

[Screen recording on a phone](docs/screenshots/site.webm) (about 11 seconds, WebM): the tooth chart, the symptom helper and a scroll through the page.

- **Tooth chart in the hero:** the patient taps the tooth that bothers them, picks what is wrong and gets the right visit. Urgent cases (swelling, a broken bracket) show a call button first. It is a booking helper, not a diagnosis.
- **About the doctor:** photo or monogram, an optional introduction video that loads only after a tap, bio, years in practice, education timeline
- **Services and prices** as expandable rows, prices in TMT, USD or EUR (the manat price stays visible), price estimate
- **Live status** ("Open now, until 13:00", "Closed today (holiday). Opens Mon at 09:00") in the clinic's time zone, today highlighted, upcoming closures incl. Oraza and Gurban Bayram
- **Book** opens the doctor's Telegram bot with the service selected; without a bot it calls the doctor
- **"How treatment works"**: three steps from the specialty preset next to a scene that plays as you scroll: crooked teeth straighten (orthodontist), the implant sinks in and gets its crown (implantologist), a tooth smiles (pediatric), a clean shine (general, surgeon)
- **Motion without JavaScript:** the tooth chart assembles once per visit (front teeth first), scenes are scroll-driven CSS (`animation-timeline: view()`), rows open smoothly where supported. Browsers without support and visitors with reduced motion see the finished state.
- Three themes from the specialty (`clinical`, `calm`, `playful`), three languages, keyboard and screen-reader friendly, WCAG AA contrast

**Built for slow mobile internet.** The page is rendered to HTML at build time with its CSS and data inlined, so text appears before any script runs and nothing waits on a second request. Budget, checked in CI: HTML ≤ 40 KB and JS ≤ 40 KB compressed (today about 16 KB and 15 KB), one self-hosted font of 16–34 KB per script, no third-party code, video only on tap.

**Architecture** (clean architecture + atomic design, no framework):
```
site/js/domain/      pure rules: money, opening status and holidays, estimate     (no DOM, no texts)
site/js/view-model.js turns config + language + state into what the page shows
site/js/ui/          atoms → molecules → organisms → page: functions from data to escaped HTML
site/js/app.js       the only module that touches the browser: events, storage, language loading
site/css/            tokens → base → atoms → molecules → organisms (raw values only in tokens)
scripts/prerender.mjs  renders the default language at build time
```

### Telegram bot (`bot/`)
**Smart booking**
- **⚡ Earliest available:** after choosing a service, one tap takes the first free time; or choose another day
- **Symptom helper** inside the bot, with a call-back button for urgent cases
- **Real availability:** only free slots are shown, using opening hours, breaks, public holidays, blocked days, service length and a minimum notice period
- **No double booking:** an atomic database check stops two patients from taking the same time

**Fewer no-shows, more returning patients**
- **Reminders** 24 h and 2 h before the visit. The 24 h reminder asks **"Will you come?"** with *I'll come / Cancel / Another time* buttons.
- **Waiting list:** when a day is full, patients can ask to be notified. When someone cancels, everyone waiting for that day gets a message and the first to book gets the slot.
- **Feedback after the visit** (1–5 stars). High ratings are invited to leave a Google review. Low ratings go privately to the doctor.
- **Recall:** e.g. 6 months after a check-up or cleaning, the patient is invited to book again (skipped if they already came back)

**For the doctor**
- Instant alerts for new and cancelled bookings, urgent call-back requests and low ratings
- `/today`, `/tomorrow`: schedule with booking numbers and attendance status (✅ confirmed / ❔ not yet)
- **False bookings:** every new-booking alert has a *Cancel this booking* button (with a confirmation); `/drop 12` cancels booking #12. The patient gets a message and the time is offered to the waiting list.
- `/block 2030-01-15`, `/unblock …`, `/blocks`: close a day (vacation, conference, sick day). If patients are booked on it, the bot first shows who, and asks: *Close and tell the patients*, *Close, tell nobody* or *Leave it open*. `/block` on a closed day shows who has not answered yet.
- `/stats [days]`: bookings, cancellation rate, confirmations, revenue, top services, busiest day, average rating
- `/export`: all appointments as a CSV file that opens in Excel
- `/requests`: open questions and unfinished bookings, each with a *Done* button
- A morning summary of the day's appointments

**No lost patients**
- A message typed outside a booking still shows the menu, and also offers **"Send my question to the doctor"**. The bot asks for a phone number and says when to expect an answer, from the opening hours (lunch break, days off and holidays count as closed).
- A booking left half-way gets **one** reminder to the patient after an hour, never a second one, and none after `/cancel`. The doctor gets a note with the service, the step reached and the phone if given. If the patient books after all, the note closes by itself.
- While the clinic is open the doctor gets each request at once, with a *Done* button. Requests from closed hours come together in one message at opening time. Urgent call-backs still go at once, day or night.
- A long list (many requests at night, or `/requests`) comes in several messages under Telegram's 4096-character limit; a request is never cut in two, and each message has the buttons for its own requests.
- **The doctor answers from Telegram.** Each question has an *Answer* button. The bot shows whom the doctor is answering, and only the next message goes to that patient, on the website chat or in Telegram, marked as written by the doctor. If the doctor writes nothing for 10 minutes, answer mode ends and a later message goes nowhere. The doctor is told whether the patient got it or will see it at their next visit. The patient's next messages go to the doctor until the doctor ends the conversation or 30 minutes pass without a message; booking buttons keep working. The patient never sees the doctor's Telegram account or phone.
- **Moving a visit.** "My appointments" and the 24-hour reminder have a button for another time. The old time stays the patient's until they confirm the new one, and both change in one step, so nobody loses a booking when two people want the same time. Reminders follow the new time, the doctor gets one message with the old and the new time, and the freed time is offered to the waiting list. A booking can be moved 5 times; after that the bot asks to call the clinic.
- **Closed days.** When the doctor closes a day and tells the patients, each gets a message with *Another time* and *Cancel*. The booking stays until the patient answers, so nobody disappears unnoticed; reminders then repeat the message instead of asking "Will you come?". If there is no answer, the booking ends as cancelled when its time comes. Patients the bot cannot be sure to reach (no chat, website chat only, message refused) are on a list to call.
- Requests, and conversations nobody touched, are deleted after 30 days. These times can be changed in the config:

```json
"requests": {"abandoned_after_minutes": 60, "keep_days": 30, "answer_minutes": 10, "chat_minutes": 30}
```

**Patients:** "My appointments" to see, move and cancel visits, urgent help with a call-back request, and three languages picked automatically from Telegram settings.

**Prices** are kept in manat (TMT) and also shown in USD and EUR using rates from the config.

## One config for everything

Everything specific to a doctor lives in [`config/clinic.json`](config/clinic.json). The `specialty` preset in [`presets/dental/`](presets/dental) brings default services (with durations and starting prices), symptoms, FAQ, tagline and theme; any of these set in the config replaces the preset.

| Section | What you set |
|---|---|
| `package`, `features` | `basic`, `standard` or `premium`, plus optional per-feature switches (see Plans) |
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
| `booking` | Slot size, days ahead, minimum notice, reminder times, attendance reminder, waiting list, morning summary time, booking limits (below) |
| `services` | Optional: your own list (id, duration in minutes, price, name, description, `recall_months`); otherwise the preset's |
| `faq` | Optional: your own questions and answers; otherwise the preset's plus common booking questions |
| `telegram_bot_username` | Your bot's username, used by the website buttons |

The bot checks the config at start-up and gives a clear error if something is missing, for example a missing translation, an unknown specialty or a symptom that points to a service that does not exist.

Interface texts live in `locales/en.json`, `locales/ru.json` and `locales/tk.json`. To add a language, add a locale file and add the language code and translations to `clinic.json`.

### Booking limits

So that nobody can fill the doctor's calendar with false bookings, the bot limits open bookings (future, not cancelled).
Past visits and cancelled bookings do not count; cancelling frees a place. The waiting list follows the same limits.

| Setting in `booking` | Default | Counts |
|---|---|---|
| `max_open_per_patient` | 3 | open bookings of one patient (one Telegram account or one website visitor) |
| `max_open_per_phone` | 3 | open bookings with the same phone number, however it is written (`+993 61 234567` = `0099361234567`) |
| `max_per_address_day` | 20 | bookings made on the website chat from one network address in one day (many patients can share an address, so keep it generous); the address is stored only as a keyed hash |

The limits are checked in the same database transaction that saves the booking. Over a limit the patient gets a
friendly message with the clinic's phone number, and nothing about other bookings with the same number.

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

Bookings are stored in SQLite (`data/clinic.db`), readable only by the server's user. The bot copies it every night: see [Copies of the database](#copies-of-the-database).

Or in a container, without Python and Node on the machine: see [Run in Docker](#run-in-docker).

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
bot/backup.py          nightly copies of the database, and restoring one
bot/stats.py, money.py statistics, CSV export, currency formatting
site/                  static website (see Architecture above)
scripts/build_site.sh  resolves the config, copies the site and pre-renders it into _site/ (needs Python 3 and Node 18+)
Dockerfile, compose.yaml   the whole kit in a container (see Run in Docker); scripts/docker_check.py tries it out
update.sh              installs and updates the kit on a server; scripts/update_check.py tries it out
tests/                 pytest suite; tests/js: node --test for the website
```

## First run: connect the doctor's bot

No token to copy into files. Start the server with `python -m bot`. Without a bot token the website, its chat and the admin panel already work (on `WEB_PORT`, default 8080), and the console shows two private links: one to connect a bot and one to set the password of the admin panel.

1. The doctor creates a bot with @BotFather and pastes the token into the setup page. It is checked with Telegram `getMe` and stored only in `data/secrets.json` (file mode 600).
2. The server restarts with the bot by itself.
3. The page shows a code: the doctor sends `/claim CODE` to the bot (within 30 minutes, once) and becomes its owner. From then on bookings and alerts go to the doctor, and `/admin` opens the panel.

<img src="docs/screenshots/setup.png" alt="Setup page: connect your Telegram bot" width="30%">

### Without Telegram

Nothing waits for Telegram. It connects in the background and is tried again until it answers.

| | Website, chat, admin panel | Reminders for website patients | Messages through Telegram |
|---|---|---|---|
| No bot token | work | in the chat | none: the doctor sees bookings and questions in the admin panel |
| Telegram cannot be reached | work | in the chat | wait and go out later (see [When a message cannot be sent](#when-a-message-cannot-be-sent)) |

## Put it on a server, step by step

For somebody who is not a programmer. One server is for one doctor. In the commands, replace `dr-karayeva.example` with your own name.

**1. Rent a server** with Ubuntu and a public IPv4 address. The kit is small: measured without visitors it takes about 41 MB of memory, and its image 422 MB of the disk. In the firewall on the website of the hosting company, open ports 22, 80 and 443.

**2. Buy a domain** and point it to the server: in its DNS settings add an `A` record with the IPv4 address. Add no `AAAA` record. It can take a while until the whole world sees it.

**3. Connect to the server.** Open a terminal on your computer (on Windows: PowerShell). The hosting company gives the user name, often `root` or `ubuntu`, and the address:

```bash
ssh root@203.0.113.10
```

When the user name is not `root`, type `sudo -i` next. All commands from here on are typed on the server.

**4. Install Docker**: copy the commands under "Install using the apt repository" from [Docker's page for Ubuntu](https://docs.docker.com/engine/install/ubuntu/#install-using-the-repository). Afterwards this shows two versions, 25 or newer and 2.24 or newer:

```bash
docker version --format '{{.Server.Version}}' && docker compose version --short
```

**5. Install the kit:**

```bash
apt install -y git
git clone https://github.com/eliotlastdance00-art/dental-clinic-booking-kit.git
cd dental-clinic-booking-kit
echo "DOMAIN=dr-karayeva.example" >> .env
./update.sh
```

At the end it says `Version v… is running.` Open `https://` and your name in a browser: that is the website. When it does not open, see [HTTPS](#https).

**6. Make the link for the doctor's password** and send it to the doctor. It works once, for 24 hours:

```bash
docker compose exec app python -m bot password-link
```

**7. Connect the Telegram bot**, if there is one. The kit works without it too. This shows a link that starts with `https://` and is only for you:

```bash
docker compose logs app | grep -A 1 "To connect a bot"
```

### Updates

Connect to the server as in step 3, then:

```bash
cd dental-clinic-booking-kit
./update.sh
```

It gets the newest version, makes a copy of the database, starts the new version and waits until it is healthy. The website is away for the few seconds between the old and the new one.

- **When something fails, the last line is the command that helps.** Copy it and press Enter.
- `./update.sh v0.4.0` goes to that version, also back to it. An older version cannot read a database that a newer one has changed. Then it prints the command that brings back the copy from before the change. Bookings made after that copy are not in it.
- When the ready image cannot be downloaded from GitHub, the kit is built on the server instead. That takes some minutes.
- Settings stay in `.env`, and changes to `compose.yaml` belong in a file `compose.override.yaml`. Both survive an update.

## Run in Docker

Needs [Docker](https://docs.docker.com/engine/install/) 25 or newer with Compose 2.24 or newer, and nothing else. One server, one doctor.

```bash
git clone https://github.com/eliotlastdance00-art/dental-clinic-booking-kit.git
cd dental-clinic-booking-kit
cp .env.example .env                 # optional: add the bot token; a setup page can take it later
docker compose up -d --wait          # downloads the image, then starts the kit; with --build it uses the files in this folder
docker compose exec app python -m bot password-link
```

The last command prints the link where the doctor sets the password of the admin panel. The website, its chat and the panel are at `http://127.0.0.1:8080`, reachable **only from this machine**. `KIT_PORT=9000` in `.env` changes the port. For patients it needs a domain and [HTTPS](#https).

| What | Command |
|---|---|
| State and problems | `docker compose exec app python -m bot health` |
| Log | `docker compose logs -f app` |
| Copy of the database now | `docker compose exec app python -m bot backup` |
| Bring the last copy back | `docker compose stop`, then `docker compose run --rm app python -m bot restore latest`, then `docker compose up -d --wait` |
| Stop, keep the data | `docker compose down` |
| Certificate, HTTPS | `docker compose logs caddy` |

- **The data** is in the volumes `dental-kit_data` and `dental-kit_backups`. The container can be deleted and created again, nothing is lost. `docker compose down -v` deletes the volumes **with all bookings and all copies**.
- **Copies on another disk:** `BACKUP_DIR=/mnt/other-disk/dr-karayeva` in `.env`. The folder must belong to the kit's user: `sudo install -d -o 10001 -g 10001 -m 700 /mnt/other-disk/dr-karayeva`.
- **Healthy** for Docker (`docker compose ps`) means that the program answers and its database opens. Telegram that cannot be reached or a late copy does not count here, because the website and the panel still work: these are in the health report.
- The program does not run as root, can write only to its volumes, and the image has no token and no patient data.
- `python scripts/docker_check.py` tries all this in a separate, temporary installation: booking, restart, copy and restore, HTTPS. `python scripts/update_check.py` does the same for `./update.sh`, with a version that breaks.
- **A new version** (for the developer): the same number in `bot/__init__.py` and `compose.yaml`, merge, then `git tag v0.4.0 && git push origin v0.4.0`. GitHub tries the image on amd64 and arm64, publishes it, and then follows the guide above on a clean machine.

### HTTPS

1. At the company where the domain was bought, point the name to the server: an `A` record with its IPv4 address. **No `AAAA` record**: the kit answers on IPv4 only, and Let's Encrypt [tries that record first](https://letsencrypt.org/docs/ipv6-support/).
2. Open ports 80 and 443 in the firewall of the hosting company, for everyone. Let's Encrypt checks the name from several places in the world.
3. Write the name into `.env`, without `https://`, and start again:

```bash
echo "DOMAIN=dr-karayeva.example" >> .env
docker compose up -d --wait
```

That is all. [Caddy](https://caddyserver.com/docs/automatic-https) starts next to the kit, gets the certificate by itself and renews it. `http://` leads to `https://`, the links for the doctor have the new address, and the cookie of the admin panel travels only over HTTPS.

- Only ports 80 and 443 are open to the outside. The program itself stays reachable only from this machine. Docker opens ports [past `ufw`](https://docs.docker.com/engine/network/packet-filtering-firewalls/#docker-and-ufw), so a rule there does not close them.
- The certificates are in the volume `dental-kit_certificates`.
- The page does not open? `docker compose logs caddy` says why the certificate was refused. Mostly the name does not point to the server yet, or port 80 is closed.

## Admin panel for the doctor

The doctor edits everything from a phone, without touching files. The panel is served by the bot's own process.

- **Login:** with a password on `/admin/`, or send `/admin` to your bot and get a one-time link (15 minutes, single use).
- **Password:** the doctor sets it on the **Password** page after a login with the bot's link. Without Telegram the provider runs `python -m bot password-link` on the server (as the same user as the bot) and sends the printed link: it works once, for 24 hours, and also replaces a forgotten password. At least 15 characters ([NIST SP 800-63B-4](https://pages.nist.gov/800-63-4/sp800-63b/passwords) for a password without a second factor). A change logs out all other devices.
- **Menu:** grouped pages, always one click away. **Work:** overview, bookings, website chat, ad links. **My website:** profile, contacts, hours, services and prices, photo and video. **Settings:** specialty and look, exchange rates. From 900 px the menu is a side bar; on a phone a sticky bar names the page and has a **Menu** button (works without JavaScript).
- **Overview:** the first page. **Today:** today's bookings (time, service, the patient's first name) and the next free time. **Waiting for you:** unanswered patient questions with a link to answer them in the bot (`/requests`). **Last 30 days:** website chats, questions, bookings and visits (counted like `/stats`), and chats, bookings and visits per ad link. Plan, status and saved versions (with **Undo**) are small, at the bottom. Every number is read from the bot's database; nothing is estimated. With `python -m bot web` the page uses `DB_PATH` only if that database already exists, and otherwise says that bookings appear once the bot runs.
- **Bookings:** today and the next 7 days (a date picker and ← / → move by a week). Each booking shows time, service, patient, phone, where the patient came from (Telegram, website chat, ad code) and its status. **Confirm**, **Cancel** (with an optional reason; the patient gets the same message as when the doctor cancels in Telegram, and anyone on the waiting list for that day is told), **Visited** / **No-show** (a no-show is not counted as a visit in `/stats`). Every change is listed under *Recent changes* and can be undone (visits moved by patients are listed too, but only the patient can move them back); undoing a cancellation books the time again only if it is still free and tells the patient. With `python -m bot web` the list is read only, because only the running bot can tell patients.
- **Bookings on closed days** (at the top of the Bookings page, only when there are any): everyone who is still booked on a day without work, however it was closed: `/block`, a day off, a weekday closed for good, a holiday added later. Each patient is marked *Not told*, *Told, no answer yet* or *Call* with the reason. **Tell the patients** sends the message once per booking. A patient leaves the list when the booking is moved or cancelled, or when the doctor confirms it after the message (they come anyway). Opening the day again puts those who were told on the list to call.
- **Add a booking** (on the Bookings page): for a patient who called or came in. The doctor picks a service, a day, one of the free times, and types the name and phone. The time is taken at once in the bot and on the website. The doctor can book a time that patients can no longer ask for (later today, or further ahead than they may book), but not outside the opening hours. There is no chat with this patient, so the bot sends them nothing: no reminder, no question after the visit, no message when the booking is cancelled. The panel and `/drop` then ask the doctor to call. These bookings count in `/stats`, but not as bookings made by patients.
- **Hours:** 24-hour times (typed as `09:00`, `9:00` or `0900`; no browser shows AM/PM). A day ticked *Closed* hides its times. Breaks are either the same every day (one pair of times, the simple case) or set per day, including none. **Days off** (vacation, conference) are dates or date ranges with a note only the doctor sees: nobody can book them, and the bot and the website show them as closed. If saving would close days that already have bookings, the page first shows who is booked and asks whether to tell them; until then nothing is saved. Shorter hours on an open day are not checked. In the config they are `breaks_by_day` (`{"mon": [["13:00", "14:00"]], "sat": []}`, overrides `breaks` for the days it names) and `days_off` (`[{"from": "2030-01-08", "to": "2030-01-10", "note": "..."}]`); configs with only `breaks` work as before.
- **Lists (services, education):** each row shows its name on the left and the price or year on the right; open it to edit. **Add** opens one empty row, **Move up** / **Move down** change the order (the website follows it), **Remove** saves at once and offers **Undo** (the version history). Every button is part of the form, so it works without JavaScript and keeps what was typed in the other rows.
- **Languages of the texts:** forms with texts in several languages (profile, contacts, services, website chat) have one tab per language, in the order of `languages`; without JavaScript all languages stay visible. Only the main language (`default_language`) is required: a text left empty in another language shows the main language's text on the website and in the bot. Each tab says how many fields are still empty, and a button copies the main language into the empty fields (never over a filled one) as a starting point to translate.
- **Panel language:** TK / RU / EN buttons in the header of every page (only the clinic's languages). The choice is also used for the bot's messages to the doctor.
- **Screenshots for review:** the *Admin screenshots* workflow (on pull requests that change the panel, or by hand) takes 1280 px and 390 px pictures of every page in every language, writes `audit.json` (sideways scrolling, things sticking out of the screen, tap targets under 24 × 24 px), keeps them as a run artifact and, for a pull request, pushes them to the branch `screenshots/pr-<number>` (never merged) so the pull request can show them: `python scripts/admin_demo.py login.txt` + `node scripts/admin_screenshots.mjs login.txt out/`.
- **README pictures:** the *README screenshots* workflow (by hand, or on pull requests that change the website or its script) takes every picture in `docs/screenshots/` and the screen recording from the demo settings in a headless Chromium, on any OS, and for a pull request pushes them to `screenshots/docs-pr-<number>`: build the site (`sh scripts/build_site.sh`), serve `_site/`, start `python scripts/admin_demo.py login.txt` and `python scripts/setup_demo.py setup.txt`, then `node scripts/docs_screenshots.mjs http://127.0.0.1:8097/ login.txt setup.txt out/`. `scripts/screenshot_macos.js` still works on a Mac without installing a browser.
- **Unsaved changes:** leaving a page with changes that were not saved asks first (only when something changed; never after Save). After saving, the message shows at the top and next to the Save button, and screen readers announce it; on an error the cursor goes to the first field to fix. Long forms keep the Save bar at the bottom of the screen.
- **Saving:** every save is checked with the same rules as the bot. Bad input is shown next to the field and never saved. The last 20 versions are kept and **Undo** brings the previous one back.
- **Live changes:** the bot and the website use new settings right away, without a restart.
- **Security:** the password is kept as a salted scrypt hash in `data/admin_password.json` (mode 600); 5 wrong tries block an address for 15 minutes, and the bot's link still works then. Behind nginx or Caddy set `WEB_TRUST_PROXY=1`, otherwise all visitors count as one address. Use https on a public address (`ADMIN_BASE_URL=https://...`), so that nobody on the way can read the password. One-time hashed login tokens, `HttpOnly` + `SameSite=Strict` cookie (`Secure` behind https), CSRF tokens, strict Content-Security-Policy, uploads checked by content (photo ≤ 2 MB, video ≤ 30 MB).

```bash
WEB_PORT=8080 python -m bot   # bot + website + admin panel
python -m bot password-link   # a one-time link to set the panel's password, for a doctor without Telegram
python -m bot web             # website + admin panel only, prints a login link (useful before the bot exists)
```

<p><img src="docs/screenshots/admin-hours-tk.png" alt="Admin panel in Turkmen: opening hours" width="30%"> <img src="docs/screenshots/admin-services.png" alt="Admin panel: services and prices" width="30%"></p>

## Website chat

Patients book in a chat on the doctor's own page, without Telegram (useful where Telegram needs a VPN). It is the same
booking assistant as the Telegram bot: same steps, texts, rules and reminders.

**What it needs**
- The page must come from the bot's own server: `WEB_PORT=8080 python -m bot`. That server answers the chat API and
  builds the page with the chat. Copies on GitHub Pages or any static host have no chat: their book buttons stay
  Telegram links (or the phone when there is no bot), and so do they in browsers without JavaScript.
- The feature `web_chat` (in every plan), and the switch in the admin panel (**Website chat**) left on.
- Behind your own nginx or Caddy (with [`DOMAIN`](#https) in Docker all this is done already):
  - `WEB_TRUST_PROXY=1`, so the limits see each visitor's IP;
  - buffering off for the stream, for example in nginx:
    ```nginx
    location /chat/api/stream {
        proxy_pass http://127.0.0.1:8080;
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_buffering off;
        proxy_read_timeout 1h;
    }
    ```
    The server also sends `X-Accel-Buffering: no`. Where the stream still fails, the page falls back to checking
    for new messages every 15 seconds.

**How it works**
- `POST /chat/api/send` takes what the patient typed or tapped and returns the assistant's answers.
- `GET /chat/api/stream` (Server-Sent Events) brings later messages, such as reminders and waiting-list offers.
  `GET /chat/api/inbox` returns the same messages for polling.
- Each visitor gets a random token from the server, kept in the browser and sent in the `X-Chat-Token` header.
  The server stores only its SHA-256.
- Limits: 30 messages a minute per visitor, 120 per IP, 20 new visitors an hour per IP, 500 characters per message.
- Doctor commands (`/today`, `/admin`, `/claim` ...) do not work from the website.

**Admin panel → Website chat**: switch the chat on or off and write your own greeting in each language (or leave
it empty for the standard one). Changes are live after saving, without a restart.

**Patients without Telegram** get their reminders in the chat the next time they open it; the doctor sees their
phone number in `/today`.

## Ad links: which ad brings bookings

In **Admin panel → Ad links** the doctor creates one link per ad: a short code (2–16 lowercase letters or digits),
a name only the doctor sees, and optionally a service the link opens straight away. The page shows two links to copy:

- **Website:** `https://<your site>/?c=insta1`. The code stays in the address only (no cookies, no storage, no
  third-party trackers). Every Telegram button on the page then carries it, and the website chat sends it with each message.
- **Telegram:** `https://t.me/<bot>?start=book_consult-c-insta1`, or `?start=c-insta1` without a service. This works with
  the existing `book_<service>` links and stays within Telegram's rule for start parameters (at most 64 characters:
  `A–Z a–z 0–9 _ -`).

The bot keeps the **first** code a patient came with and saves it with their booking and with questions and unfinished
bookings for the doctor. `/stats` adds a line per ad: conversations (patients who first came with it) · bookings ·
visits; the CSV export (`/export`) has a `campaign` column. An unknown or malformed code is ignored and `/start` works
as usual. The public site gets only the codes, never the names.

```json
"campaigns": [{"code": "insta1", "name": "Instagram, spring", "service": "consult"}]
```

## Plans

Each installation has a `package` in the config; it switches features on for both the bot and the website. Single features can be turned on or off with `"features": {"video": false}`.

| | Basic | Standard | Premium |
|---|---|---|---|
| Website, 3 languages, Telegram booking, website chat, reminders, symptom helper, price estimate, CSV export | ✅ | ✅ | ✅ |
| Waiting list, recall, ad links with results, feedback, `/stats`, video | | ✅ | ✅ |
| AI assistant and Instagram (planned, not built yet) | | | ✅ |

Settings files from before December 2026 have `"plan"` with the old names. They keep working without a change: `standard` is read as Basic, `pro` as Standard and `ultra` as Premium. New files use `package`.

### Plan, last day and payments

The provider sets the plan on the server. The admin panel shows it but cannot change it, and **Undo** does not touch it.

```bash
python -m bot plan set standard --months 1 --amount 450 --currency TMT --note "cash"
python -m bot plan set premium                  # upgrade, keeps the last day
python -m bot plan extend --months 3 --amount 1300
python -m bot plan show                         # Premium until 2027-04-23 (121 day(s) left)
python -m bot plan history                      # every change and payment
```

The amounts above are examples, not prices. The plan is stored in `data/plan.json` (file mode 600) with a copy in `data/plan.json.bak`, which is used if the file is damaged. Once this file exists, `package` and `features` in the settings are ignored. Without it, the plan in the settings is used and has no end. A running bot notices a change within a minute.

**When a plan ends**

| When | What happens |
|---|---|
| 14, 7 and 1 day before the last day | The doctor gets a Telegram message (between 09:00 and 21:00), each once |
| 7 days after the last day | Everything stays on; the doctor is told until when |
| After that | Only Basic features are on, until the plan is extended |

Booking and reminders work in every state and cannot be switched off by a plan. Nothing is deleted: ad links already given out keep opening the site and booking, people already on the waiting list are still told about a free time, and an uploaded video is kept. A Basic plan that ended also keeps the Basic features: the kit does not lock an installation, that decision stays with the provider.

## Health check and monitoring

- `python -m bot health` prints the installation's state and exits with 1 when something is wrong.
- With `HEALTH_PORT` set, the bot also serves it at `GET /health` (HTTP 200 when ok, 503 otherwise). It has no login, so keep it on the local address (`HEALTH_HOST`, default `127.0.0.1`).
- `/health` on the public website answers only the status, for example `{"status": "ok"}`.
- With `MONITOR_URL` set, the bot posts the same report every few minutes (`HEARTBEAT_MINUTES`, default 5) to a central panel, so a provider can watch all installations.

The report contains:
- status and the list of problems;
- version, plan, enabled features and instance id;
- database check;
- when the last good copy of the database was made and how many copies there are; a failed copy, or none for 48 hours, is a problem;
- time since the reminder job last ran;
- whether Telegram is connected (`connected`, `unreachable`, `refused` for a wrong token, `off` without a bot); more than 5 minutes without it is a problem;
- overdue reminders;
- messages that wait to be sent, that never arrived, and that were refused (counts only, see below);
- bookings today;
- use this month and last month: bookings made, website chats, reminders and recall messages sent (counts only, no patient data);
- recent errors, without the values in them: no names, phones or chat ids.

### Monitoring agent

With Docker, `MONITOR_URL=https://...` in `.env` also starts a small agent next to the program (`python -m bot agent`, in its own container). It opens no port: every few minutes it connects out to the panel. The program then sends no heartbeat of its own, so the panel hears from the installation once.

- It sends the program's health report, with `MONITOR_TOKEN` as a bearer token. When the program does not answer, the agent says so: `"status": "down"`, `"program": "not answering"`, with the plan from the plan file.
- The panel's answer can hold commands. Commands count only when `MONITOR_URL` is https, a redirect is never followed, and only known commands with exactly the expected fields are taken. Nothing runs in a shell and the agent reads no patient data.
- The first command sets the plan as an exact result, never "one month more": `{"commands": [{"id": "c-41", "type": "plan", "package": "standard", "until": "2027-01-31"}]}` (`"until": null` is a plan with no end). The program uses the new plan within a minute.
- Every command has an id. Its result (`"Standard until 2027-01-31"`, or why it was not carried out) is kept in `data/agent.json` and sent with the next report under `"agent": {"results": [...]}`. A command that comes again with the same id is not carried out again; its kept result is sent again.
- A panel from before this ignores the `agent` part, and an answer without commands changes nothing. Without Docker the program keeps sending its own heartbeat; to use the agent there, start `python -m bot agent` with `AGENT_HEALTH_URL` set to the program's `/health` (`HEALTH_PORT`) and leave `MONITOR_URL` out of the program's settings.

### When a message cannot be sent

Reminders, alerts and offers to other chats are stored in the database first and sent second, so a network failure or a restart does not lose them.

| What happens | What the bot does |
|---|---|
| Telegram cannot be reached | The messages wait and are tried again every few minutes. After 10 minutes the health report names it |
| The message is no longer useful | It is dropped: a reminder when the next one is due, after the visit began or was cancelled; an offer when the free time passed; anything else after 3 days |
| The patient blocked the bot, or the chat does not exist | It is not tried again and counts as refused |
| Another error | It is tried 10 times over about 5 hours, then counts as failed |

A message is deleted when it was sent, and its text and chat are erased when it is given up. If Telegram took a message but its answer got lost on the way, the patient can get that message twice.

## Copies of the database

The running bot copies the database, the doctor's settings and the plan every night after 03:00, clinic time. Each copy is checked before it counts, and the last 14 are kept. A damaged database never pushes out the good copies.

```bash
python -m bot backup                     # make a copy now
python -m bot backup list
python -m bot restore latest             # stop the bot first; or the name or path of a copy
python -m bot restore latest --settings  # also replace the doctor's settings and the plan
```

- **Restoring** checks the copy first and changes nothing when the copy is damaged or the bot is running. What was there before stays next to the database in `before-restore-…`. Without `--settings`, the settings and the plan come back only when they are missing or damaged.
- **What is lost:** bookings made after the copy. A reminder sent after the copy can be sent again. New booking numbers continue 10,000 higher, so a button in an old message never reaches another patient's booking.
- **Not in a copy:** the bot token and its owner, the panel password, the doctor's photo and video, and the earlier versions of the settings (**Undo**). On a new server, connect the bot and set the password again.
- **Keep copies elsewhere too.** By default they are in `data/backups`, on the same disk, so they do not help when the disk or the server is lost. Set `BACKUP_DIR` to a folder on another disk, one folder per installation, or download the files.
- **Copies hold patient data** and are not encrypted; only the server's user can read them. Something deleted from the database stays in the nightly copies for up to 14 days, and in the copies made by hand or before an upgrade until you delete them.
- **Upgrades:** the database keeps its own version number. Before a new version of the kit changes it, a copy is made. If that copy fails, the bot does not start and the database stays as it was.

## Oraza and Gurban Bayram dates

These holidays follow the lunar Hijri calendar, so their date moves every year. The kit ships with dates for 2026–2030 and a script that fetches more from the free [Aladhan API](https://aladhan.com/islamic-calendar-api):

```bash
python scripts/update_holidays.py             # this year + 4 years
python scripts/update_holidays.py --dry-run   # only print the dates
```

It uses the Umm al-Qura calendar, which matched every official Turkmen decree we checked (Oraza 2023–2025, Gurban 2023–2025). The official date is confirmed by decree a few days before the holiday. If it differs, edit that entry in `holidays_dated` and delete its `"source"` field: manual entries are never overwritten. The bot does not offer these days, and the website lists the closures coming up in the next 60 days.

## Roadmap
- Google Sheets sync of bookings
- Web admin dashboard
- Deployment guide for a free cloud VM

## License
MIT. See [LICENSE](LICENSE).

Built by **BotForge Studio**. Need this for your practice? Get in touch on Fiverr.
