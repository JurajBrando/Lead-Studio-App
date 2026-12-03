"""Enrich the company list for the five offers we actually sell.

Two passes, cheapest first:

1. Offline. The 3.9M DuckDB already holds the technology stack, a description and
   precomputed buying signals per domain, and the Google Ads + Shopify evidence
   tables. One query per batch, no network, nothing to rate limit.
2. Site scan, only when asked. One homepage read per domain detects ad pixels,
   attribution and booking tools, the store platform and the trade/clinic words.

The result is a short signal, one plain sentence of evidence, the merged
technology list and a description, written back into the candidate and its CSV.
"""
import concurrent.futures as futures
import os
import re
import urllib.request

from . import files_store, paths, state

UA = "Mozilla/5.0 (compatible; AffiliateEngine/1.0)"
MAX_DOMAINS = 300
MAX_FETCH = 400000
WORKERS = 6

AD_PIXELS = {
    "meta": ("connect.facebook.net", "fbq(", "facebook pixel", "facebook web custom audiences"),
    "google_ads": ("googleadservices.com", "googlesyndication.com", "gtag/js?id=aw-",
                   "google_conversion_id", "google adwords conversion", "google ads"),
    "tiktok": ("analytics.tiktok.com", "ttq.load", "tiktok-pixel", "tiktok ads"),
    "linkedin": ("snap.licdn.com", "_linkedin_partner_id", "linkedin insight",
                 "linkedin display ads"),
    "bing": ("bat.bing.com", "uetq", "bing ads"),
    "pinterest": ("pintrk(", "s.pinimg.com/ct"),
}
ATTRIBUTION = ("hyros", "t.hyros.com", "triplewhale", "triple whale", "northbeam", "datafa.st",
               "datafast", "wickedreports", "wicked reports", "rockerbox", "segment.com")
COMPETITOR_ATTRIBUTION = ("triplewhale", "triple whale", "northbeam", "wickedreports", "rockerbox")

ECOMMERCE = ("cdn.shopify.com", "shopify", "woocommerce", "magento", "bigcommerce",
             "prestashop", "shoptet", "squarespace commerce", "wix stores", "add-to-cart",
             "add to cart")
MARKETPLACES = ("amazon.", "ebay.", "etsy.com", "aliexpress.", "allegro.", "heureka.",
                "emag.", "walmart marketplace")
OFFICIAL_STORE = ("official store", "official shop", "authorized dealer", "authorised dealer",
                  "official distributor", "beware of counterfeit", "genuine product",
                  "brand protection")
TRADEMARK = ("registered trademark", "trademark", "ochranna znamka")

BOOKING = ("calendly.com", "acuityscheduling", "booksy", "simplybook", "reservio.com", "noona",
           "setmore", "squareup.com/appointments", "fresha.com", "timify", "bookla", "cal.com",
           "youcanbook.me", "zenoti", "mindbody", "appointlet", "bookeo", "boulevard",
           "book online", "book an appointment", "online booking")
MEDICAL = ("dental", "dentist", "orthodont", "implantolog", "dermatolog", "aesthetic clinic",
           "medical spa", "medspa", "plastic surgery", "cosmetic clinic", "skin clinic",
           "physiotherapy", "zubna", "zubar", "stomatolog", "ambulancia", "klinika",
           "estetick", "dermatologie")

HOME_SERVICE = ("roofing", "roofer", "plumbing", "plumber", "hvac", "heating and cooling",
                "landscaping", "lawn care", "pressure washing", "power washing", "window cleaning",
                "gutter", "junk removal", "pest control", "paving", "fencing", "remodeling",
                "handyman", "painting contractor", "carpet cleaning", "pool service",
                "tree service", "electrician", "garage door", "concrete", "siding",
                "deck building", "moving company", "cleaning service", "upratovanie",
                "cistenie okien")
QUOTING = ("jobber", "housecall pro", "housecallpro", "servicetitan", "quoteiq", "service fusion",
           "workiz", "jobnimbus", "fieldedge", "markate", "getjobber", "thryv",
           "service autopilot")
ESTIMATE = ("free estimate", "free quote", "get a quote", "request a quote", "request an estimate",
            "instant quote", "cenova ponuka", "nezavazna ponuka")

TECH = ("artificial intelligence", "machine learning", "data annotation", "data labeling", "llm",
        "generative ai", "software development", "software engineering", "engineering services",
        "outsourcing", "bpo", "staffing", "it services", "data science", "computer vision",
        "information technology", "cloud computing", "data analytics")
SCALE = ("our team of", "employees", "offices in", "global team", "enterprise clients",
         "fortune 500", "worldwide", "board of directors", "series a", "series b")
US_MARKERS = ("united states", " usa", "u.s.a", "llc", ", inc", "inc.", "+1 (", "1-800-")
HIRING = ("we're hiring", "we are hiring", "join our team", "job openings", "open positions",
          "careers", "greenhouse", "lever.co", "workday")

FORM_RX = re.compile(r"(?is)<form\b.*?</form>")
EMAIL_FIELD_RX = re.compile(r"(?i)(type=[\"']?email|name=[\"']?e?-?mail)")
TEL_RX = re.compile(r"(?i)(tel:|href=[\"']tel:)")
TAG_RX = re.compile(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>")
STRIP_RX = re.compile(r"<[^>]+>")
WS_RX = re.compile(r"\s+")


def _norm(text):
    return WS_RX.sub(" ", str(text or "")).lower()


def _has(text, markers):
    return any(marker in text for marker in markers)


def _num(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


class Site:
    def __init__(self, domain, html):
        self.domain = domain
        raw = html or ""
        self.html = _norm(raw)
        self.text = _norm(STRIP_RX.sub(" ", TAG_RX.sub(" ", raw)))[:200000]
        title = re.search(r"(?is)<title[^>]*>(.*?)</title>", raw)
        self.title = _norm(title.group(1)) if title else ""

    def has(self, markers):
        return _has(self.html, markers)

    def says(self, markers):
        return _has(self.text, markers) or _has(self.title, markers)

    def pixels(self):
        return [name for name, markers in AD_PIXELS.items() if self.has(markers)]


def fetch_site(domain):
    headers = {"User-Agent": UA}
    for url in ("https://" + domain, "http://" + domain):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=8) as res:
                raw = res.read(MAX_FETCH)
            text = raw.decode("utf-8", "ignore")
            if text:
                return Site(domain, text)
        except Exception:  # noqa: BLE001 - a dead site is a normal answer
            continue
    return None


def _duck():
    if not os.path.exists(paths.DUCKDB_PATH):
        return None
    import duckdb
    return duckdb.connect(paths.DUCKDB_PATH, read_only=True)


def _in_list(values):
    return ",".join("?" for _ in values)


def offline(domains, emails, offer_name=""):
    """Technology, description, ads evidence and cached signals by domain."""
    domains = sorted({str(d or "").strip().lower() for d in domains if d})[:MAX_DOMAINS]
    emails = sorted({str(e or "").strip().lower() for e in emails if e})[:MAX_DOMAINS]
    out = {}
    if not domains and not emails:
        return out
    con = _duck()
    if con is None:
        return out
    try:
        if domains:
            marks = _in_list(domains)
            rows = con.execute(
                "SELECT lower(domain) d, "
                "max(coalesce(nullif(web_technologies,''), '')) wt, "
                "max(coalesce(nullif(technologies,''), '')) t, "
                "max(coalesce(nullif(web_platforms,''), '')) p, "
                "max(coalesce(nullif(web_description,''), '')) wd, "
                "max(coalesce(industry,'')) ind, max(coalesce(country,'')) c, "
                "max(coalesce(company_size,'')) sz "
                "FROM leads WHERE lower(domain) IN (%s) GROUP BY d" % marks, domains).fetchall()
            for row in rows:
                out.setdefault(str(row[0]).lower(), {})["tech"] = str(row[1] or row[2] or "")
                out[str(row[0]).lower()]["platforms"] = str(row[3] or "")
                out[str(row[0]).lower()]["description"] = str(row[4] or "")
                out[str(row[0]).lower()]["industry"] = str(row[5] or "")
                out[str(row[0]).lower()]["country"] = str(row[6] or "")
                out[str(row[0]).lower()]["size"] = str(row[7] or "")
            for row in con.execute(
                    "SELECT lower(domain) d, max(coalesce(technologies,'')) t, "
                    "max(coalesce(description,'')) ds FROM base_enrichment "
                    "WHERE lower(domain) IN (%s) GROUP BY d" % marks, domains).fetchall():
                item = out.setdefault(str(row[0]).lower(), {})
                item["tech"] = (item.get("tech") or "") + "," + str(row[1] or "")
                item["description"] = item.get("description") or str(row[2] or "")
            for row in con.execute(
                    "SELECT lower(domain) d, max(coalesce(cc_technologies,'')) t, "
                    "max(coalesce(cc_description,'')) ds FROM crm_crm_domain_enrichment "
                    "WHERE lower(domain) IN (%s) GROUP BY d" % marks, domains).fetchall():
                item = out.setdefault(str(row[0]).lower(), {})
                item["tech"] = (item.get("tech") or "") + "," + str(row[1] or "")
                item["description"] = item.get("description") or str(row[2] or "")
            for row in con.execute(
                    "SELECT lower(domain) d, max(coalesce(matched_signal,'')) s, "
                    "max(coalesce(radar_reason,'')) r, max(coalesce(source_description,'')) ds "
                    "FROM new_icp_discovery_leads WHERE lower(domain) IN (%s) GROUP BY d" % marks,
                    domains).fetchall():
                item = out.setdefault(str(row[0]).lower(), {})
                item["cached_signal"] = str(row[1] or "")
                item["cached_reason"] = str(row[2] or "")
                item["description"] = item.get("description") or str(row[3] or "")
            keys = list(domains) + emails
            if keys:
                kmarks = _in_list(keys)
                for table in ("shopify_google_ads_exact", "shopify_google_ads_review"):
                    for row in con.execute(
                            "SELECT lower(website_domain) d, max(coalesce(company,'')) co, "
                            "max(coalesce(advertiser_disclosed_name,'')) ad, "
                            "max(cast(last_ad_shown AS VARCHAR)) last, "
                            "max(cast(unique_creatives AS VARCHAR)) cr "
                            "FROM %s WHERE lower(website_domain) IN (%s) OR lower(email) IN (%s) "
                            "GROUP BY d" % (table, kmarks, kmarks), keys + keys).fetchall():
                        if not row[0]:
                            continue
                        item = out.setdefault(str(row[0]).lower(), {})
                        item["ads"] = {"company": row[1], "advertiser": row[2],
                                       "last": row[3], "creatives": row[4], "table": table}
            if offer_name:
                for row in con.execute(
                        "SELECT lower(domain) d, max(coalesce(why,'')) w, "
                        "max(coalesce(blockers,'')) b, "
                        "max(cast(score AS DOUBLE)) sc, max(cast(fit AS DOUBLE)) f, "
                        "max(cast(pain AS DOUBLE)) p, max(cast(timing AS DOUBLE)) tm, "
                        "max(cast(pay AS DOUBLE)) py "
                        "FROM crm_verified_leads WHERE lower(domain) IN (%s) AND offer = ? "
                        "GROUP BY d" % marks, domains + [offer_name]).fetchall():
                    item = out.setdefault(str(row[0]).lower(), {})
                    item["studio"] = {"why": str(row[1] or ""), "blockers": str(row[2] or ""),
                                      "score": _num(row[3]), "fit": _num(row[4]),
                                      "pain": _num(row[5]), "timing": _num(row[6]),
                                      "pay": _num(row[7])}
        return out
    except Exception:  # noqa: BLE001 - enrichment must never break the list
        return out
    finally:
        try:
            con.close()
        except Exception:  # noqa: BLE001
            pass


def _offer_kind(offer_name):
    name = str(offer_name or "").lower()
    if "red points" in name:
        return "red_points"
    if "hyros" in name:
        return "hyros"
    if "dermis" in name:
        return "dermis"
    if "quoteiq" in name:
        return "quoteiq"
    if "micro1" in name:
        return "micro1"
    return ""


def _tech_words(tech):
    return _norm(tech).replace(",", " ")


def _verdict(kind, data, site):
    """(label, weight, reason) for the best signal of one offer."""
    tech = _tech_words(data.get("tech") or "")
    platforms = _norm(data.get("platforms") or "")
    text = _norm(" ".join([data.get("description") or "", data.get("industry") or "",
                           data.get("cached_reason") or ""]))
    ads = data.get("ads")
    pixels = site.pixels() if site else []
    site_text = site.text if site else ""
    site_html = site.html if site else ""
    all_text = tech + " " + platforms + " " + text + " " + site_text

    if kind == "hyros":
        channels = set(pixels)
        for name, markers in AD_PIXELS.items():
            if _has(tech, markers):
                channels.add(name)
        attribution = _has(tech + " " + site_html, ATTRIBUTION)
        competitor = _has(tech, COMPETITOR_ATTRIBUTION)
        if ads:
            when = (" (last ad %s)" % ads["last"]) if ads.get("last") else ""
            return ("Google Ads + Shopify", 5,
                    "Google Ads evidence for %s%s - paid traffic that needs attribution."
                    % (ads.get("company") or data.get("domain") or "this company", when))
        if channels and not attribution:
            names = ", ".join(sorted(channels))
            return ("Ads, no attribution", 5,
                    "Runs %s ads and no attribution tool is visible - spend it cannot trace."
                    % names)
        if channels and competitor:
            return ("Attribution to replace", 3,
                    "Already pays a competitor attribution tool; HYROS is a displacement pitch.")
        if channels:
            return ("Runs ads", 2, "Advertising on %s." % ", ".join(sorted(channels)))
        return ("", 0, "")

    if kind == "red_points":
        store = _has(all_text, ECOMMERCE)
        market = _has(all_text, MARKETPLACES)
        official = _has(all_text, OFFICIAL_STORE) or _has(all_text, TRADEMARK)
        if ads and store:
            return ("Shopify brand, Google Ads", 5,
                    "Shopify store with Google Ads evidence - counterfeits target exactly this.")
        if store and market:
            return ("Store + marketplaces", 4,
                    "Sells its own products online and on marketplaces, where fakes appear first.")
        if store and official:
            return ("Brand-protection language", 4,
                    "Calls itself the official seller - has already met the counterfeit problem.")
        if store:
            return ("Sells online", 3, "Runs its own online store.")
        return ("", 0, "")

    if kind == "dermis":
        clinic = _has(all_text, MEDICAL)
        booking = _has(tech + " " + site_html, BOOKING)
        if clinic and not booking:
            return ("Clinic, no online booking", 4,
                    "Clinic or practice with no booking tool - every appointment is a phone call.")
        if clinic and booking:
            return ("Clinic, booking tool", 2,
                    "Clinic that already books online; Dermis is a displacement pitch.")
        return ("", 0, "")

    if kind == "quoteiq":
        trade = _has(all_text, HOME_SERVICE)
        quoting = _has(tech + " " + site_html, QUOTING)
        estimates = _has(all_text + " " + site_text, ESTIMATE)
        phone_only = bool(site) and bool(TEL_RX.search(site_html)) and not (
            any(EMAIL_FIELD_RX.search(block) for block in FORM_RX.findall(site_html)) or
            _has(site_html, BOOKING))
        if trade and not quoting:
            reason = "Home-service trade quoting by hand"
            if estimates:
                reason += " - the site asks people to request a free estimate"
            if phone_only:
                reason += " and the phone is the only intake"
            return ("Trade, quotes by hand", 4, reason + ".")
        if trade and quoting:
            return ("Trade, quoting software", 2,
                    "Already runs quoting software; QuoteIQ is a displacement pitch.")
        return ("", 0, "")

    if kind == "micro1":
        tech_work = _has(all_text, TECH)
        us = _has(all_text, US_MARKERS) or _norm(data.get("country")) in ("us", "usa",
                                                                          "united states")
        scale = _has(all_text, SCALE) or _size_at_least(data.get("size"), 30)
        hiring = _has(all_text, HIRING)
        if tech_work and us and scale:
            return ("US engineering, 30+", 5,
                    "US company doing engineering or data work at scale - micro1's buyer.")
        if tech_work and us:
            return ("US engineering", 4, "US company doing engineering or data work.")
        if tech_work and scale:
            return ("Engineering at scale", 3,
                    "Engineering or data company large enough for a data partnership.")
        if hiring and tech_work:
            return ("Hiring engineers", 2, "Hiring technical roles right now.")
        return ("", 0, "")

    return ("", 0, "")


def _size_at_least(value, floor):
    digits = re.sub(r"[^0-9]", "", str(value or ""))
    if digits:
        try:
            return int(digits) >= floor
        except ValueError:
            return False
    return False


def enrich_rows(offer_name, rows, deep=False):
    """Enrich candidate rows in place. Returns a summary."""
    kind = _offer_kind(offer_name)
    rows = [r for r in (rows or []) if r.get("domain") or r.get("email")][:MAX_DOMAINS]
    if not rows:
        return {"ok": True, "checked": 0, "signals": 0, "deep": bool(deep)}
    domains = [r.get("domain") for r in rows]
    emails = [r.get("email") for r in rows]
    data = offline(domains, emails, offer_name)
    sites = {}
    if deep and kind:
        wanted = sorted({str(d or "").strip().lower() for d in domains if d})
        with futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
            for domain, site in zip(wanted, pool.map(fetch_site, wanted)):
                if site:
                    sites[domain] = site
    updates, signals = [], 0
    for row in rows:
        domain = str(row.get("domain") or "").strip().lower()
        item = data.get(domain, {})
        site = sites.get(domain)
        label, weight, reason = _verdict(kind, dict(item, domain=domain), site)
        studio = item.get("studio") or {}
        why = str(studio.get("why") or "").strip()
        real = bool(why) and not why.lower().startswith("no signal")
        if real and (not reason or len(reason) < 40):
            reason = why[:1].upper() + why[1:]
        blockers = str(studio.get("blockers") or "").strip()
        if real and blockers and "|" not in blockers and len(blockers) <= 160:
            reason = (reason + " Watch: " + blockers).strip()[:400]
        tech = _merge_tech(row.get("technologies"), item.get("tech"), item.get("platforms"))
        description = (row.get("description") or item.get("description")
                       or item.get("cached_reason") or "").strip()[:500]
        if not label and item.get("cached_signal"):
            label, weight = item["cached_signal"][:60], 1
            reason = item.get("cached_reason") or ""
        score = int(row.get("score") or 0)
        if weight:
            signals += 1
            score = max(score, min(95, 45 + weight * 7))
        mix = 0.0
        if real:
            mix = (0.45 * studio.get("pain", 0.0) + 0.30 * studio.get("fit", 0.0)
                   + 0.15 * studio.get("pay", 0.0) + 0.10 * studio.get("timing", 0.0))
        if mix:
            score = max(score, min(95, int(round(100 * mix))))
            if not label:
                label = "Studio fit"
                signals += 1
        updates.append({"id": row.get("id"), "email": row.get("email"), "domain": domain,
                        "technologies": tech[:300], "description": description,
                        "signal": label, "reason": reason[:400], "score": score,
                        "updated_ts": state.now(), "source_path": row.get("source_path")})
    _save(updates)
    files_store.write_enrichment_many(updates, offer_name)
    return {"ok": True, "checked": len(rows), "signals": signals, "deep": bool(deep),
            "sites": len(sites)}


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
        if not row.get("id"):
            continue
        conn.execute(
            "UPDATE candidates SET technologies=?, description=?, signal=?, reason=?, "
            "score=?, updated_ts=? WHERE id=?",
            (row["technologies"], row["description"], row["signal"], row["reason"],
             row["score"], row["updated_ts"], row["id"]))
    conn.commit()


def run(offer_name, ids=None, limit=80, deep=False, filters=None):
    """Enrich the given candidates, or the top of this offer's list."""
    offer = None
    from . import source
    for row in source.offers():
        if row["name"] == offer_name:
            offer = row
            break
    if not offer:
        return {"ok": False, "error": "Pick an offer first."}
    if ids:
        rows = [state.get_candidate(int(i)) for i in ids]
        rows = [r for r in rows if r]
    else:
        f = filters or {}
        rows = state.list_candidates(
            offer_id=offer["id"], limit=max(1, min(int(limit or 80), 300)),
            industry=(f.get("industry") or None), size=(f.get("size") or None),
            tech=(f.get("tech") or None), title=(f.get("title") or None),
            country=(f.get("country") or None))
    return enrich_rows(offer_name, rows, deep=deep)
