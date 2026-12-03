"""Read-only access to Lead Studio's offers, mailboxes and ICP exports.

Everything here opens Lead Studio's files with mode=ro (SQLite) or read_only=True
(DuckDB). Nothing in this module writes to Lead Studio's 48 GB database.
"""
import os
import re
import sqlite3
import difflib

import duckdb

from . import paths, settings_store

ROLE_WORDS = {
    "info", "press", "support", "sales", "hello", "contact", "admin", "office",
    "team", "help", "billing", "accounts", "marketing", "jobs", "careers", "hi",
    "enquiries", "inquiries", "service", "reception", "mail", "email", "hr",
    "bookings", "booking", "customercare", "customer", "editor", "news", "newsletter",
    "orders", "purchasing", "procurement", "reservations", "general", "enquiry",
    "media", "pr", "communications", "payroll", "finance", "legal", "privacy",
    "shop", "store", "webshop", "web", "website", "talktous", "letschat",
}

COMPANY_SUFFIX = re.compile(
    r"\b(llc|inc|inc\.|ltd|ltd\.|co\.|corp|corp\.|gmbh|s\.r\.o\.|sro|plc|pty|limited|company|group|holdings)\b",
    re.I)

COUNTRY_ALIASES = {
    "us": "United States", "usa": "United States", "united states": "United States",
    "united states of america": "United States",
    "gb": "United Kingdom", "uk": "United Kingdom", "united kingdom": "United Kingdom",
    "great britain": "United Kingdom", "england": "United Kingdom",
    "ca": "Canada", "canada": "Canada",
    "au": "Australia", "australia": "Australia",
    "de": "Germany", "germany": "Germany", "deutschland": "Germany",
    "fr": "France", "france": "France",
    "nl": "Netherlands", "netherlands": "Netherlands", "the netherlands": "Netherlands",
    "ch": "Switzerland", "switzerland": "Switzerland",
    "at": "Austria", "austria": "Austria",
    "cz": "Czechia", "czechia": "Czechia", "czech republic": "Czechia",
    "sk": "Slovakia", "slovakia": "Slovakia",
    "ie": "Ireland", "ireland": "Ireland",
    "es": "Spain", "spain": "Spain",
    "it": "Italy", "italy": "Italy",
    "pl": "Poland", "poland": "Poland",
    "se": "Sweden", "sweden": "Sweden",
    "no": "Norway", "norway": "Norway",
    "dk": "Denmark", "denmark": "Denmark",
    "fi": "Finland", "finland": "Finland",
    "nz": "New Zealand", "new zealand": "New Zealand",
    "sg": "Singapore", "singapore": "Singapore",
    "ae": "United Arab Emirates", "uae": "United Arab Emirates",
}


def clean(value, limit=300):
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    text = fix_mojibake(text)
    return text[:limit]


def fix_mojibake(text):
    """Repair UTF-8 that was read as Latin-1 somewhere upstream."""
    if not text or not re.search(r"[\u00c2\u00c3\u00e2]", text):
        return text
    try:
        fixed = text.encode("latin-1").decode("utf-8")
        return fixed if fixed else text
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text


def clean_domain(value):
    text = str(value or "").strip().lower()
    text = re.sub(r"^https?://", "", text)
    text = re.sub(r"^www\.", "", text)
    text = text.split("/")[0].split("?")[0].split("#")[0]
    return text.strip(" .")


def domain_of(email):
    email = str(email or "").strip().lower()
    return email.split("@", 1)[1] if "@" in email else ""


def looks_like_domain(value):
    text = str(value or "").strip()
    return bool(text) and " " not in text and "." in text and len(text) < 90


def title_case_name(value):
    text = clean(value, 120)
    if not text:
        return ""
    if text.isupper() or text.islower():
        return " ".join(part.capitalize() for part in text.split())
    return text


def person_from_email(email):
    local = str(email or "").split("@")[0].lower()
    if local in ROLE_WORDS:
        return ""
    if re.search(r"\d", local):
        return ""
    parts = [p for p in re.split(r"[._\-+]", local) if p and not p.isdigit()]
    if not parts or parts[0] in ROLE_WORDS:
        return ""
    if len(parts) >= 2 and len(parts[0]) > 1 and len(parts[1]) > 1:
        return title_case_name(parts[0] + " " + parts[1])
    if len(parts[0]) > 2:
        return parts[0].capitalize()
    return ""


def looks_like_person(value):
    text = clean(value, 90)
    if not text or "|" in text or "." in text or "@" in text:
        return False
    if COMPANY_SUFFIX.search(text):
        return False
    parts = text.split()
    if not 1 <= len(parts) <= 3:
        return False
    return all(re.match(r"^[A-Za-z][A-Za-z'\-]*$", p) for p in parts)


def company_from_domain(domain):
    label = clean_domain(domain).split(".")[0]
    if not label:
        return ""
    label = re.sub(r"[-_]+", " ", label)
    return " ".join(p.capitalize() for p in label.split())


def company_name(raw, domain, email):
    value = clean(raw, 160)
    dom = clean_domain(domain or domain_of(email))
    if "\ufffd" in value:
        return company_from_domain(dom)
    if value and ("|" in value or " - " in value):
        label = dom.split(".")[0] if dom else ""
        parts = [p.strip() for p in re.split(r"\s*[|]\s*|\s+-\s+", value) if p.strip()]
        if len(parts) > 1 and label:
            def likeness(part):
                compact = re.sub(r"[^a-z0-9]", "", part.lower())
                return difflib.SequenceMatcher(None, compact, label).ratio()
            value = max(parts, key=likeness)
    if value and not looks_like_domain(value) and not re.match(r"^(home|home page|welcome)$", value, re.I):
        value = re.sub(r"\s+(official( site)?|home ?page|website)$", "", value, flags=re.I).rstrip(" ,;")
        return pretty_company(value)
    return company_from_domain(dom)


SMALL_WORDS = {"and", "of", "the", "for", "at", "in", "on", "to", "by", "a", "an"}


def pretty_company(value):
    """Title-case a company that arrives in all lower case, without touching mixed case."""
    text = clean(value, 160)
    if not text or text != text.lower():
        return text
    words = []
    for index, word in enumerate(text.split()):
        if word.lower() in SMALL_WORDS and index > 0:
            words.append(word.lower())
        elif word.lower() in ("llc", "inc", "ltd", "plc", "gmbh", "sro"):
            words.append(word.upper())
        else:
            words.append(word[:1].upper() + word[1:])
    return " ".join(words)


def person_name(first, last, crm_name, email):
    crm = title_case_name(crm_name)
    if looks_like_person(crm):
        return crm
    combo = clean((str(first or "") + " " + str(last or "")).strip(), 90)
    if looks_like_person(combo):
        return title_case_name(combo)
    return person_from_email(email)


def person_title(raw, crm_title):
    crm = clean(crm_title, 100)
    if crm and not re.match(r"^(home|home page)$", crm, re.I):
        return title_case_name(crm)
    value = clean(raw, 100)
    if not value or "|" in value or re.match(r"^(home|home page|welcome)$", value, re.I):
        return ""
    return title_case_name(value)


def country_name(value):
    text = clean(value, 80)
    key = text.lower().strip(" .")
    return COUNTRY_ALIASES.get(key, text)


def size_band(value):
    text = clean(value, 40).lower().replace(",", "")
    if not text:
        return ""
    if text in ("small", "1-10", "11-50", "1 to 10", "11 to 50"):
        return "small"
    if text in ("medium", "51-200", "201-500", "50 to 99", "100 to 249"):
        return "medium"
    if text in ("large", "1001-5000", "5001-10000", "250 to 499", "500 to 999",
                "1000 to 4999", "5000 to 9999", "10000+"):
        return "large"
    return text


def valid_email(addr):
    text = clean(addr, 200).lower()
    if not re.match(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", text):
        return False
    if text.split("@")[0] in ("noreply", "no-reply", "donotreply", "postmaster", "abuse"):
        return False
    return True


# ------------------------------------------------------------------ Lead Studio
def _ro():
    """A read-only SQLite connection: no WAL, no lock, no accidental write."""
    uri = "file:%s?mode=ro" % paths.SQLITE_PATH.replace("\\", "/")
    con = sqlite3.connect(uri, uri=True, timeout=10)
    con.row_factory = sqlite3.Row
    return con


def _offer_row(row):
    words = []
    raw = (row["keywords"] or "") + "," + (row["category"] or "")
    for part in re.split(r"[,;]", raw):
        word = part.strip().lower()
        if len(word) >= 3 and word not in words:
            words.append(word)
    return {
        "id": row["id"], "name": row["name"], "category": row["category"] or "",
        "description": row["description"] or "",
        "commission": row["commission"] or "",
        "affiliate_url": row["affiliate_url"] or "",
        "disclosure": row["disclosure"] or "",
        "keywords": row["keywords"] or "",
        "keyword_list": words,
        "pitch_subject": row["pitch_subject"] or "",
        "pitch_body": row["pitch_body"] or "",
        "active": row["active"] or 0,
    }


def offers():
    try:
        con = _ro()
    except sqlite3.Error:
        rows = []
    else:
        try:
            rows = con.execute(
                "SELECT * FROM offers ORDER BY active DESC, name COLLATE NOCASE").fetchall()
        finally:
            con.close()
    hidden = settings_store.hidden_offers()
    custom = [o for o in settings_store.custom_offers() if int(o["id"]) not in hidden]
    custom_ids = {int(o["id"]) for o in custom}
    out = [o for o in (_offer_row(row) for row in rows)
           if int(o["id"]) not in hidden and int(o["id"]) not in custom_ids]
    out += custom
    return out


def offer(offer_id):
    for row in offers():
        if int(row["id"]) == int(offer_id):
            return row
    return None


def mailbox_rows(active_only=True):
    where = "WHERE active=1 AND smtp_host IS NOT NULL AND smtp_host<>''" if active_only else ""
    try:
        con = _ro()
    except sqlite3.Error:
        rows = []
    else:
        try:
            rows = con.execute(
                "SELECT * FROM mailboxes %s ORDER BY last_send_ts ASC, id ASC" % where).fetchall()
        finally:
            con.close()
    hidden = settings_store.hidden_mailboxes()
    custom = [row for row in settings_store.custom_mailboxes()
              if int(row["id"]) not in hidden]
    custom_ids = {int(row["id"]) for row in custom}
    custom_emails = {str(row.get("from_email") or "").lower() for row in custom}
    out = [dict(row) for row in rows
           if int(row["id"]) not in hidden and int(row["id"]) not in custom_ids
           and str(row.get("from_email") or "").lower() not in custom_emails]
    for row in custom:
        if active_only and not (row.get("active") and (row.get("smtp_host") or "")):
            continue
        out.append(row)
    return out


def public_mailboxes():
    out = []
    for row in mailbox_rows():
        out.append({
            "id": row["id"], "name": row.get("name") or "",
            "from_name": row.get("from_name") or "", "from_email": row.get("from_email") or "",
            "smtp_host": row.get("smtp_host") or "", "daily_limit": row.get("daily_limit") or 0,
            "last_test_ok": row.get("last_test_ok") or 0,
            "last_send_ts": row.get("last_send_ts") or 0,
            "has_password": bool(row.get("smtp_pass")) or (
                (row.get("auth_type") or "") == "oauth" and bool(row.get("oauth_refresh"))),
        })
    return out


def mailbox(box_id):
    for row in mailbox_rows():
        if int(row["id"]) == int(box_id):
            return row
    return None


# ------------------------------------------------------------------ DuckDB
def _duck():
    if not os.path.exists(paths.DUCKDB_PATH):
        raise FileNotFoundError(paths.DUCKDB_PATH)
    return duckdb.connect(paths.DUCKDB_PATH, read_only=True)


def _discovery_rows(con, offer_name, filters, limit, offset=0):
    where = ["offer = ?", "email IS NOT NULL", "email <> ''"]
    args = [offer_name]
    if filters.get("country"):
        where.append("lower(country) LIKE ?")
        args.append("%" + filters["country"].lower() + "%")
    if filters.get("industry"):
        where.append("lower(industry) LIKE ?")
        args.append("%" + filters["industry"].lower() + "%")
    if filters.get("size"):
        where.append("lower(size_band) = ?")
        args.append(filters["size"].lower())
    sql = ("SELECT rank, offer, domain, company, country, size_band, industry, email, "
           "matched_signal, radar_reason, source, technologies, source_description "
           "FROM new_icp_discovery_leads WHERE " + " AND ".join(where) +
           " ORDER BY try_cast(rank AS DOUBLE) ASC NULLS LAST LIMIT ? OFFSET ?")
    return con.execute(sql, args + [limit, offset]).fetchall()


def _verified_rows(con, offer_name, filters, limit, offset=0):
    where = ["offer = ?", "email IS NOT NULL", "email <> ''"]
    args = [offer_name]
    if filters.get("country"):
        where.append("lower(country) LIKE ?")
        args.append("%" + filters["country"].lower() + "%")
    if filters.get("industry"):
        where.append("lower(industry) LIKE ?")
        args.append("%" + filters["industry"].lower() + "%")
    if filters.get("size"):
        where.append("lower(company_size) = ?")
        args.append(filters["size"].lower())
    if filters.get("min_fit") is not None:
        where.append("try_cast(fit AS DOUBLE) >= ?")
        args.append(float(filters["min_fit"]))
    sql = ("SELECT lead_id, offer, fit, pain, timing, pay, company, domain, email, "
           "first_name, last_name, title, industry, company_size, country, city, why, "
           "blockers, description, crm_name, crm_title, email_source "
           "FROM crm_verified_leads WHERE " + " AND ".join(where) +
           " ORDER BY try_cast(fit AS DOUBLE) DESC NULLS LAST, lead_id LIMIT ? OFFSET ?")
    return con.execute(sql, args + [limit, offset]).fetchall()


def find(offer_id, filters=None, limit=120, known=None):
    """Return normalized candidates for one offer from the ICP exports."""
    filters = filters or {}
    known = known or set()
    off = offer(offer_id)
    if not off:
        raise ValueError("Unknown offer")
    limit = max(1, min(int(limit or 120), 500))
    offset = max(0, int(filters.get("offset") or 0))
    # Over-fetch so candidates already in the pipeline do not eat the whole page.
    want = min(limit * 4, 2000)
    con = _duck()
    try:
        fresh = _discovery_rows(con, off["name"], filters, want, offset)
        verified = _verified_rows(con, off["name"], filters, want, offset)
    finally:
        con.close()

    def keep(rows, normalizer):
        out, seen = [], set()
        for row in rows:
            c = normalizer(row, off)
            if c and c["email"] not in seen and c["email"] not in known:
                seen.add(c["email"])
                out.append(c)
        return out

    fresh_out = keep(fresh, normalize_discovery)
    verified_out = keep(verified, normalize_verified)
    # Verified CRM rows carry names and titles; discovery rows carry fresh signals.
    # Two verified for every discovery row, then rank the mix by fit.
    merged, i, j = [], 0, 0
    while i < len(fresh_out) or j < len(verified_out):
        for _ in range(2):
            if j < len(verified_out):
                merged.append(verified_out[j]); j += 1
        if i < len(fresh_out):
            merged.append(fresh_out[i]); i += 1
    if filters.get("person_only"):
        merged = [c for c in merged if c["person"]]
    if filters.get("no_role_email"):
        merged = [c for c in merged if c["email"].split("@")[0].lower() not in ROLE_WORDS]
    merged.sort(key=lambda c: (-float(c.get("fit") or 0), 0 if c.get("person") else 1,
                               0 if c.get("title") else 1))
    return merged[:limit]


def normalize_discovery(row, off):
    (rank, _offer, domain, company, country, size_band_value, industry, email,
     matched_signal, radar_reason, source, technologies, source_description) = row
    email = clean(email, 200).lower()
    if not valid_email(email):
        return None
    dom = clean_domain(domain or domain_of(email))
    return {
        "offer_id": off["id"], "source": "icp_discovery", "source_id": str(rank or ""),
        "company": company_name(company, dom, email), "domain": dom, "email": email,
        "person": person_name("", "", "", email), "title": "",
        "industry": clean(industry, 120), "size": size_band(size_band_value),
        "country": country_name(country), "city": "",
        "signal": clean(matched_signal, 120),
        "reason": clean(radar_reason or source_description, 300),
        "description": clean(source_description, 500),
        "fit": 0.65, "pain": 0.5, "timing": 0.6, "pay": 0.5,
    }


def normalize_verified(row, off):
    (lead_id, _offer, fit, pain, timing, pay, company, domain, email, first_name,
     last_name, title, industry, company_size_value, country, city, why, blockers,
     description, crm_name, crm_title, email_source) = row
    email = clean(email, 200).lower()
    if not valid_email(email):
        return None
    dom = clean_domain(domain or domain_of(email))
    try:
        fit_value = float(fit or 0)
    except (TypeError, ValueError):
        fit_value = 0.0
    try:
        pain_value = float(pain or 0)
    except (TypeError, ValueError):
        pain_value = 0.0
    try:
        timing_value = float(timing or 0)
    except (TypeError, ValueError):
        timing_value = 0.0
    try:
        pay_value = float(pay or 0)
    except (TypeError, ValueError):
        pay_value = 0.0
    why_text = clean(why, 300)
    if "no signal yet" in why_text.lower():
        why_text = ""
    return {
        "offer_id": off["id"], "source": "crm_verified", "source_id": str(lead_id or ""),
        "company": company_name(company, dom, email), "domain": dom, "email": email,
        "person": person_name(first_name, last_name, crm_name, email),
        "title": person_title(title, crm_title),
        "industry": clean(industry, 120), "size": size_band(company_size_value),
        "country": country_name(country), "city": clean(city, 80),
        "signal": "", "reason": why_text, "description": clean(description, 500),
        "fit": fit_value, "pain": pain_value, "timing": timing_value, "pay": pay_value,
        "blockers": clean(blockers, 200),
    }

