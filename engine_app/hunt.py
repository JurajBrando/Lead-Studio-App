"""Hunt: pull the best companies for an offer, read their sites, find and verify
an email, and score what came back.

Runs in the background, one job at a time, over the local 3.9M-row table. Sites
are fetched over the network; nothing is written to Lead Studio's files.
"""
import html as html_mod
import re
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import finder, source, state, verify

EMAIL_RX = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
JUNK_DOMAINS = {
    "example.com", "example.org", "domain.com", "email.com", "yourdomain.com",
    "sentry.io", "wixpress.com", "sentry-next.wixpress.com", "w3.org", "schema.org",
    "google.com", "googlemail.com", "facebook.com", "cloudflare.com", "wordpress.com",
}
JUNK_LOCAL = {"noreply", "no-reply", "donotreply", "postmaster", "abuse", "webmaster"}
CONTACT_PATHS = ("/contact", "/contact-us", "/contactus", "/about", "/about-us")

# One job reads at most this many company sites. A size filter over the whole
# 3.9M-row table can match a million domains, which would never finish.
MAX_TARGETS = 0  # 0 = hunt every matching company

_JOBS = {}
_LOCK = threading.Lock()
_LAST = {"id": ""}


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
    if not job:
        return None
    out = dict(job)
    out.pop("cancel", None)
    items = out.get("items") or []
    out["items_total"] = len(items)
    out["items"] = items[:300]
    return out


def _fetch(domain, path=""):
    url = "https://" + domain + path
    headers = {"User-Agent": "Mozilla/5.0 (compatible; AffiliateEngine/1.0)"}
    for target in (url, "http://" + domain + path):
        try:
            req = urllib.request.Request(target, headers=headers)
            with urllib.request.urlopen(req, timeout=8) as res:
                raw = res.read(400000)
            text = raw.decode("utf-8", "ignore")
            if text:
                return text
        except Exception:
            continue
    return ""


def _clean_emails(values, domain):
    out = []
    for raw in values:
        addr = html_mod.unescape(str(raw or "")).strip().strip(".,;:()<>\"'").lower()
        if not verify.valid_email(addr):
            continue
        local, host = addr.rsplit("@", 1)
        if host in JUNK_DOMAINS or local in JUNK_LOCAL:
            continue
        if re.search(r"\.(png|jpg|jpeg|gif|webp|svg|css|js)$", host):
            continue
        if host == domain or host.endswith("." + domain):
            rank = 0
        elif local.split("+")[0] not in verify.ROLE_PREFIXES:
            rank = 2
        else:
            rank = 3
        out.append((rank, addr))
    seen, ordered = set(), []
    for _, addr in sorted(out, key=lambda x: (x[0], len(x[1]))):
        if addr not in seen:
            seen.add(addr)
            ordered.append(addr)
    return ordered


def _deep(domain, company, base_rank, offer_name):
    text = _fetch(domain)
    emails = _clean_emails(EMAIL_RX.findall(text), domain) if text else []
    if text and not emails:
        for path in CONTACT_PATHS:
            page = _fetch(domain, path)
            if page:
                emails = _clean_emails(EMAIL_RX.findall(page), domain)
                if emails:
                    break
    email = emails[0] if emails else ""
    status, detail = "", "No email found on the site."
    if email:
        result = verify.verify(email, {"mx": True})
        status, detail = result["status"], result["detail"]

    score = float(base_rank or 0)
    if email:
        score += 6 if status == "valid" else (2 if status == "risky" else -8)
    if text:
        low = text.lower()
        for word, bonus in (("book", 2), ("quote", 2), ("estimate", 2),
                            ("schedule", 1), ("contact", 1), ("crm", 2)):
            if word in low:
                score += bonus
    score = round(max(0.0, min(100.0, score)), 1)
    return {
        "domain": domain,
        "company": company,
        "email": email,
        "emails": emails[:4],
        "verify_status": status,
        "verify_detail": detail,
        "site_ok": bool(text),
        "rank": score,
        "score": score,
        "why": ("site lists " + email) if email else "no email on the site",
        "source": "hunt",
        "offer": offer_name,
    }


def _run(job_id, offer, targets):
    started = time.time()
    _update(job_id, status="running", stage="reading sites")
    items = []
    errors = []
    found = 0
    valid = 0
    with _LOCK:
        job = _JOBS.get(job_id)
        if job:
            job["items"] = items
    stopped = False
    pool = ThreadPoolExecutor(max_workers=16)
    futures = {
        pool.submit(_deep, t["domain"], t["company"], t["rank"], offer["name"]): t
        for t in targets
    }
    try:
            for future in as_completed(futures):
                base = futures[future]
                try:
                    item = future.result()
                except Exception as exc:  # noqa: BLE001 - one site must not stop the hunt
                    errors.append("%s: %s" % (base["domain"], exc))
                    item = dict(base, email="", verify_status="", site_ok=False,
                                why="the site could not be read", source="hunt")
                item.setdefault("industry", base.get("industry", ""))
                item.setdefault("company_size", base.get("company_size", ""))
                item.setdefault("country", base.get("country", ""))
                item.setdefault("city", base.get("city", ""))
                item.setdefault("contact", base.get("contact", ""))
                item.setdefault("title", base.get("title", ""))
                item.setdefault("description", base.get("description", ""))
                items.append(item)
                if item.get("email"):
                    found += 1
                if item.get("verify_status") == "valid":
                    valid += 1
                with _LOCK:
                    job = _JOBS.get(job_id)
                    if job and job.get("cancel"):
                        job["status"] = "stopped"
                        job["stage"] = "stopped"
                        stopped = True
                if stopped:
                    break
                _update(job_id, checked=len(items), found=found, valid_found=valid)
    finally:
        for future in futures:
            future.cancel()
        pool.shutdown(wait=False, cancel_futures=True)
    try:
        snapshot = sorted(list(items), key=lambda x: (-float(x.get("score") or 0), x.get("domain") or ""))
        _update(job_id,
                status="stopped" if stopped else "done",
                stage="stopped" if stopped else "done",
                items=snapshot, errors=errors[:20], found=found, valid_found=valid,
                checked=len(snapshot),
                took_ms=int((time.time() - started) * 1000))
    except Exception as exc:  # noqa: BLE001
        _update(job_id, status="error", stage="error", error=str(exc),
                took_ms=int((time.time() - started) * 1000))


def start(offer, brief=None, limit=25):
    offer = (offer or "").strip()
    if not offer:
        return {"ok": False, "error": "Pick an offer first."}
    known = None
    for row in source.offers():
        if row["name"] == offer:
            known = row
            break
    if not known:
        return {"ok": False, "error": "That offer is not in the database."}
    try:
        limit = int(limit or 0)
    except (TypeError, ValueError):
        limit = 0
    brief = dict(brief or {})
    brief["offer"] = offer
    brief["no_person"] = True
    result = finder.search(brief, limit=1000, offset=0)
    if not result.get("ok"):
        return result
    total_matches = int(result.get("total") or 0)
    want = limit if limit > 0 else 0
    cap = want or MAX_TARGETS
    seen, targets = set(), []
    offset = 0
    while True:
        page = result if offset == 0 else finder.search(brief, limit=1000, offset=offset)
        items = page.get("items") or []
        for item in items:
            domain = (item.get("domain") or "").strip().lower()
            if not domain or domain in seen:
                continue
            seen.add(domain)
            targets.append(item)
            if cap and len(targets) >= cap:
                break
        offset += len(items)
        if not items or (cap and len(targets) >= cap) or offset >= total_matches:
            break
    if not targets:
        return {"ok": False, "error": "No companies matched those filters."}

    job_id = "hunt-%d" % int(time.time() * 1000)
    job = {
        "ok": True, "id": job_id, "offer": offer, "status": "running",
        "stage": "starting", "checked": 0, "total": len(targets), "found": 0,
        "items": [], "errors": [], "took_ms": 0, "cancel": False,
        "started": time.time(), "filters": result.get("filters") or {},
    }
    with _LOCK:
        _JOBS[job_id] = job
        _LAST["id"] = job_id
    thread = threading.Thread(target=_run, args=(job_id, known, targets),
                              name="hunt", daemon=True)
    thread.start()
    return {"ok": True, "job_id": job_id, "total": len(targets), "offer": offer,
            "matched": total_matches, "capped": bool(total_matches > len(targets))}


def start_domains(offer, items, limit=0):
    """Hunt the sites of companies that came from a file and have no email."""
    offer = (offer or "").strip()
    known = None
    for row in source.offers():
        if row["name"] == offer:
            known = row
            break
    if not known:
        return {"ok": False, "error": "Pick an offer first."}
    seen, targets = set(), []
    for item in items or []:
        domain = re.sub(r"^https?://", "", str(item.get("domain") or "").strip().lower())
        domain = domain.split("/")[0].split("?")[0].strip()
        if not domain or "." not in domain or domain in seen:
            continue
        seen.add(domain)
        targets.append({
            "domain": domain,
            "company": (item.get("company") or domain)[:200],
            "rank": float(item.get("rank") or item.get("score") or 0),
            "industry": item.get("industry") or "",
            "company_size": item.get("company_size") or "",
            "country": item.get("country") or "",
            "city": item.get("city") or "",
            "contact": item.get("contact") or "",
            "title": item.get("title") or "",
            "description": item.get("description") or "",
        })
        if limit and len(targets) >= limit:
            break
    if not targets:
        return {"ok": False, "error": "No company domains in those files."}
    job_id = "hunt-%d" % int(time.time() * 1000)
    job = {
        "ok": True, "id": job_id, "offer": offer, "status": "running",
        "stage": "starting", "checked": 0, "total": len(targets), "found": 0,
        "items": [], "errors": [], "took_ms": 0, "cancel": False,
        "started": time.time(), "filters": {"source": "file"}, "source": "file",
    }
    with _LOCK:
        _JOBS[job_id] = job
        _LAST["id"] = job_id
    thread = threading.Thread(target=_run, args=(job_id, known, targets),
                              name="hunt-files", daemon=True)
    thread.start()
    return {"ok": True, "job_id": job_id, "total": len(targets), "offer": offer}


def status(job_id=""):
    with _LOCK:
        job_id = job_id or _LAST["id"]
    job = _job(job_id)
    if not job:
        return {"ok": False, "error": "No hunt with that id."}
    return {"ok": True, "job": _public(job)}


def stop(job_id=""):
    with _LOCK:
        job_id = job_id or _LAST["id"]
        job = _JOBS.get(job_id)
        if not job:
            return {"ok": False, "error": "No hunt with that id."}
        job["cancel"] = True
        job["stage"] = "stopping"
    return {"ok": True, "job_id": job_id}


def import_job(job_id="", offer_name="", mode="all"):
    """Add the emails a hunt found, even when the hunt was stopped early.

    Unverified addresses get a quick MX check (no paid provider call) so the
    company list still knows which ones are valid. Addresses the check rejects
    are left out; valid, risky and unknown ones are imported.
    """
    with _LOCK:
        job_id = job_id or _LAST["id"]
        job = _JOBS.get(job_id)
        items = list((job or {}).get("items") or [])
        offer = offer_name or (job or {}).get("offer") or ""
    if not items:
        return {"ok": False, "error": "No hunt results to add yet."}
    found = [it for it in items if (it.get("email") or "").strip()]
    if not found:
        return {"ok": False, "error": "The hunt has not found any email yet."}
    pending = [it for it in found if (it.get("verify_status") or "") not in
               ("valid", "risky", "invalid")]
    if pending:
        addresses = [(it.get("email") or "").strip().lower() for it in pending]
        results = verify.verify_many(addresses, opts={"mx": True, "provider": False},
                                     limit=min(150, len(addresses)))
        by_email = {str(r.get("email") or "").lower(): r for r in results}
        for item in pending:
            hit = by_email.get((item.get("email") or "").strip().lower())
            if hit:
                item["verify_status"] = hit["status"]
                item["verify_detail"] = hit["detail"]
    picks = [it for it in found if (it.get("verify_status") or "") != "invalid"]
    if not picks:
        return {"ok": False, "error": "Every email the hunt found failed the MX check."}
    counts = {}
    for item in picks:
        status = item.get("verify_status") or "unknown"
        counts[status] = counts.get(status, 0) + 1
    added = skipped = 0
    for start in range(0, len(picks), 500):
        res = finder.import_leads(picks[start:start + 500], offer)
        if not res.get("ok"):
            return res
        added += res.get("added") or 0
        skipped += res.get("skipped") or 0
    return {"ok": True, "added": added, "skipped": skipped, "total": len(picks),
            "statuses": counts}


def latest():
    with _LOCK:
        return _LAST["id"]
