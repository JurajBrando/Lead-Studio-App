"""Local web app for the affiliate acquisition engine.

Run:  python -m engine_app.server
Then open http://127.0.0.1:8787
"""
import json
import os
import socket
import sys
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import (assistant, compose, engage, enrich, files_store, finder, hunt, llm, outreach,
               paths, picker, qualify, radar, refer, settings_store, source, state, tools,
               verify, warc, writer)


def _prepare(rows):
    out = []
    for row in rows:
        row = dict(row)
        for key in ("score_reasons", "blockers"):
            value = row.get(key)
            if isinstance(value, (list, tuple)):
                row[key] = json.dumps(list(value))
            elif value is None:
                row[key] = "[]"
        out.append(row)
    return out


def _offer_brief(offer):
    return {k: offer.get(k) for k in (
        "id", "name", "category", "commission", "affiliate_url", "active", "description")}


def api_state():
    stats = state.stats()
    offers = [_offer_brief(o) for o in source.offers()]
    open_now, why = engage.window_status()
    boxes = source.public_mailboxes()
    ready = [b for b in boxes if b.get("has_password")]
    return {
        "ok": True,
        "stats": stats,
        "offers": offers,
        "mailboxes": ready[:8],
        "mailbox_total": len(boxes),
        "mailbox_ready": len(ready),
        "missing": paths.missing(),
        "window": {"open": open_now, "note": why},
        "handovers": state.list_handovers(12),
        "activity": state.recent_events(30),
    }


def api_lan():
    """The address a phone on the same Wi-Fi uses to open this app."""
    urls = []
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.connect(("8.8.8.8", 80))
            ip = probe.getsockname()[0]
        finally:
            probe.close()
        if ip and not ip.startswith("127."):
            urls.append("http://%s:%d/find/" % (ip, paths.PORT))
    except OSError:
        pass
    return {"ok": True, "urls": urls, "port": paths.PORT}


def api_find(payload):
    offer_id = int(payload.get("offer_id") or 0)
    offer = source.offer(offer_id)
    if not offer:
        return {"ok": False, "error": "Choose an offer first."}
    limit = max(1, min(int(payload.get("limit") or 60), 300))
    filters = payload.get("filters") or {}
    known = {r[0] for r in state.conn().execute(
        "SELECT email FROM candidates WHERE offer_id=?", (offer_id,))}
    rows = source.find(offer_id, filters, limit=limit, known=known)
    if not rows:
        return {"ok": True, "found": 0, "inserted": 0, "offer": offer["name"],
                "message": "No new leads matched those filters. Try another country, size or offset."}
    for row in rows:
        row["stage"] = "found"
        row["score"] = 0
        row["tier"] = ""
        row["score_reasons"] = []
        row["blockers"] = []
    inserted = state.insert_candidates(_prepare(rows))
    for row in rows:
        hit = state.conn().execute(
            "SELECT id FROM candidates WHERE offer_id=? AND email=?",
            (offer_id, row["email"])).fetchone()
        row["id"] = hit[0] if hit else None
    return {"ok": True, "found": len(rows), "inserted": inserted, "offer": offer["name"],
            "candidates": rows}


def api_qualify(payload):
    offer_id = int(payload.get("offer_id") or 0)
    offer = source.offer(offer_id)
    if not offer:
        return {"ok": False, "error": "Choose an offer first."}
    return qualify.run_offer(offer_id)


def api_compose(payload):
    ids = payload.get("ids") or ([payload.get("id")] if payload.get("id") else [])
    return compose.run([int(i) for i in ids if i])


def api_approve(payload):
    ids = payload.get("ids") or ([payload.get("id")] if payload.get("id") else [])
    ids = [int(i) for i in ids if i]
    changed = 0
    for cid in ids:
        cand = state.get_candidate(cid)
        if not cand or cand["stage"] in ("found", "engaged", "replied", "referred", "rejected"):
            continue
        state.update_candidate(cid, stage="approved")
        state.add_event(cid, "approved", "Approved for outreach")
        changed += 1
    return {"ok": True, "approved": changed}


def api_update_email(payload):
    cid = int(payload.get("id") or 0)
    cand = state.get_candidate(cid)
    if not cand:
        return {"ok": False, "error": "Not found."}
    subject = str(payload.get("subject") or cand["email_subject"]).strip()
    body = str(payload.get("body") or cand["email_body"]).strip()
    if not subject or not body:
        return {"ok": False, "error": "Subject and body cannot be empty."}
    state.update_candidate(cid, email_subject=subject, email_body=body)
    return {"ok": True, "words": compose.word_count(body)}


def api_send(payload):
    return engage.send(int(payload.get("id") or 0), payload.get("mailbox_id"),
                       confirm=bool(payload.get("confirm")),
                       force=bool(payload.get("force")))


def api_refer(payload):
    return refer.build(int(payload.get("offer_id") or 0), payload.get("note") or "")


def api_suppress(payload):
    email = (payload.get("email") or "").strip().lower()
    if "@" not in email:
        return {"ok": False, "error": "That is not an email address."}
    state.suppress(email, payload.get("reason") or "manual")
    cid = payload.get("id")
    if cid:
        state.update_candidate(int(cid), stage="rejected")
        state.add_event(int(cid), "suppressed", email)
    return {"ok": True}


def api_replies(payload):
    return engage.check_replies(int(payload.get("days") or 14))


def api_replies_check(payload):
    return engage.check_replies(int(payload.get("days") or 7))


def api_files_import(payload):
    """Parse files or a whole folder on this computer and preview the contacts."""
    paths = []
    for raw in payload.get("paths") or []:
        if not raw:
            continue
        item = str(raw)
        if os.path.isdir(item):
            paths += files_store.scan_folder(item)
        else:
            paths.append(item)
    folder = str(payload.get("folder") or "").strip()
    if folder:
        paths += files_store.scan_folder(folder)
    if not paths:
        return {"ok": False, "error": "Pick a file or a folder first."}
    items, domains, files, errors, seen = [], [], [], [], set()
    for path in paths[:80]:
        parsed, err = files_store.read_contacts(path)
        if err:
            errors.append({"path": path, "error": err})
            continue
        kept = 0
        for item in parsed:
            email = str(item.get("email") or "").lower()
            domain = str(item.get("domain") or "").lower()
            key = email or ("domain:" + domain)
            if not (email or domain) or key in seen:
                continue
            seen.add(key)
            if email:
                items.append(item)
            else:
                domains.append(item)
            kept += 1
        files.append({"path": path, "count": kept})
    return {"ok": True, "items": items[:20000], "domains": domains[:20000],
            "total": len(items) + len(domains), "with_email": len(items),
            "files": files, "errors": errors[:8], "offer": payload.get("offer") or ""}


def api_dialog_pick(payload):
    """Open a real Windows file or folder dialog and return the chosen paths."""
    try:
        paths = picker.ask(
            title=str(payload.get("title") or "Choose files to import"),
            extensions=payload.get("extensions") or None,
            multi=bool(payload.get("multi")),
            folder=bool(payload.get("folder")),
        )
    except picker.PickerError as exc:
        return {"ok": False, "error": str(exc)}
    if not paths:
        return {"ok": True, "cancelled": True, "paths": []}
    return {"ok": True, "paths": paths, "path": paths[0]}


def api_sources():
    try:
        files_store.ensure_offer_files()
    except Exception:  # noqa: BLE001 - a file problem must not hide the list
        pass
    return {"ok": True, "sources": files_store.sources()}


def api_sources_sync(payload):
    return files_store.sync_sources(only_changed=not (payload or {}).get("all"))


def _reply_poller():
    """Read the inboxes every few minutes so replies move leads between stages."""
    while True:
        time.sleep(300)
        try:
            engaged = state.conn().execute(
                "SELECT COUNT(*) FROM candidates WHERE stage='engaged'").fetchone()[0]
            if engaged:
                engage.check_replies(days=7)
        except Exception:  # noqa: BLE001 - the poller must survive a bad mailbox
            pass


def api_find_status():
    return finder.status()


def api_find_offers():
    return finder.offers()


def api_find_analyze(payload):
    return finder.analyse(payload.get("domain") or "", payload.get("offer") or "")


def api_find_search(payload):
    return finder.search(payload.get("brief") or {},
                         payload.get("limit") or 50, payload.get("offset") or 0)


def api_find_import(payload):
    return finder.import_leads(payload.get("items") or [], payload.get("offer") or "")


def api_verify(payload):
    items = payload.get("items")
    if items:
        return verify.verify_items(items, payload.get("limit") or 60)
    emails = [str(e).strip() for e in (payload.get("emails") or []) if str(e).strip()]
    if not emails:
        return {"ok": False, "error": "Nothing to verify."}
    results = verify.verify_many(emails, limit=min(200, len(emails)))
    counts = {}
    for result in results:
        counts[result["status"]] = counts.get(result["status"], 0) + 1
    changed = state.apply_verification(results, payload.get("offer_id"))
    for cid in changed:
        cand = state.get_candidate(cid)
        if not cand:
            continue
        offer = source.offer(cand.get("offer_id"))
        try:
            files_store.write_back(cand, (offer or {}).get("name") or "")
        except Exception:  # noqa: BLE001 - a locked file must not stop a verify run
            pass
    return {"ok": True, "checked": len(results), "results": counts,
            "items": results, "saved": len(changed)}


def api_enrich(payload):
    """Fill technology, description and a buying signal for the list."""
    ids = [int(i) for i in (payload.get("ids") or []) if str(i).strip().isdigit()]
    return enrich.run(payload.get("offer") or "", ids=ids or None,
                      limit=int(payload.get("limit") or 80),
                      deep=bool(payload.get("deep")),
                      filters=payload.get("filters") or {})


def api_warc_enrich(payload):
    """Fill missing emails and technologies from Common Crawl WARC records."""
    ids = [int(i) for i in (payload.get("ids") or []) if str(i).strip().isdigit()]
    return warc.start(payload.get("offer") or "", int(payload.get("limit") or 25),
                      bool(payload.get("verify", True)), ids or None)


def api_warc_stop(payload):
    return warc.stop(payload.get("id") or "")


def api_tools_status():
    return tools.status()


def api_brands():
    answer = tools.brands_list()
    answer["findings"] = tools.findings(0, 120)["findings"]
    return answer


def api_brands_add(payload):
    return tools.brands_add(payload.get("text") or "")


def api_brands_delete(payload):
    return tools.brands_delete(payload.get("id") or 0)


def api_brands_scan(payload):
    if payload.get("all"):
        return tools.scan_all(int(payload.get("limit") or 50))
    brand_id = int(payload.get("id") or 0)
    row = [b for b in tools.brands_list()["brands"] if int(b["id"]) == brand_id]
    if not row:
        return {"ok": False, "error": "Pick a brand first."}
    return tools.scan_brand(row[0])


def api_brands_dorks(payload):
    return tools.dorks_sweep(payload.get("brand") or "", payload.get("own") or [],
                             limit=int(payload.get("limit") or 80))


def api_osm_search(payload):
    return tools.osm_search(payload.get("text") or "", payload.get("area") or "",
                            int(payload.get("limit") or 200))


def api_osm_import(payload):
    return tools.osm_import(payload.get("offer") or "", payload.get("category") or "",
                            payload.get("area") or "", int(payload.get("limit") or 300),
                            bool(payload.get("include_website", True)))


def api_treg_verify(payload):
    return tools.treg_verify(payload.get("emails") or [], int(payload.get("limit") or 40))


def api_treg_maps(payload):
    return tools.treg_maps(payload.get("query") or "", int(payload.get("limit") or 20))


def api_domains_check(payload):
    return tools.domains_check(payload.get("domains") or [], payload.get("mode") or "dnsniffer",
                               int(payload.get("limit") or 200))


def api_hunt_start(payload):
    brief = {"size": payload.get("size") or "", "country": payload.get("country") or "",
             "industries": payload.get("industries") or []}
    limit = payload.get("limit")
    if limit is None:
        limit = 0
    return hunt.start(payload.get("offer") or "", brief, limit)


def api_hunt_stop(payload):
    return hunt.stop(payload.get("job_id") or "")


def api_hunt_import(payload):
    return hunt.import_job(payload.get("job_id") or "", payload.get("offer") or "")


def api_hunt_domains(payload):
    return hunt.start_domains(payload.get("offer") or "", payload.get("items") or [],
                              limit=int(payload.get("limit") or 0))


def api_find_reply_state(payload):
    offer_name = (payload.get("offer") or "").strip()
    offer_id = 0
    for off in source.offers():
        if off["name"] == offer_name:
            offer_id = off["id"]
            break
    if not offer_id:
        return {"ok": False, "error": "Pick an offer first."}
    return {"ok": True,
            "states": state.reply_map(offer_id, payload.get("emails") or [])}


def api_write(payload):
    cid = int(payload.get("candidate_id") or payload.get("id") or 0)
    return outreach.write_candidate(cid, payload.get("angle") or None)


def api_write_sample(payload):
    item = dict(payload.get("item") or {})
    offer = payload.get("offer") or ""
    if not item.get("size"):
        item["size"] = item.get("company_size") or ""
    if not item.get("person"):
        item["person"] = item.get("contact") or ""
    if not item.get("signal"):
        item["signal"] = item.get("why") or ""
    examples = {}
    for angle in ("Pain", "Signal", "Proof"):
        examples[angle] = writer.preview(item, angle, offer)
    return {"ok": True, "offer": offer, "examples": examples,
            "default": "Signal" if str(item.get("signal") or "").strip() else "Pain"}


def api_chat(payload):
    return assistant.run(payload.get("message") or "", payload.get("history") or [],
                         payload.get("context") or {})


def api_send_bulk(payload):
    if not payload.get("confirm"):
        return {"ok": False, "error": "Sending needs confirm=true."}
    offer_id = int(payload.get("offer_id") or 0)
    rows = state.list_candidates(stage="approved", offer_id=offer_id or None,
                                 limit=max(1, min(10, int(payload.get("limit") or 5))))
    sent, errors = [], []
    for row in rows:
        result = engage.send(row["id"], payload.get("mailbox_id"), confirm=True,
                             force=bool(payload.get("force")))
        if result.get("ok"):
            sent.append({"id": row["id"], "company": row.get("company"),
                         "email": row.get("email")})
        else:
            errors.append({"id": row["id"], "error": result.get("error")})
    return {"ok": True, "sent": len(sent), "sent_to": sent, "errors": errors[:8]}


def api_inbox(payload):
    return engage.read_inbox(days=int(payload.get("days") or 7),
                             limit=int(payload.get("limit") or 25),
                             mailbox_id=int(payload.get("mailbox_id") or 0))


def api_outreach_run(payload):
    return outreach.start(int(payload.get("offer_id") or 0),
                          int(payload.get("limit") or 3),
                          bool(payload.get("force")),
                          payload.get("mailbox_id") or None)


def api_outreach_write(payload):
    item = payload.get("item") or {}
    angle = payload.get("angle") or None
    if item.get("id"):
        return outreach.write_candidate(int(item["id"]), angle)
    offer = source.offer(payload.get("offer_id") or 0)
    if not offer and payload.get("offer"):
        for row in source.offers():
            if row["name"] == payload["offer"]:
                offer = row
                break
    if not offer:
        return {"ok": False, "error": "Pick an offer first."}
    return outreach.write(item, offer, angle)


def api_outreach_stop(payload):
    return outreach.stop(payload.get("job_id") or "")


def api_settings():
    assignments = settings_store.mailbox_offers()
    rules = settings_store.domain_offers()
    boxes = []
    for row in source.mailbox_rows(active_only=False):
        email = row.get("from_email") or ""
        domain = email.split("@")[-1].lower() if "@" in email else ""
        own = assignments.get(int(row["id"]), 0)
        by_domain = rules.get(domain, 0) if domain else 0
        boxes.append({
            "id": row["id"],
            "name": row.get("name") or "",
            "from_name": row.get("from_name") or "",
            "from_email": row.get("from_email") or "",
            "smtp_host": row.get("smtp_host") or "",
            "smtp_port": row.get("smtp_port") or 587,
            "smtp_user": row.get("smtp_user") or "",
            "daily_limit": row.get("daily_limit") or 0,
            "last_send_ts": row.get("last_send_ts") or 0,
            "active": int(row.get("active") or 0),
            "has_password": bool(row.get("smtp_pass")) or (
                (row.get("auth_type") or "") == "oauth" and bool(row.get("oauth_refresh"))),
            "custom": bool(row.get("custom")),
            "offer_id": own or by_domain,
            "offer_source": "mailbox" if own else ("domain" if by_domain else ""),
            "domain": domain,
        })
    offers = []
    for off in source.offers():
        offers.append({
            "id": off["id"], "name": off["name"],
            "category": off.get("category") or "",
            "description": off.get("description") or "",
            "commission": off.get("commission") or "",
            "affiliate_url": off.get("affiliate_url") or "",
            "disclosure": off.get("disclosure") or "",
            "custom": bool(off.get("custom")),
        })
    open_now, why = engage.window_status()
    return {"ok": True, "mailboxes": boxes, "offers": offers,
            "llm": llm.catalog(),
            "verifiers": [settings_store.public_verifier(v)
                          for v in settings_store.verifiers()],
            "verifiers_usable": len(verify.usable_verifiers()),
            "sending": settings_store.sending_settings(),
            "assignments": assignments,
            "domain_offers": [{"domain": d, "offer_id": oid}
                              for d, oid in sorted(rules.items())],
            "keys": {name: bool(value) for name, value in settings_store.keys().items()},
            "window": {"open": open_now, "note": why}}


def api_settings_action(payload):
    action = (payload.get("action") or "").strip()
    kind = (payload.get("kind") or "").strip()
    fields = payload.get("fields") or {}
    target = payload.get("id")
    if action == "add":
        if kind == "mailbox":
            return settings_store.add_mailbox(fields)
        if kind == "llm":
            return settings_store.add_llm(fields)
        if kind == "verifier":
            return settings_store.add_verifier(fields)
        if kind == "offer":
            result = settings_store.add_offer(fields)
            if result.get("ok"):
                finder.invalidate()
            return result
    if action == "delete":
        if kind == "mailbox":
            return settings_store.delete_mailbox(target)
        if kind == "llm":
            return settings_store.delete_llm(target)
        if kind == "verifier":
            return settings_store.delete_verifier(target)
        if kind == "offer":
            result = settings_store.delete_offer(target)
            finder.invalidate()
            return result
    if action == "test" and kind == "llm":
        return llm.test(fields.get("id") or target)
    if action == "save_sending":
        return settings_store.save_sending(fields)
    if action == "assign":
        return settings_store.assign_mailbox(fields.get("mailbox_id"), fields.get("offer_id"))
    if action == "assign_domain":
        return settings_store.assign_domain(fields.get("domain"), fields.get("offer_id"))
    if action == "reset_verifiers":
        settings_store.clear_verifier_exhausted()
        return {"ok": True}
    if action == "save_keys":
        return settings_store.save_keys(fields)
    if action == "import_source":
        return settings_store.import_mailboxes_from_source()
    return {"ok": False, "error": "Unknown settings action: %s %s" % (action, kind)}


ROUTES = {
    "/api/find": api_find,
    "/api/qualify": api_qualify,
    "/api/compose": api_compose,
    "/api/approve": api_approve,
    "/api/update_email": api_update_email,
    "/api/send": api_send,
    "/api/refer": api_refer,
    "/api/suppress": api_suppress,
    "/api/replies": api_replies,
    "/api/replies/check": api_replies_check,
    "/api/find/analyze": api_find_analyze,
    "/api/find/search": api_find_search,
    "/api/find/import": api_find_import,
    "/api/verify": api_verify,
    "/api/enrich": api_enrich,
    "/api/warc/enrich": api_warc_enrich,
    "/api/warc/stop": api_warc_stop,
    "/api/brands/add": api_brands_add,
    "/api/brands/delete": api_brands_delete,
    "/api/brands/scan": api_brands_scan,
    "/api/brands/dorks": api_brands_dorks,
    "/api/osm/search": api_osm_search,
    "/api/osm/import": api_osm_import,
    "/api/treg/verify": api_treg_verify,
    "/api/treg/maps": api_treg_maps,
    "/api/domains/check": api_domains_check,
    "/api/hunt/start": api_hunt_start,
    "/api/hunt/stop": api_hunt_stop,
    "/api/hunt/import": api_hunt_import,
    "/api/hunt/domains": api_hunt_domains,
    "/api/find/reply_state": api_find_reply_state,
    "/api/write": api_write,
    "/api/write/sample": api_write_sample,
    "/api/chat": api_chat,
    "/api/send_bulk": api_send_bulk,
    "/api/inbox": api_inbox,
    "/api/outreach/run": api_outreach_run,
    "/api/outreach/write": api_outreach_write,
    "/api/outreach/stop": api_outreach_stop,
    "/api/settings": api_settings_action,
    "/api/dialog/pick": api_dialog_pick,
    "/api/files/import": api_files_import,
    "/api/sources/sync": api_sources_sync,
}


class Handler(BaseHTTPRequestHandler):
    server_version = "AffiliateEngine/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _json(self, data, code=200):
        raw = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _file(self, path, content_type):
        try:
            with open(path, "rb") as fh:
                raw = fh.read()
        except OSError:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        try:
            if path == "/api/state":
                return self._json(api_state())
            if path == "/api/offers":
                return self._json({"ok": True, "offers": [_offer_brief(o) for o in source.offers()]})
            if path == "/api/mailboxes":
                open_now, note = engage.window_status()
                return self._json({"ok": True, "mailboxes": engage.mailbox_usage(),
                                   "window": {"open": open_now, "note": note}})
            if path == "/api/candidates":
                stage = (query.get("stage") or [None])[0]
                offer_id = (query.get("offer_id") or [None])[0]
                q = (query.get("q") or [None])[0]
                limit = int((query.get("limit") or ["300"])[0])
                min_score = (query.get("min_score") or [None])[0]
                industry = (query.get("industry") or [None])[0]
                title = (query.get("title") or [None])[0]
                tech = (query.get("tech") or [None])[0]
                size = (query.get("size") or [None])[0]
                country = (query.get("country") or [None])[0]
                rows = state.list_candidates(stage=stage, offer_id=offer_id, q=q, limit=limit,
                                             min_score=min_score, industry=industry,
                                             title=title, tech=tech, size=size,
                                             country=country)
                return self._json({"ok": True, "candidates": rows,
                                   "counts": state.company_counts(
                                       offer_id, industry, title, tech, size, country)})
            if path == "/api/candidate":
                cid = int((query.get("id") or ["0"])[0])
                cand = state.get_candidate(cid)
                if not cand and (query.get("email") or [""])[0]:
                    cand = state.find_candidate(
                        int((query.get("offer_id") or ["0"])[0]),
                        (query.get("email") or [""])[0])
                if not cand:
                    return self._json({"ok": False, "error": "Not found."}, 404)
                cand["events"] = state.events_for(cid)
                cand["offer"] = source.offer(cand["offer_id"])
                cand["send_preview"] = engage.preview(cid)
                return self._json({"ok": True, "candidate": cand})
            if path == "/api/handovers":
                return self._json({"ok": True, "handovers": state.list_handovers(50)})
            if path == "/api/activity":
                return self._json({"ok": True, "activity": state.recent_events(80)})
            if path == "/api/find/status":
                return self._json(api_find_status())
            if path == "/api/lan":
                return self._json(api_lan())
            if path == "/api/find/offers":
                return self._json(api_find_offers())
            if path == "/api/radar":
                return self._json(radar.overview(
                    (query.get("offer") or [""])[0],
                    (query.get("size") or [""])[0],
                    (query.get("country") or [""])[0]))
            if path == "/api/files":
                return self._json(files_store.listing((query.get("path") or [""])[0]))
            if path == "/api/sources":
                return self._json(api_sources())
            if path == "/api/hunt/status":
                return self._json(hunt.status((query.get("job_id") or [""])[0]))
            if path == "/api/outreach/status":
                return self._json(outreach.status((query.get("job_id") or [""])[0]))
            if path == "/api/outreach/preview":
                return self._json(outreach.preview(
                    int((query.get("offer_id") or ["0"])[0]),
                    int((query.get("limit") or ["3"])[0]),
                    int((query.get("mailbox_id") or ["0"])[0]) or None))
            if path == "/api/chat/status":
                return self._json(assistant.status())
            if path == "/api/write/preview":
                return self._json(writer.for_candidate(
                    int((query.get("id") or ["0"])[0]),
                    (query.get("angle") or ["Pain"])[0]))
            if path == "/api/inbox":
                return self._json(engage.read_inbox(
                    days=int((query.get("days") or ["7"])[0]),
                    limit=int((query.get("limit") or ["25"])[0]),
                    mailbox_id=int((query.get("mailbox_id") or ["0"])[0])))
            if path == "/api/settings":
                return self._json(api_settings())
            if path == "/api/tools/status":
                return self._json(api_tools_status())
            if path == "/api/warc/status":
                return self._json(warc.status((query.get("id") or [""])[0]))
            if path == "/api/brands":
                return self._json(api_brands())
            if path == "/api/osm/lists":
                return self._json(tools.osm_lists(
                    (query.get("category") or [""])[0],
                    (query.get("area") or [""])[0]))
            if path == "/api/refer_preview":
                offer_id = int((query.get("offer_id") or ["0"])[0])
                return self._json(refer.preview(offer_id))
            if path == "/api/download":
                name = (query.get("name") or [""])[0]
                raw = refer.read_file(name)
                if raw is None:
                    return self._json({"ok": False, "error": "File not found."}, 404)
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="%s"' % os.path.basename(name))
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            if path in ("/", "/index.html"):
                return self._file(os.path.join(paths.WEB_DIR, "index.html"), "text/html; charset=utf-8")
            if path == "/app.js":
                return self._file(os.path.join(paths.WEB_DIR, "app.js"), "application/javascript; charset=utf-8")
            if path == "/styles.css":
                return self._file(os.path.join(paths.WEB_DIR, "styles.css"), "text/css; charset=utf-8")
            if path in ("/find", "/find/", "/find/index.html"):
                return self._file(os.path.join(paths.WEB_DIR, "find", "index.html"),
                                  "text/html; charset=utf-8")
            if path == "/find/app.js":
                return self._file(os.path.join(paths.WEB_DIR, "find", "app.js"),
                                  "application/javascript; charset=utf-8")
            if path == "/find/styles.css":
                return self._file(os.path.join(paths.WEB_DIR, "find", "styles.css"),
                                  "text/css; charset=utf-8")
            if path == "/find/manifest.webmanifest":
                return self._file(os.path.join(paths.WEB_DIR, "find", "manifest.webmanifest"),
                                  "application/manifest+json; charset=utf-8")
            if path == "/find/sw.js":
                return self._file(os.path.join(paths.WEB_DIR, "find", "sw.js"),
                                  "application/javascript; charset=utf-8")
            if path in ("/find/icon-192.png", "/find/icon-512.png",
                        "/find/icon-maskable-512.png", "/find/apple-touch-icon.png"):
                return self._file(os.path.join(paths.WEB_DIR, "find", path.rsplit("/", 1)[-1]),
                                  "image/png")
            self.send_error(404)
        except Exception as exc:
            traceback.print_exc()
            self._json({"ok": False, "error": str(exc)}, 500)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        route = ROUTES.get(parsed.path)
        if not route:
            return self._json({"ok": False, "error": "Unknown endpoint."}, 404)
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self._json({"ok": False, "error": "Invalid JSON."}, 400)
        try:
            return self._json(route(payload))
        except Exception as exc:
            traceback.print_exc()
            return self._json({"ok": False, "error": str(exc)}, 500)


def main():
    paths.ensure_dirs()
    state.init()
    try:
        if not settings_store.load().get("mailboxes"):
            imported = settings_store.import_mailboxes_from_source()
            if imported.get("ok"):
                print("Imported %d mailboxes from Lead Studio (passwords encrypted)."
                      % imported.get("added", 0))
            else:
                print("Mailbox import skipped: %s" % imported.get("error"))
    except Exception as exc:  # noqa: BLE001 - a bad source DB must not stop the app
        print("Mailbox import skipped: %s" % exc)
    bind = os.environ.get("LS_BIND") or "0.0.0.0"
    try:
        server = ThreadingHTTPServer((bind, paths.PORT), Handler)
    except OSError as exc:
        print("Port %d is busy (%s). Close the other window or set AFFILIATE_PORT." % (paths.PORT, exc))
        raise SystemExit(1)
    print("Affiliate engine on http://127.0.0.1:%d" % paths.PORT)
    for url in api_lan()["urls"]:
        print("On your phone (same Wi-Fi): %s" % url)
    if bind == "127.0.0.1":
        print("Phone access is off (LS_BIND=127.0.0.1).")
    print("Lead Studio: %s" % paths.LS_HOME)
    print("State: %s" % paths.STATE_DB)
    threading.Thread(target=_reply_poller, name="replies", daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        state.close()


if __name__ == "__main__":
    main()
