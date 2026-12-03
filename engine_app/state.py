"""The engine's own pipeline state. Never writes to Lead Studio's databases."""
import json
import os
import sqlite3
import threading
import time

from . import paths

_local = threading.local()


def now():
    return int(time.time())


def conn():
    c = getattr(_local, "c", None)
    if c is None:
        paths.ensure_dirs()
        c = sqlite3.connect(paths.STATE_DB, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
        _local.c = c
    return c


SCHEMA = """
CREATE TABLE IF NOT EXISTS candidates (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  offer_id INTEGER NOT NULL,
  source TEXT NOT NULL DEFAULT '',
  source_id TEXT DEFAULT '',
  company TEXT DEFAULT '',
  domain TEXT DEFAULT '',
  email TEXT NOT NULL,
  person TEXT DEFAULT '',
  title TEXT DEFAULT '',
  industry TEXT DEFAULT '',
  size TEXT DEFAULT '',
  technologies TEXT DEFAULT '',
  country TEXT DEFAULT '',
  city TEXT DEFAULT '',
  source_path TEXT DEFAULT '',
  signal TEXT DEFAULT '',
  reason TEXT DEFAULT '',
  description TEXT DEFAULT '',
  fit REAL DEFAULT 0,
  pain REAL DEFAULT 0,
  timing REAL DEFAULT 0,
  pay REAL DEFAULT 0,
  score INTEGER DEFAULT 0,
  tier TEXT DEFAULT '',
  score_reasons TEXT DEFAULT '',
  blockers TEXT DEFAULT '',
  verify_status TEXT DEFAULT '',
  verify_detail TEXT DEFAULT '',
  reply_kind TEXT DEFAULT '',
  reply_text TEXT DEFAULT '',
  reply_ts INTEGER DEFAULT 0,
  stage TEXT NOT NULL DEFAULT 'found',
  email_subject TEXT DEFAULT '',
  email_body TEXT DEFAULT '',
  mailbox_id INTEGER DEFAULT 0,
  sent_ts INTEGER DEFAULT 0,
  created_ts INTEGER NOT NULL,
  updated_ts INTEGER NOT NULL,
  UNIQUE(offer_id, email)
);
CREATE INDEX IF NOT EXISTS idx_cand_stage ON candidates(stage);
CREATE INDEX IF NOT EXISTS idx_cand_offer ON candidates(offer_id);
CREATE INDEX IF NOT EXISTS idx_cand_score ON candidates(score DESC);

CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  candidate_id INTEGER,
  ts INTEGER NOT NULL,
  kind TEXT NOT NULL,
  detail TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_events_cand ON events(candidate_id);

CREATE TABLE IF NOT EXISTS handovers (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  offer_id INTEGER NOT NULL,
  created_ts INTEGER NOT NULL,
  path TEXT DEFAULT '',
  count INTEGER DEFAULT 0,
  status TEXT DEFAULT 'ready',
  note TEXT DEFAULT '',
  ids TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS suppressions (
  email TEXT PRIMARY KEY,
  reason TEXT DEFAULT '',
  ts INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS sources (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  path TEXT NOT NULL UNIQUE,
  offer_id INTEGER DEFAULT 0,
  rows INTEGER DEFAULT 0,
  mtime REAL DEFAULT 0,
  imported_ts INTEGER DEFAULT 0
);
"""


def init():
    c = conn()
    c.executescript(SCHEMA)
    have = {row[1] for row in c.execute("PRAGMA table_info(candidates)").fetchall()}
    for name in ("verify_status", "verify_detail", "reply_kind", "reply_text", "reply_ts",
                 "technologies", "source_path"):
        if name not in have:
            c.execute("ALTER TABLE candidates ADD COLUMN %s TEXT DEFAULT ''" % name)
    src_have = {row[1] for row in c.execute("PRAGMA table_info(sources)").fetchall()}
    if "mtime" not in src_have:
        c.execute("ALTER TABLE sources ADD COLUMN mtime REAL DEFAULT 0")
    c.commit()


CANDIDATE_FIELDS = [
    "offer_id", "source", "source_id", "company", "domain", "email", "person",
    "title", "industry", "size", "technologies", "country", "city", "source_path",
    "signal", "reason",
    "description", "fit", "pain", "timing", "pay", "score", "tier",
    "score_reasons", "blockers", "stage", "email_subject", "email_body",
    "verify_status", "verify_detail", "mailbox_id", "sent_ts", "updated_ts",
    "reply_kind", "reply_text", "reply_ts",
]


def _row(r):
    d = dict(r)
    for key in ("score_reasons", "blockers"):
        value = d.get(key)
        if isinstance(value, list):
            d[key] = value
        elif value:
            try:
                parsed = json.loads(value)
                d[key] = parsed if isinstance(parsed, list) else [str(parsed)]
            except (ValueError, TypeError):
                d[key] = [str(value)]
        else:
            d[key] = []
    return d


def insert_candidates(rows):
    """Insert new candidates, skipping (offer_id, email) already present."""
    c = conn()
    inserted = 0
    ts = now()
    for r in rows:
        r = dict(r)
        r.setdefault("created_ts", ts)
        r.setdefault("updated_ts", ts)
        cols = [k for k in r if k in CANDIDATE_FIELDS or k == "created_ts"]
        sql = "INSERT INTO candidates (%s) VALUES (%s) ON CONFLICT(offer_id,email) DO NOTHING" % (
            ",".join(cols), ",".join("?" for _ in cols))
        cur = c.execute(sql, [r[k] for k in cols])
        inserted += cur.rowcount
    c.commit()
    return inserted


def upsert_candidates(rows):
    """Add new rows from a file, and let a file update the rows it already has.

    A file never resets progress: a stage only moves forward from found, and
    replies, verification and empty profile fields are filled in. Returns
    (added, updated).
    """
    c = conn()
    added = updated = 0
    ts = now()
    for raw in rows or []:
        r = dict(raw)
        email = str(r.get("email") or "").strip()
        if not email or not r.get("offer_id"):
            continue
        r["email"] = email
        r.setdefault("created_ts", ts)
        r.setdefault("updated_ts", ts)
        hit = c.execute(
            "SELECT * FROM candidates WHERE offer_id=? AND lower(email)=lower(?) "
            "ORDER BY id LIMIT 1", (int(r["offer_id"]), email)).fetchone()
        if not hit:
            cols = [k for k in r if k in CANDIDATE_FIELDS or k == "created_ts"]
            c.execute("INSERT INTO candidates (%s) VALUES (%s)" % (
                ",".join(cols), ",".join("?" for _ in cols)),
                [r[k] for k in cols])
            added += 1
            continue
        cur = dict(hit)
        upd = {}
        for key in ("company", "domain", "person", "title", "industry", "size",
                    "technologies", "country", "city", "source_path", "source_id"):
            if not str(cur.get(key) or "").strip() and str(r.get(key) or "").strip():
                upd[key] = str(r.get(key)).strip()
        stage = str(r.get("stage") or "").strip()
        current = str(cur.get("stage") or "found").strip()
        reply_stages = ("replied", "positive", "negative", "unsubscribe", "unsubscribed",
                        "not_interested", "referred", "bounce")
        if stage and stage != current:
            if stage in reply_stages or (current in ("", "found") and stage in
                                         ("qualified", "approved", "engaged")):
                upd["stage"] = stage
        for key in ("reply_kind", "reply_text", "verify_status", "verify_detail"):
            if str(r.get(key) or "").strip():
                upd[key] = str(r.get(key)).strip()
        for key in ("reply_ts", "sent_ts"):
            try:
                value = int(r.get(key) or 0)
            except (TypeError, ValueError):
                value = 0
            if value > int(cur.get(key) or 0):
                upd[key] = value
        if upd:
            upd["updated_ts"] = ts
            c.execute("UPDATE candidates SET %s WHERE id=?" % ",".join(
                "%s=?" % key for key in upd), list(upd.values()) + [cur["id"]])
            updated += 1
    c.commit()
    return added, updated


def touch_source(path, rows=None):
    """Record a file's current timestamp after the engine itself rewrote it."""
    path = os.path.abspath(str(path or ""))
    if not path:
        return
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = 0
    c = conn()
    c.execute("UPDATE sources SET mtime=?, imported_ts=? WHERE path=?",
              (float(mtime), now(), path))
    if rows is not None:
        c.execute("UPDATE sources SET rows=? WHERE path=?", (int(rows), path))
    c.commit()


def update_candidate(cid, **fields):
    fields = {k: v for k, v in fields.items() if k in CANDIDATE_FIELDS}
    if not fields:
        return
    fields["updated_ts"] = now()
    cols = ",".join("%s=?" % k for k in fields)
    conn().execute("UPDATE candidates SET %s WHERE id=?" % cols,
                   list(fields.values()) + [cid])
    conn().commit()
    try:
        from . import files_store, source
        row = get_candidate(cid)
        offer = source.offer(row.get("offer_id")) if row else None
        files_store.write_back(row, (offer or {}).get("name") or "")
    except Exception:  # noqa: BLE001 - a locked source file must not stop a send
        pass


def apply_verification(results, offer_id=None):
    """Write verification results onto every matching lead. Returns their ids."""
    c = conn()
    ts = now()
    changed = []
    for result in results or []:
        email = str(result.get("email") or "").strip().lower()
        status = str(result.get("status") or "").strip()
        if not email or not status:
            continue
        detail = str(result.get("detail") or "").strip()
        sql = "SELECT id FROM candidates WHERE lower(email)=?"
        args = [email]
        if offer_id:
            sql += " AND offer_id=?"
            args.append(int(offer_id))
        for row in c.execute(sql, args).fetchall():
            c.execute("UPDATE candidates SET verify_status=?, verify_detail=?, "
                      "updated_ts=? WHERE id=?", (status, detail, ts, row["id"]))
            changed.append(int(row["id"]))
    c.commit()
    return changed


def get_candidate(cid):
    r = conn().execute("SELECT * FROM candidates WHERE id=?", (cid,)).fetchone()
    return _row(r) if r else None


def find_candidate(offer_id, email):
    """The candidate row for one address inside an offer, if it was added."""
    r = conn().execute(
        "SELECT * FROM candidates WHERE offer_id=? AND lower(email)=lower(?) "
        "ORDER BY id DESC LIMIT 1", (int(offer_id or 0), str(email or "").strip())).fetchone()
    return _row(r) if r else None


def _size_clause(band):
    band = str(band or "").lower()
    numeric = "CAST(size AS INTEGER)"
    if band == "small":
        return ("(size LIKE '%1-10%' OR size LIKE '%1-50%' OR size LIKE '%11-50%' "
                "OR size LIKE '%1 to%' OR size LIKE '%5 to%' OR size LIKE '%10 to%' "
                "OR size LIKE '%20 to%' OR lower(size) LIKE '%small%' "
                "OR lower(size) LIKE '%startup%' OR (" + numeric + " BETWEEN 1 AND 49))")
    if band == "mid":
        return ("(size LIKE '%51-200%' OR size LIKE '%201-500%' OR size LIKE '%50 to%' "
                "OR size LIKE '%100 to%' OR size LIKE '%250 to%' OR lower(size) LIKE '%medium%' "
                "OR (" + numeric + " BETWEEN 50 AND 499))")
    if band == "large":
        return ("(size LIKE '%501-1000%' OR size LIKE '%1001-5000%' OR size LIKE '%500 to%' "
                "OR size LIKE '%1,000%' OR size LIKE '%5,000%' OR size LIKE '%10000%' "
                "OR lower(size) LIKE '%large%' OR lower(size) LIKE '%enterprise%' "
                "OR " + numeric + " >= 500)")
    return ""


def _filters(offer_id=None, industry=None, title=None, tech=None, size=None, country=None):
    """The same field filters for the list and for its sequencer counts."""
    where, args = [], []
    if offer_id:
        where.append("offer_id=?")
        args.append(int(offer_id))
    if industry:
        where.append("lower(industry)=lower(?)")
        args.append(str(industry))
    if title:
        where.append("lower(trim(title))=lower(trim(?))")
        args.append(str(title))
    if tech:
        where.append("lower(coalesce(technologies,'')) LIKE ?")
        args.append("%" + str(tech).lower() + "%")
    size_sql = _size_clause(size)
    if size_sql:
        where.append(size_sql)
    if country:
        where.append("lower(coalesce(country,'')) LIKE ?")
        args.append("%" + str(country).lower() + "%")
    return where, args


def list_candidates(stage=None, offer_id=None, q=None, limit=200, min_score=None,
                    industry=None, title=None, tech=None, size=None, country=None):
    where, args = [], []
    if stage and stage != "all":
        if stage == "open":
            where.append("stage IN ('found','qualified','approved')")
        elif stage == "engage":
            where.append("stage IN ('approved','engaged')")
        elif stage == "active":
            where.append("stage IN ('found','qualified','approved','engaged')")
        elif stage == "contacted":
            where.append("(coalesce(reply_kind,'')='' AND (sent_ts>0 OR stage IN "
                         "('engaged','replied')))")
        elif stage == "negative":
            where.append("reply_kind IN ('negative','bounce')")
        elif stage in ("unsubscribe", "not_interested", "positive"):
            where.append("reply_kind=?")
            args.append(stage)
        elif stage == "referred":
            where.append("(reply_kind='referral' OR stage='referred')")
        else:
            where.append("stage=?")
            args.append(stage)
    if q:
        where.append("(company LIKE ? OR email LIKE ? OR person LIKE ? OR domain LIKE ?)")
        like = "%" + q + "%"
        args += [like, like, like, like]
    if min_score is not None:
        where.append("score>=?")
        args.append(int(min_score))
    extra, extra_args = _filters(offer_id, industry, title, tech, size, country)
    where += extra
    args += extra_args
    sql = "SELECT * FROM candidates"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY CASE stage WHEN 'approved' THEN 0 WHEN 'qualified' THEN 1 WHEN 'engaged' THEN 2 ELSE 3 END, score DESC, id DESC LIMIT ?"
    args.append(max(1, min(int(limit or 200), 5000)))
    return [_row(r) for r in conn().execute(sql, args).fetchall()]


def company_counts(offer_id=None, industry=None, title=None, tech=None, size=None,
                   country=None):
    """How many leads sit in each reply stage, for the company list sequencer."""
    sql = ("SELECT COUNT(*) AS all_rows, "
           "SUM(CASE WHEN coalesce(reply_kind,'')='' AND (sent_ts>0 OR stage IN "
           "('engaged','replied')) THEN 1 ELSE 0 END) AS contacted, "
           "SUM(CASE WHEN reply_kind='unsubscribe' THEN 1 ELSE 0 END) AS unsubscribe, "
           "SUM(CASE WHEN reply_kind='not_interested' THEN 1 ELSE 0 END) AS not_interested, "
           "SUM(CASE WHEN reply_kind='positive' THEN 1 ELSE 0 END) AS positive, "
           "SUM(CASE WHEN reply_kind IN ('negative','bounce') THEN 1 ELSE 0 END) AS negative, "
           "SUM(CASE WHEN reply_kind='referral' OR stage='referred' THEN 1 ELSE 0 END) AS referred "
           "FROM candidates")
    where, args = _filters(offer_id, industry, title, tech, size, country)
    if where:
        sql += " WHERE " + " AND ".join(where)
    row = conn().execute(sql, args).fetchone()
    return {k: int(row[k] or 0) for k in
            ("all_rows", "contacted", "unsubscribe", "not_interested",
             "positive", "negative", "referred")}


def stats():
    c = conn()
    out = {}
    for stage, n in c.execute("SELECT stage, COUNT(*) FROM candidates GROUP BY stage"):
        out[stage] = n
    out["total"] = c.execute("SELECT COUNT(*) FROM candidates").fetchone()[0]
    out["engaged_today"] = c.execute(
        "SELECT COUNT(*) FROM candidates WHERE sent_ts>=?", (now() - 86400,)).fetchone()[0]
    out["handovers"] = c.execute("SELECT COUNT(*) FROM handovers").fetchone()[0]
    out["referred"] = out.get("referred", 0)
    out["by_offer"] = {}
    for offer_id, stage, n in c.execute(
            "SELECT offer_id, stage, COUNT(*) FROM candidates GROUP BY offer_id, stage"):
        entry = out["by_offer"].setdefault(str(offer_id), {})
        entry[stage] = n
    return out


def recent_events(limit=40):
    rows = conn().execute(
        "SELECT e.*, c.company, c.email, c.offer_id FROM events e "
        "LEFT JOIN candidates c ON c.id=e.candidate_id ORDER BY e.id DESC LIMIT ?",
        (max(1, min(int(limit or 40), 200)),)).fetchall()
    return [dict(r) for r in rows]


def add_event(candidate_id, kind, detail=""):
    conn().execute("INSERT INTO events (candidate_id,ts,kind,detail) VALUES (?,?,?,?)",
                   (candidate_id, now(), kind, detail))
    conn().commit()


def events_for(candidate_id, limit=30):
    rows = conn().execute(
        "SELECT * FROM events WHERE candidate_id=? ORDER BY id DESC LIMIT ?",
        (candidate_id, limit)).fetchall()
    return [dict(r) for r in rows]


def reply_map(offer_id, emails):
    """Stage and last reply for each email, so the company list can show it."""
    wanted = []
    seen = set()
    for raw in emails or []:
        addr = str(raw or "").strip().lower()
        if addr and addr not in seen:
            seen.add(addr)
            wanted.append(addr)
    out = {}
    for start in range(0, len(wanted), 400):
        part = wanted[start:start + 400]
        sql = ("SELECT email, id, stage, reply_kind, reply_text, reply_ts, sent_ts "
               "FROM candidates WHERE offer_id=? AND lower(email) IN (%s)" %
               ",".join("?" for _ in part))
        for row in conn().execute(sql, [int(offer_id or 0)] + part):
            out[(row["email"] or "").lower()] = {
                "candidate_id": row["id"],
                "stage": row["stage"] or "",
                "reply_kind": row["reply_kind"] or "",
                "reply_text": row["reply_text"] or "",
                "reply_ts": int(row["reply_ts"] or 0),
                "sent_ts": int(row["sent_ts"] or 0),
            }
    return out


def add_handover(offer_id, path, count, ids, note=""):
    c = conn()
    cur = c.execute(
        "INSERT INTO handovers (offer_id,created_ts,path,count,status,note,ids) VALUES (?,?,?,?,?,?,?)",
        (offer_id, now(), path, count, "ready", note, json.dumps(ids)))
    c.commit()
    return cur.lastrowid


def list_handovers(limit=50):
    rows = conn().execute("SELECT * FROM handovers ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["ids"] = json.loads(d.get("ids") or "[]")
        except ValueError:
            d["ids"] = []
        out.append(d)
    return out


def suppress(email, reason=""):
    c = conn()
    c.execute("INSERT OR REPLACE INTO suppressions (email,reason,ts) VALUES (?,?,?)",
              (email.lower(), reason, now()))
    c.commit()


def suppressed():
    return {r[0] for r in conn().execute("SELECT email FROM suppressions")}


def close():
    """Checkpoint the WAL and close this thread's connection."""
    c = getattr(_local, "c", None)
    if c is None:
        return
    try:
        c.commit()
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except sqlite3.Error:
        pass
    finally:
        c.close()
        _local.c = None

