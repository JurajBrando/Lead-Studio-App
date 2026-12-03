# Company data for LeadStudio (DuckDB)

Self-contained DuckDB built from `M:\Emails\B2B Outreach` plus the Hugging Face
`OpenDataFoundation/opendata` company registry. Nothing here writes to
`leadstudio.db`; point DuckDB or any LLM SQL tool at this file instead.

## Files

| File | Size | Contents |
|---|---|---|
| `M:\Emails\B2B Outreach\leadstudio_companies.duckdb` | 4.3 GB | companies, work contacts, open-data enrichment |
| `M:\Emails\B2B Outreach\companies_0..2.parquet` | 1.4 GB | original source, unchanged |
| `M:\Emails\B2B Outreach\work_contacts_0.parquet` | 292 MB | original source, unchanged |

## Tables

### `company` - 33,530,598 rows, 31,943,385 distinct domains

| Column | Notes |
|---|---|
| `company_id` | source id (text) |
| `bq_id` | joins to `opendata_company`; filled on 10,629,487 rows |
| `company_name` | |
| `domain` | lowercased, the join key to leads and contacts |
| `industry` | LinkedIn-style categories |
| `company_type` | private 25.0M, public 1.37M, nonprofit 1.17M, educational 474k, government_agency 119k, null 8.26M |
| `company_size` | 1-10 (20.1M), 11-50 (5.3M), 51-200 (1.67M), 201-500 (614k), 501-1000 (190k), 1001-5000 (155k), 5001-10000 (35k), 10001+ (56k), null 5.4M |
| `city`, `state` | |
| `country_code` | US 13.5M, null 22.9M, a few hundred others |

2,853,250 source rows had no domain and were dropped.

### `work_contact` - 4,845,945 rows, 579,192 distinct employer domains

`work_email`, `person_id`, `company_id`, `full_name`, `first_name`, `last_name`,
`linkedin_profile`, `executive_indicator`, `contact_state`, `contact_country`,
`company_name`, `employer_domain`, `industry`, `company_size`, `company_city`,
`company_state`, `company_country`, `match_method`, `email_source`, `profile_joined`

Every row has a distinct work email and a LinkedIn profile. The table is
self-contained: `industry`, `company_size`, `company_city`, `company_state` and
`company_country` are already on each contact, so no join is needed to filter it.

### `opendata_company` - 12,912,035 rows

Hugging Face registry, filtered to the `bq_id`s that exist locally: every local
`bq_id` matched. Adds `bq_company_legal_name`, `bq_website`,
`bq_company_linkedin_url`, `bq_company_crunchbase_url`, `pitchbook_id`, full
address (`address1_line_1`, `city`, `state`, `zip5`, `country_code2`), `bq_cik`,
`bq_company_lei`, `bq_ticker`.

What it actually added:
- LinkedIn URLs for **5,701,034** companies (local had none)
- legal names, addresses, CIK / LEI / ticker identifiers
- **no** country where the local `country_code` was empty (local was already filled for 99.99% of `bq_id` rows)

## Views

- `v_company_full` - `company` left-joined to `opendata_company` on `bq_id`.
- `v_company_domain` - one row per domain (31,943,385 rows), keeping the
  best-filled row when a domain appears more than once.

Query the tables directly. `company`, `work_contact` and `v_company_full` answer
in about a second; `v_company_domain` aggregates first, so it costs about 5 s.

## Join keys

```
leads.email domain  =  company.domain            -- lower(substr(email, instr(email,'@')+1))
company.bq_id       =  opendata_company.bq_id
work_contact.employer_domain = v_company_domain.domain
```

## Example

```sql
SELECT domain, company_name, industry, company_size, country_code
FROM v_company_domain
WHERE company_size IN ('51-200','201-500','501-1000','1001-5000','5001-10000','10001+')
  AND industry = 'software development'
LIMIT 20;
```

2,715,241 companies have 51+ employees.

## Caveats

- No secondary indexes. DuckDB scans are columnar: filtering 33.5M companies by
  industry and size takes about 0.1 s, a single-domain lookup about 1 s.
- 1,587,213 companies share a domain with another company row (33,530,598 rows
  over 31,943,385 domains). Use `v_company_domain` when you need one row per
  domain, otherwise joins on `domain` will repeat rows.
- `country_code` is US-or-null. Do not treat null as "not US" without checking.
- The Hugging Face registry maps a `bq_id` to the parent record, so a local brand
  row can carry the parent company's address, ticker and city.
- Work emails and personal LinkedIn profiles are personal data; GDPR applies to
  any resale or cold outreach.
