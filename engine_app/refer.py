"""Package approved affiliates into a CSV handover for the offer owner."""
import csv
import datetime as dt
import os
import re

from . import paths, source, state

COLUMNS = [
    ("offer", "offer"), ("affiliate_url", "affiliate_url"), ("company", "company"),
    ("domain", "domain"), ("contact_name", "person"), ("title", "title"),
    ("email", "email"), ("country", "country"), ("industry", "industry"),
    ("company_size", "size"), ("fit", "fit"), ("score", "score"), ("tier", "tier"),
    ("signal", "signal"), ("why", "reason"), ("first_email_subject", "email_subject"),
    ("first_email_sent", "sent_ts"), ("source", "source"), ("source_id", "source_id"),
]


def _slug(text):
    return re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")[:48] or "offer"


def eligible(offer_id, stage="approved"):
    if stage == "ready":
        rows = state.conn().execute(
            "SELECT * FROM candidates WHERE offer_id=? AND stage IN ('approved','engaged') "
            "ORDER BY score DESC, id", (int(offer_id),)).fetchall()
    else:
        rows = state.conn().execute(
            "SELECT * FROM candidates WHERE offer_id=? AND stage=? ORDER BY score DESC, id",
            (int(offer_id), stage)).fetchall()
    return [state._row(r) for r in rows]


def preview(offer_id):
    rows = eligible(offer_id, "ready")
    return {"ok": True, "count": len(rows),
            "with_email": sum(1 for r in rows if r.get("email_subject")),
            "engaged": sum(1 for r in rows if r["stage"] == "engaged")}


def build(offer_id, note=""):
    """Write the handover CSV and mark its rows referred. Returns path and count."""
    offer = source.offer(offer_id)
    if not offer:
        return {"ok": False, "error": "Unknown offer."}
    rows = eligible(offer_id, "ready")
    if not rows:
        return {"ok": False, "error": "No approved or engaged leads for this offer yet."}

    paths.ensure_dirs()
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    name = "handover_%s_%s.csv" % (_slug(offer["name"]), stamp)
    path = os.path.join(paths.HANDOVER_DIR, name)
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.writer(fh)
        writer.writerow([label for label, _ in COLUMNS])
        for row in rows:
            out = []
            for _, key in COLUMNS:
                value = offer["name"] if key == "offer" else (
                    offer.get("affiliate_url") if key == "affiliate_url" else row.get(key))
                if key == "sent_ts":
                    value = dt.datetime.fromtimestamp(int(value)).strftime("%Y-%m-%d %H:%M") if value else ""
                out.append(value if value not in (None,) else "")
            writer.writerow(out)

    ids = [r["id"] for r in rows]
    handover_id = state.add_handover(offer_id, path, len(rows), ids, note)
    for cid in ids:
        state.update_candidate(cid, stage="referred")
        state.add_event(cid, "referred", "Handover #%d (%s)" % (handover_id, name))
    return {"ok": True, "id": handover_id, "path": path, "file": name, "count": len(rows),
            "offer": offer["name"]}


def read_file(name):
    """Serve a handover file back, refusing anything outside the handover folder."""
    safe = os.path.basename(name or "")
    path = os.path.join(paths.HANDOVER_DIR, safe)
    if not safe or not os.path.exists(path):
        return None
    with open(path, "rb") as fh:
        return fh.read()
