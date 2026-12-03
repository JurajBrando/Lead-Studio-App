"""The chat operator: one window that can drive the whole engine.

Provider-agnostic. The model answers with JSON: either a tool call
{"tool": "...", "arguments": {...}} or a final {"answer": "..."}. Any other
reply is shown as the answer, so a model that ignores the protocol still works.
"""
import json
import re

from . import (compose, engage, finder, hunt, llm, qualify, radar, refer,
               source, state, verify, writer)

MAX_STEPS = 6
RESULT_CHARS = 2800

SYSTEM = """You operate the Affiliate Engine: Find -> Qualify -> Engage -> Refer.
You work on the person's own local data: a 3.9M-row company table, Lead Studio's
mailboxes, and the engine's pipeline.

Reply with JSON and nothing else, in one of these two shapes:
  {{"tool": "<name>", "arguments": {{...}}}}
  {{"answer": "<short answer for the person>"}}

Tools:
{tools}

The person's current screen: {context}

Rules:
- Never invent a company, email, count or status. Call a tool and use its result.
- Ask before sending email. Only call send_email or send_approved with confirm=true
  after the person clearly said yes in this conversation.
- Ask before building a handover (refer) as well; it marks leads as referred.
- You can read the inbox, check replies, qualify, compose, approve and send.
- When a tool returns ui, the app shows that result; describe it briefly.
- Keep answers short and concrete: counts, company names, next step.
"""


def _offer(name):
    text = str(name or "").strip().lower()
    if not text:
        return None
    for row in source.offers():
        if row["name"].lower() == text:
            return row
    for row in source.offers():
        if row["name"].lower().startswith(text):
            return row
    return None


def _ids(args):
    values = args.get("ids")
    if values is None:
        values = [args.get("id")] if args.get("id") else []
    out = []
    for value in values or []:
        try:
            out.append(int(value))
        except (TypeError, ValueError):
            continue
    return out


def _brief(args, context):
    raw = str(args.get("offer") or context.get("offer") or "").strip()
    resolved = _offer(raw)
    offer = (resolved or {}).get("name") or raw
    return {
        "offer": offer,
        "size": args.get("size") or context.get("size") or "",
        "country": args.get("country") or context.get("country") or "",
        "industries": args.get("industries") or [],
    }


def t_search(args, context):
    brief = _brief(args, context)
    if not brief["offer"]:
        return {"ok": False, "error": "Pick an offer first, or tell me which one to search."}
    limit = max(1, min(100, int(args.get("limit") or 20)))
    result = finder.search(brief, limit=limit, offset=int(args.get("offset") or 0))
    if not result.get("ok"):
        return result
    imported = 0
    if args.get("import"):
        imported = finder.import_leads(result["items"], brief["offer"]).get("added", 0)
    qualified = 0
    if imported and args.get("qualify"):
        offer = _offer(brief["offer"])
        if offer:
            qualified = qualify.run_offer(offer["id"]).get("rescored", 0)
    return {
        "ok": True, "total": result["total"], "took_ms": result["took_ms"],
        "imported": imported, "qualified": qualified,
        "items": [{k: item.get(k) for k in ("company", "domain", "email", "contact",
                                            "title", "industry", "country", "rank")}
                  for item in result["items"][:10]],
        "ui": {"tab": "find", "offer": brief["offer"], "size": brief["size"],
               "country": brief["country"], "items": result["items"],
               "total": result["total"], "took": result["took_ms"]},
    }


def t_read_site(args, context):
    domain = str(args.get("domain") or context.get("domain") or "").strip()
    if not domain:
        return {"ok": False, "error": "Give me a domain, for example acme.com."}
    result = finder.analyse(domain)
    if result.get("ok"):
        result["ui"] = {"tab": "find", "domain": domain, "brief": result.get("brief"),
                        "offer": (result.get("brief") or {}).get("offer") or ""}
    return result


def t_radar(args, context):
    brief = _brief(args, context)
    if not brief["offer"]:
        return {"ok": False, "error": "Pick an offer first."}
    result = radar.overview(brief["offer"], brief["size"], brief["country"])
    if result.get("ok"):
        payload = {k: v for k, v in result.items() if k != "ui"}
        result["ui"] = {"tab": "radar", "offer": brief["offer"], "radar": payload}
    return result


def t_hunt(args, context):
    brief = _brief(args, context)
    if not brief["offer"]:
        return {"ok": False, "error": "Pick an offer first."}
    result = hunt.start(brief["offer"], brief, limit=int(args.get("limit") or 25))
    if result.get("ok"):
        result["ui"] = {"tab": "hunt", "offer": brief["offer"],
                        "hunt_job": result.get("job_id"), "hunt_total": result.get("total")}
    return result


def t_hunt_status(args, context):
    return hunt.status(str(args.get("job_id") or context.get("hunt_job") or ""))


def t_mailboxes(args, context):
    boxes = engage.mailbox_usage()
    open_now, note = engage.window_status()
    return {"ok": True, "mailboxes": boxes, "window": {"open": open_now, "note": note},
            "ui": {"tab": "mail", "mailboxes": boxes}}


def t_verify(args, context):
    ids = _ids(args)
    emails = [str(e).strip() for e in (args.get("emails") or []) if str(e).strip()]
    if ids:
        for cid in ids:
            cand = state.get_candidate(cid)
            if cand and cand.get("email"):
                emails.append(cand["email"])
    if not emails:
        return {"ok": False, "error": "Give me emails or lead ids to verify."}
    results = verify.verify_many(emails, limit=min(80, len(emails)))
    counts = {}
    by_email = {r["email"].lower(): r for r in results}
    for cid in ids:
        cand = state.get_candidate(cid)
        if not cand:
            continue
        hit = by_email.get((cand.get("email") or "").lower())
        if hit:
            state.update_candidate(cid, verify_status=hit["status"],
                                   verify_detail=hit["detail"])
    for result in results:
        counts[result["status"]] = counts.get(result["status"], 0) + 1
    return {"ok": True, "checked": len(results), "results": counts,
            "items": results[:40],
            "ui": {"tab": "find", "verified": results}}


def t_list_leads(args, context):
    stage = args.get("stage") or "all"
    offer = _offer(args.get("offer") or context.get("offer") or "")
    rows = state.list_candidates(stage=stage, offer_id=(offer or {}).get("id"),
                                 q=args.get("q"), limit=int(args.get("limit") or 40))
    return {"ok": True, "count": len(rows),
            "items": [{k: row.get(k) for k in ("id", "company", "email", "person", "stage",
                                               "score", "tier", "verify_status", "offer_id")}
                      for row in rows],
            "ui": {"tab": "pipeline", "pipeline_stage": stage,
                   "pipeline_items": rows}}


def t_lead(args, context):
    cid = int(args.get("id") or 0)
    cand = state.get_candidate(cid)
    if not cand:
        return {"ok": False, "error": "No lead with that id."}
    cand["events"] = state.events_for(cid)
    cand["offer"] = source.offer(cand.get("offer_id") or 0)
    return {"ok": True, "lead": cand}


def t_qualify(args, context):
    offer = _offer(args.get("offer") or context.get("offer") or "")
    if not offer:
        return {"ok": False, "error": "Pick an offer first."}
    result = qualify.run_offer(offer["id"])
    if result.get("ok"):
        result["ui"] = {"tab": "pipeline", "offer": offer["name"]}
    return result


def t_write(args, context):
    cid = int(args.get("id") or 0)
    angle = args.get("angle") or "Pain"
    result = writer.for_candidate(cid, angle)
    if result.get("ok"):
        result["ui"] = {"tab": "write", "write": result}
    return result


def t_compose(args, context):
    ids = _ids(args)
    if not ids:
        return {"ok": False, "error": "Give me one or more lead ids."}
    result = compose.run(ids)
    if result.get("ok"):
        result["ui"] = {"tab": "pipeline"}
    return result


def t_approve(args, context):
    ids = _ids(args)
    if not ids:
        return {"ok": False, "error": "Give me one or more lead ids."}
    changed = 0
    for cid in ids:
        cand = state.get_candidate(cid)
        if not cand or cand["stage"] in ("found", "engaged", "replied", "referred", "rejected"):
            continue
        state.update_candidate(cid, stage="approved")
        state.add_event(cid, "approved", "Approved from chat")
        changed += 1
    return {"ok": True, "approved": changed, "ui": {"tab": "pipeline"}}


def t_send(args, context):
    cid = int(args.get("id") or 0)
    if not args.get("confirm"):
        preview = engage.preview(cid)
        return {"ok": False, "needs_confirmation": True, "preview": preview,
                "error": "Ask the person to confirm before sending."}
    result = engage.send(cid, args.get("mailbox_id"), confirm=True,
                         force=bool(args.get("force")))
    if result.get("ok"):
        result["ui"] = {"tab": "pipeline"}
    return result


def t_send_approved(args, context):
    if not args.get("confirm"):
        return {"ok": False, "needs_confirmation": True,
                "error": "Ask the person to confirm before sending."}
    offer = _offer(args.get("offer") or context.get("offer") or "")
    rows = state.list_candidates(stage="approved", offer_id=(offer or {}).get("id"),
                                 limit=max(1, min(10, int(args.get("limit") or 5))))
    sent, errors = [], []
    for row in rows:
        result = engage.send(row["id"], args.get("mailbox_id"), confirm=True,
                             force=bool(args.get("force")))
        if result.get("ok"):
            sent.append({"id": row["id"], "company": row.get("company"),
                         "email": row.get("email")})
        else:
            errors.append({"id": row["id"], "error": result.get("error")})
    return {"ok": True, "sent": len(sent), "sent_to": sent, "errors": errors[:6],
            "ui": {"tab": "pipeline"}}


def t_replies(args, context):
    result = engage.check_replies(days=int(args.get("days") or 14))
    if result.get("ok"):
        result["ui"] = {"tab": "pipeline"}
    return result


def t_inbox(args, context):
    result = engage.read_inbox(days=int(args.get("days") or 7),
                               limit=int(args.get("limit") or 25),
                               mailbox_id=int(args.get("mailbox_id") or 0))
    if result.get("ok"):
        result["ui"] = {"tab": "mail", "inbox": result.get("messages") or []}
    return result


def t_refer(args, context):
    if not args.get("confirm"):
        return {"ok": False, "needs_confirmation": True,
                "error": "Ask the person to confirm the handover first."}
    offer = _offer(args.get("offer") or context.get("offer") or "")
    if not offer:
        return {"ok": False, "error": "Pick an offer first."}
    return refer.build(offer["id"], str(args.get("note") or ""))


def t_stats(args, context):
    open_now, note = engage.window_status()
    return {"ok": True, "stats": state.stats(),
            "window": {"open": open_now, "note": note},
            "mailboxes": engage.mailbox_usage()[:6],
            "ui": {"tab": "pipeline"}}


TOOLS = {
    "search_leads": "search the company table (offer, size, country, limit, import, qualify)",
    "read_site": "read a website and draft its profile (domain)",
    "radar": "scan one offer across the whole table (offer, size, country)",
    "hunt": "start a hunt: read sites, find and verify emails (offer, size, country, limit)",
    "hunt_status": "read a hunt's progress (job_id)",
    "mailboxes": "list mailboxes, limits and today's usage",
    "verify_emails": "check addresses or lead ids (emails, ids)",
    "list_leads": "list pipeline leads (stage, offer, q, limit)",
    "lead": "read one lead and its events (id)",
    "qualify": "rescore an offer's open leads (offer)",
    "write_email": "write an email from the examples (id, angle: Pain|Signal|Proof)",
    "compose": "compose the first email for lead ids (ids)",
    "approve": "approve qualified lead ids (ids)",
    "send_email": "send one approved email (id, confirm)",
    "send_approved": "send up to 10 approved emails (offer, limit, confirm)",
    "check_replies": "read sent mailboxes and mark replies and bounces",
    "read_inbox": "read recent inbox messages (days, limit)",
    "refer": "build the approved handover CSV (offer, confirm)",
    "stats": "pipeline counts, sending window, mailboxes",
}

_RUN = {
    "search_leads": t_search, "read_site": t_read_site, "radar": t_radar,
    "hunt": t_hunt, "hunt_status": t_hunt_status, "mailboxes": t_mailboxes,
    "verify_emails": t_verify, "list_leads": t_list_leads, "lead": t_lead,
    "qualify": t_qualify, "write_email": t_write, "compose": t_compose,
    "approve": t_approve, "send_email": t_send, "send_approved": t_send_approved,
    "check_replies": t_replies, "read_inbox": t_inbox, "refer": t_refer,
    "stats": t_stats,
}


def _parse(text_value):
    if not text_value:
        return None
    match = re.search(r"\{.*\}", text_value, re.S)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _find_offer_in(text_value):
    low = str(text_value or "").lower()
    best = None
    for row in source.offers():
        short = row["name"].split(" - ")[0].lower()
        if short and short in low:
            if best is None or len(short) > len(best[0]):
                best = (short, row)
    return best[1] if best else None


def offline(message, context):
    """A small command parser used when no LLM provider answers.

    It covers the common asks so the chat window is not dead while the provider
    is out of credits. It never sends or builds a handover without the word
    confirm in the same message.
    """
    text_value = str(message or "").strip()
    low = text_value.lower()
    context = context or {}
    offer = _find_offer_in(text_value)
    if not offer:
        name = context.get("offer") or ""
        offer = _offer(name)
    steps = []

    def done(answer, ui=None, tool="offline"):
        steps.append({"tool": tool, "ok": True, "offline": True})
        return {"ok": True, "answer": answer, "steps": steps, "ui": ui, "offline": True}

    if re.search(r"\b(hi|hello|hey|help)\b", low) and len(low) < 24:
        return done("I can search the company table, run a hunt, scan radar, verify emails, "
                    "qualify, read the inbox and show the pipeline. Try: "
                    "\"find 20 QuoteIQ leads in United States\" or \"hunt 25 micro1\".")

    if "mailbox" in low:
        boxes = engage.mailbox_usage()
        open_now, note = engage.window_status()
        return done("%d mailboxes, %d with room today. Sending window %s. %s" % (
            len(boxes), sum(1 for b in boxes if b.get("room")),
            "open" if open_now else "closed", note), {"tab": "mail", "mailboxes": boxes})

    if "inbox" in low or "read email" in low or "read mail" in low:
        result = engage.read_inbox(days=7, limit=20)
        if not result.get("ok"):
            return done(result.get("error") or "The inbox could not be read.")
        return done("%d recent messages across %d mailboxes." % (
            len(result.get("messages") or []), result.get("mailboxes") or 0),
            {"tab": "mail", "inbox": result.get("messages") or []}, "read_inbox")

    if "radar" in low:
        if not offer:
            return done("Tell me which offer to scan, for example \"radar QuoteIQ\".")
        result = radar.overview(offer["name"], context.get("size") or "",
                                context.get("country") or "")
        return done("%s: %s companies, average fit %.1f, top industry %s." % (
            offer["name"].split(" - ")[0], format(result.get("total", 0), ","),
            result.get("avg_rank") or 0,
            (result.get("industries") or [{}])[0].get("name") or "unknown"),
            {"tab": "radar", "offer": offer["name"], "radar": result}, "radar")

    if "hunt" in low:
        if not offer:
            return done("Tell me which offer to hunt, for example \"hunt 25 micro1\".")
        numbers = [int(n) for n in re.findall(r"\b(\d{1,3})\b", text_value)]
        limit = next((n for n in numbers if 5 <= n <= 60), 25)
        result = hunt.start(offer["name"], {"size": context.get("size") or "",
                                            "country": context.get("country") or ""}, limit)
        if not result.get("ok"):
            return done(result.get("error") or "The hunt did not start.")
        return done("Hunt started: %d companies, reading their sites now." % result["total"],
                    {"tab": "hunt", "offer": offer["name"], "hunt_job": result.get("job_id"),
                     "hunt_total": result.get("total")}, "hunt")

    if "verify" in low:
        items = context.get("items") or []
        emails = [item.get("email") for item in items if item.get("email")]
        if not emails:
            return done("Search some leads first, then ask me to verify them.")
        result = verify.verify_many(emails, limit=min(60, len(emails)))
        counts = {}
        for row in result:
            counts[row["status"]] = counts.get(row["status"], 0) + 1
        return done("Checked %d addresses: %s." % (
            len(result), ", ".join("%d %s" % (n, s) for s, n in counts.items())),
            {"tab": "find", "verified": result}, "verify_emails")

    if "qualify" in low:
        if not offer:
            return done("Tell me which offer to qualify, for example \"qualify QuoteIQ\".")
        result = qualify.run_offer(offer["id"])
        return done("Rescored %d leads for %s." % (result.get("rescored", 0),
                    offer["name"].split(" - ")[0]),
                    {"tab": "pipeline", "offer": offer["name"]}, "qualify")

    if "stats" in low or "pipeline" in low:
        stats = state.stats()
        return done("%d leads: %s." % (stats.get("total", 0), ", ".join(
            "%d %s" % (n, s) for s, n in stats.items()
            if s in ("found", "qualified", "approved", "engaged", "replied", "referred"))),
            {"tab": "pipeline"}, "stats")

    if re.search(r"\b(send|mail)\b", low):
        ids = [int(n) for n in re.findall(r"\b(\d{1,6})\b", text_value)]
        if "confirm" not in low or not ids:
            return done("Sending needs an explicit confirmation. Say: send confirm <lead id>.")
        result = engage.send(ids[0], None, confirm=True)
        return done(result.get("error") or "Sent to %s." % result.get("to", "the lead"),
                    {"tab": "pipeline"}, "send_email")

    if "refer" in low or "handover" in low:
        if not offer or "confirm" not in low:
            return done("A handover marks leads as referred. Say: refer confirm %s." % (
                (offer or {}).get("name", "<offer>").split(" - ")[0]))
        result = refer.build(offer["id"], "")
        return done(result.get("error") or "Handover %s with %d leads." % (
            result.get("file"), result.get("count", 0)), {"tab": "pipeline"}, "refer")

    if re.search(r"\b(find|search|leads)\b", low):
        if not offer:
            return done("Tell me which offer to search, for example \"find 20 QuoteIQ in United States\".")
        numbers = [int(n) for n in re.findall(r"\b(\d{1,3})\b", text_value)]
        limit = next((n for n in numbers if 1 <= n <= 100), 20)
        country = ""
        match = re.search(r"\bin\s+([a-z][a-z .\-]{2,40})$", low)
        if match:
            country = match.group(1).strip()
        size = "small" if "small" in low else ("mid" if "mid" in low else
                ("large" if "large" in low else context.get("size") or ""))
        result = finder.search({"offer": offer["name"], "country": country, "size": size},
                               limit=limit)
        if not result.get("ok"):
            return done(result.get("error") or "The search failed.")
        return done("%d companies match; showing %d." % (
            result["total"], len(result["items"])),
            {"tab": "find", "offer": offer["name"], "size": size, "country": country,
             "items": result["items"], "total": result["total"],
             "took": result["took_ms"]}, "search_leads")

    return None


def status():
    return llm.status()


def _chat(messages):
    return llm.chat(messages, max_tokens=900, temperature=0.2)


def run(message, history=None, context=None):
    text_value = str(message or "").strip()
    if not text_value:
        return {"ok": False, "error": "Type a message first."}
    context = context or {}

    def fallback(reason):
        local = offline(text_value, context)
        if local is None:
            return {"ok": False, "error": reason}
        local["answer"] = local["answer"] + "\n\n(Local commands: the LLM provider is offline - " + reason + ")"
        return local

    st = status()
    if not st.get("configured"):
        return fallback(st.get("error") or
                        "No LLM provider configured. Add one in Lead Studio: Settings -> LLM providers.")

    messages = [{"role": "system", "content": SYSTEM.format(
        tools="\n".join("- %s: %s" % (name, desc) for name, desc in TOOLS.items()),
        context=json.dumps(context, ensure_ascii=False)[:1200])}]
    for turn in (history or [])[-8:]:
        if not isinstance(turn, dict):
            continue
        role, content = turn.get("role"), turn.get("content")
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": str(content)[:3000]})
    messages.append({"role": "user", "content": text_value})

    steps, ui = [], None
    for _ in range(MAX_STEPS):
        try:
            reply = _chat(messages)
        except Exception as exc:  # noqa: BLE001
            if steps:
                return {"ok": False, "error": str(exc), "steps": steps, "ui": ui}
            return fallback(str(exc)[:300])
        data = _parse(reply)
        if not data:
            return {"ok": True, "answer": reply.strip()[:4000], "steps": steps, "ui": ui}
        if data.get("answer") is not None:
            return {"ok": True, "answer": str(data["answer"])[:4000], "steps": steps, "ui": ui}

        tool = str(data.get("tool") or "").strip()
        args = data.get("arguments") if isinstance(data.get("arguments"), dict) else {}
        if tool not in _RUN:
            messages.append({"role": "assistant", "content": reply[:1500]})
            messages.append({"role": "user", "content":
                             "That tool does not exist. Use one of: %s" % ", ".join(_RUN)})
            continue
        try:
            result = _RUN[tool](args, context)
        except Exception as exc:  # noqa: BLE001
            result = {"ok": False, "error": str(exc)}
        if isinstance(result, dict) and result.get("ui"):
            ui = result["ui"]
        steps.append({"tool": tool, "ok": bool(result.get("ok", True))
                      if isinstance(result, dict) else True})
        try:
            rendered = json.dumps(result, ensure_ascii=False, default=str)[:RESULT_CHARS]
        except (TypeError, ValueError):
            rendered = str(result)[:RESULT_CHARS]
        messages.append({"role": "assistant", "content": reply[:1500]})
        messages.append({"role": "user", "content": "TOOL RESULT %s: %s" % (tool, rendered)})

    return {"ok": True, "steps": steps, "ui": ui,
            "answer": "I stopped after %d tool calls. Ask me to continue." % len(steps)}
