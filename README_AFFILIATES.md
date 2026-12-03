# Affiliate Engine

Find → Qualify → Engage → Refer. One local workflow that reads the ICP exports and
Lead Studio's offers, mailboxes and mail settings, then produces an approved CSV
handover for an offer owner.

## Start it

Double-click `START_AFFILIATES.bat`, or run:

```
python run.py
```

The app opens at http://127.0.0.1:8787. Set `AFFILIATE_PORT` to use another port.

## Use it on your phone

The server listens on the local network, so a phone on the same Wi-Fi can open it.
The Settings tab shows the exact address, usually `http://192.168.x.x:8787/find/`.

1. Open that address in the phone browser.
2. Add it to the home screen (iPhone: Share > Add to Home Screen; Android: menu >
   Add to Home screen). The manifest, icons and service worker make it open
   full-screen like an app.
3. Allow Python or TCP port 8787 through Windows Defender Firewall on private
   networks the first time Windows asks.

The computer must stay on: the app reads its files and sends mail from there. To
keep it off the network again, start it with `LS_BIND=127.0.0.1`.

## What each stage does

- **Find** pulls candidates for the selected offer from
  `data/icp_exports/icp_exports.duckdb` (read-only). It mixes `crm_verified_leads`
  with `new_icp_discovery_leads`, normalises company, person, title, country and
  size, and skips addresses already in the pipeline.
- **Qualify** scores each lead 0-100 from ICP fit, pain, timing, pay, seniority,
  mailbox type and industry match against the offer's own keyword list. Tier A/B/C
  stays in the pipeline; tier D is rejected. Role mailboxes such as `info@` and
  `sales@` are penalised, and domains already over-represented are pushed down.
- **Engage** writes a first email from the lead's real attributes and the offer's
  own commission, price and affiliate link. Compose and approve are free. Sending
  is approval-gated: the Send button asks once, respects the sending window and
  each mailbox's daily limit, and picks the least recently used mailbox.
  **Check replies** reads the inboxes that actually sent, marks real replies as
  `replied`, and rejects bounces and out-of-office messages.
- **Refer** writes a UTF-8 CSV to `data/handovers/` with every approved or engaged
  lead, then marks those leads referred. Nothing is sent to the offer owner
  automatically; you hand over the file.

## Radar tools

The **Radar** card in Find adds five sourcing tools. Keys go in Settings - Keys.

- **Brand watch** (free) builds lookalike names for a brand - TLD swaps, keyword
  and hyphen variants, typos and homoglyphs - then asks DNS which ones resolve and
  accept mail. Findings can be added to the company list as leads.
- **Dork sweep** (Serper key) runs marketplace and fake-shop Google dorks and keeps
  only domains that carry the brand name, so retailers and social media drop out.
- **OpenStreetMap** (free, no key) pulls clinics for Dermis and trades for QuoteIQ
  through Nominatim and Overpass, then imports them into the selected offer.
  Data is ODbL - credit "(c) OpenStreetMap contributors".
- **Treg** (paid token, usually free on the public route) verifies emails in bulk
  and looks up Google Maps businesses.
- **Domain check** removes names that no longer exist. DNSniffer uses the key and
  its certificate record. Common Crawl is free and keyless: it reads the Hugging
  Face host index (`commoncrawl/host-index-testing-v2`), picks the parquet part
  that holds the name and reports `live` (with its page count), `seen` (crawled,
  no 200s) or `missing`. The newest crawl in that dataset is CC-MAIN-2025-18, so
  a very new site can show as missing. The first lookup takes about 30 s (part
  ranges plus one part scan); results are cached in `data/affiliates.db` for 30
  days and the part ranges in `data/cc_ranges.json` for 7, so repeats are instant.

Brands, findings and OSM results live in `data/affiliates.db`; nothing is written
to Lead Studio's own files.

## Fill from Common Crawl (WARC)

**Fill from Common Crawl** in the Companies toolbar fills the gaps for contacts
that have no email, no technology list, or both. It does two steps per domain:

1. **Search the index.** It reads the Common Crawl columnar index published in the
   Hugging Face bucket `commoncrawl/commoncrawl` at
   `cc-index/table/cc-main/warc/crawl=CC-MAIN-*/subset=warc`. The parts are sorted
   by SURT URL, so a domain needs one part and one row group. The two newest crawls
   are tried; the index row gives the WARC file, byte offset and length.
2. **Download the record.** A ranged GET on `data.commoncrawl.org` brings just that
   record. It is gzip decompressed and parsed for emails (including Cloudflare
   `data-cfemail` and `[at]`/`(dot)` obfuscation) and for technology markers
   (Shopify, WooCommerce, HubSpot, Klaviyo, Meta Pixel, Google Ads, HYROS, clinic
   booking tools and so on). Homepages are read first, then contact and about
   pages, so an address is more likely to come from a contact page.

Only contacts missing an email or a technology list are touched. A found address
is checked for a working MX record before it is written; the full provider
verification stays in the normal **Verify emails** button. Results are written to
the contact's source file, the offer's live CSV and the candidate database. The
run is a background job with progress and a Stop button.

The first run reads the parquet footers for the crawls it needs (about 20 s per
crawl, in parallel) and caches them per crawl in `data/warc_index.json` for a
week. Domain lookups are cached for 14 days in `data/affiliates.db`
(`warc_lookup`), and a domain already processed is remembered in `warc_seen`, so
repeats and other contacts at the same domain are cheap. A typical new domain
takes 10-40 s; a cache hit is instant. The homepage of a large brand often lists
no email at all - the contact page is preferred, but a form-only site can still
come back with technology and no address.

## Where data lives

| What | Where | Access |
| --- | --- | --- |
| Candidate database | `.../LeadStudio_Personal/data/icp_exports/icp_exports.duckdb` | read-only |
| Offers, mailboxes, settings | `.../LeadStudio_Personal/data/leadstudio.db` and `settings.json` | read-only |
| Pipeline state | `data/affiliates.db` | read/write, engine only |
| Handovers | `data/handovers/*.csv` | written on demand |

The engine never writes to Lead Studio's SQLite or DuckDB. Sending uses Lead
Studio's own `engine.mail.smtp_send`, so the mailbox passwords and OAuth tokens
already saved there are the ones used.

Override the Lead Studio location with `LS_HOME` and the DuckDB file with
`LS_DUCKDB`.

## Email rules

The copy follows the campaign notes: under 120 words, peer-to-peer, no hype or
exclamation marks, one observation from the lead's own data, the math, what the
product does, and one low-friction question. Numbers come from the size band and a
stable hash of the email, so no two leads get the same math. There are no
invented case studies and no unresolved placeholders. The affiliate link and a
short disclosure are appended automatically.

Edit the wording in `engine_app/compose.py`. Qualification thresholds are at the
top of `engine_app/qualify.py` (`TIER_A`, `TIER_B`, `REJECT`).

## Sender name

The signature uses Lead Studio's `sender_name` setting. If that is empty, it uses
the `from_name` of the first active mailbox, then `company_name`.

## Send safety

- Sending needs `confirm: true` on the API and a confirmation in the UI.
- The sending window and weekday rule come from Lead Studio's `sending` settings.
- Each mailbox's `daily_limit` is counted from the engine's own send log.
- Suppressed addresses are never sent to.
- If the window is closed, the UI warns before forcing a send.

## Troubleshooting

- **"Cannot reach" banner**: the Lead Studio folder, DuckDB or SQLite path is
  wrong. Set `LS_HOME` or `LS_DUCKDB`.
- **No leads**: try another country or size, clear the industry filter, or raise
  the pull count. `crm_verified_leads` and discovery rows are different pools.
- **No mailbox**: Lead Studio has 709 active mailboxes, but a send needs a saved
  SMTP password (or an OAuth refresh token).
- **Port busy**: close the other engine window or set `AFFILIATE_PORT`.

## Checks

`python smoke_affiliates.py` reads the sources, scores a sample from every offer
and composes an email for each, printing word counts and any failure. It does not
write to the pipeline database.
