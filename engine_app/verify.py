"""Email verification without a mandatory third-party package.

Cheapest checks first: syntax and placeholders, role addresses, disposable and
typo domains, then MX records (dnspython if installed, else nslookup, else the
domain's A record). The live SMTP probe is off by default.
"""
import re
import shutil
import socket
import subprocess
import threading
import datetime
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from . import settings_store

DISPOSABLE = {
    "mailinator.com", "guerrillamail.com", "10minutemail.com", "tempmail.com",
    "temp-mail.org", "throwawaymail.com", "yopmail.com", "trashmail.com",
    "sharklasers.com", "getnada.com", "dispostable.com", "maildrop.cc",
    "fakeinbox.com", "mytemp.email", "spam4.me", "grr.la", "pokemail.net",
    "tempinbox.com", "emailondeck.com",
}

ROLE_PREFIXES = {
    "admin", "administrator", "info", "sales", "support", "contact", "hello",
    "help", "billing", "office", "team", "marketing", "enquiries", "inquiries",
    "enquiry", "noreply", "no-reply", "postmaster", "webmaster", "abuse",
    "privacy", "jobs", "careers", "hr", "accounts",
}

TYPO_DOMAINS = {
    "gmial.com": "gmail.com", "gmai.com": "gmail.com", "gmail.co": "gmail.com",
    "gnail.com": "gmail.com", "hotmial.com": "hotmail.com", "hotmai.com": "hotmail.com",
    "yaho.com": "yahoo.com", "yahooo.com": "yahoo.com", "outlok.com": "outlook.com",
}

EMAIL_RX = re.compile(r"^[^@\s,;<>]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
BAD_DOMAIN_RX = re.compile(r"\.(png|jpg|jpeg|gif|webp|svg|css|js)$", re.I)
PLACEHOLDER_RX = re.compile(
    r"(example\.(com|org|net)|test@|your@email|email@domain|n/a|none|^\W*$|@\W)", re.I)

_MX_CACHE = {}
_MX_LOCK = threading.Lock()


def valid_email(addr):
    return bool(EMAIL_RX.match(str(addr or "").strip()))


def domain_of(addr):
    return (addr or "").rsplit("@", 1)[-1].strip().lower().strip(".")


def _mx_dnspython(domain):
    try:
        import dns.resolver  # type: ignore
    except ImportError:
        return None
    try:
        answers = dns.resolver.resolve(domain, "MX", lifetime=6)
        hosts = sorted((r.preference, str(r.exchange).rstrip(".").lower()) for r in answers)
        return [h for _, h in hosts if h]
    except Exception:
        return []


def _mx_nslookup(domain):
    exe = shutil.which("nslookup")
    if not exe:
        return None
    try:
        proc = subprocess.run([exe, "-type=MX", domain], capture_output=True, timeout=12)
    except (OSError, subprocess.SubprocessError):
        return None
    text = (proc.stdout or b"").decode("utf-8", "replace")
    hosts = re.findall(r"mail exchanger\s*=\s*([A-Za-z0-9.\-]+)", text, re.I)
    if not hosts and "can't find" not in text.lower() and "non-existent" not in text.lower():
        return None
    return [h.rstrip(".").lower() for h in hosts if h]


def _a_record(domain):
    try:
        return bool(socket.getaddrinfo(domain, None, proto=socket.IPPROTO_TCP))
    except (socket.gaierror, UnicodeError):
        return False


def mx_lookup(domain):
    """Returns (hosts, source). Source: dnspython | nslookup | a_record | none."""
    for fn, name in ((_mx_dnspython, "dnspython"), (_mx_nslookup, "nslookup")):
        hosts = fn(domain)
        if hosts:
            return hosts, name
        if hosts == []:
            return [], name
    if _a_record(domain):
        return [], "a_record"
    return [], "none"


def _mx(domain):
    with _MX_LOCK:
        hit = _MX_CACHE.get(domain)
    if hit:
        return hit
    result = mx_lookup(domain)
    with _MX_LOCK:
        _MX_CACHE[domain] = result
    return result


QUOTA_COOLDOWN = 6 * 3600
KIND_DEFAULTS = {
    "zerobounce": "https://api.zerobounce.net/v2/validate",
    "abstract": "https://emailvalidation.abstractapi.com/v1/",
    "hunter": "https://api.hunter.io/v2/email-verifier",
    "neverbounce": "https://api.neverbounceapi.com/v4/single/check",
}

STATUS_WORDS = {
    "valid": "valid", "deliverable": "valid", "ok": "valid", "safe": "valid",
    "accepted": "valid", "true": "valid",
    "invalid": "invalid", "undeliverable": "invalid", "rejected": "invalid",
    "bad": "invalid", "false": "invalid", "disposable": "invalid",
    "spamtrap": "invalid", "abuse": "invalid", "do_not_mail": "invalid",
    "risky": "risky", "accept_all": "risky", "accept-all": "risky",
    "catch_all": "risky", "catch-all": "risky", "catchall": "risky",
    "role": "risky", "unknown": "unknown", "unverified": "unknown",
}


class QuotaError(Exception):
    """The verifier key is out of credits or refused."""


def _quota_text(text):
    return bool(re.search(
        r"(quota|credit|insufficient|limit reached|out of (credits|quota)|"
        r"daily limit|rate.?limit|unauthori[sz]ed|invalid api key|forbidden|subscription)",
        str(text or ""), re.I))


def _http_json(url, payload=None, headers=None, timeout=15):
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=dict(headers or {}))
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return json.loads(res.read().decode("utf-8", "ignore") or "{}")
    except urllib.error.HTTPError as exc:
        text = exc.read(400).decode("utf-8", "ignore")
        if exc.code in (401, 402, 403, 429) or _quota_text(text):
            raise QuotaError("%s %s" % (exc.code, text[:160]))
        raise RuntimeError("HTTP %s: %s" % (exc.code, text[:160]))


def _status_of(raw):
    text = str(raw or "").strip().lower().replace(" ", "_")
    if text in STATUS_WORDS:
        return STATUS_WORDS[text]
    if text.startswith("valid") or text.startswith("deliver"):
        return "valid"
    if text.startswith("invalid") or text.startswith("undeliver"):
        return "invalid"
    if "catch" in text or "risky" in text or "accept" in text:
        return "risky"
    return "unknown"


def _check_zerobounce(v, addr):
    url = v["endpoint"] or KIND_DEFAULTS["zerobounce"]
    data = _http_json(url + "?" + urllib.parse.urlencode(
        {"api_key": v["key"], "email": addr, "ip_address": ""}))
    return _status_of(data.get("status")), str(
        data.get("sub_status") or data.get("status") or "")[:200]


def _check_abstract(v, addr):
    url = v["endpoint"] or KIND_DEFAULTS["abstract"]
    data = _http_json(url + "?" + urllib.parse.urlencode(
        {"api_key": v["key"], "email": addr}))
    return _status_of(data.get("deliverability") or data.get("status")), str(
        data.get("deliverability") or "")[:200]


def _check_hunter(v, addr):
    url = v["endpoint"] or KIND_DEFAULTS["hunter"]
    data = _http_json(url + "?" + urllib.parse.urlencode(
        {"email": addr, "api_key": v["key"]}))
    body = data.get("data") if isinstance(data.get("data"), dict) else data
    return _status_of(body.get("status") or body.get("result")), str(
        body.get("status") or "")[:200]


def _check_neverbounce(v, addr):
    url = v["endpoint"] or KIND_DEFAULTS["neverbounce"]
    data = _http_json(url, {"email": addr}, {"Authorization": "Bearer " + v["key"]})
    if str(data.get("status") or "").lower() not in ("success", "ok", ""):
        raise QuotaError(str(data.get("message") or data.get("status")))
    return _status_of(data.get("result")), str(data.get("result") or "")[:200]


def _check_generic(v, addr):
    headers = {"Authorization": "Bearer " + v["key"]} if v["key"] else {}
    data = _http_json(v["endpoint"], {"email": addr}, headers)
    body = data.get("data") if isinstance(data.get("data"), dict) else data
    raw = body.get("status") or body.get("result") or body.get("state") or body.get("verdict")
    if raw is None and "valid" in body:
        raw = "valid" if body.get("valid") else "invalid"
    if raw is None and isinstance(body.get("score"), (int, float)):
        score = body["score"]
        raw = "valid" if score >= 70 else ("risky" if score >= 40 else "invalid")
    if raw is None:
        raise RuntimeError("Unrecognised answer: " + json.dumps(data)[:180])
    return _status_of(raw), str(raw)[:200]


CHECKERS = {
    "zerobounce": _check_zerobounce,
    "abstract": _check_abstract,
    "hunter": _check_hunter,
    "neverbounce": _check_neverbounce,
    "generic": _check_generic,
}


def usable_verifiers():
    now = time.time()
    today = datetime.date.today().isoformat()
    out = []
    for v in settings_store.verifiers():
        if not v.get("key") and v.get("kind") != "generic":
            continue
        if v.get("exhausted_ts") and now - v["exhausted_ts"] < QUOTA_COOLDOWN:
            continue
        limit = int(v.get("daily_limit") or 0)
        used = int(v.get("used") or 0) if v.get("used_date") == today else 0
        if limit and used >= limit:
            continue
        out.append(v)
    return out


def provider_verify(addr):
    """Ask each configured verifier in turn; None when none has a usable key."""
    for v in usable_verifiers():
        check = CHECKERS.get(v["kind"]) or _check_generic
        try:
            status, detail = check(v, addr)
        except QuotaError:
            settings_store.mark_verifier(v["id"], used=1, exhausted=True)
            continue
        except Exception:
            settings_store.mark_verifier(v["id"], used=1)
            continue
        settings_store.mark_verifier(v["id"], used=1)
        return {"email": addr, "status": status, "mx": [],
                "detail": ("%s: %s" % (v["name"], detail)).strip()[:240],
                "verifier": v["name"]}
    return None


def smtp_probe(host, to_addr, from_addr, timeout=8):
    """RCPT check. Returns accepted | rejected | unknown."""
    try:
        with socket.create_connection((host, 25), timeout=timeout) as sock:
            sock.settimeout(timeout)
            fh = sock.makefile("rb")

            def read():
                lines = []
                while True:
                    line = fh.readline()
                    if not line:
                        break
                    lines.append(line.decode("latin-1", "replace"))
                    if len(line) < 4 or line[3:4] != b"-":
                        break
                return "".join(lines)

            read()
            sock.sendall(b"EHLO affiliate.local\r\n")
            read()
            sock.sendall(("MAIL FROM:<%s>\r\n" % from_addr).encode())
            read()
            sock.sendall(("RCPT TO:<%s>\r\n" % to_addr).encode())
            reply = read()
            sock.sendall(b"QUIT\r\n")
            code = (reply[:3] or "").strip()
            if code.startswith("2"):
                return "accepted"
            if code.startswith("5"):
                return "rejected"
            return "unknown"
    except (OSError, socket.timeout, ValueError):
        return "unknown"


def verify(addr, opts=None, from_addr="check@example.com"):
    """Return {email, status, detail, mx}. Status: valid|risky|invalid|unknown."""
    opts = opts or {}
    addr = (addr or "").strip()
    res = {"email": addr, "status": "invalid", "detail": "", "mx": []}
    if not addr:
        res["detail"] = "No address."
        return res
    if not valid_email(addr):
        res["detail"] = "Not a valid email address."
        return res
    local, domain = addr.rsplit("@", 1)
    domain = domain.lower()

    if PLACEHOLDER_RX.search(addr):
        res["detail"] = "Placeholder or example address."
        return res
    if BAD_DOMAIN_RX.search(domain):
        res["detail"] = "That is a file, not a domain."
        return res
    if domain in DISPOSABLE:
        res["status"] = "risky"
        res["detail"] = "Disposable mailbox provider."
        return res
    if domain in TYPO_DOMAINS:
        res["status"] = "risky"
        res["detail"] = "Likely typo of %s." % TYPO_DOMAINS[domain]
        return res

    if opts.get("provider", True):
        checked = provider_verify(addr)
        if checked:
            return checked

    hosts, source = ([], "skipped")
    if opts.get("mx", True):
        hosts, source = _mx(domain)
        res["mx"] = hosts
        if source == "none":
            res["detail"] = "Domain does not resolve - the address cannot receive mail."
            return res
        if not hosts and source in ("dnspython", "nslookup"):
            res["detail"] = "Domain has no mail server (no MX record)."
            return res
        if not hosts and source == "a_record":
            hosts = [domain]

    role = local.split("+")[0].lower() in ROLE_PREFIXES
    if opts.get("smtp_probe") and hosts:
        verdict = smtp_probe(hosts[0], addr, from_addr)
        if verdict == "rejected":
            res["detail"] = "The mail server rejected this mailbox."
            return res
        if verdict == "accepted":
            res["status"] = "valid"
            res["detail"] = "Server accepted the address" + (
                " (role account)." if role else ".")
            return res

    res["status"] = "risky" if role else "valid"
    if role:
        res["detail"] = "Role address (info@, sales@...) - real, but lower reply rates."
    elif source == "a_record":
        res["detail"] = "Domain resolves, no MX record found."
    else:
        res["detail"] = "Mail server found%s." % (
            " via " + source if source not in ("skipped", "none") else "")
    return res


def verify_many(addresses, opts=None, limit=200, workers=6):
    addresses = [a for a in (addresses or []) if a][:limit]
    if not addresses:
        return []
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(addresses)))) as pool:
        return list(pool.map(lambda a: verify(a, opts), addresses))


def verify_items(items, limit=60):
    """Verify the emails on search results and write the status back on each item."""
    items = [dict(x) for x in (items or [])]
    if not items:
        return {"ok": False, "error": "Search some leads first."}
    emails = [(i, (it.get("email") or "").strip()) for i, it in enumerate(items)]
    emails = [(i, e) for i, e in emails if e][:max(1, min(200, int(limit or 60)))]
    results = verify_many([e for _, e in emails], limit=len(emails))
    counts = {"valid": 0, "risky": 0, "invalid": 0, "unknown": 0}
    for (index, _), result in zip(emails, results):
        items[index]["verify_status"] = result["status"]
        items[index]["verify_detail"] = result["detail"]
        counts[result["status"]] = counts.get(result["status"], 0) + 1
    for item in items:
        if not (item.get("email") or "").strip():
            item["verify_status"] = ""
            item["verify_detail"] = "No email to check."
    return {"ok": True, "items": items, "checked": len(emails), "results": counts}
