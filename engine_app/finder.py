"""Find clients on Lead Studio's local company table.

The table is the same one the Lead Studio app uses: 3.9M scored companies built
from the Hugging Face dataset plus the local CRM and website enrichment. It is
opened read-only; nothing here writes to it.
"""
import html
import json
import os
import re
import threading
import time
import urllib.request

import duckdb

from . import files_store, paths, source, state

HF_DATASET = "https://huggingface.co/datasets/Jurajbrando/lead-studio-data"
HF_ROWS = 25203723

JUNK_TITLES = {"home", "home page", "homepage", "welcome", "index", "untitled", "start", "main"}

SIZE_SQL = {
    "small": ("(regexp_matches(lower(coalesce(company_size,'')), "
              "'(\\b1-10\\b|\\b1-50\\b|\\b1 to 4\\b|\\b5 to 9\\b|\\b10 to 19\\b|\\b20 to 49\\b|\\b11-50\\b)"
              "|small|startup|self') OR TRY_CAST(li_employees AS INTEGER) BETWEEN 1 AND 49)"),
    "mid": ("(regexp_matches(lower(coalesce(company_size,'')), "
            "'(\\b50 to 99\\b|\\b100 to 249\\b|\\b250 to 499\\b|\\b51-200\\b|\\b201-500\\b|\\b50-99\\b"
            "|\\b100-249\\b|\\b250-499\\b|\\b50\\b|\\b100\\b|\\b250\\b)|medium|growing|emerging') "
            "OR TRY_CAST(li_employees AS INTEGER) BETWEEN 50 AND 499)"),
    "large": ("(regexp_matches(lower(coalesce(company_size,'')), "
              "'(\\b500 to 999\\b|\\b1,000 to 4,999\\b|\\b5,000 to 9,999\\b|\\b501-1000\\b|\\b1001-5000\\b"
              "|\\b5001-10000\\b|\\b10001\\+\\b)|\\b(1000|5000|10000)\\b|large|enterprise') "
              "OR TRY_CAST(li_employees AS INTEGER) >= 500)"),
}

OFFER_HINTS = {
    "micro1": ["data", "ai", "artificial intelligence", "annotation", "training data",
               "machine learning", "llm", "enterprise data"],
    "red points": ["counterfeit", "brand protection", "piracy", "trademark", "ip protection",
                   "brand abuse"],
    "hyros": ["attribution", "ad tracking", "tracking", "conversion", "ad spend",
              "performance marketing"],
    "highlevel": ["agency", "crm", "marketing automation", "funnel", "client management"],
    "dermis": ["clinic", "med spa", "medspa", "aesthetic", "skin", "dermatology",
               "patient"],
    "ataraxis": ["virtual assistant", "offshore", "staffing", "remote team", "outsourcing",
                 "va "],
    "quoteiq": ["home service", "contractor", "roofing", "plumbing", "hvac", "quote",
                "estimate"],
}

_LOCK = threading.RLock()
_OFFERS_CACHE = {"at": 0.0, "data": None}


def invalidate():
    """Forget the cached offer counts after settings change."""
    _OFFERS_CACHE.update({"at": 0.0, "data": None})


class FinderError(Exception):
    pass


def _connect():
    if not os.path.exists(paths.DUCKDB_PATH):
        raise FinderError("The company database is not there: %s" % paths.DUCKDB_PATH)
    return duckdb.connect(paths.DUCKDB_PATH, read_only=True)


def _clean_list(values, limit=8):
    if isinstance(values, str):
        values = re.split(r"[,;\n]", values)
    out, seen = [], set()
    for value in values or []:
        text = str(value or "").strip()[:60]
        key = text.lower()
        if text and key not in seen:
            seen.add(key)
            out.append(text)
    return out[:limit]


def _rx(values):
    values = [v for v in values if v]
    return "|".join(re.escape(v.lower()) for v in values) if values else ""


def _person_name(crm_name, first, last):
    name = (crm_name or "").strip()
    if name:
        return " ".join(w.capitalize() if w.isupper() else w for w in name.split())
    return " ".join(x for x in [(first or "").strip(), (last or "").strip()] if x).strip()


def _job_title(crm_title, title):
    value = (crm_title or "").strip() or (title or "").strip()
    if value.lower() in JUNK_TITLES or value.lower().startswith("home"):
        return ""
    return value


def _company_name(domain, company, li_company, crm_company):
    for value in (li_company, company):
        value = (value or "").strip()
        if value and value.lower() != (domain or "").lower():
            return value
    value = (crm_company or "").strip()
    return value.title() if value else (domain or "")


def _why(industry, size, country, technologies, email, title):
    parts = []
    if industry:
        parts.append(str(industry))
    if size:
        parts.append(str(size))
    if country:
        parts.append(str(country))
    tech = (technologies or "").strip()
    if tech:
        parts.append("uses " + tech.split(",")[0].strip())
    if email:
        parts.append("named contact" + ((" - " + title) if title else ""))
    return " - ".join(parts[:4])


def status():
    out = {
        "ok": True,
        "path": paths.DUCKDB_PATH,
        "exists": os.path.exists(paths.DUCKDB_PATH),
        "rows": 0,
        "domains": 0,
        "size_gb": 0,
        "updated": "",
        "hf": {"url": HF_DATASET, "rows": HF_ROWS, "linked": True},
    }
    if not out["exists"]:
        return out
    stat = os.stat(paths.DUCKDB_PATH)
    out["size_gb"] = round(stat.st_size / 1e9, 2)
    out["updated"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(stat.st_mtime))
    try:
        with _LOCK:
            con = _connect()
            try:
                out["rows"] = con.execute("SELECT count(*) FROM leads").fetchone()[0]
                out["domains"] = con.execute("SELECT count(DISTINCT domain) FROM leads").fetchone()[0]
            finally:
                con.close()
    except Exception as exc:  # noqa: BLE001 - the page still opens
        out["error"] = str(exc)
    return out


def _counts():
    with _LOCK:
        con = _connect()
        try:
            rows = con.execute(
                "SELECT offer, count(DISTINCT CASE WHEN ok = '1' THEN domain END) AS qualified, "
                "count(DISTINCT domain) AS total FROM leads "
                "WHERE coalesce(offer, '') <> '' GROUP BY offer").fetchall()
        finally:
            con.close()
    return {r[0]: {"qualified": int(r[1] or 0), "total": int(r[2] or 0)} for r in rows}


def offers():
    now = time.time()
    if _OFFERS_CACHE["data"] and now - _OFFERS_CACHE["at"] < 120:
        return _OFFERS_CACHE["data"]
    try:
        counts = _counts()
    except Exception:  # noqa: BLE001 - offer counts are optional; the page still opens
        counts = {}
    items = []
    for off in source.offers():
        entry = counts.get(off["name"]) or {}
        items.append({
            "id": off["id"],
            "name": off["name"],
            "description": off["description"],
            "keywords": off["keywords"],
            "qualified": entry.get("qualified", 0),
            "total": entry.get("total", 0),
            "in_db": bool(entry),
        })
    items.sort(key=lambda x: (-x["qualified"], x["name"]))
    data = {"ok": True, "items": items, "hf": {"url": HF_DATASET, "rows": HF_ROWS}}
    if counts:
        _OFFERS_CACHE.update({"at": now, "data": data})
    return data


def _search_offer(offer, brief, limit, offset, off=None):
    inds = _clean_list(brief.get("industries"), 6)
    band = (brief.get("size") or "").strip().lower()
    country = (brief.get("country") or "").strip().lower()
    ind_rx = _rx(inds)

    where = ["ok = '1'", "domain IS NOT NULL", "domain <> ''"]
    params = []
    if off and off.get("custom"):
        words = [w for w in (off.get("keyword_list") or []) if len(w) >= 3][:8]
        if words:
            like = ("lower(coalesce(industry,'') || ' ' || coalesce(company,'') || ' ' || "
                    "coalesce(description,'') || ' ' || coalesce(technologies,'')) LIKE ?")
            where.append("(" + " OR ".join([like] * len(words)) + ")")
            params += ["%" + word + "%" for word in words]
    else:
        where.insert(0, "offer = ?")
        params.insert(0, offer)
    if ind_rx:
        where.append("regexp_matches(lower(coalesce(li_industry, industry, '')), ?)")
        params.append(ind_rx)
    if band in SIZE_SQL:
        where.append(SIZE_SQL[band])
    if country:
        where.append("contains(lower(coalesce(country, '')), ?)")
        params.append(country)
    if brief.get("no_email"):
        where.append("coalesce(email, '') = ''")
    if brief.get("no_person"):
        where.append("coalesce(crm_name, '') = '' AND coalesce(li_first_name, '') = '' "
                     "AND coalesce(first_name, '') = ''")

    sql = """
WITH hit AS (
  SELECT domain, company, industry, company_size, country, city, website,
         description, technologies, email, first_name, last_name, title,
         why, blockers, crm_name, crm_title, crm_company,
         li_company_name, li_industry, li_employees,
         TRY_CAST(rank AS DOUBLE) AS rnk,
         row_number() OVER (
             PARTITION BY domain
             ORDER BY TRY_CAST(rank AS DOUBLE) DESC, (coalesce(email, '') <> '') DESC
         ) AS rn
  FROM leads
  WHERE %s
)
SELECT domain, company, industry, company_size, country, city, website,
       description, technologies, email, first_name, last_name, title,
       why, blockers, crm_name, crm_title, crm_company,
       li_company_name, li_industry, li_employees, rnk
FROM hit
WHERE rn = 1
ORDER BY rnk DESC, (coalesce(email, '') <> '') DESC, hash(domain)
LIMIT ? OFFSET ?
""" % " AND ".join(where)

    started = time.time()
    with _LOCK:
        con = _connect()
        try:
            rows = con.execute(sql, params + [limit, offset]).fetchall()
            total = con.execute(
                "SELECT count(DISTINCT domain) FROM leads WHERE %s" % " AND ".join(where),
                params).fetchone()[0]
        finally:
            con.close()
    took = int((time.time() - started) * 1000)

    items = []
    for row in rows:
        (domain, company, industry, size, ctry, city, website, description,
         technologies, email, first, last, title, why, blockers, crm_name,
         crm_title, crm_company, li_company, li_industry, li_employees, rank) = row
        domain = (domain or "").strip()
        company = _company_name(domain, company, li_company, crm_company)
        industry = (li_industry or industry or "").strip()
        size = (li_employees or size or "").strip()
        title = _job_title(crm_title, title)
        items.append({
            "domain": domain,
            "company": company,
            "industry": industry,
            "company_size": size,
            "country": (ctry or "").strip(),
            "city": (city or "").strip(),
            "website": (website or "").strip() or (("https://" + domain) if domain else ""),
            "description": (description or "")[:300],
            "technologies": (technologies or "")[:200],
            "email": (email or "").strip(),
            "contact": _person_name(crm_name, first, last),
            "title": title,
            "rank": round(float(rank or 0), 1),
            "score": round(float(rank or 0), 1),
            "why": (why or "").strip() or _why(industry, size, ctry, technologies, email, title),
            "blockers": (blockers or "").replace("|", ", ").strip(),
        })
    return {"ok": True, "items": items, "total": int(total or 0), "took_ms": took,
            "limit": limit, "offset": offset, "offer": offer,
            "filters": {"industries": inds, "keywords": [], "roles": [],
                        "size": band, "country": country}}


def _search_brief(brief, limit, offset):
    inds = _clean_list(brief.get("industries"))
    kws = _clean_list(brief.get("keywords"), 6)
    roles = _clean_list(brief.get("roles"), 5)
    band = (brief.get("size") or "").strip().lower()
    country = (brief.get("country") or "").strip().lower()
    if not inds and not kws:
        return {"ok": False, "error": "Add at least one industry or one word to search by."}
    ind_rx, kw_rx, role_rx = _rx(inds), _rx(kws), _rx(roles)

    where = ["domain IS NOT NULL", "domain <> ''"]
    params = []
    if ind_rx:
        where.append("regexp_matches(lower(coalesce(industry,'')), ?)")
        params.append(ind_rx)
    elif kw_rx:
        where.append("regexp_matches(lower(coalesce(description,'')), ?)")
        params.append(kw_rx)
    else:
        where.append("coalesce(trim(description),'') <> ''")
    if band in SIZE_SQL:
        where.append(SIZE_SQL[band])
    if country:
        where.append("contains(lower(coalesce(country,'')), ?)")
        params.append(country)

    score_parts, score_params = [], []
    if ind_rx:
        score_parts.append("CASE WHEN regexp_matches(lower(coalesce(industry,'')), ?) THEN 4.0 ELSE 0 END")
        score_params.append(ind_rx)
    if kw_rx:
        score_parts.append("CASE WHEN regexp_matches(lower(coalesce(description,'')), ?) THEN 2.0 ELSE 0 END")
        score_params.append(kw_rx)
        score_parts.append("CASE WHEN regexp_matches(lower(coalesce(company,'')), ?) THEN 1.0 ELSE 0 END")
        score_params.append(kw_rx)
    if role_rx:
        score_parts.append("CASE WHEN regexp_matches(lower(coalesce(title,'')), ?) THEN 1.5 ELSE 0 END")
        score_params.append(role_rx)
    score_parts.append("CASE WHEN coalesce(email,'') <> '' THEN 0.5 ELSE 0 END")
    score = " + ".join(score_parts)

    sql = """
WITH hit AS (
  SELECT domain, company, industry, company_size, country, city, website,
         description, technologies, email, first_name, last_name, title,
         (%s) AS score,
         row_number() OVER (
             PARTITION BY domain
             ORDER BY (%s) DESC, (coalesce(email,'') <> '') DESC
         ) AS rn
  FROM leads
  WHERE %s
)
SELECT domain, company, industry, company_size, country, city, website,
       description, technologies, email, first_name, last_name, title, score
FROM hit WHERE rn = 1
ORDER BY score DESC, (coalesce(email,'') <> '') DESC,
         (coalesce(trim(description),'') <> '') DESC, hash(domain)
LIMIT ? OFFSET ?
""" % (score, score, " AND ".join(where))

    started = time.time()
    with _LOCK:
        con = _connect()
        try:
            rows = con.execute(sql, score_params + score_params + params + [limit, offset]).fetchall()
            total = con.execute(
                "SELECT count(DISTINCT domain) FROM leads WHERE %s" % " AND ".join(where),
                params).fetchone()[0]
        finally:
            con.close()
    took = int((time.time() - started) * 1000)

    items = []
    for row in rows:
        (domain, company, industry, size, ctry, city, website, description,
         technologies, email, first, last, title, score) = row
        domain = (domain or "").strip()
        items.append({
            "domain": domain,
            "company": (company or domain).strip(),
            "industry": (industry or "").strip(),
            "company_size": (size or "").strip(),
            "country": (ctry or "").strip(),
            "city": (city or "").strip(),
            "website": (website or "").strip() or (("https://" + domain) if domain else ""),
            "description": (description or "")[:300],
            "technologies": (technologies or "")[:200],
            "email": (email or "").strip(),
            "contact": _person_name("", first, last),
            "title": _job_title("", title),
            "rank": round(float(score or 0), 1),
            "score": round(float(score or 0), 1),
            "why": _why(industry, size, ctry, technologies, email, title),
            "blockers": "",
        })
    return {"ok": True, "items": items, "total": int(total or 0), "took_ms": took,
            "limit": limit, "offset": offset, "offer": "",
            "filters": {"industries": inds, "keywords": kws, "roles": roles,
                        "size": band, "country": country}}


def search(brief, limit=50, offset=0):
    limit = max(1, min(200, int(limit or 50)))
    offset = max(0, int(offset or 0))
    offer = (brief.get("offer") or "").strip()
    if offer:
        off = next((o for o in source.offers() if o["name"] == offer), None)
        return _search_offer(offer, brief, limit, offset, off)
    return _search_brief(brief, limit, offset)


def _normalise_domain(raw):
    text = (raw or "").strip().lower()
    text = re.sub(r"^https?://", "", text)
    text = text.split("/")[0].split("?")[0].split("@")[-1]
    text = re.sub(r":\d+$", "", text).strip(".")
    if text.startswith("www."):
        text = text[4:]
    return text if "." in text and " " not in text else ""


def _read_site(host):
    req = urllib.request.Request(
        "https://" + host,
        headers={"User-Agent": "Mozilla/5.0 (compatible; AffiliateEngine/1.0)"})
    with urllib.request.urlopen(req, timeout=10) as res:
        raw = res.read(400000)
    text = raw.decode("utf-8", "ignore")
    title = re.search(r"<title[^>]*>(.*?)</title>", text, re.I | re.S)
    desc = re.search(
        r'<meta[^>]+name=["\']description["\'][^>]+content=["\'](.*?)["\']', text, re.I | re.S)
    if not desc:
        desc = re.search(
            r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\'](.*?)["\']',
            text, re.I | re.S)
    plain = re.sub(r"<script.*?</script>|<style.*?</style>", " ", text, flags=re.I | re.S)
    plain = html.unescape(re.sub(r"<[^>]+>", " ", plain))
    plain = re.sub(r"\s+", " ", plain).strip()
    return {
        "title": html.unescape(re.sub(r"\s+", " ", title.group(1)).strip()) if title else host,
        "description": html.unescape(re.sub(r"\s+", " ", desc.group(1)).strip()) if desc else "",
        "text": plain[:20000],
    }


def _match_offer(text):
    low = text.lower()
    best, best_hits = "", 0
    for name, words in OFFER_HINTS.items():
        hits = sum(1 for word in words if word in low)
        if hits > best_hits:
            best, best_hits = name, hits
    offers = source.offers()
    for off in offers:
        hits = sum(1 for word in (off.get("keyword_list") or []) if word and word in low)
        if hits > best_hits:
            best, best_hits = off["name"], hits
    if not best:
        return ""
    for off in offers:
        if off["name"] == best or off["name"].lower().startswith(best):
            return off["name"]
    return ""


def analyse(domain, offer_name=""):
    host = _normalise_domain(domain)
    if not host:
        return {"ok": False, "error": "That does not look like a domain. Try example.com"}
    try:
        site = _read_site(host)
    except Exception as exc:  # noqa: BLE001 - the user can still search
        site = {"title": host, "description": "", "text": "", "note": str(exc)}
    text = " ".join([site.get("title") or "", site.get("description") or "",
                     site.get("text") or "", host])
    offer = ""
    wanted = (offer_name or "").strip()
    if wanted:
        for off in source.offers():
            if off["name"] == wanted:
                offer = off["name"]
                break
    if not offer:
        offer = _match_offer(text)
    words = re.findall(r"[a-z][a-z-]{3,}", text.lower())
    stop = {"this", "that", "with", "from", "your", "have", "will", "what", "when",
            "where", "which", "their", "about", "more", "than", "them", "they"}
    keywords = []
    for word in words:
        if word not in stop and word not in keywords:
            keywords.append(word)
    return {
        "ok": True,
        "brief": {
            "domain": host,
            "offer": offer,
            "summary": site.get("description") or site.get("title") or host,
            "name": site.get("title") or host,
            "industries": [],
            "keywords": keywords[:6],
            "roles": [],
            "size": "",
            "country": "",
            "source": "site" if site.get("text") else "domain",
            "note": site.get("note", ""),
        },
        "read": {
            "url": "https://" + host,
            "name": site.get("title") or host,
            "summary": site.get("description") or "",
            "ok": bool(site.get("text")),
            "note": site.get("note", ""),
        },
    }


def _enrich_import_items(items):
    """Fill missing profile fields from the 3.9M table, so the filters work.

    A CSV often has an email and a job title but no industry, size or
    technology. The company table already knows those by domain, so an import
    joins them in before the row is stored.
    """
    items = list(items or [])
    domains = []
    for item in items:
        domain = _normalise_domain(item.get("domain") or "")
        if domain and not item.get("_enriched"):
            domains.append(domain)
    domains = sorted(set(domains))[:400]
    if not domains:
        return items
    try:
        with _LOCK:
            con = _connect()
            try:
                marks = ",".join("?" for _ in domains)
                rows = con.execute(
                    "SELECT lower(domain) AS d, any_value(company), any_value(industry), "
                    "any_value(company_size), any_value(country), any_value(city), "
                    "any_value(technologies) FROM leads WHERE lower(domain) IN (%s) "
                    "GROUP BY d" % marks, domains).fetchall()
            finally:
                con.close()
    except Exception:  # noqa: BLE001 - an import must not fail when the table is busy
        return items
    known = {str(row[0]).lower(): row for row in rows if row and row[0]}
    for item in items:
        row = known.get(_normalise_domain(item.get("domain") or ""))
        if not row:
            continue
        for key, value in (("company", row[1]), ("industry", row[2]),
                           ("company_size", row[3]), ("country", row[4]),
                           ("city", row[5]), ("technologies", row[6])):
            if not str(item.get(key) or "").strip() and value:
                item[key] = str(value)
        item["_enriched"] = True
    return items


def import_leads(items, offer_name):
    items = items or []
    if not items:
        return {"ok": False, "error": "Nothing to add."}
    offer = None
    for off in source.offers():
        if off["name"] == offer_name:
            offer = off
            break
    if not offer:
        return {"ok": False, "error": "Pick an offer first."}
    items = _enrich_import_items(items)
    rows = []
    live = files_store.ensure_live(offer["name"])
    live_rows = []
    for item in items[:500]:
        email = (item.get("email") or "").strip()
        domain = (item.get("domain") or "").strip()
        if not email and not domain:
            continue
        rank = float(item.get("rank") or item.get("score") or 0)
        source_file = str(item.get("source_file") or "").strip()
        source_path = source_file if source_file and os.path.isfile(source_file) else live
        row = {
            "offer_id": offer["id"],
            "source": "find",
            "source_id": domain,
            "source_path": source_path[:500],
            "company": (item.get("company") or "").strip()[:200],
            "domain": domain[:200],
            "email": email[:200],
            "person": (item.get("contact") or "").strip()[:120],
            "title": (item.get("title") or "").strip()[:120],
            "industry": (item.get("industry") or "").strip()[:120],
            "size": (item.get("company_size") or "").strip()[:40],
            "technologies": (item.get("technologies") or "").strip()[:300],
            "country": (item.get("country") or "").strip()[:80],
            "city": (item.get("city") or "").strip()[:80],
            "signal": "",
            "reason": (item.get("why") or "").strip()[:400],
            "description": (item.get("description") or "").strip()[:500],
            "fit": round(min(rank, 100) / 100.0, 2),
            "pain": 0,
            "timing": 0,
            "pay": 0,
            "score": int(round(rank)),
            "tier": "A" if rank >= 70 else ("B" if rank >= 50 else "C"),
            "score_reasons": json.dumps(["found on the company table"]),
            "blockers": json.dumps([item.get("blockers")] if item.get("blockers") else []),
            "stage": "found",
            "verify_status": (item.get("verify_status") or "").strip()[:20],
            "verify_detail": (item.get("verify_detail") or "").strip()[:200],
        }
        row["updated_ts"] = int(time.time())
        rows.append(row)
        live_rows.append(row)
    added, updated = state.upsert_candidates(rows)
    files_store.append_live(offer["name"], live_rows)
    try:
        files_store.write_back_many(rows, offer["name"])
    except Exception:  # noqa: BLE001 - a locked source file must not stop an import
        pass
    files_store.register_source(live, offer["id"])
    for path in {r["source_path"] for r in rows if r.get("source_path") and r["source_path"] != live}:
        try:
            small = os.path.getsize(path) <= 10 * 1024 * 1024
        except OSError:
            small = False
        files_store.register_source(path, offer["id"], None if small else 0)
    return {"ok": True, "added": added, "updated": updated,
            "skipped": max(0, len(rows) - added - updated),
            "offer": offer["name"], "file": live}
