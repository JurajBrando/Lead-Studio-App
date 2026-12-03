"""Score and stage candidates: 0-100, tier A/B/C, with reasons and blockers."""
import re

from . import source

FREE_MAIL = {
    "gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "aol.com", "icloud.com",
    "protonmail.com", "proton.me", "gmx.com", "gmx.de", "mail.com", "yandex.com",
    "yandex.ru", "seznam.cz", "centrum.cz", "zoho.com", "live.com", "msn.com",
}

SENIOR = re.compile(
    r"\b(founder|co-?founder|ceo|cto|cmo|coo|cfo|chief|owner|president|partner|"
    r"principal|head|director|vp|vice president|manager|lead|marketing|growth|"
    r"operations|revenue|sales|ecommerce|e-commerce|brand|digital|acquisition)\b", re.I)

BAD_TITLE = re.compile(r"\b(intern|assistant to|student|trainee)\b", re.I)

TIER_A = 62
TIER_B = 48
REJECT = 36


def _norm(text):
    return re.sub(r"[^a-z0-9 ]+", " ", str(text or "").lower()).strip()


def industry_match(candidate, offer):
    """How well the lead's industry matches the offer's own keyword list (0-1)."""
    industry = _norm(candidate.get("industry"))
    if not industry:
        return 0.0
    best = 0.0
    for word in offer.get("keyword_list") or []:
        word = _norm(word)
        if not word or len(word) < 3:
            continue
        if word == industry:
            return 1.0
        if word in industry or industry in word:
            best = max(best, 0.85)
        else:
            parts = set(industry.split())
            words = set(word.split())
            if len(words) > 1 and words <= parts:
                best = max(best, 0.7)
            elif len(words) == 1 and word in parts:
                best = max(best, 0.5)
    return best


def score(candidate, offer, domain_count=0):
    """Return score, tier, human reasons and blockers for one candidate."""
    reasons, blockers = [], []
    points = 0.0

    fit = max(0.0, min(1.0, float(candidate.get("fit") or 0)))
    points += fit * 30
    if fit >= 0.7:
        reasons.append("ICP fit %.2f" % fit)
    elif fit >= 0.45:
        reasons.append("partial ICP fit %.2f" % fit)

    points += max(0.0, min(1.0, float(candidate.get("pain") or 0))) * 10
    points += max(0.0, min(1.0, float(candidate.get("timing") or 0))) * 8
    points += max(0.0, min(1.0, float(candidate.get("pay") or 0))) * 7

    if candidate.get("person"):
        points += 8
        reasons.append("named contact")
    else:
        blockers.append("no named person")

    title = candidate.get("title") or ""
    if title and SENIOR.search(title):
        points += 9
        reasons.append("senior title: " + title[:48])
    elif title and BAD_TITLE.search(title):
        points -= 6
        blockers.append("junior title")

    local = candidate["email"].split("@")[0].lower()
    domain = candidate.get("domain") or source.domain_of(candidate["email"])
    if local in source.ROLE_WORDS:
        points -= 20
        blockers.append("role mailbox (%s@)" % local)
    else:
        points += 6
        reasons.append("direct mailbox")

    if domain in FREE_MAIL:
        points -= 12
        blockers.append("free email provider")

    match = industry_match(candidate, offer)
    points += match * 12
    if match >= 0.7:
        reasons.append("industry match: " + (candidate.get("industry") or "")[:40])
    elif not candidate.get("industry"):
        blockers.append("no industry")

    if candidate.get("size"):
        points += 3
        reasons.append("size %s" % candidate["size"])
    if candidate.get("country"):
        points += 2
    if candidate.get("signal"):
        points += 5
        reasons.append("signal: " + candidate["signal"][:40])
    if candidate.get("city"):
        points += 1

    if not candidate.get("company"):
        points -= 8
        blockers.append("no company name")

    raw_blockers = candidate.get("blockers")
    if isinstance(raw_blockers, str) and raw_blockers.strip():
        points -= 10
        blockers.append(raw_blockers.strip()[:120])
    elif isinstance(raw_blockers, list) and raw_blockers:
        points -= 10
        blockers.extend(str(b)[:120] for b in raw_blockers)

    if domain_count >= 3:
        points -= 8
        blockers.append("domain already has %d leads" % domain_count)

    value = int(max(0, min(100, round(points))))
    if value >= TIER_A:
        tier = "A"
    elif value >= TIER_B:
        tier = "B"
    elif value >= REJECT:
        tier = "C"
    else:
        tier = "D"
    return {"score": value, "tier": tier, "reasons": reasons, "blockers": blockers}


def apply(rows, offer, domain_counts=None):
    """Score a batch and set the stage: qualified for A/B/C, rejected for D."""
    domain_counts = dict(domain_counts or {})
    for row in rows:
        domain = row.get("domain") or source.domain_of(row["email"])
        result = score(row, offer, domain_counts.get(domain, 0))
        row["score"] = result["score"]
        row["tier"] = result["tier"]
        row["score_reasons"] = result["reasons"]
        row["blockers"] = result["blockers"]
        row["stage"] = "rejected" if result["tier"] == "D" else "qualified"
        domain_counts[domain] = domain_counts.get(domain, 0) + 1
    return rows


def run_offer(offer_id):
    """Rescore every open candidate for one offer and move it to qualified/rejected."""
    import json

    from . import state

    offer = source.offer(int(offer_id or 0))
    if not offer:
        return {"ok": False, "error": "Choose an offer first."}
    rows = state.list_candidates(stage="all", offer_id=offer["id"], limit=1000)
    counts = {}
    changed = 0
    for row in rows:
        if row["stage"] in ("engaged", "replied", "referred"):
            continue
        domain = row.get("domain") or source.domain_of(row["email"])
        result = score(row, offer, counts.get(domain, 0))
        counts[domain] = counts.get(domain, 0) + 1
        stage = "rejected" if result["tier"] == "D" else (
            "approved" if row["stage"] == "approved" else "qualified")
        state.update_candidate(row["id"], score=result["score"], tier=result["tier"],
                               score_reasons=json.dumps(result["reasons"]),
                               blockers=json.dumps(result["blockers"]), stage=stage)
        changed += 1
    return {"ok": True, "rescored": changed, "offer": offer["name"]}
