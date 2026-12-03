"""Read lead files directly, and write stage and replies back into them.

SQLite is only an index now. Every offer has a live CSV under data/live/, and
every external file the person imports is registered, so a stage change, a
reply or a verification lands in the file as well as in the index.
"""
import csv
import json
import os
import re
import threading

from . import paths

LIVE_DIR = os.path.join(paths.STATE_DIR, "live")
MAX_WRITE_BYTES = 40 * 1024 * 1024
MAX_ITEMS_PER_FILE = 20000
MAX_SCAN_FILES = 500

CONTACT_EXT = {".csv", ".tsv", ".txt", ".vcf", ".vcard", ".eml", ".md", ".json",
               ".html", ".htm", ".xml", ".log"}

EMAIL_RX = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
BAD_HOST_RX = re.compile(r"\.(png|jpe?g|gif|webp|svg|css|js|json|html?)$", re.I)
JUNK_LOCAL = {"noreply", "no-reply", "donotreply", "postmaster", "abuse", "webmaster"}

EMAIL_COLS = {"email", "e_mail", "mail", "email_address", "work_email", "contact_email",
              "business_email", "corporate_email", "emailaddress"}
NAME_COLS = {"name", "full_name", "fullname", "contact", "contact_name", "person"}
FIRST_COLS = {"first_name", "firstname", "first"}
LAST_COLS = {"last_name", "lastname", "last", "surname"}
TITLE_COLS = {"title", "job_title", "position", "role", "job_position", "seniority"}
COMPANY_COLS = {"company", "company_name", "organization", "organisation", "org", "employer",
                "store_name", "brand"}
DOMAIN_COLS = {"domain", "website", "site", "company_domain", "url", "web", "website_url",
               "store_domain", "company_website", "domain_name"}
TECH_COLS = {"technologies", "tech", "technology", "tech_stack"}
INDUSTRY_COLS = {"industry", "sector", "vertical", "niche", "category", "segment"}
SIZE_COLS = {"company_size", "size", "employees", "headcount", "employees_on_linkedin"}
COUNTRY_COLS = {"country", "country_name"}
CITY_COLS = {"city", "town", "location", "headquarter", "hq", "region"}
STAGE_COLS = {"stage", "status", "pipeline_stage"}
REPLY_COLS = {"reply_kind", "reply", "reply_type"}
REPLY_TEXT_COLS = {"reply_text", "last_reply", "response"}
VERIFY_COLS = {"verify_status", "verified", "email_status"}

_LOCK = threading.RLock()

LIVE_FIELDS = [
    "email", "company", "domain", "person", "title", "industry", "size",
    "country", "city", "website", "technologies", "stage", "reply_kind",
    "reply_text", "reply_ts", "verify_status", "verify_detail", "sent_ts",
    "mailbox_id", "offer", "source_file", "updated_ts",
]

WRITE_FIELDS = ("stage", "reply_kind", "reply_text", "reply_ts", "verify_status",
                "verify_detail", "sent_ts")
ENRICH_FIELDS = ("technologies", "description", "signal", "reason", "score")


def _norm(value):
    return re.sub(r"[^a-z0-9]+", "_", str(value or "").strip().lower()).strip("_")


def _clean_name(value):
    text = str(value or "").replace('"', "").replace("<", "").replace(">", "").strip()
    if len(text) < 2 or len(text) > 80 or "@" in text or "http" in text.lower():
        return ""
    return text if re.search(r"[A-Za-z]", text) else ""


def _clean_title(value):
    text = _clean_name(value)
    return text if text and text.lower() not in ("home", "home page", "homepage") else ""


def _is_email(value):
    text = str(value or "").strip().lower()
    if not EMAIL_RX.fullmatch(text):
        return False
    local, host = text.rsplit("@", 1)
    if local in JUNK_LOCAL or BAD_HOST_RX.search(host):
        return False
    return True


def _domain_of(email):
    return str(email or "").split("@")[-1].strip().lower()


def _host(value):
    text = str(value or "").strip().lower()
    text = re.sub(r"^https?://", "", text)
    text = text.split("/")[0].split("?")[0].strip()
    return text if "." in text and " " not in text and re.search(r"[a-z]", text) else ""


def _company_from(domain):
    label = (domain or "").replace("www.", "").split(".")[0]
    return label[:1].upper() + label[1:] if label else domain


def _item(email, contact="", title="", company="", domain="", source="", **extra):
    email = str(email or "").strip().lower()
    domain = domain or _domain_of(email)
    item = {
        "email": email,
        "contact": _clean_name(contact),
        "title": _clean_title(title),
        "company": _clean_name(company) or _company_from(domain),
        "domain": domain,
        "why": "imported from " + os.path.basename(source or "a file"),
        "source_file": source or "",
    }
    for key, value in extra.items():
        item[key] = str(value or "").strip() if value is not None else ""
    return item


def _email_index(norm):
    for i, name in enumerate(norm):
        if name in EMAIL_COLS:
            return i
    return None


def _col(norm, names):
    for i, name in enumerate(norm):
        if name in names:
            return i
    return None


def _cell(row, idx):
    if idx is None or idx >= len(row):
        return ""
    return str(row[idx] or "").strip()


def _read_csv(path):
    delim = "\t" if path.lower().endswith(".tsv") else ","
    with open(path, "r", encoding="utf-8-sig", errors="ignore", newline="") as fh:
        sample = fh.read(16384)
        fh.seek(0)
        if not path.lower().endswith(".tsv"):
            try:
                delim = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
            except csv.Error:
                delim = ","
        reader = csv.reader(fh, delimiter=delim)
        rows = []
        for i, row in enumerate(reader):
            if i >= MAX_ITEMS_PER_FILE:
                break
            rows.append(row)
    if not rows:
        return []
    norm = [_norm(h) for h in rows[0]]
    email_idx = _email_index(norm)
    start = 1
    if email_idx is None:
        for row in rows[:5]:
            for j, cell in enumerate(row):
                if _is_email(cell):
                    email_idx = j
                    break
            if email_idx is not None:
                break
        if email_idx is not None:
            start = 0
            norm = []

    def idx(names):
        return _col(norm, names)

    i_name, i_first, i_last = idx(NAME_COLS), idx(FIRST_COLS), idx(LAST_COLS)
    i_title, i_company = idx(TITLE_COLS), idx(COMPANY_COLS)
    i_domain, i_tech = idx(DOMAIN_COLS), idx(TECH_COLS)
    i_industry, i_size = idx(INDUSTRY_COLS), idx(SIZE_COLS)
    i_country, i_city = idx(COUNTRY_COLS), idx(CITY_COLS)
    i_stage, i_reply = idx(STAGE_COLS), idx(REPLY_COLS)
    i_reply_text, i_verify = idx(REPLY_TEXT_COLS), idx(VERIFY_COLS)

    if email_idx is None:
        domain_idx = i_domain
        if domain_idx is None:
            for row in rows[:5]:
                for j, cell in enumerate(row):
                    if _host(cell):
                        domain_idx = j
                        break
                if domain_idx is not None:
                    break
            if domain_idx is not None:
                start = 0
        if domain_idx is None:
            return []
        items, seen = [], set()
        for row in rows[start:]:
            domain = _host(_cell(row, domain_idx))
            if not domain or domain in seen:
                continue
            seen.add(domain)
            name = _clean_name(_cell(row, i_name))
            if not name:
                name = " ".join(x for x in (_clean_name(_cell(row, i_first)),
                                            _clean_name(_cell(row, i_last))) if x)
            company = _cell(row, i_company)
            contact = name
            if not company and contact:
                company, contact = contact, ""
            items.append(_item(
                "", contact, _cell(row, i_title), company or _company_from(domain),
                domain, path, industry=_cell(row, i_industry),
                company_size=_cell(row, i_size), country=_cell(row, i_country),
                city=_cell(row, i_city), technologies=_cell(row, i_tech), stage="found"))
        return items

    items, seen = [], set()
    for row in rows[start:]:
        email = _cell(row, email_idx).lower()
        if not _is_email(email) or email in seen:
            continue
        seen.add(email)
        name = _clean_name(_cell(row, i_name))
        if not name:
            name = " ".join(x for x in (_clean_name(_cell(row, i_first)),
                                        _clean_name(_cell(row, i_last))) if x)
        domain = _host(_cell(row, i_domain)) or _domain_of(email)
        items.append(_item(
            email, name, _cell(row, i_title), _cell(row, i_company), domain, path,
            industry=_cell(row, i_industry), company_size=_cell(row, i_size),
            country=_cell(row, i_country), city=_cell(row, i_city),
            technologies=_cell(row, i_tech), stage=_cell(row, i_stage) or "found",
            reply_kind=_cell(row, i_reply), reply_text=_cell(row, i_reply_text),
            verify_status=_cell(row, i_verify)))
    return items


def _read_vcards(text, path):
    items, seen = [], set()
    for card in re.split(r"BEGIN:VCARD", text, flags=re.I)[1:]:
        mails = EMAIL_RX.findall(card)
        if not mails:
            continue
        fn = (re.search(r"^FN[^:]*:(.*)$", card, re.I | re.M) or [None, ""])[1]
        org = (re.search(r"^ORG[^:]*:(.*)$", card, re.I | re.M) or [None, ""])[1]
        title = (re.search(r"^TITLE[^:]*:(.*)$", card, re.I | re.M) or [None, ""])[1]
        for mail in mails:
            email = mail.lower()
            if not _is_email(email) or email in seen:
                continue
            seen.add(email)
            items.append(_item(email, _clean_name(fn) or _clean_name(org),
                               _clean_title(title), _clean_name(org), "", path))
    return items


def _read_json(text, path):
    try:
        data = json.loads(text)
    except ValueError:
        return _read_text(text, path)
    items, seen = [], set()

    def pick(node, names):
        for key, value in node.items():
            if _norm(key) in names and not isinstance(value, (dict, list)):
                return str(value or "").strip()
        return ""

    def walk(node, depth=0):
        if depth > 8 or len(items) >= MAX_ITEMS_PER_FILE:
            return
        if isinstance(node, dict):
            email = ""
            for key, value in node.items():
                if _norm(key) in EMAIL_COLS and _is_email(value):
                    email = str(value).strip().lower()
                    break
            if email and email not in seen:
                seen.add(email)
                name = _clean_name(pick(node, NAME_COLS))
                if not name:
                    name = " ".join(x for x in (_clean_name(pick(node, FIRST_COLS)),
                                                _clean_name(pick(node, LAST_COLS))) if x)
                domain = _host(pick(node, DOMAIN_COLS)) or _domain_of(email)
                items.append(_item(
                    email, name, pick(node, TITLE_COLS), pick(node, COMPANY_COLS), domain, path,
                    industry=pick(node, INDUSTRY_COLS), company_size=pick(node, SIZE_COLS),
                    country=pick(node, COUNTRY_COLS), city=pick(node, CITY_COLS),
                    technologies=pick(node, TECH_COLS), stage=pick(node, STAGE_COLS) or "found",
                    reply_kind=pick(node, REPLY_COLS), reply_text=pick(node, REPLY_TEXT_COLS),
                    verify_status=pick(node, VERIFY_COLS)))
            for value in node.values():
                walk(value, depth + 1)
        elif isinstance(node, list):
            for value in node:
                walk(value, depth + 1)

    walk(data)
    return items or _read_text(text, path)


def _read_text(text, path):
    items, seen = [], set()
    for line in str(text or "").splitlines():
        if re.match(r"^(BEGIN|END):VCARD", line, re.I):
            continue
        mails = EMAIL_RX.findall(line)
        if not mails:
            continue
        name = ""
        for cell in re.split(r"[;,\t|]", line):
            candidate = _clean_name(re.sub(r'^["\']+|["\']+$', "", cell))
            if candidate:
                name = candidate
                break
        if not name:
            name = _clean_name(re.split(r"[<(]", line)[0])
        for mail in mails:
            email = mail.lower()
            if not _is_email(email) or email in seen:
                continue
            seen.add(email)
            items.append(_item(email, name, "", "", "", path))
    return items


def read_contacts(path):
    """Parse one file into contact dicts. Returns (items, error)."""
    path = os.path.abspath(str(path or ""))
    if not os.path.isfile(path):
        return [], "File not found."
    ext = os.path.splitext(path)[1].lower()
    if ext not in CONTACT_EXT:
        return [], "Not a contact file."
    try:
        if ext in (".csv", ".tsv"):
            return _read_csv(path), ""
        if os.path.getsize(path) > MAX_WRITE_BYTES:
            return [], "File is too large to read."
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            text = fh.read()
        if "BEGIN:VCARD" in text.upper():
            return _read_vcards(text, path), ""
        if ext == ".json":
            return _read_json(text, path), ""
        return _read_text(text, path), ""
    except (OSError, csv.Error) as exc:
        return [], str(exc)


def scan_folder(path, depth=2, limit=MAX_SCAN_FILES):
    path = os.path.abspath(str(path or ""))
    if not os.path.isdir(path):
        return []
    base_depth = path.rstrip("\\/").count(os.sep)
    out = []
    for root, dirs, files in os.walk(path):
        if root.count(os.sep) - base_depth > depth:
            dirs[:] = []
            continue
        dirs[:] = [d for d in dirs if not d.startswith(".")
                   and d not in ("node_modules", "__pycache__", ".git", "$RECYCLE.BIN")]
        for name in files:
            if os.path.splitext(name)[1].lower() in CONTACT_EXT:
                out.append(os.path.join(root, name))
                if len(out) >= limit:
                    return out
    return out


def roots():
    out = []
    if os.name == "nt":
        import string
        for letter in string.ascii_uppercase:
            drive = letter + ":\\"
            if os.path.exists(drive):
                out.append({"name": letter + ":", "path": drive})
    else:
        out.append({"name": "/", "path": "/"})
    return out


def listing(path=""):
    """Folders and contact files for the server-side file picker."""
    path = str(path or "").strip()
    if not path:
        home = os.path.expanduser("~")
        desktop = os.path.join(home, "Desktop")
        path = desktop if os.path.isdir(desktop) else home
    path = os.path.abspath(path)
    if not os.path.isdir(path):
        return {"ok": False, "error": "That folder is not there."}
    parent = os.path.dirname(path.rstrip("\\/"))
    if parent == path:
        parent = ""
    folders, files = [], []
    try:
        names = sorted(os.listdir(path), key=lambda n: (
            not os.path.isdir(os.path.join(path, n)), n.lower()))
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
    for name in names[:1500]:
        full = os.path.join(path, name)
        try:
            if os.path.isdir(full):
                if name.startswith(".") or name in ("node_modules", "__pycache__", "$RECYCLE.BIN",
                                                    "System Volume Information"):
                    continue
                folders.append({"name": name, "path": full})
            else:
                ext = os.path.splitext(name)[1].lower()
                if ext in CONTACT_EXT:
                    files.append({"name": name, "path": full, "size": os.path.getsize(full)})
        except OSError:
            continue
    return {"ok": True, "path": path, "parent": parent, "roots": roots(),
            "folders": folders[:400], "files": files[:600]}


def live_path(offer_name):
    slug = re.sub(r"[^a-z0-9]+", "-", str(offer_name or "").lower()).strip("-") or "offer"
    return os.path.join(LIVE_DIR, slug + ".csv")


def ensure_live(offer_name):
    path = live_path(offer_name)
    with _LOCK:
        os.makedirs(LIVE_DIR, exist_ok=True)
        if not os.path.exists(path):
            with open(path, "w", encoding="utf-8", newline="") as fh:
                csv.writer(fh).writerow(LIVE_FIELDS)
    return path


def _live_value(row, field):
    if field == "source_file":
        return row.get("source_path") or row.get("source_file") or ""
    if field == "updated_ts":
        return row.get("updated_ts") or ""
    return row.get(field) or ""


def append_live(offer_name, rows):
    """Append new contacts to the offer's own CSV. Returns how many were new."""
    path = ensure_live(offer_name)
    with _LOCK:
        seen = set()
        try:
            with open(path, "r", encoding="utf-8-sig", newline="") as fh:
                for i, row in enumerate(csv.reader(fh)):
                    if i and row:
                        seen.add(str(row[0]).strip().lower())
        except OSError:
            pass
        added = 0
        with open(path, "a", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh)
            for row in rows or []:
                email = str(row.get("email") or "").strip().lower()
                if not email or email in seen:
                    continue
                seen.add(email)
                writer.writerow([_live_value(row, field) for field in LIVE_FIELDS])
                added += 1
    return added


def _write_delim(path):
    return "\t" if path.lower().endswith(".tsv") else ","


def update_file_many(path, cands, offer_name=""):
    """Write stage, reply and verification fields into one file, by email.

    One read and one rewrite for the whole batch, so importing thousands of
    rows into a source file stays fast.
    """
    path = os.path.abspath(str(path or ""))
    if not os.path.isfile(path):
        return False
    if os.path.getsize(path) > MAX_WRITE_BYTES:
        return False
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as fh:
            sample = fh.read(16384)
            fh.seek(0)
            delim = _write_delim(path)
            if not path.lower().endswith(".tsv"):
                try:
                    delim = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
                except csv.Error:
                    delim = ","
            rows = list(csv.reader(fh, delimiter=delim))
    except (OSError, csv.Error):
        return False
    if not rows:
        return False
    header = list(rows[0])
    norm = [_norm(h) for h in header]
    email_idx = _email_index(norm)
    start = 1
    if email_idx is None:
        for row in rows[:5]:
            for j, cell in enumerate(row):
                if _is_email(cell):
                    email_idx = j
                    break
            if email_idx is not None:
                break
        if email_idx is None:
            return False
        start = 0
        header = ["col_%d" % i for i in range(max(len(r) for r in rows[:5]))]
        norm = [_norm(h) for h in header]
    for name in WRITE_FIELDS + ("offer", "engine_updated"):
        if name not in norm:
            header.append(name)
            norm.append(name)
    idx = {name: norm.index(name) for name in WRITE_FIELDS + ("offer", "engine_updated")}
    wanted = {}
    for cand in cands or []:
        email = str(cand.get("email") or "").strip().lower()
        if not email:
            continue
        values = {name: str(cand.get(name) or "").replace("\r", " ").replace("\n", " ")
                  for name in WRITE_FIELDS}
        values["offer"] = offer_name or ""
        values["engine_updated"] = str(cand.get("updated_ts") or "")
        wanted[email] = values
    if not wanted:
        return False
    changed = False
    out = [header]
    for row in rows[start:]:
        row = list(row)
        while len(row) < len(header):
            row.append("")
        email = str(row[email_idx]).strip().lower() if email_idx < len(row) else ""
        values = wanted.get(email)
        if values:
            for name, at in idx.items():
                row[at] = values[name]
            changed = True
        out.append(row)
    if not changed:
        return False
    had_bom = False
    try:
        with open(path, "rb") as fh:
            had_bom = fh.read(3) == b"\xef\xbb\xbf"
    except OSError:
        pass
    tmp = path + ".engine.tmp"
    try:
        with open(tmp, "w", encoding="utf-8-sig" if had_bom else "utf-8", newline="") as fh:
            csv.writer(fh, delimiter=delim).writerows(out)
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False
    try:
        from . import state
        state.touch_source(path)
    except Exception:  # noqa: BLE001 - the file is written even if the index is busy
        pass
    return True


def update_file(path, cand, offer_name=""):
    """Write one candidate's state into one file, by email."""
    return update_file_many(path, [cand], offer_name)


def write_back_many(cands, offer_name=""):
    """Persist many candidates into their source files and the live CSV at once."""
    groups = {}
    live = live_path(offer_name) if offer_name else ""
    for cand in cands or []:
        source = str(cand.get("source_path") or "").strip()
        if source and os.path.isfile(source):
            groups.setdefault(source, []).append(cand)
        if live and os.path.isfile(live) and live != source:
            groups.setdefault(live, []).append(cand)
    for path, group in groups.items():
        try:
            update_file_many(path, group, offer_name)
        except OSError:
            continue


def _cell_domain(value):
    text = str(value or "").strip().lower()
    text = re.sub(r"^https?://", "", text)
    text = text.split("/")[0].split("?")[0].strip().strip(".")
    return text[4:] if text.startswith("www.") else text


def _update_enrichment_file(path, cands, with_email=False):
    """Write technologies, description, signal, reason and score into one file.

    Rows are matched by email first, then by domain, so a company without a
    contact still gets its enrichment. With ``with_email`` a blank email cell
    is filled from the candidate (or the one it had before the run).
    """
    if not os.path.isfile(path) or os.path.getsize(path) > MAX_WRITE_BYTES:
        return False
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as fh:
            sample = fh.read(16384)
            fh.seek(0)
            delim = _write_delim(path)
            if not path.lower().endswith(".tsv"):
                try:
                    delim = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
                except csv.Error:
                    delim = ","
            rows = list(csv.reader(fh, delimiter=delim))
    except (OSError, csv.Error):
        return False
    if not rows:
        return False
    header = list(rows[0])
    norm = [_norm(h) for h in header]
    email_idx = next((i for i, h in enumerate(norm) if h in EMAIL_COLS), None)
    domain_idx = next((i for i, h in enumerate(norm) if h in DOMAIN_COLS), None)
    if email_idx is None and domain_idx is None:
        return False
    write_fields = ENRICH_FIELDS + ("engine_updated",)
    if with_email and email_idx is not None:
        write_fields += ("email",)
    for name in write_fields:
        if name not in norm:
            header.append(name)
            norm.append(name)
    idx = {name: norm.index(name) for name in write_fields}
    by_email, by_domain = {}, {}
    for cand in cands or []:
        values = {name: str(cand.get(name) or "").replace("\r", " ").replace("\n", " ")
                  for name in ENRICH_FIELDS}
        values["engine_updated"] = str(cand.get("updated_ts") or "")
        values["old_email"] = str(cand.get("old_email") or "").strip().lower()
        values["email"] = str(cand.get("email") or "").strip()
        email = str(cand.get("email") or "").strip().lower()
        domain = _cell_domain(cand.get("domain"))
        if email:
            by_email[email] = values
        if domain:
            by_domain[domain] = values
    if not by_email and not by_domain:
        return False
    out = [header]
    changed = False
    for row in rows[1:]:
        row = list(row)
        while len(row) < len(header):
            row.append("")
        email = str(row[email_idx]).strip().lower() if email_idx is not None else ""
        domain = _cell_domain(row[domain_idx]) if domain_idx is not None else ""
        values = by_email.get(email) or by_domain.get(domain)
        if values:
            for name, at in idx.items():
                if name == "email":
                    if email and email != values.get("old_email"):
                        continue
                    if values.get("email"):
                        row[at] = values["email"]
                    continue
                row[at] = values[name]
            changed = True
        out.append(row)
    if not changed:
        return False
    had_bom = False
    try:
        with open(path, "rb") as fh:
            had_bom = fh.read(3) == b"\xef\xbb\xbf"
    except OSError:
        pass
    tmp = path + ".engine.tmp"
    try:
        with open(tmp, "w", encoding="utf-8-sig" if had_bom else "utf-8", newline="") as fh:
            csv.writer(fh, delimiter=delim).writerows(out)
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False
    try:
        from . import state
        state.touch_source(path)
    except Exception:  # noqa: BLE001
        pass
    return True


def write_enrichment_many(cands, offer_name="", with_email=False):
    """Persist enrichment into every source file and the offer's live CSV."""
    groups = {}
    live = live_path(offer_name) if offer_name else ""
    for cand in cands or []:
        source = str(cand.get("source_path") or "").strip()
        if source and os.path.isfile(source):
            groups.setdefault(source, []).append(cand)
        if live and os.path.isfile(live) and live != source:
            groups.setdefault(live, []).append(cand)
    written = 0
    for path, group in groups.items():
        try:
            if _update_enrichment_file(path, group, with_email=with_email):
                written += 1
        except OSError:
            continue
    return written


def write_back(cand, offer_name=""):
    """Persist one candidate's state into its source file and the live CSV."""
    if not cand:
        return
    targets = []
    source = str(cand.get("source_path") or "").strip()
    if source:
        targets.append(source)
    if offer_name:
        live = live_path(offer_name)
        if os.path.isfile(live) and live not in targets:
            targets.append(live)
    for path in targets:
        try:
            update_file(path, cand, offer_name)
        except OSError:
            continue


def export_offer(offer_name, offer_id):
    """Make the offer's CSV hold every contact the index knows for it."""
    from . import state
    rows = state.conn().execute(
        "SELECT * FROM candidates WHERE offer_id=?", (int(offer_id or 0),)).fetchall()
    if not rows:
        return 0
    data = [dict(r) for r in rows]
    added = append_live(offer_name, data)
    register_source(ensure_live(offer_name), offer_id)
    return added


def ensure_offer_files():
    """Create a CSV for every offer that has contacts but no file yet."""
    from . import source
    made = 0
    for off in source.offers():
        path = live_path(off["name"])
        if os.path.isfile(path):
            continue
        if export_offer(off["name"], off["id"]):
            made += 1
    return made


def _count_rows(path):
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as fh:
            return max(0, sum(1 for _ in fh) - 1)
    except OSError:
        return 0


def register_source(path, offer_id, rows=None):
    from . import state
    path = os.path.abspath(str(path or ""))
    if not path:
        return
    if rows is None:
        rows = _count_rows(path)
    try:
        mtime = float(os.path.getmtime(path))
    except OSError:
        mtime = 0.0
    conn = state.conn()
    conn.execute(
        "INSERT INTO sources(path,offer_id,rows,mtime,imported_ts) VALUES(?,?,?,?,?) "
        "ON CONFLICT(path) DO UPDATE SET offer_id=excluded.offer_id, "
        "rows=excluded.rows, mtime=excluded.mtime, imported_ts=excluded.imported_ts",
        (path, int(offer_id or 0), int(rows or 0), mtime, state.now()))
    conn.commit()


def sources():
    from . import state
    rows = state.conn().execute("SELECT * FROM sources ORDER BY id DESC").fetchall()
    return [dict(r) for r in rows]


def sync_sources(only_changed=False):
    """Read registered files again, so the files stay the source of truth.

    only_changed skips a file whose timestamp the engine already recorded,
    which makes a refresh cheap. New rows are added, and rows a file already
    has are updated with its stage, replies and verification.
    """
    from . import state
    added = updated = files = skipped = 0
    errors = []
    for src in sources():
        path = src.get("path") or ""
        offer_id = int(src.get("offer_id") or 0)
        if not offer_id:
            continue
        if not os.path.isfile(path):
            errors.append("%s: file is not there" % os.path.basename(path))
            continue
        try:
            if os.path.getsize(path) > MAX_WRITE_BYTES:
                skipped += 1
                continue
            mtime = float(os.path.getmtime(path))
        except OSError as exc:
            errors.append("%s: %s" % (os.path.basename(path), exc))
            continue
        if only_changed and abs(float(src.get("mtime") or 0) - mtime) < 0.5:
            skipped += 1
            continue
        items, err = read_contacts(path)
        if err:
            errors.append("%s: %s" % (os.path.basename(path), err))
            continue
        rows = []
        for item in items:
            if not item.get("email"):
                continue
            rows.append({
                "offer_id": offer_id,
                "source": "file",
                "source_id": item.get("domain") or "",
                "source_path": path,
                "company": item.get("company") or "",
                "domain": item.get("domain") or "",
                "email": item.get("email") or "",
                "person": item.get("contact") or "",
                "title": item.get("title") or "",
                "industry": item.get("industry") or "",
                "size": item.get("company_size") or "",
                "country": item.get("country") or "",
                "city": item.get("city") or "",
                "technologies": item.get("technologies") or "",
                "description": "",
                "stage": item.get("stage") or "found",
                "reply_kind": item.get("reply_kind") or "",
                "reply_text": item.get("reply_text") or "",
                "verify_status": item.get("verify_status") or "",
            })
        new_rows, changed_rows = state.upsert_candidates(rows)
        added += new_rows
        updated += changed_rows
        register_source(path, offer_id, len(items))
        files += 1
    return {"ok": True, "added": added, "updated": updated, "files": files,
            "skipped": skipped, "errors": errors[:10]}


def sync_changed():
    """The cheap refresh: only files whose timestamp changed since last read."""
    return sync_sources(only_changed=True)
