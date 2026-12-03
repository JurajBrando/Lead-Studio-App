"""The writing examples from the first Outbox app, rebuilt for real leads.

Eight offers, three angles each (Pain, Signal, Proof). The numbers are estimated
from the lead's headcount, so the copy reads like a specific email instead of a
template with the name swapped in.
"""
import re

from . import compose, state

ORDER = ("quoteiq", "dermis", "hyros", "highlevel", "ataraxis", "red points",
         "micro1", "modulario")


def _int(value, default=0):
    digits = re.sub(r"[^0-9]", "", str(value or ""))
    return int(digits) if digits else default


def _key(offer):
    low = str(offer or "").lower()
    for key in ORDER:
        if key in low:
            return key
    return "quoteiq"


def _money(value):
    return "$%s" % format(int(round(value)), ",d")


def _article(employees):
    return "a" if employees < 100 else "a"


def _size_adj(employees):
    if employees < 15:
        return "small"
    if employees < 60:
        return "growing"
    if employees < 300:
        return "mid-sized"
    return "larger"


def metrics(candidate):
    employees = _int(candidate.get("size"), 0) or _int(candidate.get("company_size"), 0) or 20
    jobs = max(8, employees * 4)
    hours = round(jobs * 45 / 60)
    missed = max(6, employees * 2)
    lost = round(missed * 0.3)
    clinic_year = lost * 12 * 240
    spend = employees * 35
    save = max(200, spend - 497)
    revenue = employees * 4000
    brand_loss = round(revenue * 0.1)
    brand_year = brand_loss * 12
    sheets = max(3, employees // 40 + 3)
    hours_week = max(5, employees // 20 + 4)
    referrals = max(2, employees // 8)
    avg_client = 2500
    return {
        "employees": employees,
        "jobs": jobs,
        "hours": hours,
        "missed": missed,
        "lost": lost,
        "clinic_year": clinic_year,
        "spend": spend,
        "save": save,
        "revenue": revenue,
        "brand_loss": brand_loss,
        "brand_year": brand_year,
        "sheets": sheets,
        "hours_week": hours_week,
        "hours_month": hours_week * 4,
        "referrals": referrals,
        "commission": round(referrals * avg_client * 0.4),
    }


def _ctx(candidate):
    m = metrics(candidate)
    company = (candidate.get("company") or candidate.get("domain") or "your company").strip()
    city = (candidate.get("city") or candidate.get("country") or "your city").strip()
    industry = (candidate.get("industry") or "company").strip().lower()
    signal = (candidate.get("signal") or candidate.get("reason") or "").strip().rstrip(".")
    low = signal.lower()
    if "no signal" in low:
        signal = ""
    elif low.startswith("their site"):
        tail = signal.split("say", 1)[-1].strip().strip('"').strip("'")
        signal = ("your site mentions " + tail) if tail else ""
    elif signal and not low.startswith(("you", "we", "i ", "our", "your")):
        signal = "%s %s" % (company, signal)
    return {
        "company": company,
        "city": city,
        "industry": industry,
        "signal": signal,
        "person": compose.first_name(candidate),
        "m": m,
        "size": _size_adj(m["employees"]),
        "article": _article(m["employees"]),
    }


def _blocks():
    return {
        "quoteiq": {
            "subject": {
                "Pain": lambda c: "The quote queue at %s" % c["company"],
                "Signal": lambda c: "%s quotes a month at %s" % (c["m"]["jobs"], c["company"]),
                "Proof": lambda c: "The faster reply at %s" % c["company"],
            },
            "open": {
                "Pain": lambda c: "A %s %s %s in %s usually has one person writing quotes and a queue behind them. At %s jobs a month and 45 minutes each, that is %s hours of admin before anyone picks up a tool." % (
                    c["size"], c["industry"], "company", c["city"], c["m"]["jobs"], c["m"]["hours"]),
                "Signal": lambda c: "Saw that %s. For a %s %s company, that usually means the quote queue is growing faster than the office can clear it." % (
                    c["signal"] or "your team is busy", c["size"], c["industry"]),
                "Proof": lambda c: "A %s %s %s in %s usually loses the job to whoever quotes first, not whoever quotes best. One contractor your size went from 45 minutes a quote to five and stopped losing the ones that came in after 5pm." % (
                    c["size"], c["industry"], "company", c["city"]),
            },
            "value": {
                "Pain": lambda c: "QuoteIQ builds the estimate on site in about five minutes, so the quote goes out before the drive home.",
                "Signal": lambda c: "QuoteIQ turns each of those %s monthly quotes into a five-minute job on site instead of 45 minutes at the desk - about %s hours back a month." % (
                    c["m"]["jobs"], c["m"]["hours"]),
                "Proof": lambda c: "At %s jobs a month, that is %s hours back, and the quote is in the customer's inbox the same day." % (
                    c["m"]["jobs"], c["m"]["hours"]),
            },
            "cta": {
                "Pain": lambda c: "Would it help to run one of your last jobs through it?",
                "Signal": lambda c: "Worth a look at how it would fit your crew?",
                "Proof": lambda c: "Open to a short demo?",
            },
        },
        "dermis": {
            "subject": {
                "Pain": lambda c: "The calls after 6pm at %s" % c["company"],
                "Signal": lambda c: "%s missed calls at %s" % (c["m"]["missed"], c["company"]),
                "Proof": lambda c: "The after-hours bookings at %s" % c["company"],
            },
            "open": {
                "Pain": lambda c: "A %s %s usually misses about %s calls a month: the ones that ring out during treatment, after 6pm, and on Saturdays. At a 30%% close rate and $240 a booking, that is %s bookings and about %s a year." % (
                    c["size"], c["industry"], c["m"]["missed"], c["m"]["lost"], _money(c["m"]["clinic_year"])),
                "Signal": lambda c: "Saw that %s. For a %s %s, that usually means the front desk is carrying more call volume than it can answer." % (
                    c["signal"] or "your calendar is full", c["size"], c["industry"]),
                "Proof": lambda c: "A %s %s in %s usually loses its after-hours calls to whoever answers first. A clinic group your size was sending about %s calls a month to voicemail before they put an AI receptionist on the line." % (
                    c["size"], c["industry"], c["city"], c["m"]["missed"]),
            },
            "value": {
                "Pain": lambda c: "Dermis answers those calls, books the patient, and hands the rest to your front desk.",
                "Signal": lambda c: "Dermis picks up the calls that ring out, books the patient, and passes anything clinical to staff. At a 30%% close rate, %s missed calls a month is %s bookings, or about %s a year." % (
                    c["m"]["missed"], c["m"]["lost"], _money(c["m"]["clinic_year"])),
                "Proof": lambda c: "They recovered roughly %s bookings a month without adding front-desk hours - about %s a year at $240 a booking." % (
                    c["m"]["lost"], _money(c["m"]["clinic_year"])),
            },
            "cta": {
                "Pain": lambda c: "Can I send the one-page missed-call report?",
                "Signal": lambda c: "Would the missed-call numbers for %s be useful?" % c["company"],
                "Proof": lambda c: "Worth a look at the numbers for %s?" % c["company"],
            },
        },
        "hyros": {
            "subject": {
                "Pain": lambda c: "What Meta does not report at %s" % c["company"],
                "Signal": lambda c: "The reporting gap at %s" % c["company"],
                "Proof": lambda c: "What the report misses at %s" % c["company"],
            },
            "open": {
                "Pain": lambda c: "At %s, a retainer that came from Meta and one that came from a repeat purchase look the same in the report. Native attribution usually misses 20-40%% of the sales an ad actually drove, which is the gap a client asks about when the spend goes up." % c["company"],
                "Signal": lambda c: "Saw that %s. That usually means more spend to track, and more places for the report to miss a sale." % (c["signal"] or "you are scaling paid media"),
                "Proof": lambda c: "A %s %s in %s usually has enough clients to see the gap between Meta's report and the bank account. One agency your size added HYROS to their client reporting and found 28%% more attributed sales in the first month." % (
                    c["size"], c["industry"], c["city"]),
            },
            "value": {
                "Pain": lambda c: "HYROS tracks the full path across devices and browsers, so the report shows what the ad actually closed. Partners earn 40%% lifetime; %s referrals at $2,500 a month is about %s recurring." % (
                    c["m"]["referrals"], _money(c["m"]["commission"])),
                "Signal": lambda c: "HYROS closes the gap between what Meta reports and what actually closed. Partners earn 40%% lifetime; for %s, %s referrals at $2,500 a month is roughly %s recurring." % (
                    c["company"], c["m"]["referrals"], _money(c["m"]["commission"])),
                "Proof": lambda c: "They now sell it as a retainer add-on. The terms are 40%% lifetime; %s referrals is about %s a month recurring." % (
                    c["m"]["referrals"], _money(c["m"]["commission"])),
            },
            "cta": {
                "Pain": lambda c: "Would a demo of the tracking be useful?",
                "Signal": lambda c: "Open to seeing how the tracking works?",
                "Proof": lambda c: "Worth a look?",
            },
        },
        "highlevel": {
            "subject": {
                "Pain": lambda c: "Six logins at %s" % c["company"],
                "Signal": lambda c: "One login at %s" % c["company"],
                "Proof": lambda c: "The tool stack at %s" % c["company"],
            },
            "open": {
                "Pain": lambda c: "An agency with %s people usually pays for six tools that each do a quarter of the job: CRM, funnels, email, SMS, booking, and phone. At about %s a month, that is %s more than HighLevel Pro at $497." % (
                    c["m"]["employees"], _money(c["m"]["spend"]), _money(c["m"]["save"])),
                "Signal": lambda c: "Saw that %s. Adding clients usually adds another tool before it adds another person." % (c["signal"] or "you are growing the client list"),
                "Proof": lambda c: "A %s %s in %s usually has five or six tools doing one job. One agency your size moved six of them into a single white-label account and cut about %s a month." % (
                    c["size"], c["industry"], c["city"], _money(c["m"]["save"])),
            },
            "value": {
                "Pain": lambda c: "HighLevel puts all six under one white-label login.",
                "Signal": lambda c: "HighLevel puts CRM, funnels, email, SMS, booking, and phone under one login, white-labelled to the agency. At %s a month in tools, the saving is around %s." % (
                    _money(c["m"]["spend"]), _money(c["m"]["save"])),
                "Proof": lambda c: "At %s a month, %s is in the same range." % (
                    _money(c["m"]["spend"]), c["company"]),
            },
            "cta": {
                "Pain": lambda c: "Would a short walkthrough be useful?",
                "Signal": lambda c: "Open to a 15-minute walkthrough?",
                "Proof": lambda c: "Can I show you the setup?",
            },
        },
        "ataraxis": {
            "subject": {
                "Pain": lambda c: "Twenty hours per VA at %s" % c["company"],
                "Signal": lambda c: "The follow-up load at %s" % c["company"],
                "Proof": lambda c: "The VA hire at %s" % c["company"],
            },
            "open": {
                "Pain": lambda c: "Hiring a VA usually costs about twenty hours of interviews and three false starts before someone stays. In a %s-person %s, that time comes out of follow-up." % (
                    c["m"]["employees"], c["industry"]),
                "Signal": lambda c: "Saw that %s. In an office with %s people, that usually lands on whoever is already doing follow-up." % (
                    c["signal"] or "the team is stretched", c["m"]["employees"]),
                "Proof": lambda c: "A %s %s in %s usually has more follow-up than people. One team your size stopped hiring VAs themselves and took one from Ataraxis when the listing load spiked." % (
                    c["size"], c["industry"], c["city"]),
            },
            "value": {
                "Pain": lambda c: "Ataraxis sends VAs already checked for English, skills, and time zone, at $75 a month per active VA - paid only once they are working.",
                "Signal": lambda c: "Ataraxis places VAs who have been checked for English, skills, and time zone. One hire takes about two hours instead of twenty, at $75 a month per active VA.",
                "Proof": lambda c: "No interviews, no three bad hires first, and $75 a month per active VA.",
            },
            "cta": {
                "Pain": lambda c: "Would two or three profiles be useful?",
                "Signal": lambda c: "Worth a look at who is available?",
                "Proof": lambda c: "Would you like two or three profiles?",
            },
        },
        "red points": {
            "subject": {
                "Pain": lambda c: "Counterfeit listings for %s" % c["company"],
                "Signal": lambda c: "The new listings at %s" % c["company"],
                "Proof": lambda c: "The fakes under %s" % c["company"],
            },
            "open": {
                "Pain": lambda c: "A DTC brand at roughly %s a month usually has fakes on at least two marketplaces, and most sit on the pages nobody checks. At the conservative 10%%, that is about %s a year." % (
                    _money(c["m"]["revenue"]), _money(c["m"]["brand_year"])),
                "Signal": lambda c: "Saw that %s. More products and more channels usually mean more listings to watch, and fakes follow whatever sells." % (
                    c["signal"] or "you launched new products"),
                "Proof": lambda c: "A DTC brand at roughly %s a month usually has fakes on two marketplaces it is not watching. A skincare brand your size was losing about %s a month before it automated takedowns." % (
                    _money(c["m"]["revenue"]), _money(c["m"]["brand_loss"])),
            },
            "value": {
                "Pain": lambda c: "Red Points finds the listings, files the takedowns, and reports what came down.",
                "Signal": lambda c: "Red Points monitors marketplaces and social, files the takedowns, and reports what was removed. At about %s a month in sales, 10%% lost to fakes is %s a year." % (
                    _money(c["m"]["revenue"]), _money(c["m"]["brand_year"])),
                "Proof": lambda c: "Most of it was on pages they had never checked.",
            },
            "cta": {
                "Pain": lambda c: "Can I send what is live under %s right now?" % c["company"],
                "Signal": lambda c: "Can I send the current exposure?",
                "Proof": lambda c: "Open to a 15-minute look at the listings?",
            },
        },
        "micro1": {
            "subject": {
                "Pain": lambda c: "The support history at %s" % c["company"],
                "Signal": lambda c: "The data behind %s" % c["company"],
                "Proof": lambda c: "$50K upfront at %s" % c["company"],
            },
            "open": {
                "Pain": lambda c: "A %s %s usually has years of tickets, internal docs, and code nobody has opened since it shipped. That archive has a buyer now: AI training partners license it, and micro1 pays $50K upfront on a closed deal, typically $100K-$3M." % (
                    c["size"], c["industry"]),
                "Signal": lambda c: "Saw that %s. For a %s %s company, that usually means the team has more history than systems to use it." % (
                    c["signal"] or "your platform has grown", c["size"], c["industry"]),
                "Proof": lambda c: "A %s %s in %s usually has enough history to qualify. A 90-person software company I worked with licensed three years of theirs; the deal closed at $400K, with $50K paid upfront and no engineering time from their team." % (
                    c["size"], c["industry"], c["city"]),
            },
            "value": {
                "Pain": lambda c: "No engineering work on your side, and the data is anonymized before it leaves.",
                "Signal": lambda c: "micro1 licenses that kind of data to AI training partners. The payout is $50K upfront on a closed deal, and the data is anonymized before it leaves.",
                "Proof": lambda c: "Yours may be in the same range.",
            },
            "cta": {
                "Pain": lambda c: "Worth 15 minutes to see whether yours qualifies?",
                "Signal": lambda c: "Open to checking whether yours qualifies?",
                "Proof": lambda c: "Worth a short assessment?",
            },
        },
        "modulario": {
            "subject": {
                "Pain": lambda c: "One order, %s spreadsheets at %s" % (c["m"]["sheets"], c["company"]),
                "Signal": lambda c: "The order trail at %s" % c["company"],
                "Proof": lambda c: "One order record at %s" % c["company"],
            },
            "open": {
                "Pain": lambda c: "A %s %s usually reconciles the same order in purchasing, production, and dispatch, each in its own sheet. That is about %s hours a week spent matching rows that should already agree." % (
                    c["size"], c["industry"], c["m"]["hours_week"]),
                "Signal": lambda c: "Saw that %s. For a %s %s company, that usually means every new line adds a spreadsheet before it adds a system." % (
                    c["signal"] or "you are adding capacity", c["size"], c["industry"]),
                "Proof": lambda c: "A %s %s in %s usually reconciles the same order in three places. A fabrication shop your size was doing it across %s spreadsheets every morning." % (
                    c["size"], c["industry"], c["city"], c["m"]["sheets"]),
            },
            "value": {
                "Pain": lambda c: "Modulario puts one order record across those steps without replacing the ERP.",
                "Signal": lambda c: "Modulario connects the existing tools so one order has one status. At %s spreadsheets and %s people, the reconciliation load is typically %s hours a month." % (
                    c["m"]["sheets"], c["m"]["employees"], c["m"]["hours_month"]),
                "Proof": lambda c: "One order record cut that to about %s hours a week and stopped the duplicate entries." % c["m"]["hours_week"],
            },
            "cta": {
                "Pain": lambda c: "Worth walking through one order end to end?",
                "Signal": lambda c: "Open to walking through one order?",
                "Proof": lambda c: "Can I show you what that looks like?",
            },
        },
    }


def preview(candidate, angle="Pain", offer_name=""):
    if not candidate:
        return {"ok": False, "error": "Pick a lead first."}
    angle = angle if angle in ("Pain", "Signal", "Proof") else "Pain"
    key = _key(offer_name or candidate.get("offer") or "")
    block = _blocks().get(key) or _blocks()["quoteiq"]
    ctx = _ctx(candidate)
    if angle == "Signal" and not ctx["signal"]:
        angle = "Pain"
    subject = block["subject"][angle](ctx)
    body = "Hi %s,\n\n%s\n\n%s\n\n%s\n\n- %s" % (
        ctx["person"], block["open"][angle](ctx), block["value"][angle](ctx),
        block["cta"][angle](ctx), compose.signer())
    return {
        "ok": True, "subject": subject, "body": body, "angle": angle,
        "words": len(body.split()), "offer": offer_name or candidate.get("offer") or "",
        "candidate_id": candidate.get("id"),
    }


def for_candidate(candidate_id, angle="Pain"):
    candidate = state.get_candidate(int(candidate_id or 0))
    if not candidate:
        return {"ok": False, "error": "That lead is not in the pipeline yet."}
    offer = None
    from . import source
    offer = source.offer(candidate.get("offer_id") or 0)
    return preview(candidate, angle, (offer or {}).get("name") or "")
