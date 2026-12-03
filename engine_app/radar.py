"""Radar over the whole company table.

One offer, one scan: how many companies fit it, where they are, which industries
and sizes carry them, what their sites run, and how many have a reachable email.
All of it comes from the 3.9M-row local table, read-only.
"""
import time

from . import finder

SIZE_BAND = """
CASE
  WHEN TRY_CAST(li_employees AS INTEGER) >= 500
    OR regexp_matches(lower(coalesce(company_size, '')), '500|1,000|5,000|10,001|large|enterprise')
    THEN 'Large (500+)'
  WHEN TRY_CAST(li_employees AS INTEGER) >= 50
    OR regexp_matches(lower(coalesce(company_size, '')), '50 to|100 to|250 to|51-200|201-500|medium')
    THEN 'Mid (50-500)'
  WHEN TRY_CAST(li_employees AS INTEGER) >= 1
    OR regexp_matches(lower(coalesce(company_size, '')), '1-10|1-50|1 to|5 to|10 to|20 to|11-50|small|startup')
    THEN 'Small (1-50)'
  ELSE 'Unknown'
END
"""


def _where(offer, size="", country=""):
    where = ["offer = ?", "ok = '1'", "domain IS NOT NULL", "domain <> ''"]
    params = [offer]
    if size:
        band = {"small": "Small (1-50)", "mid": "Mid (50-500)", "large": "Large (500+)"}.get(
            str(size).lower(), "")
        if band:
            where.append("(%s) = ?" % SIZE_BAND)
            params.append(band)
    if country:
        where.append("contains(lower(coalesce(country, '')), ?)")
        params.append(str(country).lower())
    return " AND ".join(where), params


def overview(offer, size="", country="", limit=8):
    offer = (offer or "").strip()
    if not offer:
        return {"ok": False, "error": "Pick an offer first."}
    where, params = _where(offer, size, country)
    started = time.time()
    with finder._LOCK:
        con = finder._connect()
        try:
            total, avg_rank, with_email, with_person, with_site = con.execute("""
                SELECT count(DISTINCT domain),
                       avg(TRY_CAST(rank AS DOUBLE)),
                       count(DISTINCT domain) FILTER (WHERE coalesce(email, '') <> ''),
                       count(DISTINCT domain) FILTER (WHERE coalesce(crm_name, '') <> ''
                                                       OR coalesce(li_first_name, '') <> ''),
                       count(DISTINCT domain) FILTER (WHERE coalesce(description, '') <> '')
                FROM leads WHERE %s
            """ % where, params).fetchone()

            industries = con.execute("""
                SELECT coalesce(nullif(li_industry, ''), nullif(industry, ''), 'Unknown') AS name,
                       count(DISTINCT domain) AS n,
                       avg(TRY_CAST(rank AS DOUBLE)) AS avg_rank,
                       count(DISTINCT domain) FILTER (WHERE coalesce(email, '') <> '') AS mail
                FROM leads WHERE %s
                GROUP BY name ORDER BY n DESC LIMIT ?
            """ % where, params + [limit]).fetchall()

            countries = con.execute("""
                SELECT coalesce(nullif(country, ''), 'Unknown') AS name,
                       count(DISTINCT domain) AS n,
                       avg(TRY_CAST(rank AS DOUBLE)) AS avg_rank
                FROM leads WHERE %s
                GROUP BY name ORDER BY n DESC LIMIT ?
            """ % where, params + [limit]).fetchall()

            sizes = con.execute("""
                SELECT %s AS name, count(DISTINCT domain) AS n
                FROM leads WHERE %s
                GROUP BY name ORDER BY n DESC
            """ % (SIZE_BAND, where), params).fetchall()

            tech = con.execute("""
                SELECT token, count(DISTINCT domain) AS n
                FROM (
                    SELECT domain, unnest(string_split(coalesce(technologies, ''), '|')) AS token
                    FROM leads WHERE %s
                )
                WHERE token <> ''
                GROUP BY token ORDER BY n DESC LIMIT 12
            """ % where, params).fetchall()

            titles = con.execute("""
                SELECT coalesce(nullif(crm_title, ''), nullif(title, '')) AS name,
                       count(DISTINCT domain) AS n
                FROM leads WHERE %s
                  AND coalesce(nullif(crm_title, ''), nullif(title, '')) <> ''
                  AND length(coalesce(nullif(crm_title, ''), nullif(title, ''))) < 80
                GROUP BY name ORDER BY n DESC LIMIT 12
            """ % where, params).fetchall()
        finally:
            con.close()
    took = int((time.time() - started) * 1000)

    def rows(values, with_rank=False, with_mail=False):
        out = []
        for row in values:
            entry = {"name": row[0] or "Unknown", "count": int(row[1] or 0)}
            if with_rank:
                entry["avg_rank"] = round(float(row[2] or 0), 1)
            if with_mail:
                entry["with_email"] = int(row[3] or 0)
            out.append(entry)
        return out

    total = int(total or 0)
    return {
        "ok": True,
        "offer": offer,
        "total": total,
        "avg_rank": round(float(avg_rank or 0), 1),
        "with_email": int(with_email or 0),
        "email_share": round(100.0 * (with_email or 0) / total, 1) if total else 0,
        "with_person": int(with_person or 0),
        "with_site": int(with_site or 0),
        "industries": rows(industries, True, True),
        "countries": rows(countries, True),
        "sizes": rows(sizes),
        "technologies": rows(tech),
        "titles": rows(titles),
        "took_ms": took,
        "filters": {"size": size, "country": country},
    }
