"""Prospecting tools ported from the main studio.

Brand watch (lookalike domains over DNS), Serper dorks, OpenStreetMap
businesses, Treg email verification and Google Maps, and DNSniffer plus
Common Crawl live checks for cleaning a domain list.

Everything here is optional: a missing key only disables its own tool.
"""
import json
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from . import finder, paths, settings_store, state, verify

UA = "LeadStudio/1.0 (local lead research)"


# ------------------------------------------------------------------ storage
def _db():
    conn = state.conn()
    conn.execute(
        "CREATE TABLE IF NOT EXISTS brands (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "name TEXT DEFAULT '', domain TEXT DEFAULT '', aliases TEXT DEFAULT '', "
        "created_ts INTEGER DEFAULT 0, last_scan_ts INTEGER DEFAULT 0, "
        "last_findings INTEGER DEFAULT 0)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS brand_findings (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "brand_id INTEGER DEFAULT 0, brand TEXT DEFAULT '', domain TEXT DEFAULT '', "
        "kind TEXT DEFAULT '', score INTEGER DEFAULT 0, has_mail INTEGER DEFAULT 0, "
        "reason TEXT DEFAULT '', source TEXT DEFAULT '', seen_ts INTEGER DEFAULT 0, "
        "UNIQUE(brand_id, domain))")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS osm_business (id TEXT PRIMARY KEY, name TEXT DEFAULT '', "
        "category TEXT DEFAULT '', email TEXT DEFAULT '', website TEXT DEFAULT '', "
        "phone TEXT DEFAULT '', city TEXT DEFAULT '', area TEXT DEFAULT '', "
        "address TEXT DEFAULT '', tags TEXT DEFAULT '', fetched_ts INTEGER DEFAULT 0)")
    conn.commit()
    return conn


def _now():
    return int(time.time())


def keys():
    return settings_store.keys()


def status():
    k = keys()
    return {"ok": True,
            "serper": bool(k.get("serper")),
            "treg": bool(k.get("treg")),
            "dnsniffer": bool(k.get("dnsniffer"))}


# ------------------------------------------------------------------- brands
TLD_SWAPS = ("com", "net", "org", "shop", "store", "site", "online", "co", "io", "eu",
             "de", "at", "cz", "sk", "app", "xyz", "biz")
KEYWORDS = ("shop", "store", "official", "sale", "outlet", "buy", "order", "kaufen",
            "geschaft", "versand", "bestellen", "deutsch", "austria", "gmbh", "service")
HOMOGLYPHS = {"o": "0", "i": "1", "l": "1", "a": "4", "e": "3", "s": "5", "b": "6"}
SECOND_LEVEL = {"co", "com", "net", "org", "gov", "ac", "edu"}
KIND_SCORE = {"tld": 1, "hyphen": 1, "typo": 2, "keyword": 3, "keyword_prefix": 3,
              "homoglyph": 4, "dork": 4}
STRONG_WORDS = {"official", "shop", "store", "sale", "outlet", "kaufen", "geschaft",
                "versand", "bestellen"}


def _host(value):
    text = str(value or "").strip()
    if not text:
        return ""
    if "://" not in text:
        text = "https://" + text
    host = urllib.parse.urlsplit(text).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def _split_domain(domain):
    labels = [p for p in _host(domain).split(".") if p]
    if len(labels) < 2:
        return (labels[0] if labels else ""), ""
    label = labels[0]
    suffix = ".".join(labels[1:])
    if len(labels) >= 3 and labels[-2] in SECOND_LEVEL and len(labels[-1]) == 2:
        suffix = ".".join(labels[-2:])
    return label, suffix


def _token(label):
    return re.sub(r"[^a-z0-9]", "", (label or "").lower())


def _base_tld(domain):
    _label, suffix = _split_domain(domain)
    return suffix.rsplit(".", 1)[-1] if suffix else ""


def candidates(domain, limit=80):
    """Plausible lookalike names, best guesses first."""
    label, suffix = _split_domain(domain)
    if not label or not suffix:
        return []
    stem = _token(label)
    if not stem:
        return []
    tld = _base_tld(domain)
    out, seen = [], {_host(domain)}

    def add(name, kind):
        full = name.lower().strip(".-")
        if not full or full in seen or len(full) > 253:
            return
        if not re.match(r"^[a-z0-9][a-z0-9.\-]*\.[a-z]{2,}$", full):
            return
        seen.add(full)
        out.append({"domain": full, "kind": kind})

    for word in KEYWORDS:
        add(stem + word + "." + tld, "keyword")
        add(word + stem + "." + tld, "keyword_prefix")
    for swap in TLD_SWAPS:
        if swap != tld:
            add(stem + "." + swap, "tld")
    if "-" not in label and len(stem) >= 4:
        half = max(2, len(stem) // 2)
        add(stem[:half] + "-" + stem[half:] + "." + tld, "hyphen")
    for i in range(1, len(stem) - 1):
        add(stem[:i] + stem[i + 1:] + "." + tld, "typo")
        if stem[i] != stem[i + 1]:
            add(stem[:i] + stem[i + 1] + stem[i] + stem[i + 2:] + "." + tld, "typo")
    for i, char in enumerate(stem[:8]):
        if char in HOMOGLYPHS:
            add(stem[:i] + HOMOGLYPHS[char] + stem[i + 1:] + "." + tld, "homoglyph")
    return out[:limit]


def _resolves(domain):
    try:
        socket.getaddrinfo(domain, 443, proto=socket.IPPROTO_TCP)
        return True
    except (socket.gaierror, UnicodeError, OSError):
        return False


def _has_mail(domain):
    try:
        hosts, _source = verify.mx_lookup(domain)
        return bool(hosts)
    except Exception:  # noqa: BLE001 - DNS must never break a scan
        return False


def _parallel(fn, values, workers=12):
    out = []
    if not values:
        return out
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(fn, value): value for value in values}
        for future, value in futures.items():
            try:
                out.append((value, future.result(timeout=8)))
            except Exception:  # noqa: BLE001
                out.append((value, False))
    return out


def brands_list():
    conn = _db()
    rows = [dict(r) for r in conn.execute(
        "SELECT * FROM brands ORDER BY name COLLATE NOCASE").fetchall()]
    for row in rows:
        row["findings"] = conn.execute(
            "SELECT COUNT(*) FROM brand_findings WHERE brand_id=?", (row["id"],)).fetchone()[0]
        row["live"] = conn.execute(
            "SELECT COUNT(*) FROM brand_findings WHERE brand_id=? AND has_mail=1",
            (row["id"],)).fetchone()[0]
    return {"ok": True, "brands": rows}


def brands_add(text):
    """One brand per line: 'Name, domain' or just a domain."""
    conn = _db()
    added = 0
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split(",") if p.strip()]
        if len(parts) >= 2 and "." in parts[1]:
            name, domain = parts[0], _host(parts[1])
        else:
            domain = _host(parts[0]) if "." in parts[0] else ""
            name = parts[0] if domain else ""
        if not domain or "." not in domain:
            continue
        name = (name or domain.split(".")[0])[:120]
        exists = conn.execute("SELECT id FROM brands WHERE domain=?", (domain,)).fetchone()
        if exists:
            conn.execute("UPDATE brands SET name=? WHERE id=?", (name, exists[0]))
            continue
        conn.execute("INSERT INTO brands (name, domain, created_ts) VALUES (?,?,?)",
                     (name, domain, _now()))
        added += 1
    conn.commit()
    return {"ok": True, "added": added}


def brands_delete(brand_id):
    conn = _db()
    conn.execute("DELETE FROM brand_findings WHERE brand_id=?", (int(brand_id),))
    conn.execute("DELETE FROM brands WHERE id=?", (int(brand_id),))
    conn.commit()
    return {"ok": True}


def scan_brand(brand, candidates_per_brand=60, mx_cap=25, min_score=3):
    domain, name = brand["domain"], brand["name"]
    conn = _db()
    cands = candidates(domain, limit=candidates_per_brand)
    resolved = dict(_parallel(_resolves, [c["domain"] for c in cands], workers=16))
    live = [c for c in cands if resolved.get(c["domain"])]
    mail = dict(_parallel(_has_mail, [c["domain"] for c in live[:mx_cap]], workers=8))
    original_tld = _base_tld(domain)
    findings = 0
    for cand in live:
        has_mail = bool(mail.get(cand["domain"]))
        score = KIND_SCORE.get(cand["kind"], 1)
        if cand["kind"] in ("keyword", "keyword_prefix"):
            word = next((w for w in KEYWORDS if w in cand["domain"]), "")
            if word in STRONG_WORDS:
                score += 2
        if has_mail:
            score += 2
        if _base_tld(cand["domain"]) != original_tld:
            score += 1
        if score < min_score:
            continue
        reason = "%s variant of %s%s" % (cand["kind"], domain,
                                         ", accepts mail" if has_mail else "")
        conn.execute(
            "INSERT OR REPLACE INTO brand_findings (brand_id, brand, domain, kind, score, "
            "has_mail, reason, source, seen_ts) VALUES (?,?,?,?,?,?,?,?,?)",
            (brand["id"], name, cand["domain"], "lookalike", score, int(has_mail),
             reason, "dns", _now()))
        findings += 1
    conn.execute("UPDATE brands SET last_scan_ts=?, last_findings=? WHERE id=?",
                 (_now(), findings, brand["id"]))
    conn.commit()
    return {"ok": True, "brand": name, "checked": len(cands), "live": len(live),
            "findings": findings}


def scan_all(limit=50):
    rows = brands_list()["brands"][:max(1, min(int(limit or 50), 200))]
    total = 0
    for brand in rows:
        try:
            total += scan_brand(brand).get("findings") or 0
        except Exception:  # noqa: BLE001
            continue
    return {"ok": True, "brands": len(rows), "findings": total}


def findings(brand_id=0, limit=200):
    conn = _db()
    if brand_id:
        rows = conn.execute("SELECT * FROM brand_findings WHERE brand_id=? "
                            "ORDER BY has_mail DESC, score DESC LIMIT ?",
                            (int(brand_id), int(limit))).fetchall()
    else:
        rows = conn.execute("SELECT * FROM brand_findings ORDER BY has_mail DESC, score DESC, "
                            "seen_ts DESC LIMIT ?", (int(limit),)).fetchall()
    return {"ok": True, "findings": [dict(r) for r in rows]}


# -------------------------------------------------------------------- dorks
SERPER = "https://google.serper.dev/search"
DORK_TEMPLATES = (
    '"{brand}" official store',
    '"{brand}" shop now',
    '"{brand}" outlet -site:{domain}',
    'site:myshopify.com "{brand}"',
    '"{brand}" "official website" -site:{domain}',
    '"{brand}" replica',
    '"{brand}" cheap online',
)
NOISE = {"instagram.com", "facebook.com", "youtube.com", "linkedin.com", "twitter.com",
         "x.com", "pinterest.com", "tiktok.com", "amazon.com", "ebay.com", "walmart.com",
         "etsy.com", "reddit.com", "wikipedia.org", "google.com", "apple.com",
         "microsoft.com", "trustpilot.com", "yelp.com", "glassdoor.com"}


def _serper(query, num=10, timeout=30):
    key = (keys().get("serper") or "").strip()
    if not key:
        raise ValueError("No Serper key. Add one in Settings - Keys.")
    body = json.dumps({"q": query, "num": max(1, min(int(num or 10), 20))}).encode()
    request = urllib.request.Request(SERPER, data=body, headers={
        "X-API-KEY": key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as exc:
        raise ValueError("Serper said %s - the key may be out of credits." % exc.code)
    except (urllib.error.URLError, OSError) as exc:
        raise ValueError("Could not reach Serper: %s" % str(exc)[:160])
    out = []
    for item in data.get("organic") or []:
        link = str(item.get("link") or "").strip()
        if link:
            out.append({"title": str(item.get("title") or "")[:200], "link": link[:400],
                        "snippet": str(item.get("snippet") or "")[:300]})
    return out


def _own(domain, own_domains):
    domain = domain.lower()
    return any(domain == other or domain.endswith("." + other) for other in own_domains)


def dorks_sweep(brand, own_domains=(), per_template=10, limit=100):
    """Google dorks through Serper; stores each foreign domain as a finding."""
    brand = str(brand or "").strip()
    if not brand:
        raise ValueError("Type a brand to sweep for.")
    own = [str(d).strip().lower() for d in own_domains if str(d).strip()]
    words = [w for w in re.split(r"[^a-z0-9]+", brand.lower()) if len(w) >= 3]
    conn = _db()
    row = conn.execute("SELECT id, name, domain FROM brands WHERE lower(name)=? "
                       "OR lower(domain)=?", (brand.lower(), _host(brand))).fetchone()
    brand_id = int(row["id"]) if row else 0
    name = row["name"] if row else brand
    seen, hits, queries = set(), [], 0
    for template in DORK_TEMPLATES:
        query = template.format(brand=brand, domain=own[0] if own else "")
        try:
            results = _serper(query, num=per_template)
        except ValueError:
            continue
        queries += 1
        for result in results:
            domain = _host(result["link"])
            if not domain or domain in seen or _own(domain, own):
                continue
            if any(domain == noise or domain.endswith("." + noise) for noise in NOISE):
                continue
            seen.add(domain)
            label, _suffix = _split_domain(domain)
            if brand_id and _token(label) == _token(name):
                continue                      # the brand's own ccTLD, e.g. nike.in
            text = (result["title"] + " " + result["snippet"] + " " + domain).lower()
            if words and not any(word in text for word in words):
                continue
            brand_tok = _token(words[0]) if words else ""
            named = bool(brand_tok) and brand_tok in _token(label)
            if not named:
                continue                      # a shop that fakes a brand carries its name
            score = 6
            conn.execute(
                "INSERT OR REPLACE INTO brand_findings (brand_id, brand, domain, kind, score, "
                "has_mail, reason, source, seen_ts) VALUES (?,?,?,?,?,?,?,?,?)",
                (brand_id, name, domain, "dork", score, 0, result["title"][:300] or query,
                 "serper", _now()))
            hits.append({"domain": domain, "title": result["title"], "link": result["link"],
                         "score": score})
            if len(hits) >= int(limit or 100):
                conn.commit()
                return {"ok": True, "brand": brand, "queries": queries, "hits": hits}
    conn.commit()
    return {"ok": True, "brand": brand, "queries": queries, "hits": hits}


# ---------------------------------------------------------------------- OSM
OVERPASS = ("https://overpass-api.de/api/interpreter",
            "https://overpass.kumi.systems/api/interpreter",
            "https://overpass.osm.ch/api/interpreter")
NOMINATIM = "https://nominatim.openstreetmap.org/search"
CATEGORIES = {
    "roof": ["craft=roofer"], "gutter": ["craft=roofer"], "roofer": ["craft=roofer"],
    "plumb": ["craft=plumber"], "plumber": ["craft=plumber"],
    "electric": ["craft=electrician"], "electrician": ["craft=electrician"],
    "builder": ["craft=builder", "office=construction_company"],
    "construction": ["office=construction_company", "craft=builder"],
    "painter": ["craft=painter"], "painting": ["craft=painter"],
    "carpenter": ["craft=carpenter"], "joiner": ["craft=carpenter"],
    "hvac": ["craft=hvac"], "heating": ["craft=hvac"],
    "gardener": ["craft=gardener"], "landscap": ["craft=gardener", "leisure=garden_centre"],
    "clean": ["shop=cleaning", "office=cleaning", "craft=cleaning"],
    "dentist": ["healthcare=dentist", "amenity=dentist"], "dental": ["healthcare=dentist"],
    "doctor": ["amenity=doctors"], "clinic": ["amenity=clinic", "amenity=doctors"],
    "medspa": ["shop=beauty", "leisure=spa"], "spa": ["leisure=spa", "shop=beauty"],
    "beauty": ["shop=beauty"], "aesthetic": ["shop=beauty", "amenity=clinic"],
    "physio": ["healthcare=physiotherapist"], "dermatolog": ["amenity=clinic"],
    "gym": ["leisure=fitness_centre"], "fitness": ["leisure=fitness_centre"],
    "yoga": ["leisure=fitness_centre", "sport=yoga"],
    "estate agent": ["office=estate_agent"], "real estate": ["office=estate_agent"],
    "lawyer": ["office=lawyer"], "legal": ["office=lawyer"],
    "accountant": ["office=accountant", "office=tax_advisor"],
    "insurance": ["office=insurance"], "consult": ["office=consulting"],
    "car repair": ["shop=car_repair"], "mechanic": ["shop=car_repair"],
    "restaurant": ["amenity=restaurant"], "cafe": ["amenity=cafe"],
    "hotel": ["tourism=hotel"], "hairdress": ["shop=hairdresser"],
    "barber": ["shop=hairdresser"], "tattoo": ["shop=tattoo"],
}


def _clean(value):
    return " ".join(str(value or "").replace("\n", " ").split())[:300]


def osm_parse(text):
    """'roofers in Slovakia' or 'dentists, Bratislava' -> (tags, place)."""
    raw = _clean(text).lower()
    if not raw:
        raise ValueError("Type what to look for - a trade or a business type.")
    place = ""
    match = re.search(r"\b(?:in|near|around|at)\s+(.+)$", raw)
    if match:
        place = match.group(1).strip()
        raw = raw[:match.start()].strip()
    elif "," in raw:
        head, tail = raw.split(",", 1)
        if head.strip() and tail.strip():
            raw, place = head.strip(), tail.strip()
    tags = []
    for keyword, filters in CATEGORIES.items():
        if keyword in raw:
            for value in filters:
                if value not in tags:
                    tags.append(value)
    if not tags:
        term = re.escape(raw[:40])
        tags = ['name~"%s",i' % term, 'craft~"%s",i' % term, 'shop~"%s",i' % term]
    return tags, place, raw[:60]


def osm_geocode(place, timeout=30):
    place = _clean(place)
    if not place:
        raise ValueError("Name a country, region or city - OpenStreetMap needs an area.")
    query = urllib.parse.urlencode({"q": place, "format": "json", "limit": 1})
    request = urllib.request.Request(NOMINATIM + "?" + query, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8", "replace") or "[]")
    except (urllib.error.URLError, OSError) as exc:
        raise ValueError("Could not look up %r: %s" % (place, str(exc)[:120]))
    if not data:
        raise ValueError("OpenStreetMap does not know a place called %r." % place)
    south, north, west, east = (float(v) for v in data[0]["boundingbox"])
    return {"south": south, "north": north, "west": west, "east": east,
            "display": data[0].get("display_name", place)[:120]}


def _overpass(tags, box, limit, timeout=180):
    bbox = "(%s,%s,%s,%s)" % (box["south"], box["west"], box["north"], box["east"])
    parts = []
    for tag in tags:
        if "~" in tag:
            key, _, rest = tag.partition("~")
            parts.append('node["%s"%s]%s;' % (key.strip(), rest, bbox))
            parts.append('way["%s"%s]%s;' % (key.strip(), rest, bbox))
        else:
            key, _, value = tag.partition("=")
            parts.append('node["%s"="%s"]%s;' % (key.strip(), value.strip(), bbox))
            parts.append('way["%s"="%s"]%s;' % (key.strip(), value.strip(), bbox))
    body = "[out:json][timeout:150];(" + "".join(parts) + ");out center tags %d;" % max(
        1, min(int(limit or 200), 1000))
    last = ""
    for _attempt in range(2):
        for endpoint in OVERPASS:
            request = urllib.request.Request(endpoint, data=body.encode("utf-8"), headers={
                "User-Agent": UA, "Content-Type": "text/plain; charset=utf-8"})
            try:
                with urllib.request.urlopen(request, timeout=timeout) as response:
                    data = json.loads(response.read().decode("utf-8", "replace") or "{}")
                return {"ok": True, "elements": data.get("elements") or []}
            except (urllib.error.URLError, OSError, ValueError) as exc:
                last = str(exc)[:140]
                continue
        time.sleep(2)
    return {"ok": False, "error": "OpenStreetMap did not answer (%s). Try again in a minute."
                                  % (last or "no response")}


def _contact(tags, names):
    for key in names:
        value = _clean(tags.get(key))
        if value:
            return urllib.parse.unquote(value) if key.endswith(":url") else value
    return ""


def _osm_save(elements, category, area):
    conn = _db()
    added = 0
    for element in elements or []:
        tags = element.get("tags") or {}
        name = _clean(tags.get("name"))
        if not name:
            continue
        osm_id = "%s/%s" % (element.get("type", "node"), element.get("id"))
        email = _contact(tags, ("email", "contact:email")).lower()
        website = _contact(tags, ("website", "contact:website", "url", "contact:url"))
        phone = _contact(tags, ("phone", "contact:phone", "contact:mobile"))
        address = " ".join(filter(None, [
            _clean(tags.get("addr:street")), _clean(tags.get("addr:housenumber")),
            _clean(tags.get("addr:postcode")), _clean(tags.get("addr:city"))]))
        row = conn.execute("SELECT id FROM osm_business WHERE id=?", (osm_id,)).fetchone()
        payload = (name, category, email, website, phone, _clean(tags.get("addr:city")),
                   area, address, json.dumps(tags, ensure_ascii=False)[:4000], _now())
        if row:
            conn.execute("UPDATE osm_business SET name=?, category=?, email=?, website=?, "
                         "phone=?, city=?, area=?, address=?, tags=?, fetched_ts=? WHERE id=?",
                         payload + (osm_id,))
        else:
            conn.execute("INSERT INTO osm_business (name, category, email, website, phone, "
                         "city, area, address, tags, fetched_ts, id) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?,?)", payload + (osm_id,))
            added += 1
    conn.commit()
    return added


def osm_lists(category="", area=""):
    conn = _db()
    where, args = [], []
    if category:
        where.append("category=?")
        args.append(category)
    if area:
        where.append("area=?")
        args.append(area)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    total = conn.execute("SELECT COUNT(*) FROM osm_business" + clause, tuple(args)).fetchone()[0]
    with_email = conn.execute("SELECT COUNT(*) FROM osm_business" + clause +
                              (" AND" if where else " WHERE") + " email<>''",
                              tuple(args)).fetchone()[0]
    website_only = conn.execute("SELECT COUNT(*) FROM osm_business" + clause +
                                (" AND" if where else " WHERE") +
                                " email='' AND website<>''", tuple(args)).fetchone()[0]
    sample = [dict(r) for r in conn.execute(
        "SELECT name, email, website, phone, city FROM osm_business" + clause +
        " ORDER BY (email<>'') DESC, name LIMIT 8", tuple(args)).fetchall()]
    return {"ok": True, "total": total, "with_email": with_email,
            "website_only": website_only, "sample": sample}


def osm_search(text, area="", limit=200):
    tags, place_from_text, label = osm_parse(text)
    place = _clean(area) or place_from_text
    box = osm_geocode(place)
    result = _overpass(tags, box, limit)
    if not result.get("ok"):
        return result
    category = " ".join(tags)[:80]
    added = _osm_save(result["elements"], category, place)
    counts = osm_lists(category, place)
    return {"ok": True, "added": added, "label": label, "place": box["display"],
            "category": category, "area": place,
            "total": counts["total"], "with_email": counts["with_email"],
            "website_only": counts["website_only"], "sample": counts["sample"]}


def osm_import(offer_name, category="", area="", limit=300, include_website=True):
    conn = _db()
    where, args = ["name<>''"], []
    if category:
        where.append("category=?")
        args.append(category)
    if area:
        where.append("area=?")
        args.append(area)
    wanted = "email<>''" + (" OR website<>''" if include_website else "")
    rows = [dict(r) for r in conn.execute(
        "SELECT * FROM osm_business WHERE " + " AND ".join(where) + " AND (" + wanted + ") "
        "ORDER BY (email<>'') DESC, name LIMIT ?", tuple(args) + (int(limit),)).fetchall()]
    items = []
    for row in rows:
        email = (row.get("email") or "").strip().lower()
        domain = _host(row.get("website") or "")
        if not email and not domain:
            continue
        items.append({
            "email": email, "company": row.get("name") or "",
            "domain": domain, "website": row.get("website") or "",
            "city": row.get("city") or "", "country": "",
            "contact": "", "title": "", "industry": row.get("category") or "",
            "description": ("OpenStreetMap: " + (row.get("address") or "")).strip()[:300],
            "why": "local business found on OpenStreetMap",
            "verify_status": "", "score": 60,
        })
    if not items:
        return {"ok": True, "added": 0, "examined": 0,
                "note": "No OpenStreetMap rows with a contact yet - run a search first."}
    answer = finder.import_leads(items, offer_name)
    if not answer.get("ok"):
        return answer
    return {"ok": True, "examined": len(items), "added": answer.get("added", 0),
            "skipped": answer.get("skipped", 0)}


# --------------------------------------------------------------------- Treg
TREG = "https://treg.to"


def _treg(path, data=None, timeout=180):
    token = (keys().get("treg") or "").strip()
    if not token:
        raise ValueError("No Treg token. Add one in Settings - Keys.")
    request = urllib.request.Request(
        TREG + path, data=json.dumps(data or {}).encode(),
        headers={"X-Treg-Token": token, "Accept": "application/json",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read(2 * 1048576).decode("utf-8", "replace") or "{}"
            return json.loads(body)
    except urllib.error.HTTPError as exc:
        body = exc.read(4096).decode("utf-8", "replace")
        try:
            detail = json.loads(body).get("detail")
        except (ValueError, AttributeError):
            detail = body[:200]
        raise ValueError("Treg said %s: %s" % (exc.code, str(detail)[:200]))
    except (urllib.error.URLError, OSError) as exc:
        raise ValueError("Could not reach treg.to: %s" % str(exc)[:160])


def treg_verify(emails, limit=40):
    addresses = [str(e).strip().lower() for e in (emails or []) if "@" in str(e)]
    addresses = list(dict.fromkeys(addresses))[:max(1, min(int(limit or 40), 100))]
    if not addresses:
        return {"ok": False, "error": "Paste at least one email address."}
    rows = []
    for address in addresses:
        try:
            data = _treg("/call/treg.people.email.verify", {"email": address})
        except ValueError as exc:
            rows.append({"email": address, "status": "error", "valid": False,
                         "detail": str(exc)[:200]})
            continue
        output = data.get("output") or {}
        valid = bool(output.get("valid"))
        status = str(output.get("status") or ("valid" if valid else "unknown"))
        meta = data.get("_treg") or {}
        rows.append({"email": address, "status": status, "valid": valid,
                     "provider": meta.get("served_by") or "",
                     "free": int(meta.get("charged_micro") or 0) == 0})
    return {"ok": True, "checked": len(rows), "valid": sum(1 for r in rows if r["valid"]),
            "rows": rows}


def treg_maps(query, limit=20):
    query = " ".join(str(query or "").split())
    if not query:
        return {"ok": False, "error": "Type what to look for and where."}
    data = _treg("/call/treg.google.serp.maps", {"q": query})
    places = ((data.get("output") or {}).get("places") or [])[:max(1, min(int(limit or 20), 40))]
    rows = [{"name": p.get("name") or "", "address": p.get("address") or "",
             "phone": p.get("phone") or "", "website": p.get("website") or "",
             "rating": p.get("rating"), "reviews": p.get("review_count") or "",
             "category": p.get("category") or ""} for p in places]
    return {"ok": True, "places": rows, "count": len(rows)}


# --------------------------------------------------------------- DNSniffer
DNSNIFFER = "https://dnsniffer.com/api/v1"
CC_DATASET = "commoncrawl/host-index-testing-v2"
CC_FILE = "https://huggingface.co/datasets/%s/resolve/main/%s"
CC_RANGE_TTL = 7 * 86400
CC_HIT_TTL = 30 * 86400
_CC = {"crawl": "", "parts": [], "ts": 0, "ranges": [], "ranges_crawl": "", "ranges_ts": 0}
_CC_FS = None


def _junk(domain):
    domain = str(domain or "").strip().lower()
    if not domain or " " in domain or "." not in domain:
        return "not a domain"
    if re.match(r"^\d{1,3}(\.\d{1,3}){3}$", domain):
        return "an IP address"
    if not re.match(r"^[a-z0-9][a-z0-9.\-]*\.[a-z]{2,}$", domain):
        return "not a domain"
    return ""


def _dns_one(domain):
    reason = _junk(domain)
    if reason:
        return {"domain": domain, "state": "junk", "detail": reason}
    token = (keys().get("dnsniffer") or "").strip()
    if not token:
        return {"domain": domain, "state": "unknown", "detail": "no DNSniffer key"}
    url = "%s/domains/%s" % (DNSNIFFER, urllib.parse.quote(domain, safe=""))
    request = urllib.request.Request(url, headers={
        "Authorization": "Bearer " + token, "Accept": "application/json",
        "User-Agent": UA})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return {"domain": domain, "state": "missing", "detail": "not in the index"}
        if exc.code in (401, 403):
            return {"domain": domain, "state": "unknown", "detail": "key refused"}
        return {"domain": domain, "state": "unknown", "detail": "HTTP %s" % exc.code}
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return {"domain": domain, "state": "unknown", "detail": str(exc)[:120]}
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        return {"domain": domain, "state": "unknown", "detail": "no data"}
    seen = (data.get("cert_last_seen") or data.get("cert_expires_at")
            or data.get("cert_valid_from") or "")
    return {"domain": domain, "state": "live" if seen else "nocert",
            "detail": str(seen)[:40] or "no certificate seen"}


def _cc_fs():
    """One HTTP filesystem: Hugging Face serves the parquet parts by range."""
    global _CC_FS
    if _CC_FS is None:
        import fsspec
        _CC_FS = fsspec.filesystem("http", block_size=8 << 20)
    return _CC_FS


def _cc_tree(path):
    url = "https://huggingface.co/api/datasets/%s/tree/main/%s" % (
        CC_DATASET, urllib.parse.quote(path, safe="/="))
    request = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        data = json.loads(response.read().decode("utf-8", "replace") or "[]")
    return data if isinstance(data, list) else []


def _cc_parts():
    """The newest crawl in the Hugging Face host index and its parquet parts."""
    if _CC["parts"] and time.time() - _CC["ts"] < CC_RANGE_TTL:
        return _CC["crawl"], _CC["parts"]
    try:
        crawls = sorted(str(e.get("path") or "").rsplit("=", 1)[-1]
                        for e in _cc_tree("data") if e.get("type") == "directory")
        crawls = [c for c in crawls if c.startswith("CC-MAIN-")]
        if not crawls:
            return "", []
        crawl = crawls[-1]
        parts = [str(e.get("path") or "") for e in _cc_tree("data/crawl=" + crawl)
                 if str(e.get("path") or "").endswith(".parquet")]
    except (urllib.error.URLError, OSError, ValueError):
        return _CC["crawl"], _CC["parts"]
    _CC.update({"crawl": crawl, "parts": parts, "ts": time.time()})
    return crawl, parts


def _cc_ranges(crawl, parts):
    """min/max SURT host per parquet part; the parts are range partitioned."""
    if (_CC["ranges"] and _CC["ranges_crawl"] == crawl
            and time.time() - _CC["ranges_ts"] < CC_RANGE_TTL):
        return _CC["ranges"]
    cache = os.path.join(paths.STATE_DIR, "cc_ranges.json")
    try:
        with open(cache, "r", encoding="utf-8") as fh:
            saved = json.load(fh)
        if (saved.get("crawl") == crawl and saved.get("parts") == parts
                and time.time() - float(saved.get("ts") or 0) < CC_RANGE_TTL):
            _CC.update({"ranges": saved.get("ranges") or [], "ranges_crawl": crawl,
                        "ranges_ts": float(saved.get("ts") or 0)})
            return _CC["ranges"]
    except (OSError, ValueError):
        pass
    import pyarrow.parquet as pq
    fs = _cc_fs()

    def one(path):
        file = pq.ParquetFile(fs.open(CC_FILE % (CC_DATASET, path), "rb"))
        meta = file.metadata
        index = file.schema_arrow.get_field_index("surt_host_name")
        lows, highs = [], []
        for group in range(meta.num_row_groups):
            stats = meta.row_group(group).column(index).statistics
            if stats and stats.has_min_max:
                lows.append(stats.min)
                highs.append(stats.max)
        if not lows:
            return (path, "", "")
        return (path, min(lows), max(highs))

    try:
        with ThreadPoolExecutor(max_workers=6) as pool:
            ranges = sorted((r for r in pool.map(one, parts) if r[1]), key=lambda r: r[1])
    except Exception:
        return []
    _CC.update({"ranges": ranges, "ranges_crawl": crawl, "ranges_ts": time.time()})
    try:
        with open(cache, "w", encoding="utf-8") as fh:
            json.dump({"crawl": crawl, "parts": parts, "ts": _CC["ranges_ts"],
                       "ranges": ranges}, fh)
    except OSError:
        pass
    return ranges


def _surt(host):
    host = str(host or "").strip().lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    return ",".join(reversed([part for part in host.split(".") if part]))


def _cc_scan(path, targets):
    """Read one part and keep only the requested SURT hosts."""
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    file = pq.ParquetFile(_cc_fs().open(CC_FILE % (CC_DATASET, path), "rb"))
    wanted = pa.array(sorted(targets))
    hits = {}
    for batch in file.iter_batches(batch_size=262144,
                                   columns=["surt_host_name", "fetch_200"]):
        mask = pc.is_in(batch.column(0), value_set=wanted)
        if pc.any(mask).as_py():
            for row in batch.filter(mask).to_pylist():
                hits[str(row["surt_host_name"])] = int(row["fetch_200"] or 0)
    return hits


def _cc_cache():
    conn = state.conn()
    conn.execute(
        "CREATE TABLE IF NOT EXISTS cc_seen (host TEXT PRIMARY KEY, fetch INTEGER DEFAULT -1, "
        "crawl TEXT DEFAULT '', ts INTEGER DEFAULT 0)")
    return conn


def _cc_check(names):
    """Live/missing from the Hugging Face host index, one part scan per batch."""
    crawl, parts = _cc_parts()
    empty = {"state": "unknown", "detail": "Hugging Face index unavailable"}
    if not parts:
        return {name: dict(empty) for name in names}
    ranges = _cc_ranges(crawl, parts)
    if not ranges:
        return {name: {"state": "unknown", "detail": "could not read the index"} for name in names}
    conn = _cc_cache()
    now = _now()
    known, todo = {}, []
    for name in names:
        row = conn.execute("SELECT fetch, crawl, ts FROM cc_seen WHERE host=?",
                           (name,)).fetchone()
        if row and now - int(row["ts"] or 0) < CC_HIT_TTL:
            known[name] = int(row["fetch"])
        else:
            todo.append(name)
    by_part, unmatched = {}, {}
    for name in todo:
        surt = _surt(name)
        path = next((p for p, low, high in ranges if low <= surt <= high), "")
        if not path:
            unmatched[name] = "outside the index range"
        else:
            by_part.setdefault(path, set()).update((surt, surt + ",www"))
    found = {}

    def scan(item):
        path, targets = item
        error = "read failed"
        for _ in range(2):
            try:
                return path, _cc_scan(path, targets)
            except Exception as exc:
                error = str(exc)[:140] or error
                time.sleep(1.5)
        return path, {"__error__": error}

    failed = {}
    if by_part:
        with ThreadPoolExecutor(max_workers=3) as pool:
            for path, hits in pool.map(scan, by_part.items()):
                if hits and "__error__" in hits:
                    failed[path] = hits["__error__"]
                elif hits is not None:
                    found[path] = hits
    out = {}
    for name in names:
        if name in known:
            fetch = known[name]
            out[name] = ({"state": "live", "detail": "%s pages in %s" % (
                              format(fetch, ","), crawl or "the crawl")}
                         if fetch > 0 else
                         {"state": "missing", "detail": "not in " + (crawl or "the crawl")})
            continue
        surt = _surt(name)
        path = next((p for p, low, high in ranges if low <= surt <= high), "")
        if path in failed:
            out[name] = {"state": "unknown",
                         "detail": "index read failed: " + failed[path]}
            continue
        if name in unmatched:
            out[name] = {"state": "unknown", "detail": unmatched[name]}
            continue
        hits = found.get(path) or {}
        fetch = hits.get(surt)
        if fetch is None:
            fetch = hits.get(surt + ",www")
        if fetch is None:
            out[name] = {"state": "missing",
                         "detail": "not in " + (crawl or "the crawl")}
            value = -1
        elif fetch > 0:
            out[name] = {"state": "live",
                         "detail": "%s pages in %s" % (format(fetch, ","), crawl)}
            value = fetch
        else:
            out[name] = {"state": "seen", "detail": "in " + crawl + ", no 200s"}
            value = 0
        if path in found:
            conn.execute("INSERT OR REPLACE INTO cc_seen (host, fetch, crawl, ts) "
                         "VALUES (?,?,?,?)", (name, value, crawl, now))
    conn.commit()
    return out


def domains_check(domains, mode="dnsniffer", limit=200):
    names = list(dict.fromkeys(
        _host(d) for d in (domains or []) if str(d).strip()))[:max(1, min(int(limit or 200), 400))]
    if not names:
        return {"ok": False, "error": "Paste at least one domain."}
    crawl = ""
    if mode == "commoncrawl":
        checked = _cc_check(names)
        rows = [dict(domain=name, **checked.get(name, {"state": "unknown", "detail": ""}))
                for name in names]
        crawl = _CC["crawl"]
    else:
        with ThreadPoolExecutor(max_workers=8) as pool:
            rows = list(pool.map(_dns_one, names))
    counts = {}
    for row in rows:
        counts[row["state"]] = counts.get(row["state"], 0) + 1
    return {"ok": True, "checked": len(rows), "counts": counts, "crawl": crawl,
            "gone": counts.get("missing", 0) + counts.get("nocert", 0) + counts.get("junk", 0),
            "rows": rows}
