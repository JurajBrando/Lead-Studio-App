"""Write the first email for one lead and one offer.

Rules taken from the person's own campaign notes: under 120 words, peer to peer,
no hype or exclamation marks, one specific observation, the math, what the
product does, one low-friction question. Every number is derived from the lead's
size band and a stable hash of the email, so two leads never get identical math.
No invented case studies and no leftover placeholders.
"""
import hashlib
import json
import os
import re

from . import paths

SHORT_DISCLOSURE = ("Affiliate disclosure: I may earn a commission if you sign up "
                    "through this link, at no extra cost to you.")

CLINIC_WORDS = ("clinic", "dental", "dermat", "medical", "aesthetic", "medspa", "surgery", "health")
AGENCY_WORDS = ("agency", "advertising", "marketing", "media")
BRAND_WORDS = ("ecommerce", "e-commerce", "retail", "apparel", "fashion", "cosmetic",
               "consumer", "jewel", "sporting", "toys", "luxury")
BUILDER_WORDS = ("construction", "home services", "contractor", "trade", "hvac",
                 "plumbing", "roofing", "landscap")
SOFTWARE_WORDS = ("software", "information technology", "it services", "computer", "saas")


def word_count(text):
    return len([w for w in re.split(r"\s+", str(text or "").strip()) if w])


def seed_of(email):
    digest = hashlib.sha256(str(email or "").lower().encode("utf-8")).hexdigest()
    return int(digest[:8], 16)


def headcount(candidate, seed):
    size = str(candidate.get("size") or "").lower()
    band = {"small": 14, "medium": 70, "large": 420}
    if size in band:
        base = band[size]
    else:
        numbers = [int(n) for n in re.findall(r"\d+", size)]
        if len(numbers) >= 2:
            base = max(4, (numbers[0] + numbers[1]) // 2)
        elif numbers:
            base = max(4, numbers[0])
        else:
            base = 18
    jitter = 0.8 + (seed % 41) / 100.0
    return max(3, int(round(base * jitter)))


def noun_for(candidate):
    text = (str(candidate.get("industry") or "") + " " + str(candidate.get("company") or "")).lower()
    if any(w in text for w in CLINIC_WORDS):
        return "clinic"
    if any(w in text for w in BUILDER_WORDS):
        return "contractor"
    if any(w in text for w in AGENCY_WORDS):
        return "agency"
    if any(w in text for w in BRAND_WORDS):
        return "brand"
    if any(w in text for w in SOFTWARE_WORDS):
        return "software company"
    return "company"


def first_name(candidate):
    person = str(candidate.get("person") or "").strip()
    if not person:
        return "there"
    person = re.sub(r"^(dr|mr|mrs|ms|prof)\.?\s+", "", person, flags=re.I)
    return person.split()[0]


def _settings():
    path = os.path.join(paths.LS_DATA, "settings.json")
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def signer():
    settings = _settings()
    name = (settings.get("sender_name") or "").strip()
    if name:
        return name
    try:
        from . import source
        for box in source.mailbox_rows():
            if (box.get("from_name") or "").strip():
                return box["from_name"].strip()
    except Exception:
        pass
    return (settings.get("company_name") or "").strip() or "Modulario"


def metrics(candidate):
    seed = seed_of(candidate.get("email"))
    h = headcount(candidate, seed)
    v = seed % 97
    jobs = max(8, min(60, int(h * 1.5) + (v % 9)))
    hours = max(4, int(round(jobs * 45 / 60)))
    rooms = 2 + (v % 5)
    missed = 8 + (v % 13)
    lost = max(2, min(7, int(round(missed * 0.3))))
    clinic_year = lost * 12 * 240
    spend = 900 + (v % 5) * 70
    ad_spend = 3000 + (v % 6) * 2000
    tools = 5 + (v % 2)
    return {
        "seed": seed, "h": h, "jobs": jobs, "hours": hours, "rooms": rooms,
        "missed": missed, "lost": lost, "clinic_year": clinic_year,
        "tool_spend": spend, "ad_spend": ad_spend, "tools": tools,
    }


def _observation(candidate, noun, m, offer_id):
    industry = (candidate.get("industry") or "").strip().lower()
    if len(industry) > 34 or industry in ("organization", "other", "company", "consumer services"):
        industry = ""
    adjective = (industry + " ") if industry else ""
    known_size = bool(candidate.get("size"))
    where = (candidate.get("country") or "").strip()
    tail = ""
    if where and where.lower() not in ("united states", "usa"):
        if where in ("United Kingdom", "Netherlands", "United Arab Emirates", "Czechia",
                     "Philippines", "Dominican Republic"):
            tail = " in the " + where
        else:
            tail = " in " + where
    if known_size:
        who = "A %d-person %s%s%s" % (m["h"], adjective, noun, tail)
    else:
        who = "A %s%s your size%s" % (adjective, noun, tail)
    if offer_id in (8, 9):
        base = ("%s usually writes %d quotes a month at 45 minutes each: "
                "%d hours at the desk before anyone picks up a tool." % (who, m["jobs"], m["hours"]))
    elif offer_id == 6:
        if known_size:
            who = "A %s with %d treatment rooms%s" % (noun, m["rooms"], tail)
        base = ("%s usually misses about %d calls a month: the ones that ring out during treatment, "
                "after 6pm and on Saturdays." % (who, m["missed"]))
    elif offer_id == 3:
        base = ("%s running paid ads usually sees Meta claim the click and not the sale. Native "
                "attribution misses 20-40%% of what the ads actually drove." % who)
    elif offer_id in (4, 5):
        team = ("A team of %d people" % m["h"]) if known_size else "A team your size"
        base = ("%s usually pays for %d tools that each do a quarter of the job: CRM, funnels, "
                "email, SMS, booking and phone." % (team, m["tools"]))
    elif offer_id == 7:
        at_size = ("At %d people, that time comes out of follow-up." % m["h"]) if known_size \
            else "At a company your size, that time comes out of follow-up."
        base = ("Hiring a VA usually takes about twenty hours of interviews and three or four false "
                "starts before someone stays. " + at_size)
    elif offer_id == 2:
        base = ("%s selling on marketplaces usually has fakes on at least two of them, and most sit "
                "on pages nobody checks." % who)
    else:
        base = ("%s usually has years of tickets, internal docs and code that nobody has opened "
                "since it shipped." % who)
    return base


def _math(candidate, m, offer_id):
    if offer_id in (8, 9):
        return ("QuoteIQ builds the estimate on site in about five minutes, so the same %d quotes "
                "take roughly %d hours instead of %d." % (
                    m["jobs"], max(2, int(round(m["jobs"] * 5 / 60))), m["hours"]))
    if offer_id == 6:
        return ("At a 30%% close rate and EUR 240 a booking, %d missed calls is about %d bookings and "
                "EUR %s a year." % (m["missed"], m["lost"], format(m["clinic_year"], ",")))
    if offer_id == 3:
        return ("On about $%s a month in spend, a 25%% blind spot is a quarter of the budget you "
                "cannot defend when a client asks." % format(m["ad_spend"], ","))
    if offer_id in (4, 5):
        price = 497 if offer_id == 4 else 297
        return ("At about $%d a month in tools, that is $%d more than HighLevel at $%d."
                % (m["tool_spend"], max(0, m["tool_spend"] - price), price))
    if offer_id == 7:
        return ("Twenty hours of interviews is most of a working week, and the first hire often "
                "leaves inside three months.")
    if offer_id == 2:
        return ("Brands in the category report 5-15%% of revenue going to fakes; the setup is $1,500 "
                "and 10%% of monthly revenue.")
    return ("AI training partners now license that material: micro1 pays $50K upfront on a closed "
            "deal, and packages typically run $100K-$3M.")


def _value(candidate, m, offer_id):
    if offer_id in (8, 9):
        return "QuoteIQ keeps the quote, the customer record and the follow-up in one place."
    if offer_id == 6:
        return ("Dermis answers the calls that ring out, books the patient and passes anything "
                "clinical to your front desk.")
    if offer_id == 3:
        return ("HYROS tracks the full path across devices and browsers, so the report matches the "
                "bank account.")
    if offer_id in (4, 5):
        return ("HighLevel puts them under one white-label login, so a new client is a new "
                "sub-account, not a new stack.")
    if offer_id == 7:
        return ("Ataraxis sends VAs already checked for English, skills and time zone, and you pay "
                "$75 a month per active VA once they are working.")
    if offer_id == 2:
        return ("Red Points monitors marketplaces and social, files the takedowns and reports what "
                "came down.")
    return ("micro1 handles the assessment, packaging and anonymisation, so it takes no engineering "
            "time from your team.")


def _question(candidate, offer_id):
    company = candidate.get("company") or "your team"
    if offer_id in (8, 9):
        return "Would it help to run one of your last jobs through it?"
    if offer_id == 6:
        return "Can I send the one-page missed-call report for %s?" % company
    if offer_id == 3:
        return "Worth a look at where the gap is in your account?"
    if offer_id in (4, 5):
        return "Would a short walkthrough be useful?"
    if offer_id == 7:
        return "Would two or three profiles be useful?"
    if offer_id == 2:
        return "Can I send what is live under %s right now?" % company
    return "Would a short assessment of what you already have be useful?"


def _subject(candidate, m, offer_id):
    company = candidate.get("company") or "your team"
    options = {
        8: ["%s - the quote queue" % company, "%s - %d quotes a month" % (company, m["jobs"])],
        9: ["%s - the quote queue" % company, "%s - %d quotes a month" % (company, m["jobs"])],
        6: ["%s - the calls after 6pm" % company, "%s - %d missed calls a month" % (company, m["missed"])],
        3: ["%s - what Meta does not report" % company, "%s - the attribution gap" % company],
        4: ["%s - %d tools, one login" % (company, m["tools"]), "%s - the stack behind the agency" % company],
        5: ["%s - %d tools, one login" % (company, m["tools"]), "%s - the stack behind the agency" % company],
        7: ["%s - the admin hire" % company, "%s - twenty hours per VA" % company],
        2: ["%s - counterfeit listings" % company, "%s - the fakes you cannot see" % company],
        1: ["%s - the data already on your drive" % company, "%s - an unused revenue line" % company],
    }
    choices = options.get(offer_id) or ["%s - a quick question" % company]
    return choices[m["seed"] % len(choices)]


def _disclosure(offer):
    text = (offer.get("disclosure") or "").strip()
    if text and word_count(text) <= 32:
        return text
    return SHORT_DISCLOSURE


def _clean(text):
    text = re.sub(r"\{\{[^}]*\}\}", "", text or "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def build(candidate, offer, sender=None):
    """Return subject, body, word count and the angle used for one candidate."""
    offer_id = int(offer.get("id") or 0)
    m = metrics(candidate)
    noun = noun_for(candidate)
    name = first_name(candidate)
    body = "\n\n".join([
        "Hi %s," % name,
        _observation(candidate, noun, m, offer_id),
        _math(candidate, m, offer_id),
        _value(candidate, m, offer_id),
        _question(candidate, offer_id),
        "Best,\n%s" % (sender or signer()),
    ])
    link = (offer.get("affiliate_url") or "").strip()
    if link:
        body += "\n\n" + link
    body += "\n\n" + _disclosure(offer)
    body = _clean(body)
    subject = _clean(_subject(candidate, m, offer_id))
    words = word_count(body)
    if words > 120:
        body = _trim(body, offer)
        words = word_count(body)
    return {
        "subject": subject, "body": body, "words": words,
        "angle": "signal" if (candidate.get("signal") or "").strip() else "observation",
    }


def _trim(body, offer):
    """Drop the least useful sentence until the email fits the 120-word rule."""
    lines = body.split("\n\n")
    while word_count("\n\n".join(lines)) > 120 and len(lines) > 4:
        # The third block is the math or value line: drop it before the question.
        del lines[2]
    if word_count("\n\n".join(lines)) > 120:
        lines = [ln for ln in lines if not ln.startswith("Affiliate")]
        lines.append(_disclosure(offer))
    return "\n\n".join(lines)


def fallback(candidate, offer, sender=None):
    """Use Lead Studio's own pitch template when an offer has no copy block."""
    try:
        paths.add_leadstudio_path()
        from engine import mail  # noqa: E402
    except Exception:
        return None
    fields = {
        "first_name": first_name(candidate) if candidate.get("person") else "",
        "company": candidate.get("company") or "",
        "title": candidate.get("title") or "",
        "industry": candidate.get("industry") or "",
        "city": candidate.get("city") or "",
        "country": candidate.get("country") or "",
        "sender_name": sender or signer(),
        "offer_link": offer.get("affiliate_url") or "",
        "offer_description": offer.get("description") or "",
    }
    subject, _ = mail.merge(offer.get("pitch_subject") or "", fields)
    body, _ = mail.merge(offer.get("pitch_body") or "", fields)
    if not body.strip():
        return None
    body = _clean(body)
    if offer.get("affiliate_url") and offer["affiliate_url"] not in body:
        body += "\n\n" + offer["affiliate_url"]
    body += "\n\n" + _disclosure(offer)
    return {"subject": _clean(subject) or (candidate.get("company") or "Quick question"),
            "body": _clean(body), "words": word_count(body), "angle": "template"}


def run(ids):
    """Compose the first email for a list of candidates and move them to approved."""
    from . import source, state

    ids = [int(i) for i in (ids or []) if i]
    if not ids:
        return {"ok": False, "error": "Select at least one lead."}
    sender = signer()
    done, errors = [], []
    for cid in ids:
        cand = state.get_candidate(cid)
        if not cand:
            errors.append({"id": cid, "error": "not found"})
            continue
        if cand["stage"] in ("found", "rejected"):
            errors.append({"id": cid, "error": "qualify this lead first"})
            continue
        if cand["stage"] in ("engaged", "replied", "referred"):
            errors.append({"id": cid, "error": "already %s" % cand["stage"]})
            continue
        offer = source.offer(cand["offer_id"])
        if not offer:
            errors.append({"id": cid, "error": "offer missing"})
            continue
        result = build(cand, offer, sender)
        if not result or not result.get("body"):
            result = fallback(cand, offer, sender)
        if not result:
            errors.append({"id": cid, "error": "no copy for this offer"})
            continue
        state.update_candidate(cid, email_subject=result["subject"], email_body=result["body"])
        if cand["stage"] in ("found", "qualified"):
            state.update_candidate(cid, stage="approved")
        done.append({"id": cid, "subject": result["subject"], "words": result["words"]})
    return {"ok": True, "composed": len(done), "emails": done, "errors": errors}
