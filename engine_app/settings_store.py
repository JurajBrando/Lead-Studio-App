"""Writable settings: mailboxes, LLM providers, verifiers and offers.

Lead Studio's own tables are read-only here. Anything the person adds or
deletes in the app lives in data/settings.json and is merged on read, so the
engine can grow without touching the 48 GB source database.
"""
import json
import os
import re
import threading

from . import paths, secrets

PATH = os.path.join(paths.STATE_DIR, "settings.json")
_LOCK = threading.RLock()
_CACHE = {"mtime": None, "data": None}


def _blank():
    return {
        "mailboxes": [], "hidden_mailboxes": [],
        "offers": [], "hidden_offers": [],
        "llm": [], "hidden_llm": [],
        "verifiers": [],
        "sending": {},
        "mailbox_offers": {},
        "domain_offers": {},
        "keys": {},
    }


def _clean(value, limit=400):
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def _normalize(data):
    base = _blank()
    if isinstance(data, dict):
        for key in base:
            if isinstance(base[key], list) and isinstance(data.get(key), list):
                base[key] = data[key]
            elif isinstance(base[key], dict) and isinstance(data.get(key), dict):
                base[key] = data[key]
    return base


def load():
    with _LOCK:
        try:
            mtime = os.path.getmtime(PATH)
        except OSError:
            mtime = None
        if _CACHE["mtime"] == mtime and _CACHE["data"] is not None:
            return _CACHE["data"]
        data = _blank()
        if mtime is not None:
            try:
                with open(PATH, encoding="utf-8") as fh:
                    data = _normalize(json.load(fh))
            except (OSError, ValueError):
                data = _blank()
        if _migrate_secrets(data):
            _save(data)
            return data
        _CACHE.update({"mtime": mtime, "data": data})
        return data


def _migrate_secrets(data):
    """Seal any password that is still stored as plain text."""
    changed = False
    for row in data.get("mailboxes") or []:
        for field in ("smtp_pass", "imap_pass", "oauth_refresh"):
            value = str(row.get(field) or "")
            if value and not secrets.is_sealed(value):
                row[field] = secrets.seal(value)
                changed = True
    return changed


def _save(data):
    os.makedirs(paths.STATE_DIR, exist_ok=True)
    tmp = PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, PATH)
    try:
        mtime = os.path.getmtime(PATH)
    except OSError:
        mtime = None
    _CACHE.update({"mtime": mtime, "data": data})


def _next_id(items):
    return max([1000] + [int(x.get("id") or 0) for x in items]) + 1


def _hidden(values):
    out = set()
    for value in values or []:
        try:
            out.add(int(value))
        except (TypeError, ValueError):
            continue
    return out


# ----------------------------------------------------------------- offers
def custom_offers():
    out = []
    for row in load()["offers"]:
        keywords = _clean(row.get("keywords"), 800)
        words = []
        for part in re.split(r"[,;]", keywords):
            word = part.strip().lower()
            if len(word) >= 3 and word not in words:
                words.append(word)
        out.append({
            "id": int(row.get("id") or 0),
            "name": _clean(row.get("name"), 200),
            "category": _clean(row.get("category"), 120),
            "description": _clean(row.get("description"), 1000),
            "commission": _clean(row.get("commission"), 200),
            "affiliate_url": _clean(row.get("affiliate_url"), 600),
            "disclosure": _clean(row.get("disclosure"), 600),
            "keywords": keywords,
            "keyword_list": words,
            "pitch_subject": _clean(row.get("pitch_subject"), 300),
            "pitch_body": str(row.get("pitch_body") or "")[:4000],
            "active": int(row.get("active") or 1),
            "custom": True,
        })
    return out


def hidden_offers():
    return _hidden(load()["hidden_offers"])


def keys():
    """Tool keys: serper, treg, dnsniffer. Stored in data/settings.json."""
    return {k: str(v or "").strip() for k, v in (load().get("keys") or {}).items()}


def save_keys(fields):
    data = load()
    keys_now = dict(data.get("keys") or {})
    for name in ("serper", "treg", "dnsniffer"):
        if name in (fields or {}):
            value = str(fields.get(name) or "").strip()
            if value:
                keys_now[name] = value[:400]
            else:
                keys_now.pop(name, None)
    data["keys"] = keys_now
    _save(data)
    return {"ok": True, "keys": {k: bool(v) for k, v in keys_now.items()}}


def add_offer(fields):
    data = load()
    name = _clean(fields.get("name"), 200)
    if not name:
        return {"ok": False, "error": "Give the offer a name."}
    if any(_clean(o.get("name"), 200).lower() == name.lower() for o in data["offers"]):
        return {"ok": False, "error": "That offer is already in the list."}
    row_id = _next_id(data["offers"])
    try:
        wanted = int(fields.get("id") or 0)
    except (TypeError, ValueError):
        wanted = 0
    if wanted > 0 and not any(int(o.get("id") or 0) == wanted for o in data["offers"]):
        row_id = wanted
    row = {
        "id": row_id,
        "name": name,
        "category": _clean(fields.get("category"), 120),
        "description": _clean(fields.get("description"), 1000),
        "commission": _clean(fields.get("commission"), 200),
        "affiliate_url": _clean(fields.get("affiliate_url"), 600),
        "disclosure": _clean(fields.get("disclosure"), 600),
        "keywords": _clean(fields.get("keywords"), 800),
        "pitch_subject": _clean(fields.get("pitch_subject"), 300),
        "pitch_body": str(fields.get("pitch_body") or "")[:4000],
        "active": 1,
    }
    data["offers"].append(row)
    _save(data)
    return {"ok": True, "offer": row}


def delete_offer(offer_id):
    data = load()
    try:
        oid = int(offer_id)
    except (TypeError, ValueError):
        return {"ok": False, "error": "Bad offer id."}
    data["mailbox_offers"] = {k: v for k, v in (data.get("mailbox_offers") or {}).items()
                              if int(v or 0) != oid}
    data["domain_offers"] = {k: v for k, v in (data.get("domain_offers") or {}).items()
                             if int(v or 0) != oid}
    before = len(data["offers"])
    data["offers"] = [o for o in data["offers"] if int(o.get("id") or 0) != oid]
    if len(data["offers"]) < before:
        _save(data)
        return {"ok": True, "deleted": "custom"}
    if oid not in _hidden(data["hidden_offers"]):
        data["hidden_offers"].append(oid)
    _save(data)
    return {"ok": True, "deleted": "source"}


# -------------------------------------------------------------- mailboxes
def _mailbox(row):
    return {
        "id": int(row.get("id") or 0),
        "name": _clean(row.get("name"), 120),
        "from_name": _clean(row.get("from_name"), 120),
        "from_email": _clean(row.get("from_email"), 200).lower(),
        "reply_to": _clean(row.get("reply_to"), 200),
        "smtp_host": _clean(row.get("smtp_host"), 200),
        "smtp_port": int(row.get("smtp_port") or 587),
        "smtp_security": _clean(row.get("smtp_security"), 20),
        "smtp_user": _clean(row.get("smtp_user"), 200),
        "smtp_pass": str(row.get("smtp_pass") or ""),
        "imap_host": _clean(row.get("imap_host"), 200),
        "imap_port": int(row.get("imap_port") or 993),
        "imap_user": _clean(row.get("imap_user"), 200),
        "imap_pass": str(row.get("imap_pass") or ""),
        "auth_type": _clean(row.get("auth_type"), 20) or "password",
        "daily_limit": int(row.get("daily_limit") or 50),
        "signature": str(row.get("signature") or "")[:4000],
        "active": int(row.get("active") if row.get("active") is not None else 1),
        "last_send_ts": int(row.get("last_send_ts") or 0),
        "last_test_ok": int(row.get("last_test_ok") or 0),
        "source": _clean(row.get("source"), 60),
        "oauth_provider": _clean(row.get("oauth_provider"), 60),
        "oauth_refresh": str(row.get("oauth_refresh") or ""),
        "custom": True,
    }


def custom_mailboxes():
    out = []
    for row in load()["mailboxes"]:
        box = _mailbox(row)
        box["smtp_pass"] = secrets.open(box.get("smtp_pass"))
        box["imap_pass"] = secrets.open(box.get("imap_pass"))
        box["oauth_refresh"] = secrets.open(box.get("oauth_refresh"))
        out.append(box)
    return out


def hidden_mailboxes():
    return _hidden(load()["hidden_mailboxes"])


def add_mailbox(fields):
    data = load()
    email = _clean(fields.get("from_email"), 200).lower()
    host = _clean(fields.get("smtp_host"), 200)
    if "@" not in email:
        return {"ok": False, "error": "Give the sending address."}
    if not host:
        return {"ok": False, "error": "Give the SMTP host."}
    if not str(fields.get("smtp_pass") or "").strip():
        return {"ok": False, "error": "Give the SMTP password or app password."}
    row = _mailbox({
        "id": _next_id(data["mailboxes"]),
        "name": fields.get("name") or email,
        "from_name": fields.get("from_name"),
        "from_email": email,
        "smtp_host": host,
        "smtp_port": fields.get("smtp_port") or 587,
        "smtp_user": fields.get("smtp_user") or email,
        "smtp_pass": fields.get("smtp_pass"),
        "daily_limit": fields.get("daily_limit") or 50,
    })
    row["smtp_pass"] = secrets.seal(row.get("smtp_pass"))
    row["imap_pass"] = secrets.seal(row.get("imap_pass"))
    data["mailboxes"].append(row)
    _save(data)
    return {"ok": True, "mailbox": public_mailbox(row)}


def delete_mailbox(mailbox_id):
    data = load()
    try:
        mid = int(mailbox_id)
    except (TypeError, ValueError):
        return {"ok": False, "error": "Bad mailbox id."}
    assignments = data.get("mailbox_offers") or {}
    assignments.pop(str(mid), None)
    assignments.pop(mid, None)
    before = len(data["mailboxes"])
    data["mailboxes"] = [m for m in data["mailboxes"] if int(m.get("id") or 0) != mid]
    if len(data["mailboxes"]) < before:
        _save(data)
        return {"ok": True, "deleted": "custom"}
    if mid not in _hidden(data["hidden_mailboxes"]):
        data["hidden_mailboxes"].append(mid)
    _save(data)
    return {"ok": True, "deleted": "source"}


_IMPORT_FIELDS = (
    "name", "from_name", "reply_to", "smtp_host", "smtp_port", "smtp_security",
    "smtp_user", "imap_host", "imap_port", "imap_user", "daily_limit",
    "signature", "active", "last_send_ts", "auth_type", "source",
    "oauth_provider",
)


def import_mailboxes_from_source():
    """Copy Lead Studio's mailboxes into our own settings, passwords sealed.

    This is what keeps the addresses working if the Lead Studio folder moves
    again: after the import the app no longer needs its database for mail.
    """
    import sqlite3
    path = paths.SQLITE_PATH
    if not os.path.exists(path):
        return {"ok": False, "error": "Lead Studio's database is not at %s" % path}
    uri = "file:%s?mode=ro" % path.replace("\\", "/")
    try:
        con = sqlite3.connect(uri, uri=True, timeout=15)
        con.row_factory = sqlite3.Row
        rows = con.execute("SELECT * FROM mailboxes ORDER BY id").fetchall()
        con.close()
    except sqlite3.Error as exc:
        return {"ok": False, "error": "Could not read Lead Studio's mailboxes: %s" % exc}
    data = load()
    by_email = {str(m.get("from_email") or "").lower(): m for m in data["mailboxes"]}
    used_ids = {int(m.get("id") or 0) for m in data["mailboxes"]}
    added = updated = skipped = 0
    for row in rows:
        src = {key: row[key] for key in row.keys()}
        email = _clean(src.get("from_email"), 200).lower()
        if "@" not in email:
            skipped += 1
            continue
        target = by_email.get(email)
        if target is None:
            row_id = int(src.get("id") or 0)
            if row_id <= 0 or row_id in used_ids:
                row_id = _next_id(data["mailboxes"])
            target = _mailbox({"id": row_id, "from_email": email})
            data["mailboxes"].append(target)
            by_email[email] = target
            used_ids.add(int(target["id"]))
            added += 1
        else:
            updated += 1
        merged = dict(target)
        for field in _IMPORT_FIELDS:
            if src.get(field) is not None:
                merged[field] = src.get(field)
        fresh = _mailbox(merged)
        fresh["id"] = int(target["id"])
        for field in ("smtp_pass", "imap_pass", "oauth_refresh"):
            value = str(src.get(field) or "")
            fresh[field] = secrets.seal(value) if value else str(target.get(field) or "")
        target.clear()
        target.update(fresh)
    if added or updated:
        _save(data)
    return {"ok": True, "added": added, "updated": updated, "skipped": skipped,
            "total": len(data["mailboxes"]), "source": path}


def public_mailbox(row):
    out = dict(row)
    out["smtp_pass"] = ""
    out["imap_pass"] = ""
    out["has_password"] = bool(secrets.open(row.get("smtp_pass"))) or (
        bool(row.get("oauth_refresh")) and str(row.get("auth_type") or "") == "oauth")
    out["has_imap_password"] = bool(secrets.open(row.get("imap_pass")))
    out.pop("oauth_refresh", None)
    return out


# -------------------------------------------------------------------- LLM
def custom_llm():
    out = []
    for row in load()["llm"]:
        models = row.get("models") or []
        if isinstance(models, str):
            models = [m.strip() for m in models.split(",") if m.strip()]
        out.append({
            "id": _clean(row.get("id"), 60),
            "name": _clean(row.get("name"), 120),
            "base": _clean(row.get("base"), 400).rstrip("/"),
            "models": [str(m)[:200] for m in models if str(m).strip()],
            "key": str(row.get("key") or ""),
            "custom": True,
        })
    return out


def hidden_llm():
    return {str(x) for x in load()["hidden_llm"] if str(x).strip()}


def add_llm(fields):
    data = load()
    name = _clean(fields.get("name"), 120)
    base = _clean(fields.get("base"), 400).rstrip("/")
    models = [m.strip() for m in str(fields.get("models") or "").split(",") if m.strip()]
    key = str(fields.get("key") or "").strip()
    if not name or not base or not models or not key:
        return {"ok": False, "error": "Name, base URL, model and API key are required."}
    if not re.match(r"^https?://", base):
        return {"ok": False, "error": "The base URL must start with http:// or https://"}
    row = {
        "id": "custom-%d" % _next_id(data["llm"]),
        "name": name, "base": base, "models": models, "key": key,
    }
    data["llm"].append(row)
    _save(data)
    return {"ok": True, "provider": {"id": row["id"], "name": name, "base": base,
                                     "models": models, "has_key": True}}


def delete_llm(provider_id):
    data = load()
    pid = _clean(provider_id, 60)
    before = len(data["llm"])
    data["llm"] = [p for p in data["llm"] if _clean(p.get("id"), 60) != pid]
    if len(data["llm"]) < before:
        _save(data)
        return {"ok": True, "deleted": "custom"}
    if pid not in {str(x) for x in data["hidden_llm"]}:
        data["hidden_llm"].append(pid)
    _save(data)
    return {"ok": True, "deleted": "built-in"}


# --------------------------------------------------------------- verifiers
def verifiers():
    out = []
    for row in load()["verifiers"]:
        out.append({
            "id": int(row.get("id") or 0),
            "name": _clean(row.get("name"), 120),
            "kind": _clean(row.get("kind"), 40) or "generic",
            "endpoint": _clean(row.get("endpoint"), 600),
            "key": str(row.get("key") or ""),
            "daily_limit": int(row.get("daily_limit") or 0),
            "used": int(row.get("used") or 0),
            "used_date": _clean(row.get("used_date"), 20),
            "exhausted_ts": int(row.get("exhausted_ts") or 0),
            "custom": True,
        })
    return out


def public_verifier(row):
    out = dict(row)
    out["key"] = ""
    out["has_key"] = bool(row.get("key"))
    return out


def add_verifier(fields):
    data = load()
    name = _clean(fields.get("name"), 120)
    endpoint = _clean(fields.get("endpoint"), 600)
    kind = _clean(fields.get("kind"), 40) or "generic"
    if not name or not endpoint:
        return {"ok": False, "error": "Name and endpoint are required."}
    if not re.match(r"^https?://", endpoint):
        return {"ok": False, "error": "The endpoint must start with http:// or https://"}
    row = {
        "id": _next_id(data["verifiers"]),
        "name": name, "kind": kind, "endpoint": endpoint,
        "key": str(fields.get("key") or "").strip(),
        "daily_limit": int(fields.get("daily_limit") or 0),
        "used": 0, "used_date": "", "exhausted_ts": 0,
    }
    data["verifiers"].append(row)
    _save(data)
    return {"ok": True, "verifier": public_verifier(row)}


def delete_verifier(verifier_id):
    data = load()
    try:
        vid = int(verifier_id)
    except (TypeError, ValueError):
        return {"ok": False, "error": "Bad verifier id."}
    before = len(data["verifiers"])
    data["verifiers"] = [v for v in data["verifiers"] if int(v.get("id") or 0) != vid]
    if len(data["verifiers"]) == before:
        return {"ok": False, "error": "That verifier is not there."}
    _save(data)
    return {"ok": True}


def mark_verifier(verifier_id, used=0, exhausted=False):
    """Count one check and optionally mark the key as out of quota."""
    import datetime
    data = load()
    today = datetime.date.today().isoformat()
    for row in data["verifiers"]:
        if int(row.get("id") or 0) != int(verifier_id):
            continue
        if row.get("used_date") != today:
            row["used_date"] = today
            row["used"] = 0
        row["used"] = int(row.get("used") or 0) + int(used or 0)
        if exhausted:
            row["exhausted_ts"] = int(__import__("time").time())
        _save(data)
        return True
    return False


def clear_verifier_exhausted():
    data = load()
    changed = False
    for row in data["verifiers"]:
        if row.get("exhausted_ts"):
            row["exhausted_ts"] = 0
            changed = True
    if changed:
        _save(data)
    return changed


# ------------------------------------------------------ sending + offers
SENDING_DEFAULTS = {
    "window_start": 8,
    "window_end": 18,
    "weekdays_only": True,
    "gap_seconds": 20,
    "batch_size": 3,
}


def sending_settings():
    raw = load().get("sending") or {}
    out = dict(SENDING_DEFAULTS)
    for key, default in SENDING_DEFAULTS.items():
        if key not in raw:
            continue
        if isinstance(default, bool):
            out[key] = bool(raw[key])
        else:
            try:
                out[key] = int(raw[key])
            except (TypeError, ValueError):
                pass
    out["window_start"] = max(0, min(23, int(out["window_start"])))
    out["window_end"] = max(1, min(24, int(out["window_end"])))
    if out["window_end"] <= out["window_start"]:
        out["window_end"] = min(24, out["window_start"] + 1)
    out["gap_seconds"] = max(0, min(600, int(out["gap_seconds"])))
    out["batch_size"] = max(1, min(50, int(out["batch_size"])))
    return out


def save_sending(fields):
    fields = fields or {}
    current = sending_settings()
    merged = dict(current)
    for key in SENDING_DEFAULTS:
        if key in fields:
            merged[key] = fields[key]
    data = load()
    data["sending"] = sending_settings_from(merged)
    _save(data)
    return {"ok": True, "sending": data["sending"]}


def sending_settings_from(raw):
    out = dict(SENDING_DEFAULTS)
    for key, default in SENDING_DEFAULTS.items():
        if key not in raw:
            continue
        if isinstance(default, bool):
            out[key] = bool(raw[key])
        else:
            try:
                out[key] = int(raw[key])
            except (TypeError, ValueError):
                pass
    out["window_start"] = max(0, min(23, int(out["window_start"])))
    out["window_end"] = max(1, min(24, int(out["window_end"])))
    if out["window_end"] <= out["window_start"]:
        out["window_end"] = min(24, out["window_start"] + 1)
    out["gap_seconds"] = max(0, min(600, int(out["gap_seconds"])))
    out["batch_size"] = max(1, min(50, int(out["batch_size"])))
    return out


def mailbox_offers():
    """mailbox id -> offer id, for mailboxes attached to an offer."""
    out = {}
    for key, value in (load().get("mailbox_offers") or {}).items():
        try:
            mid = int(key)
            oid = int(value or 0)
        except (TypeError, ValueError):
            continue
        if mid > 0 and oid > 0:
            out[mid] = oid
    return out


def offer_for_mailbox(mailbox_id):
    return mailbox_offers().get(int(mailbox_id or 0), 0)


def _email_domain(email):
    text = str(email or "").strip().lower()
    return text.split("@")[-1] if "@" in text else ""


def domain_offers():
    """domain -> offer id: every inbox on that domain belongs to the offer."""
    out = {}
    for key, value in (load().get("domain_offers") or {}).items():
        domain = _clean(key, 200).lower().lstrip("@").strip(".")
        try:
            oid = int(value or 0)
        except (TypeError, ValueError):
            continue
        if domain and oid > 0:
            out[domain] = oid
    return out


def effective_offer(mailbox_id, email=""):
    """A mailbox's own assignment first, then its domain rule."""
    explicit = mailbox_offers().get(int(mailbox_id or 0), 0)
    if explicit:
        return explicit
    domain = _email_domain(email)
    return domain_offers().get(domain, 0) if domain else 0


def mailboxes_for_offer(offer_id, mailboxes=None):
    """Mailbox ids for an offer, including every inbox of an assigned domain."""
    oid = int(offer_id or 0)
    explicit = mailbox_offers()
    out = [mid for mid, value in explicit.items() if value == oid]
    if mailboxes:
        rules = domain_offers()
        for box in mailboxes:
            mid = int(box.get("id") or 0)
            if not mid or mid in explicit:
                continue
            domain = _email_domain(box.get("from_email") or "")
            if domain and rules.get(domain) == oid:
                out.append(mid)
    return out


def assign_mailbox(mailbox_id, offer_id):
    try:
        mid = int(mailbox_id)
        oid = int(offer_id or 0)
    except (TypeError, ValueError):
        return {"ok": False, "error": "Bad mailbox or offer id."}
    if mid <= 0:
        return {"ok": False, "error": "Bad mailbox id."}
    data = load()
    assignments = data.setdefault("mailbox_offers", {})
    if oid > 0:
        assignments[str(mid)] = oid
    else:
        assignments.pop(str(mid), None)
    _save(data)
    return {"ok": True, "mailbox_id": mid, "offer_id": oid}


def assign_domain(domain, offer_id):
    """Connect every inbox on a domain to one offer."""
    domain = _clean(domain, 200).lower().lstrip("@").strip(".")
    if not domain or "." not in domain or " " in domain:
        return {"ok": False, "error": "Give a domain like efficientads.eu."}
    try:
        oid = int(offer_id or 0)
    except (TypeError, ValueError):
        return {"ok": False, "error": "Bad offer id."}
    data = load()
    rules = data.setdefault("domain_offers", {})
    if oid > 0:
        rules[domain] = oid
    else:
        rules.pop(domain, None)
    _save(data)
    return {"ok": True, "domain": domain, "offer_id": oid}
