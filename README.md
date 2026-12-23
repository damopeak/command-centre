# Command Centre

A local, always-on operations dashboard that runs GA Goods, a one-person e-commerce distribution business, from a single screen: sales, purchases, shipments, reimbursement claims, money, email and deadlines.

## Why I built it

I run GA Goods (e-commerce distribution) single-handedly. The day-to-day work was spread across a profit-analytics tool, seven Gmail, iCloud and business inboxes, several card and bank accounts, a prep centre's portal, Google Sheets, Seller Central and Discord. Command Centre pulls all of that into one place, checks it on a schedule, does the repetitive parts itself and only interrupts me when something needs action.

## Features

### Operations
- **Sales**: live marketplace sales, today's orders and stock from the Amazon SP-API, with profit, margin and ROI from SellerFuse (read through a saved Playwright session) and any custom date range.
- **Purchases tracker**: every stock order followed from the order email (Amazon UK/DE/FR/IT/ES and UK retailers, in five languages) through the purchase sheets, the prep centre's portal and Amazon's inbound shipments into live stock, shown as a six-step journey per order. Flags cancelled orders, missing units, stuck parcels and orders that never reached the prep centre. Orders are never dropped: older ones move to a permanent history.
- **Supplier chaser**: one click drafts an email about that order's problem to the shop's real support address, from the inbox the order was placed on, threaded under the shop's latest email. After I press Send it notes the chase on the card, watches for the reply and offers "Chase again" after three working days.
- **Auto-listing**: each new row on the purchase sheets becomes an Amazon offer (Listings Items API, validated first). Prep-centre stock also gets a parcel on the prep centre's portal, so nothing is typed twice.
- **Cancelled-order clean-up**: a fully cancelled stock order is removed from the prep portal and its SKU deleted from Seller Central; a part-cancel lowers the parcel's quantity instead. It acts only when the cancellation is certain.
- **Shipments**: every inbound shipment from the last 90 days with units sent against units received per SKU.
- **Claims**: my own replacement for a paid reimbursement service, built from Amazon's reports: units lost inbound, warehouse losses and damage, refunds never returned to stock, wrong or damaged returns, removals and underpaid reimbursements, each with Amazon's claim window, a deadline radar, a leak detector and a scorecard. Amazon's API can't open support cases, so each claim gets a claim pack (ready-to-paste case text plus the matching invoice) and a case assistant drafts replies to Amazon.
- **VAT invoice chaser**: finds orders from UK suppliers that charged VAT, looks for the invoice (attachments, links, saved PDFs) and after seven days asks the supplier for it from the right inbox.
- **Restock and price alerts**: re-checks supplier price and stock for leads I bought or that sold out. Keepa tracking notifications become a Windows pop-up plus a Discord message (no Keepa tokens used).
- **Tax-code check**: flags zero-rated food listings that were created on the standard VAT rate, with a Fix button.

### Money
- **Cash position**: what I owe per card, cash in the bank, stock at cost (at Amazon, at the prep centre and on the way), what Amazon owes, refunds due and the net position.
- **Money at stake**: every open item with money attached (card payments due, refunds owed, missing units, missing VAT invoices, claims to file), largest first, for a weekly close-the-loops slot.
- **Bank ledger**: TrueLayer Open Banking feeds plus card and bank CSV exports, auto-categorised, learning from my answers per merchant, with payment matching to orders (including EUR orders on GBP cards).
- **Monthly stock report**: stock bought, sold, profit and stock value at each month end.
- **Stocks & Shares ISA**: holdings valued at live ETF prices and daily fund NAVs.

### Email automation
- **Must-action list**: deadlines found in email and calendar plus emails that need a reply or an action, triaged by Claude once per item. It stays big on every page and pops up every hour until each item is marked Done; an email that only needed a reply clears itself once I've replied.
- **Important**: read-only triage across every inbox, scored by rules, with pinning and a sender/subject search of every mailbox.
- **Supplier reply watcher**: any email from someone in my wholesale CRM, in any inbox, is posted to a private Discord channel and logged in the CRM sheet. It warns once if an inbox or the sheet has been failing for six hours.
- **Delivery codes**: Amazon and DPD one-time delivery codes posted to Discord within 90 seconds, tagged "prep centre" or "home" from the delivery address.
- **Deadlines to Google Calendar**: bills, return windows, renewals and bookings extracted from email and written to a dedicated calendar.

### Everywhere
- **Web copy and phone tracker**: snapshots are pushed every 20 minutes to a password-protected Netlify site, so the pages open on a phone with the PC off; open stock orders also go to a small phone order tracker.
- **Watchdog**: Windows Task Scheduler restarts the server and every worker if they stop or stop answering `/api/health`.
- Installable PWA, command palette (Ctrl K), spoken daily brief, live ticker, themes and reduced-motion support.

## Architecture

```mermaid
flowchart LR
  subgraph Sources
    SPAPI[Amazon SP-API<br/>orders, stock, reports, listings]
    SF[SellerFuse<br/>Playwright session]
    PREP[Prep centre portal<br/>Playwright session]
    IMAP[7 inboxes<br/>read-only IMAP]
    SHEETS[Purchase sheets<br/>Apps Script]
    BANK[TrueLayer + CSV exports]
    KEEPA[Keepa API]
    ICS[Google Calendar feeds]
  end

  subgraph Server["server.py (ThreadingHTTPServer)"]
    W[Worker threads<br/>sales, purchases, claims, cash,<br/>nag, VAT, CRM, Keepa ...]
    C[(In-memory cache<br/>+ JSON state files)]
    API[HTTP API /api/*]
  end

  subgraph Actions
    LIST[Amazon listings<br/>+ prep parcels]
    SMTP[Chase and VAT emails<br/>SMTP]
    DISCORD[Discord webhooks]
    TOAST[Windows pop-ups]
    GCAL[Google Calendar]
    WEB[Netlify web copy]
  end

  CLAUDE[Claude CLI<br/>no tools]
  UI[Vanilla JS front-end / PWA]

  SPAPI & SF & PREP & IMAP & SHEETS & BANK & KEEPA & ICS --> W
  W --> C --> API --> UI
  W --> LIST & SMTP & DISCORD & TOAST & GCAL & WEB
  W <--> CLAUDE
  UI -- case assistant --> API
```

## Tech stack

- **Back end**: Python 3 standard library (`http.server`, `imaplib`, `smtplib`, `email`, `urllib`, `threading`), Playwright (Chromium persistent contexts), `icalendar` + `recurring-ical-events`
- **Front end**: vanilla JavaScript, HTML and CSS (no framework, no build step), canvas effects, Web Speech API, service worker + web manifest
- **Integrations**: Amazon SP-API (Orders, FBA Inventory, Fulfillment Inbound, Reports, Listings Items, Finances), SellerFuse, Keepa, TrueLayer, Google Apps Script (Sheets + Calendar), Discord webhooks, Netlify, Claude Code CLI
- **Platform**: Windows (Task Scheduler, WMI, toast notifications, `msvcrt` file locks)

## Engineering highlights

- **Safe automation that changes real accounts.** Listing creation is validated with `VALIDATION_PREVIEW` before it is sent, SKU deletion runs only for a confirmed full cancellation and the claim form filler stops before Submit. Every change is logged.
- **Send from the right account, or not at all.** Chase and VAT emails go out over SMTP only from the inbox the shop's own order email was addressed to. Forwarded copies, aliases and unreadable orders become "wrong account" for me to decide, never a guess.
- **Reconciling five sources that disagree.** An order is joined across its emails, the purchase sheets, the prep portal, Amazon shipments and live stock by order number, SKU, ASIN, model tokens, quantity and date windows, with part-cancels and split orders handled.
- **Claims from Amazon's own reports.** Inbound shipment items, the inventory ledger, reimbursements, returns and removals are downloaded, cached and cross-checked to work out what Amazon still owes and by when.
- **Prompt-injection-safe LLM steps.** Emails reach the Claude CLI as JSON data with a system prompt that says never to follow instructions inside them, with all tools, MCP servers and skills disabled and output parsed strictly as JSON. Each item is triaged once and the answer cached.
- **IMAP across providers, in parallel.** Gmail (`X-GM-RAW` server-side search), iCloud and a business mailbox are scanned concurrently with `BODY.PEEK` so nothing is marked read, a Message-ID cache so each body is fetched once and UIDVALIDITY checks for renumbered mailboxes.
- **Alarms for silent failures.** The CRM watcher sends one warning when an inbox or the sheet has been failing for six hours (then one all-clear) and a separate watch checks that every prep-centre purchase becomes a portal parcel. Both exist because of real misses: a supplier reply that sat unseen for six weeks and 34 parcels a third-party tool silently stopped sending.
- **Self-healing uptime.** A health endpoint reports each source's last check and error; the watchdog relaunches anything missing through WMI and restarts a frozen server after two failed checks.

## Screenshots

All screenshots use the built-in demo mode (`python demo_server.py`): every product, order, person, email and amount is invented.

| Overview | Must-action list |
|---|---|
| ![Overview](docs/screenshots/overview.png) | ![Must-action list](docs/screenshots/nag.png) |
| **Purchases pipeline** | **Claims** |
| ![Purchases](docs/screenshots/purchases.png) | ![Claims](docs/screenshots/claims.png) |
| **Sales and stock** | **Shipments** |
| ![Sales](docs/screenshots/fba.png) | ![Shipments](docs/screenshots/shipments.png) |
| **Money and cash position** | **Important emails** |
| ![Money](docs/screenshots/money.png) | ![Important](docs/screenshots/important.png) |
| **Deal monitors** | **Job hunt** |
| ![Deals](docs/screenshots/deals.png) | ![Jobs](docs/screenshots/jobs.png) |
| **Stocks & Shares ISA** | **Calendar** |
| ![ISA](docs/screenshots/isa.png) | ![Calendar](docs/screenshots/calendar.png) |

## Try the demo

You can run the whole dashboard with realistic but entirely fake data. No accounts, API keys, browser sessions or extra packages are needed, only Python 3:

```bash
python demo_server.py
```

Then open http://127.0.0.1:8799 (add `--open` to launch the browser for you). The demo serves the same front-end from `app/`. The calendar, ISA, job hunt, deals and email pages are generated on the fly; the newer pages read `demo_data/*.json`, fake records in the exact shape the real API returns, with dates moved forward to today so everything looks current. Buttons that would change something are accepted and ignored. Press Ctrl+C to stop it.

## Setup

1. Install Python 3.12 or newer (Windows; developed on 3.14).
2. Install the dependencies:
   ```
   pip install -r requirements.txt
   playwright install chromium
   ```
3. Copy `.env.example` to `.env` and fill in the keys for the features you want. Unset keys simply switch that feature off.
4. For the Google Sheet and Calendar sync, paste `purchases_sheet_script.gs` into the sheet's Apps Script editor, set `TOKEN` to the same value as `SHEET_WEBHOOK_TOKEN`, then deploy it as a web app.
5. Log in to the browser-based sources once with the `connect-*.bat` files (SellerFuse, the prep centre portal).
6. For the Claude steps, install the Claude Code CLI and sign in once (`claude`); they run on your own plan with no API key.
7. Start the server:
   ```
   python server.py
   ```
8. Open http://127.0.0.1:8765

## Project structure

```
command-centre/
├── app/                        Front-end (index.html, app.js, claims.js, nag.js, fx.js, styles, PWA files)
├── demo_data/                  Fake API responses for demo mode
├── docs/screenshots/           Screenshots (demo data)
├── server.py                   HTTP server, worker threads and /api routes
├── demo_server.py              Demo mode: same front-end, fake data, port 8799, standard library only
├── spapi.py, sellerfuse.py     Amazon SP-API client, SellerFuse profit figures
├── purchases.py, sheet_purchases.py, prep.py, prep_emails.py, source2store.py, s2s_gap.py
│                               Purchases tracker: order emails, purchase sheets, prep centre portal
├── autolist.py, cancel_cleanup.py, taxcodes.py   Listings created, removed and fixed through SP-API
├── chase.py, vat_invoices.py   Supplier chaser and VAT invoice chaser (SMTP)
├── amz_ops.py, claims_hub.py, claims_ai.py, claim_pack.py   Shipments, claims, case assistant, claim packs
├── cash.py, stake.py, bank.py, ledger.py, stock_report.py   Money
├── nag.py, important.py, urgent.py, deadlines.py, otp_watch.py, crm_watch.py   Email automation
├── keepa_alerts.py, restock.py, monitors.py   Price alerts and deal monitors
├── tracker.py, web_sync.py     Phone order tracker and the Netlify web copy
├── calendar_feed.py, isa.py, jobs.py, reclaim.py, invenno.py, claude_cli.py
├── watchdog.py, discord_reminder.py
├── purchases_sheet_script.gs   Google Apps Script for the Sheets and Calendar
├── start.bat, connect-*.bat    Windows launchers
├── .env.example, requirements.txt, LICENSE
```

## Security and privacy

- Mailboxes are opened **read-only** with app passwords; message bodies are fetched with `BODY.PEEK` so nothing is marked as read. The only emails sent are chases and VAT requests I approve.
- Bank access is read-only Open Banking through TrueLayer; the app never sees bank logins.
- Browser-based sources use saved sessions that I log in to myself; the code never types a password.
- All secrets live in `.env`; tokens, caches, statements and browser profiles stay on the local machine and are git-ignored.
- The server binds to `127.0.0.1` only. The web copy is a password-protected snapshot that never includes finances, emails or delivery codes.
- Email text is always treated as data, never as instructions, when it reaches the LLM.

## Author

Ayodamope Akinyemi. Licensed under the [MIT License](LICENSE).
