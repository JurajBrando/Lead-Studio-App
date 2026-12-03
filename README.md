# Lead Studio App

An automated affiliate acquisition engine that runs on your own computer and opens
as a mobile app in the browser.

Find → Qualify → Engage → Refer. One workflow: it reads your ICP database and
contact files, scores the companies against the offer you pick, finds and verifies
the decision maker's address, writes the first email, sends it from the mailbox
assigned to that offer, and tracks the replies in a seven-stage sequencer.

## What is in it

- **Find** — scan the whole ICP catalogue by industry, size, technology and job
  position, or hunt company sites, or import your own CSV/XLSX contacts. Files on
  disk are read and written directly, so nothing depends on one master database.
- **Qualify** — 0-100 fit score per offer, with the reasons and blockers shown.
- **Engage** — per-offer mailboxes, MX + SMTP verification with failover between
  several verifiers, and LLM-written unique emails per recipient.
- **Refer** — an approved CSV handover for the offer owner.
- **Sequencer** — All / Contacted / Unsubscribe / Not Interested / Positive Reply /
  Negative Reply / Referred, moving on its own from sends and inbox replies.
- **Upgrades** — the affiliate shelf with the legal notice.
- **Settings** — mailboxes, LLM providers, email verifiers, offers, sending rules.

## Requirements

- Python 3.10 or newer, with `duckdb`. Optional: `cryptography` (mailbox password
  encryption) and `pywin32` (Windows DPAPI).
- Windows, macOS or Linux. The phone connects over the same Wi-Fi.

## Start it

```
python run.py
```

Or double-click `START_AFFILIATES.bat` on Windows. The app opens at
http://127.0.0.1:8787, and the Settings tab shows the LAN address for your phone.

`AFFILIATE_PORT` changes the port, `LS_BIND=127.0.0.1` keeps it off the network.

## Data

The engine reads the Lead Studio install it is pointed at. Set `LS_HOME` to that
folder (default `D:\LeadStudio_Personal`), and `LS_DUCKDB` to the ICP export.

Nothing from `data/` is in this repository: no contacts, no mailboxes, no keys.
Mailbox passwords are stored locally, encrypted with Windows DPAPI, and are only
decrypted in memory while sending.

## Docs

- `README_AFFILIATES.md` — the pipeline stages and the API.
- `README_companies.md` — the company list and the sequencer.
- `AGENTS.md` — the Summer Engine project notes.

## Affiliate notice

The Upgrades tab lists third-party products through affiliate links. A purchase
through one may earn a commission at no extra cost to the buyer. Offers and their
terms are set by the providers, not by this app.
