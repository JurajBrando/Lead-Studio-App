"""Write a unique email for one receiver with the LLM, then send it.

Each message is composed for that company and person, saved on the candidate
row and sent through a mailbox attached to the offer. A run is a background
job so the page can show progress while the provider answers.
"""
import json
import re
import threading
import time
import uuid

from . import compose, engage, llm, settings_store, source, state

ANGLES = ("observation", "signal", "math", "proof")
_JOBS = {}
_LOCK = threading.RLock()
_JSON_RX = re.compile(r"\{.*\}", re.S)


def _clean(text, limit=4000):
    return re.sub(r"[ \t]+", " ", str(text or "")).strip()[:limit]


def _angle(candidate):
    seed = sum(ord(ch) for ch in str(candidate.get("email") or candidate.get("company") or ""))
    return ANGLES[seed % len(ANGLES)]


def _used_subjects(offer_id, limit=30):
    rows = state.conn().execute(
        "SELECT email_subject FROM candidates WHERE offer_id=? AND length(coalesce(email_subject,''))>0 "
        "ORDER BY id DESC LIMIT ?", (int(offer_id or 0), int(limit))).fetchall()
    return [str(r[0]).strip() for r in rows if str(r[0] or "").strip()]


def _parse(raw):
    text = str(raw or "").strip()
    match = _JSON_RX.search(text)
    if match:
        text = match.group(0)
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("The model did not return an object.")
    subject = _clean(data.get("subject"), 160)
    body = str(data.get("body") or "").strip()
    if not subject or not body:
        raise ValueError("The model returned no subject or body.")
    return subject, body


def _prompt(candidate, offer, angle, sender, used):
    company = candidate.get("company") or candidate.get("domain") or "the company"
    person = compose.first_name(candidate) if candidate.get("person") else "there"
    facts = [
        "Company: %s" % company,
        "Website: %s" % (candidate.get("domain") or ""),
        "Person: %s" % (candidate.get("person") or "unknown"),
        "Title: %s" % (candidate.get("title") or "unknown"),
        "Industry: %s" % (candidate.get("industry") or "unknown"),
        "Company size: %s" % (candidate.get("size") or "unknown"),
        "Location: %s, %s" % (candidate.get("city") or "", candidate.get("country") or ""),
        "Why this company fits: %s" % (candidate.get("reason") or candidate.get("description") or ""),
        "Observed signal: %s" % (candidate.get("signal") or "none"),
        "Offer: %s" % (offer.get("name") or ""),
        "Offer description: %s" % (offer.get("description") or ""),
        "Offer link: %s" % (offer.get("affiliate_url") or ""),
    ]
    system = (
        "You write one-to-one B2B cold emails. Return strict JSON only: "
        '{"subject": "...", "body": "..."}. '
        "The body is 60 to 110 words, plain text, no markdown, no bullet lists. "
        "Write like a person who looked at this company, not a template. Use only the facts given "
        "and never invent numbers, clients or results. Mention the company or a concrete detail "
        "about it in the first sentence. End with one short question. Sign with the sender name."
    )
    user = "\n".join(facts) + (
        "\n\nAngle for this email: %s. Make the opening specific to this receiver."
        "\nSender name: %s"
        "\nThe subject must be different from every subject already used for this offer."
        "\nAlready used subjects (never repeat or closely paraphrase): %s"
    ) % (angle, sender, " | ".join(used[-20:]) or "none")
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def _finish(body, offer):
    body = _clean(body)
    link = (offer.get("affiliate_url") or "").strip()
    if link and link not in body:
        body += "\n\n" + link
    disclosure = (offer.get("disclosure") or "").strip()
    if disclosure and disclosure not in body:
        body += "\n\n" + disclosure
    return body


def write(candidate, offer, angle=None):
    """One unique draft for one receiver. Falls back to the local writer."""
    sender = compose.signer()
    angle = angle or _angle(candidate)
    used = _used_subjects(offer.get("id"))
    try:
        raw = llm.chat(_prompt(candidate, offer, angle, sender, used),
                       max_tokens=600, temperature=0.8, timeout=90)
        subject, body = _parse(raw)
        if subject.lower() in {s.lower() for s in used}:
            raw = llm.chat(_prompt(candidate, offer, angle, sender, used) +
                           [{"role": "user", "content": "That subject was already used. Return a different subject and body."}],
                           max_tokens=600, temperature=0.9, timeout=90)
            subject, body = _parse(raw)
        body = _finish(body, offer)
        words = compose.word_count(body)
        if words > 130:
            body = compose._trim(body, offer)
            words = compose.word_count(body)
        return {"ok": True, "subject": subject, "body": body, "words": words,
                "angle": angle, "source": "llm"}
    except Exception as exc:                      # noqa: BLE001 - fall back, report why
        result = compose.build(candidate, offer, sender)
        result = dict(result or {})
        result.update({"ok": True, "source": "fallback", "note": str(exc)[:300]})
        return result


def write_candidate(candidate_id, angle=None):
    cand = state.get_candidate(int(candidate_id or 0))
    if not cand:
        return {"ok": False, "error": "That lead is not in the list yet."}
    offer = source.offer(cand.get("offer_id") or 0)
    if not offer:
        return {"ok": False, "error": "This lead has no offer."}
    result = write(cand, offer, angle)
    if result.get("ok") and result.get("body"):
        state.update_candidate(cand["id"], email_subject=result["subject"],
                               email_body=result["body"])
        state.add_event(cand["id"], "written", "LLM draft (%s)" % result.get("source"))
        result["saved"] = True
    return result


def _candidates(offer_id, limit):
    rows = state.list_candidates(stage="active", offer_id=offer_id, limit=1000)
    blocked = state.suppressed()
    out = []
    for row in rows:
        if row.get("stage") not in ("found", "qualified", "approved"):
            continue
        email = str(row.get("email") or "").strip()
        if not email or email.lower() in blocked:
            continue
        out.append(row)
    out.sort(key=lambda r: int(r.get("score") or 0), reverse=True)
    return out[:max(1, int(limit or 1))]


def preview(offer_id, limit=3, mailbox_id=None):
    offer = source.offer(offer_id)
    if not offer:
        return {"ok": False, "error": "Pick an offer first."}
    rows = _candidates(offer_id, limit)
    box, note = engage.pick_mailbox(mailbox_id, offer_id)
    open_now, why = engage.window_status()
    assigned = settings_store.mailboxes_for_offer(offer_id, source.mailbox_rows())
    return {
        "ok": True, "offer": offer["name"], "candidates": len(rows),
        "mailbox": engage._public(box), "mailbox_note": note,
        "assigned_mailboxes": len(assigned), "window_open": open_now,
        "window_note": why,
        "items": [{"id": r["id"], "company": r.get("company"), "email": r.get("email"),
                   "person": r.get("person")} for r in rows],
    }


def start(offer_id, limit=3, force=False, mailbox_id=None):
    offer = source.offer(offer_id)
    if not offer:
        return {"ok": False, "error": "Pick an offer first."}
    rows = _candidates(offer_id, limit)
    if not rows:
        return {"ok": False, "error": "No leads with an email in this offer. Find, verify and add some first."}
    box, note = engage.pick_mailbox(mailbox_id, offer_id)
    if not box:
        return {"ok": False, "error": note}
    open_now, why = engage.window_status()
    if not open_now and not force:
        return {"ok": False, "error": why + " Send anyway with force if you mean it."}
    job_id = uuid.uuid4().hex[:12]
    job = {
        "id": job_id, "status": "running", "offer": offer["name"],
        "offer_id": int(offer["id"]), "limit": len(rows), "done": 0, "sent": 0,
        "failed": 0, "items": [], "mailbox": engage._public(box), "mailbox_note": note,
        "error": "", "note": "Writing and sending.", "stop": False,
        "started_ts": int(time.time()), "finished_ts": 0,
    }
    with _LOCK:
        _JOBS[job_id] = job
    thread = threading.Thread(target=_run, args=(job, rows, offer, mailbox_id, bool(force)),
                              daemon=True)
    thread.start()
    return {"ok": True, "job": _public(job)}


def _run(job, rows, offer, mailbox_id, force):
    gap = int(engage.gap_seconds())
    try:
        for row in rows:
            if job.get("stop"):
                job["status"] = "stopped"
                break
            open_now, why = engage.window_status()
            if not open_now and not force:
                job["status"] = "stopped"
                job["note"] = why
                break
            item = {"id": row["id"], "company": row.get("company"),
                    "email": row.get("email"), "ok": False, "error": ""}
            try:
                draft = write(row, offer)
                state.update_candidate(row["id"], email_subject=draft["subject"],
                                       email_body=draft["body"])
                state.add_event(row["id"], "written", "LLM draft (%s)" % draft.get("source"))
                item["subject"] = draft["subject"]
                result = engage.send(row["id"], mailbox_id, confirm=True, force=force)
            except Exception as exc:              # noqa: BLE001 - report one item, keep going
                result = {"ok": False, "error": str(exc)}
            job["done"] = int(job["done"]) + 1
            if result.get("sent"):
                item["ok"] = True
                job["sent"] = int(job["sent"]) + 1
                job["mailbox"] = result.get("mailbox") or job.get("mailbox")
            else:
                item["error"] = result.get("error") or "not sent"
                job["failed"] = int(job["failed"]) + 1
            job["items"].append(item)
            if not item["ok"] and re.search(r"(password|connect|authentication|no mailbox)", item["error"], re.I):
                job["note"] = "Stopped: " + item["error"]
                job["status"] = "stopped"
                break
            if row is not rows[-1] and gap > 0:
                time.sleep(gap)
        if job["status"] == "running":
            job["status"] = "done"
            job["note"] = "Sent %d of %d." % (job["sent"], job["limit"])
    except Exception as exc:                      # noqa: BLE001 - the job must not die silently
        job["status"] = "error"
        job["error"] = str(exc)
    finally:
        job["finished_ts"] = int(time.time())


def _public(job):
    out = {k: v for k, v in job.items() if k != "stop"}
    out["items"] = list(job.get("items") or [])
    return out


def status(job_id):
    with _LOCK:
        job = _JOBS.get(str(job_id or ""))
        if not job:
            return {"ok": False, "error": "That run is not here anymore."}
        return {"ok": True, "job": _public(job)}


def stop(job_id):
    with _LOCK:
        job = _JOBS.get(str(job_id or ""))
        if not job:
            return {"ok": False, "error": "That run is not here anymore."}
        job["stop"] = True
        job["note"] = "Stopping after this email."
        return {"ok": True, "job": _public(job)}
