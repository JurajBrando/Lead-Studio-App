"""Enrich missing emails and technologies from Common Crawl WARC records.

Step 1, the index: the Common Crawl columnar index published in the Hugging
Face bucket ``cc-index/table/cc-main/warc/crawl=*/subset=warc``. Parts are
sorted by SURT URL, so a domain needs one part and one row group. The part
ranges and row-group ranges come from the parquet footers and are cached in
``data/warc_index.json`` for a week.

Step 2, the record: the index row points at a WARC file, byte offset and
length on data.commoncrawl.org. One ranged GET brings the record, gzip
decompresses it, and the HTML gives the emails and the technology markers.

Only contacts that lack an email or a technology list are touched. Results
are cached per domain so a second run is cheap.
"""
import gzip
import html as html_mod
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from . import files_store, paths, source, state, verify

UA = "LeadStudio/1.0 (local lead research)"
BUCKET = "https://huggingface.co/buckets/commoncrawl/commoncrawl/resolve/"
TREE = "https://huggingface.co/api/buckets/commoncrawl/commoncrawl/tree/"
INDEX = "cc-index/table/cc-main/warc"
DATA = "https://data.commoncrawl.org/"
PART_TTL = 7 * 86400
HIT_TTL = 14 * 86400
SEEN_TTL = 14 * 86400
MAX_LOOKUP = 200
MAX_RECORDS = 8
MAX_FETCH = 4
COLUMNS = ["url_surtkey", "url", "fetch_status", "content_mime_type",
           "warc_filename", "warc_record_offset", "warc_record_length"]

_STATE = {"crawl": "", "crawls": [], "ts": 0}
_PARTS = {}
_RANGES = {}
_RANGES_TS = {}
_INDEX_LOCK = threading.Lock()
_INDEX_LOADED = False
_FS = None

EMAIL_RX = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
TITLE_RX = re.compile(r"(?is)<title[^>]*>(.*?)</title>")
META_RX = re.compile(
    r"(?is)<meta[^>]+name=[\"']description[\"'][^>]+content=[\"'](.*?)[\"']")
CF_RX = re.compile(r'data-cfemail=["\']([0-9a-fA-F]+)["\']')

JUNK_DOMAINS = {
    "example.com", "example.org", "domain.com", "email.com", "yourdomain.com",
    "sentry.io", "wixpress.com", "w3.org", "schema.org", "google.com",
    "googlemail.com", "facebook.com", "cloudflare.com", "wordpress.com",
}
JUNK_LOCAL = {"noreply", "no-reply", "donotreply", "postmaster", "abuse",
              "webmaster", "privacy", "dmca"}
BAD_TLD = re.compile(r"\.(png|jpe?g|gif|webp|svg|css|js|woff2?|ttf)$", re.I)

TECH_SIGNS = [
    ("Shopify", ("cdn.shopify.com", "shopify.com", "shopifycdn")),
    ("WooCommerce", ("woocommerce",)),
    ("Magento", ("magento", "mage/cookies")),
    ("BigCommerce", ("bigcommerce",)),
    ("Wix", ("wixstatic.com", "wix.com")),
    ("Squarespace", ("squarespace.com", "squarespace-cdn")),
    ("Webflow", ("webflow.io", "webflow.com")),
    ("WordPress", ("wp-content", "wp-includes")),
    ("Next.js", ("/_next/", "__next_data__")),
    ("React", ("data-reactroot", "react-dom")),
    ("HubSpot", ("hs-scripts.com", "hubspot.com", "hsforms")),
    ("Klaviyo", ("klaviyo.com",)),
    ("Mailchimp", ("mailchimp.com", "chimpstatic")),
    ("Meta Pixel", ("connect.facebook.net", "fbq(")),
    ("Google Ads", ("googleadservices.com", "googlesyndication.com",
                    "gtag/js?id=aw-", "google_conversion_id")),
    ("Google Analytics", ("google-analytics.com", "gtag/js?id=g-", "ga(")),
    ("Google Tag Manager", ("googletagmanager.com/gtm",)),
    ("TikTok Pixel", ("analytics.tiktok.com", "ttq.load")),
    ("LinkedIn Insight", ("snap.licdn.com", "_linkedin_partner_id")),
    ("Bing UET", ("bat.bing.com", "uetq")),
    ("Pinterest Tag", ("pintrk(", "s.pinimg.com/ct")),
    ("HYROS", ("hyros.com", "t.hyros.com")),
    ("Triple Whale", ("triplewhale", "triple whale")),
    ("Northbeam", ("northbeam",)),
    ("Wicked Reports", ("wickedreports",)),
    ("Segment", ("segment.com/analytics", "cdn.segment.com")),
    ("Calendly", ("calendly.com",)),
    ("Acuity", ("acuityscheduling",)),
    ("Booksy", ("booksy.com",)),
    ("Fresha", ("fresha.com",)),
    ("Mindbody", ("mindbodyonline", "mindbody")),
    ("Zenoti", ("zenoti",)),
    ("Jobber", ("getjobber", "jobber.com")),
    ("Housecall Pro", ("housecallpro", "housecall pro")),
    ("ServiceTitan", ("servicetitan",)),
    ("QuoteIQ", ("quoteiq",)),
    ("Intercom", ("intercom.io", "intercomcdn")),
    ("Drift", ("drift.com", "driftt")),
    ("Zendesk", ("zendesk",)),
    ("Stripe", ("js.stripe.com", "stripe.com/v3")),
    ("Cloudflare", ("cdnjs.cloudflare.com", "cloudflare")),
]

_JOBS = {}
_LOCK = threading.Lock()
_LAST = {"id": ""}


# --------------------------------------------------------------- the index
def _fs():
    global _FS
    if _FS is None:
        import fsspec
        _FS = fsspec.filesystem("http", block_size=1 << 20)
    return _FS


def _tree(path):
    url = TREE + urllib.parse.quote(path, safe="/=") + "?recursive=false"
    request = urllib.request.Request(
        url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        data = json.loads(response.read().decode("utf-8", "replace") or "[]")
    return data if isinstance(data, list) else []


def _crawls():
    if _STATE["crawls"] and time.time() - _STATE["ts"] < PART_TTL:
        return _STATE["crawls"]
    try:
        names = sorted(str(e.get("path") or "").rsplit("=", 1)[-1]
                       for e in _tree(INDEX) if e.get("type") == "directory")
        names = [name for name in names if name.startswith("CC-MAIN-")]
    except (urllib.error.URLError, OSError, ValueError):
        return _STATE["crawls"]
    _STATE.update({"crawls": names, "ts": time.time()})
    return names


def _parts(crawl):
    hit = _PARTS.get(crawl)
    if hit and time.time() - hit[0] < PART_TTL:
        return hit[1]
    try:
        parts = sorted(str(e.get("path") or "")
                       for e in _tree(INDEX + "/crawl=" + crawl + "/subset=warc")
                       if str(e.get("path") or "").endswith(".parquet"))
    except (urllib.error.URLError, OSError, ValueError):
        return []
    _PARTS[crawl] = (time.time(), parts)
    return parts


def _footer(path):
    import pyarrow.parquet as pq
    file = pq.ParquetFile(_fs().open(BUCKET + path, "rb"))
    meta = file.metadata
    index = file.schema_arrow.get_field_index("url_surtkey")
    groups = []
    for group in range(meta.num_row_groups):
        stats = meta.row_group(group).column(index).statistics
        if stats and stats.has_min_max:
            groups.append([stats.min, stats.max])
    if not groups:
        return {"path": path, "low": "", "high": "", "groups": []}
    return {"path": path, "low": min(g[0] for g in groups),
            "high": max(g[1] for g in groups), "groups": groups}


def _index_cache_path():
    return os.path.join(paths.STATE_DIR, "warc_index.json")


def _load_index_cache():
    global _INDEX_LOADED
    if _INDEX_LOADED:
        return
    _INDEX_LOADED = True
    try:
        with open(_index_cache_path(), "r", encoding="utf-8") as fh:
            saved = json.load(fh)
    except (OSError, ValueError):
        return
    entries = saved.get("crawls")
    if not isinstance(entries, dict):
        return
    for crawl, entry in entries.items():
        if not isinstance(entry, dict):
            continue
        ts = float(entry.get("ts") or 0)
        parts = entry.get("parts") or []
        ranges = entry.get("ranges") or []
        if parts:
            _PARTS[crawl] = (ts, parts)
        if ranges:
            _RANGES[crawl] = ranges
            _RANGES_TS[crawl] = ts


def _save_index_cache():
    data = {"crawls": {}}
    for crawl, ranges in _RANGES.items():
        ts = _RANGES_TS.get(crawl) or 0
        parts = (_PARTS.get(crawl) or (0, []))[1]
        data["crawls"][crawl] = {"ts": ts, "parts": parts, "ranges": ranges}
    tmp = _index_cache_path() + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, _index_cache_path())
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass


def _ranges(crawl, parts):
    _load_index_cache()
    now = time.time()
    hit = _RANGES.get(crawl)
    if hit and now - _RANGES_TS.get(crawl, 0) < PART_TTL:
        return hit
    with _INDEX_LOCK:
        hit = _RANGES.get(crawl)
        if hit and time.time() - _RANGES_TS.get(crawl, 0) < PART_TTL:
            return hit
        try:
            with ThreadPoolExecutor(max_workers=8) as pool:
                ranges = sorted((r for r in pool.map(_footer, parts) if r["low"]),
                                key=lambda r: r["low"])
        except Exception:  # noqa: BLE001 - a broken part must not kill the run
            return []
        _RANGES[crawl] = ranges
        _RANGES_TS[crawl] = time.time()
        _PARTS[crawl] = (_RANGES_TS[crawl], parts)
        _save_index_cache()
        return ranges


def _surt(host):
    host = str(host or "").strip().lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    return ",".join(reversed([part for part in host.split(".") if part]))


def _host_of_surt(value):
    """com,nike,www)/path -> www.nike.com"""
    key = str(value or "").split(")", 1)[0]
    return ".".join(reversed([part for part in key.split(",") if part]))


def _host_matches(value, domain):
    host = _host_of_surt(value)
    return host == domain or host.endswith("." + domain)


def _rank(url):
    parts = urllib.parse.urlsplit(str(url or ""))
    path = parts.path.lower()
    if path in ("", "/", "/index.html", "/home"):
        return 0 if not parts.query else 2.5
    if any(word in path for word in ("contact", "kontakt", "contacto", "contatti")):
        return 1
    if any(word in path for word in ("about", "o-nas", "impressum", "team", "company")):
        return 2
    return 3 + min(len(path), 120) / 400.0


def _cache():
    conn = state.conn()
    conn.execute(
        "CREATE TABLE IF NOT EXISTS warc_lookup (domain TEXT PRIMARY KEY, "
        "crawl TEXT DEFAULT '', records TEXT DEFAULT '[]', ts INTEGER DEFAULT 0)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS warc_seen (domain TEXT PRIMARY KEY, "
        "email TEXT DEFAULT '', tech TEXT DEFAULT '', status TEXT DEFAULT '', "
        "ts INTEGER DEFAULT 0)")
    return conn


def _find(domain):
    """The best WARC records for one domain, from the newest crawl."""
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    conn = _cache()
    row = conn.execute("SELECT crawl, records, ts FROM warc_lookup WHERE domain=?",
                       (domain,)).fetchone()
    if row and time.time() - int(row["ts"] or 0) < HIT_TTL:
        _STATE["crawl"] = row["crawl"] or ""
        return row["crawl"], json.loads(row["records"] or "[]")
    base = _surt(domain)
    high = base + "\uffff"
    for crawl in list(reversed(_crawls()))[:2]:
        parts = _parts(crawl)
        ranges = _ranges(crawl, parts) if parts else []
        rows = []
        for part in ranges:
            if part["low"] > high or part["high"] < base:
                continue
            groups = [i for i, (low, top) in enumerate(part["groups"])
                      if top >= base and low <= high]
            if not groups:
                continue
            try:
                file = pq.ParquetFile(_fs().open(BUCKET + part["path"], "rb"))
                table = file.read_row_groups(groups, columns=COLUMNS)
            except Exception:  # noqa: BLE001 - a broken part must not kill the run
                continue
            mask = pc.and_(
                pc.starts_with(table.column("url_surtkey"), pattern=base),
                pc.equal(table.column("fetch_status"), 200))
            mime = pc.fill_null(
                pc.match_substring(table.column("content_mime_type"), "html"), False)
            rows = [row for row in table.filter(pc.and_(mask, mime)).to_pylist()
                    if _host_matches(row.get("url_surtkey"), domain)]
            if rows:
                break
        if not rows:
            continue
        best = {}
        for item in rows:
            url = str(item.get("url") or "")
            if not url or url in best:
                continue
            best[url] = item
        ordered = sorted(best.values(), key=lambda item: _rank(item.get("url")))
        records = [{
            "url": item.get("url"),
            "warc_filename": item.get("warc_filename"),
            "offset": int(item.get("warc_record_offset") or 0),
            "length": int(item.get("warc_record_length") or 0),
        } for item in ordered[:MAX_RECORDS] if item.get("warc_filename")]
        conn.execute("INSERT OR REPLACE INTO warc_lookup (domain, crawl, records, ts) "
                     "VALUES (?,?,?,?)", (domain, crawl, json.dumps(records), state.now()))
        conn.commit()
        _STATE["crawl"] = crawl
        return crawl, records
    return "", []


# --------------------------------------------------------------- the record
def _record(record):
    """One ranged GET on data.commoncrawl.org, gzip decompressed."""
    start = int(record.get("offset") or 0)
    length = int(record.get("length") or 0)
    if not record.get("warc_filename") or length <= 0:
        return None
    request = urllib.request.Request(
        DATA + record["warc_filename"],
        headers={"Range": "bytes=%d-%d" % (start, start + length - 1),
                 "User-Agent": UA, "Accept-Encoding": "identity"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            raw = response.read(length)
        data = gzip.decompress(raw)
    except (urllib.error.URLError, OSError, ValueError, EOFError):
        return None
    blocks = data.split(b"\r\n\r\n", 2)
    if len(blocks) < 3:
        return None
    http_head, body = blocks[1], blocks[2]
    charset = "utf-8"
    match = re.search(rb"(?i)content-type:.*charset=([\w\-]+)", http_head)
    if match:
        charset = match.group(1).decode("ascii", "ignore") or "utf-8"
    try:
        return body.decode(charset, "ignore")
    except LookupError:
        return body.decode("utf-8", "ignore")


def _cf_decode(text):
    """Cloudflare-protected addresses: hex pairs XORed with the first byte."""
    def one(match):
        raw = bytes.fromhex(match.group(1))
        if len(raw) < 2:
            return ""
        key = raw[0]
        return "".join(chr(byte ^ key) for byte in raw[1:])
    return CF_RX.sub(lambda m: one(m), text)


def _emails(html, domain):
    text = _cf_decode(str(html or ""))
    text = re.sub(r"\s*[\[\(\{]\s*(?:at|@)\s*[\]\)\}]\s*", "@", text, flags=re.I)
    text = re.sub(r"\s*[\[\(\{]\s*(?:dot|\.)\s*[\]\)\}]\s*", ".", text, flags=re.I)
    text = html_mod.unescape(text)
    out = []
    for raw in EMAIL_RX.findall(text):
        addr = raw.strip().strip(".,;:()<>\"'").lower()
        if not verify.valid_email(addr):
            continue
        local, host = addr.rsplit("@", 1)
        if host in JUNK_DOMAINS or BAD_TLD.search(host) or local in JUNK_LOCAL:
            continue
        if host == domain or host.endswith("." + domain):
            rank = 0 if local.split("+")[0] not in verify.ROLE_PREFIXES else 1
        else:
            rank = 2
        out.append((rank, len(addr), addr))
    seen, ordered = set(), []
    for _, _, addr in sorted(out):
        if addr not in seen:
            seen.add(addr)
            ordered.append(addr)
    return ordered[:6]


def _tech(html):
    low = str(html or "").lower()
    return [label for label, markers in TECH_SIGNS
            if any(marker in low for marker in markers)]


def _describe(html):
    text = str(html or "")
    title = TITLE_RX.search(text)
    meta = META_RX.search(text)
    parts = []
    if title:
        parts.append(re.sub(r"\s+", " ", html_mod.unescape(title.group(1))).strip()[:160])
    if meta:
        parts.append(re.sub(r"\s+", " ", html_mod.unescape(meta.group(1))).strip()[:240])
    return " - ".join(part for part in parts if part)[:400]


def extract(html, domain):
    return {"emails": _emails(html, domain), "tech": _tech(html),
            "description": _describe(html)}


# --------------------------------------------------------------- enrichment
def _merge_tech(*values):
    seen, out = set(), []
    for value in values:
        for part in re.split(r"[,;|]", str(value or "")):
            part = part.strip()
            key = part.lower()
            if part and key not in seen:
                seen.add(key)
                out.append(part)
    return ", ".join(out)


def _save(updates):
    conn = state.conn()
    for row in updates:
        conn.execute(
            "UPDATE candidates SET email=?, technologies=?, description=?, updated_ts=? "
            "WHERE id=?",
            (row["email"], row["technologies"], row["description"],
             row["updated_ts"], row["id"]))
    conn.commit()


def enrich_rows(offer_name, rows, limit=25, verify_email=True):
    rows = [r for r in (rows or [])
            if r.get("domain") and (not str(r.get("email") or "").strip()
                                    or not str(r.get("technologies") or "").strip())]
    rows = rows[:max(1, min(int(limit or 25), MAX_LOOKUP))]
    if not rows:
        return {"ok": True, "checked": 0, "emails": 0, "techs": 0, "records": 0,
                "crawl": _STATE["crawl"], "empty": True}
    conn = _cache()
    now = state.now()
    updates, found_email, found_tech, fetched = [], 0, 0, 0
    for row in rows:
        domain = str(row.get("domain") or "").strip().lower()
        seen = conn.execute(
            "SELECT email, tech, status, ts FROM warc_seen WHERE domain=?",
            (domain,)).fetchone()
        if seen and now - int(seen["ts"] or 0) < SEEN_TTL:
            cached_email = str(seen["email"] or "").strip()
            cached_tech = str(seen["tech"] or "").strip()
            email = str(row.get("email") or "").strip()
            if not email and cached_email:
                email = cached_email
                found_email += 1
            merged = _merge_tech(row.get("technologies"), cached_tech)
            if cached_tech and merged != str(row.get("technologies") or ""):
                found_tech += 1
            if (email != str(row.get("email") or "").strip()
                    or merged != str(row.get("technologies") or "")):
                updates.append({
                    "id": row.get("id"), "old_email": row.get("email"), "email": email,
                    "domain": domain, "technologies": merged[:300],
                    "description": (row.get("description") or "")[:500],
                    "updated_ts": now, "source_path": row.get("source_path"),
                })
            continue
        crawl, records = _find(domain)
        emails, tech, description = [], [], ""
        for record in records[:MAX_FETCH]:
            html = _record(record)
            if not html:
                continue
            fetched += 1
            got = extract(html, domain)
            emails = emails or got["emails"]
            tech = _merge_tech(tech, ", ".join(got["tech"]))
            description = description or got["description"]
            if emails and tech:
                break
        email = str(row.get("email") or "").strip()
        discovered = ""
        status = "empty"
        if not email and emails:
            for candidate in emails:
                if not verify_email:
                    email = candidate
                    discovered = candidate
                    break
                result = verify.verify(candidate, {"mx": True, "provider": False})
                if result.get("status") != "invalid":
                    email = candidate
                    discovered = candidate
                    status = result.get("status") or "valid"
                    break
            if not email:
                status = "no-mail"
        merged = _merge_tech(row.get("technologies"), tech)
        if email and not str(row.get("email") or "").strip():
            found_email += 1
        if tech and merged != str(row.get("technologies") or ""):
            found_tech += 1
        if emails or tech:
            status = status if status != "empty" else "ok"
        conn.execute("INSERT OR REPLACE INTO warc_seen (domain, email, tech, status, ts) "
                     "VALUES (?,?,?,?,?)",
                     (domain, discovered, tech[:300], status or "empty", now))
        if not email and not tech:
            continue
        updates.append({
            "id": row.get("id"), "old_email": row.get("email"), "email": email,
            "domain": domain, "technologies": merged[:300],
            "description": (row.get("description") or description or "")[:500],
            "updated_ts": now, "source_path": row.get("source_path"),
        })
    conn.commit()
    if updates:
        _save(updates)
        files_store.write_enrichment_many(updates, offer_name, with_email=True)
    return {"ok": True, "checked": len(rows), "emails": found_email, "techs": found_tech,
            "records": fetched, "crawl": _STATE["crawl"],
            "found": len(updates)}


# --------------------------------------------------------------- background job
def _job(job_id):
    with _LOCK:
        job = _JOBS.get(job_id)
        return dict(job) if job else None


def _update(job_id, **fields):
    with _LOCK:
        job = _JOBS.get(job_id)
        if job:
            job.update(fields)


def _public(job):
    out = dict(job or {})
    out.pop("cancel", None)
    out["items"] = (out.get("items") or [])[:60]
    return out


def _targets(offer_name, limit, ids=None):
    if ids:
        rows = [state.get_candidate(int(i)) for i in ids]
        return [r for r in rows if r]
    offer = None
    for row in source.offers():
        if row["name"] == offer_name:
            offer = row
            break
    if not offer:
        return []
    rows = state.list_candidates(offer_id=offer["id"], limit=3000)
    return [r for r in rows
            if r.get("domain") and (not str(r.get("email") or "").strip()
                                    or not str(r.get("technologies") or "").strip())]


def start(offer, limit=25, verify_email=True, ids=None):
    offer = (offer or "").strip()
    if not offer:
        return {"ok": False, "error": "Pick an offer first."}
    try:
        limit = max(1, min(int(limit or 25), MAX_LOOKUP))
    except (TypeError, ValueError):
        limit = 25
    rows = _targets(offer, limit, ids)[:limit]
    if not rows:
        return {"ok": False,
                "error": "Every contact here already has an email and a technology list."}
    job_id = "warc-%d" % int(time.time() * 1000)
    job = {"ok": True, "id": job_id, "offer": offer, "status": "running",
           "stage": "starting", "checked": 0, "total": len(rows), "emails": 0,
           "techs": 0, "records": 0, "crawl": "", "items": [], "errors": [],
           "took_ms": 0, "cancel": False, "started": time.time()}
    with _LOCK:
        _JOBS[job_id] = job
        _LAST["id"] = job_id
    thread = threading.Thread(target=_run, args=(job_id, offer, rows, bool(verify_email)),
                              name="warc", daemon=True)
    thread.start()
    return {"ok": True, "job_id": job_id, "total": len(rows), "offer": offer}


def _run(job_id, offer_name, rows, verify_email):
    started = time.time()
    _update(job_id, stage="reading the index")
    emails = techs = records = 0
    items = []
    try:
        for index, row in enumerate(rows):
            job = _job(job_id)
            if not job or job.get("cancel"):
                _update(job_id, status="stopped", stage="stopped")
                break
            domain = str(row.get("domain") or "").strip().lower()
            _update(job_id, stage=domain, checked=index)
            summary = enrich_rows(offer_name, [row], limit=1, verify_email=verify_email)
            emails += summary.get("emails") or 0
            techs += summary.get("techs") or 0
            records += summary.get("records") or 0
            if summary.get("emails") or summary.get("techs"):
                items.append({"domain": domain, "email": summary.get("emails") or 0,
                              "tech": summary.get("techs") or 0})
            _update(job_id, checked=index + 1, emails=emails, techs=techs,
                    records=records, crawl=summary.get("crawl") or "",
                    items=items[-60:], took_ms=int((time.time() - started) * 1000))
        else:
            _update(job_id, status="done", stage="done",
                    took_ms=int((time.time() - started) * 1000))
    except Exception as exc:  # noqa: BLE001
        _update(job_id, status="error", stage="error", error=str(exc),
                took_ms=int((time.time() - started) * 1000))


def status(job_id=""):
    with _LOCK:
        job_id = job_id or _LAST["id"]
    job = _job(job_id)
    if not job:
        return {"ok": False, "error": "No WARC run with that id."}
    return {"ok": True, "job": _public(job)}


def stop(job_id=""):
    with _LOCK:
        job_id = job_id or _LAST["id"]
        job = _JOBS.get(job_id)
        if not job:
            return {"ok": False, "error": "No WARC run with that id."}
        job["cancel"] = True
        job["stage"] = "stopping"
    return {"ok": True, "job_id": job_id}
