"""Send approved emails through Lead Studio's own mailboxes.

Nothing is sent unless the caller passes confirm=True. Sending respects the
sending window and each mailbox's daily limit, and every attempt is logged in
the engine's own database. Lead Studio's database is never written to.
"""
import datetime as dt
import re
import time

from . import paths, settings_store, source, state


UNSUB_RX = re.compile(r"\b(unsubscribe|remove me|opt[\s-]?out|stop emailing|take me off)\b", re.I)
REFER_RX = re.compile(r"\b(refer|introduce you|talk to|reach out to|contact my|passed (it|this) to)\b", re.I)
POSITIVE_RX = re.compile(r"\b(interested|sounds good|sounds great|tell me more|send (me )?more|let'?s talk|let us talk|schedule|call me|happy to|open to|yes,? please)\b", re.I)
NOT_INT_RX = re.compile(r"\b(not interested|no thanks|no thank you|not a fit|don'?t need|do not need)\b", re.I)
NEGATIVE_RX = re.compile(r"\b(not interested|no thanks|stop|don'?t contact|do not contact|unsubscribe)\b", re.I)


def _reply_kind(text, subject=""):
    body = ("%s %s" % (subject or "", text or "")).strip()
    if not body:
        return ""
    if UNSUB_RX.search(body):
        return "unsubscribe"
    if REFER_RX.search(body):
        return "referral"
    if NOT_INT_RX.search(body):
        return "not_interested"
    if NEGATIVE_RX.search(body):
        return "negative"
    if POSITIVE_RX.search(body):
        return "positive"
    return ""


def _sending_settings():
    return settings_store.sending_settings()


def window_status(now=None):
    """Is sending allowed right now, and if not, why."""
    now = now or dt.datetime.now()
    cfg = _sending_settings()
    start = int(cfg.get("window_start", 8))
    end = int(cfg.get("window_end", 18))
    if cfg.get("weekdays_only", True) and now.weekday() >= 5:
        return False, "Weekend: sending is limited to weekdays."
    if not (start <= now.hour < end):
        return False, "Outside the sending window (%02d:00-%02d:00)." % (start, end)
    return True, ""


def _midnight():
    today = dt.date.today()
    return int(dt.datetime(today.year, today.month, today.day).timestamp())


def sent_today(mailbox_id):
    row = state.conn().execute(
        "SELECT COUNT(*) FROM candidates WHERE mailbox_id=? AND sent_ts>=?",
        (int(mailbox_id), _midnight())).fetchone()
    return int(row[0] if row else 0)


def mailbox_ready(box):
    if not (box.get("smtp_host") or "").strip():
        return False
    if (box.get("auth_type") or "") == "oauth":
        return bool(box.get("oauth_refresh"))
    return bool(box.get("smtp_pass"))


def pick_mailbox(mailbox_id=None, offer_id=None):
    """Choose an active mailbox under its daily limit, least recently used first."""
    boxes = [b for b in source.mailbox_rows() if mailbox_ready(b)]
    if mailbox_id:
        boxes = [b for b in boxes if int(b["id"]) == int(mailbox_id)]
    elif offer_id:
        assigned = set(settings_store.mailboxes_for_offer(offer_id, boxes))
        if assigned:
            boxes = [b for b in boxes if int(b["id"]) in assigned]
            if not boxes:
                return None, "No active mailbox attached to this offer has a password and room left today."
    best = None
    for box in boxes:
        limit = int(box.get("daily_limit") or 0) or 50
        used = sent_today(box["id"])
        if used >= limit:
            continue
        key = (int(box.get("last_send_ts") or 0), used)
        if best is None or key < best[0]:
            best = (key, box, used, limit)
    if not best:
        return None, "No mailbox has room left today, or none has a password saved."
    _, box, used, limit = best
    return box, "%d/%d sent today" % (used, limit)


def preview(candidate_id, mailbox_id=None):
    """What a send would do, without doing it."""
    cand = state.get_candidate(candidate_id)
    if not cand:
        return {"ok": False, "error": "That candidate no longer exists."}
    if cand["stage"] == "replied":
        return {"ok": False, "error": "They already replied; do not pitch again."}
    if cand["stage"] == "engaged":
        return {"ok": False, "error": "Already emailed on %s." % dt.datetime.fromtimestamp(cand["sent_ts"]).strftime("%Y-%m-%d")}
    if cand["email"].lower() in state.suppressed():
        return {"ok": False, "error": "This address is suppressed."}
    box, note = pick_mailbox(mailbox_id, cand.get("offer_id"))
    open_now, why = window_status()
    return {
        "ok": True, "candidate": cand, "mailbox": _public(box),
        "mailbox_note": note, "window_open": open_now, "window_note": why,
    }


def _public(box):
    if not box:
        return None
    return {"id": box["id"], "name": box.get("name") or "",
            "from_name": box.get("from_name") or "",
            "from_email": box.get("from_email") or "",
            "daily_limit": box.get("daily_limit") or 0}


def send(candidate_id, mailbox_id=None, confirm=False, force=False):
    """Send one approved email. confirm=False only returns what would happen."""
    cand = state.get_candidate(candidate_id)
    if not cand:
        return {"ok": False, "error": "That candidate no longer exists."}
    if cand["stage"] in ("engaged", "replied", "referred"):
        return {"ok": False, "error": "This lead is already %s." % cand["stage"]}
    if not (cand.get("email_subject") or "").strip() or not (cand.get("email_body") or "").strip():
        return {"ok": False, "error": "Compose the email first."}
    if cand["email"].lower() in state.suppressed():
        return {"ok": False, "error": "This address is suppressed."}

    box, note = pick_mailbox(mailbox_id, cand.get("offer_id"))
    if not box:
        return {"ok": False, "error": note}
    open_now, why = window_status()
    if not open_now and not force:
        return {"ok": False, "error": why + " Send anyway with force if you mean it."}

    if not confirm:
        return {"ok": True, "dry_run": True, "mailbox": _public(box),
                "mailbox_note": note, "to": cand["email"], "subject": cand["email_subject"]}

    paths.add_leadstudio_path()
    try:
        from engine import mail  # noqa: E402
    except Exception as exc:
        return {"ok": False, "error": "Lead Studio's mail module could not load: %s" % exc}

    ok, info = mail.smtp_send(
        box, cand["email"], cand["email_subject"], cand["email_body"],
        unsub_mailto=(box.get("from_email") or ""))
    if not ok:
        state.add_event(candidate_id, "send_failed", "%s | %s" % (box.get("from_email") or "", info))
        return {"ok": False, "error": info}

    ts = state.now()
    state.update_candidate(candidate_id, stage="engaged", sent_ts=ts, mailbox_id=box["id"])
    state.add_event(candidate_id, "sent", "%s via %s (%s)" % (
        cand["email"], box.get("from_email") or "", info))
    return {"ok": True, "sent": True, "message_id": info, "mailbox": _public(box),
            "sent_ts": ts}


def gap_seconds():
    try:
        return max(0, int(_sending_settings().get("gap_seconds", 20)))
    except (TypeError, ValueError):
        return 20


def check_replies(days=14, limit=150):
    """Read the inboxes that sent mail and mark replies and bounces."""
    paths.add_leadstudio_path()
    try:
        from engine import mail  # noqa: E402
    except Exception as exc:
        return {"ok": False, "error": "Lead Studio's mail module could not load: %s" % exc}

    rows = state.conn().execute(
        "SELECT DISTINCT mailbox_id FROM candidates WHERE stage='engaged' AND mailbox_id>0").fetchall()
    if not rows:
        return {"ok": True, "mailboxes": 0, "replied": 0, "bounced": 0, "errors": []}

    checked = replied = bounced = 0
    errors = []
    for (box_id,) in rows:
        box = source.mailbox(box_id)
        if not box:
            continue
        items, err = mail.fetch_recent(box, days=days, limit=limit)
        checked += 1
        if err:
            errors.append("%s: %s" % (box.get("from_email") or box_id, err))
            continue
        for item in items:
            addr = (item.get("address") or "").lower()
            if not addr:
                continue
            hit = state.conn().execute(
                "SELECT id FROM candidates WHERE email=? AND stage='engaged'", (addr,)).fetchone()
            if not hit:
                continue
            subject = item.get("subject") or ""
            if mail.AUTOREPLY_RX.search(subject):
                state.update_candidate(hit[0], stage="negative", reply_kind="bounce",
                                       reply_text=subject[:400], reply_ts=state.now())
                state.add_event(hit[0], "bounce", subject[:160])
                bounced += 1
            else:
                text = ""
                message_id = item.get("message_id") or ""
                if message_id:
                    try:
                        text = mail.fetch_snippet(box, message_id, 500) or ""
                    except Exception:  # noqa: BLE001 - one unreadable body must not stop the run
                        text = ""
                kind = _reply_kind(text, subject)
                stage = {"unsubscribe": "unsubscribed", "not_interested": "not_interested",
                         "positive": "positive", "negative": "negative",
                         "referral": "referred"}.get(kind, "replied")
                state.update_candidate(hit[0], stage=stage, reply_kind=kind,
                                       reply_text=text[:1000], reply_ts=state.now())
                state.add_event(hit[0], "replied",
                                (kind + ": " if kind else "") + (text or subject)[:400])
                replied += 1
    return {"ok": True, "mailboxes": checked, "replied": replied,
            "bounced": bounced, "errors": errors}


def mailbox_usage():
    """Every active mailbox with how much of today's limit it has used."""
    out = []
    for box in source.public_mailboxes():
        used = sent_today(box["id"])
        limit = int(box.get("daily_limit") or 0) or 50
        entry = dict(box)
        entry["sent_today"] = used
        entry["limit"] = limit
        entry["room"] = max(0, limit - used)
        out.append(entry)
    return out


def read_inbox(days=7, limit=30, mailbox_id=0):
    """Recent inbox headers across the mailboxes that have a saved password."""
    paths.add_leadstudio_path()
    try:
        from engine import mail  # noqa: E402
    except Exception as exc:
        return {"ok": False, "error": "Lead Studio's mail module could not load: %s" % exc}

    boxes = [b for b in source.mailbox_rows() if mailbox_ready(b)]
    if mailbox_id:
        boxes = [b for b in boxes if int(b["id"]) == int(mailbox_id)]
    boxes = boxes[:4]
    if not boxes:
        return {"ok": False, "error": "No mailbox has a password saved yet."}
    messages, errors = [], []
    for box in boxes:
        items, err = mail.fetch_recent(box, days=max(1, min(60, int(days or 7))),
                                       limit=max(1, min(80, int(limit or 30))))
        if err:
            errors.append("%s: %s" % (box.get("from_email") or box["id"], err))
            continue
        for item in items:
            item = dict(item)
            item["mailbox"] = box.get("from_email") or box.get("name") or ""
            item["mailbox_id"] = box["id"]
            messages.append(item)
    messages.sort(key=lambda m: str(m.get("date") or ""), reverse=True)
    return {"ok": True, "messages": messages[:max(1, int(limit or 30))],
            "mailboxes": len(boxes), "errors": errors}
