"""
jobspy_scraper.py - Scrapes LinkedIn, Indeed, Google Jobs, and Bayt for UAE jobs
using the python-jobspy library.

Usage:
    python jobspy_scraper.py          # scrape and upsert to Supabase
    python jobspy_scraper.py --dry    # scrape and print, no DB write
"""

import sys
import time
import random
from datetime import datetime, timezone

from jobspy import scrape_jobs
from common import normalize_job, upsert_jobs, logger, is_relevant_tech_job, is_strict_uae_job, clean_string

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
SEARCH_TERMS = [
    # --- AI & Automation (Primary Focus) ---
    "AI engineer",
    "generative AI engineer",
    "machine learning engineer",
    "data scientist",
    "LLM engineer",
    "computer vision engineer",
    "MLOps engineer",
    "data engineer",
    "NLP engineer",
    "AI solutions architect",
    "AI researcher",
    "AI specialist",
    "prompt engineer",
    "RAG engineer",
    # --- Software, Cloud, Data, Support & Enterprise IT (High-Volume UAE Roles) ---
    "software engineer",
    "senior software engineer",
    "full stack developer",
    "DevOps engineer",
    "cloud engineer",
    "cloud architect",
    "backend developer",
    "frontend developer",
    "python developer",
    "java developer",
    ".net developer",
    "react developer",
    "flutter developer",
    "mobile developer",
    "QA engineer",
    "test automation engineer",
    "cybersecurity engineer",
    "cybersecurity analyst",
    "network engineer",
    "system administrator",
    "IT support engineer",
    "IT specialist",
    "data analyst",
    "Power BI developer",
    "SAP consultant",
    "Oracle developer",
    "Salesforce developer",
    "UI UX designer",
    "IT project manager",
    "scrum master",
    "tech lead",
    "solutions architect",
    # --- Product & Business Analysis ---
    "business analyst",
    "product manager",
    "product owner",
    # --- High-Demand UAE Non-IT Roles ---
    "accountant",
    "senior accountant",
    "accounts payable",
    "financial analyst",
    "auditor",
    "HR manager",
    "HR executive",
    "recruiter",
    "document controller",
    "office administrator",
    "customer service",
    "receptionist",
    "sales executive",
    "business development manager",
    "real estate agent",
    "store manager",
    "digital marketing",
    "graphic designer",
    "supply chain",
    "logistics coordinator",
    "procurement officer",
    "warehouse supervisor",
    "civil engineer",
    "MEP engineer",
    "quantity surveyor",
    "safety officer",
    "facilities manager",
    "registered nurse",
    "pharmacist",
    "operations manager",
    "hotel manager",
    "teacher",
]

NON_IT_TERMS = {
    "accountant", "senior accountant", "accounts payable", "financial analyst", "auditor",
    "HR manager", "HR executive", "recruiter", "document controller", "office administrator",
    "customer service", "receptionist", "sales executive", "business development manager",
    "real estate agent", "store manager", "digital marketing", "graphic designer",
    "supply chain", "logistics coordinator", "procurement officer", "warehouse supervisor",
    "civil engineer", "MEP engineer", "quantity surveyor", "safety officer",
    "facilities manager", "registered nurse", "pharmacist", "operations manager",
    "hotel manager", "teacher",
}

LOCATIONS = [
    "UAE", "Dubai", "Abu Dhabi", "Sharjah"
]

# Sites supported by JobSpy for UAE ('google' removed as it returns 0 UAE jobs and slows runs)
SITES = ["indeed", "linkedin", "bayt"]

HOURS_OLD = 72          # jobs posted in the last 3 days (matches 3-day DB cleanup)
RESULTS_PER_QUERY = 25  # per site per search term for higher IT & Non-IT volume
MAX_RUNTIME_SECONDS = 42 * 60  # graceful stop at 42m so cleanup & resources always finish before 60m limit


# ---------------------------------------------------------------------------
# Scrape one search term + location combo
# ---------------------------------------------------------------------------
def scrape_combo(search_term: str, location: str) -> list[dict]:
    """Run JobSpy for one search_term/location pair. Returns normalized jobs."""
    jobs_out = []
    
    for site in SITES:
        # Bayt ignores minor emirate queries and returns global listings; query it only on UAE/Dubai/Abu Dhabi
        if site == "bayt" and location not in ("UAE", "Dubai", "Abu Dhabi"):
            continue
        try:
            logger.info(f"  JobSpy [{site}]: '{search_term}' in '{location}'")
            df = scrape_jobs(
                site_name=[site],
                search_term=search_term,
                location=location,
                results_wanted=RESULTS_PER_QUERY,
                hours_old=HOURS_OLD,
                country_indeed="United Arab Emirates",
                fetch_description=True,    # fetch full job descriptions from LinkedIn/Indeed/Bayt
                verbose=0,
            )

            if df is None or df.empty:
                logger.info(f"    -> 0 results from {site}")
                continue

            logger.info(f"    -> {len(df)} results from {site}")

            for _, row in df.iterrows():
                title = str(row.get("title", "")).strip()
                company = str(row.get("company", "")).strip()
                if not title or not company or title == "nan" or company == "nan":
                    continue

                # Build location string
                city = str(row.get("city", "")).strip()
                state = str(row.get("state", "")).strip()
                country = str(row.get("country", "")).strip()
                loc_parts = [p for p in [city, state] if p and p != "nan"]
                loc = ", ".join(loc_parts) if loc_parts else location

                # Reject if JobSpy explicitly reports a non-UAE country
                if country and country.lower() not in ("nan", "none", "", "united arab emirates", "uae", "ae"):
                    logger.info(f"    -> Rejecting non-UAE country ({country}): {title} @ {company}")
                    continue

                # Determine source from site column
                row_site = str(row.get("site", "")).strip().lower()
                source_map = {
                    "indeed": "indeed",
                    "linkedin": "linkedin",
                    "google": "google",
                    "zip_recruiter": "indeed",   # fallback
                    "bayt": "bayt",
                }
                source = source_map.get(row_site, site)

                # URL
                job_url = str(row.get("job_url", "")).strip()
                if not job_url or job_url == "nan":
                    continue

                # Apply URL: use job_url_direct if present (direct employer link)
                apply_url = str(row.get("job_url_direct", "")).strip()
                if not apply_url or apply_url == "nan":
                    apply_url = job_url

                # Posted date
                posted_at = None
                date_posted = row.get("date_posted")
                if date_posted is not None and str(date_posted) != "nan" and str(date_posted) != "NaT":
                    try:
                        if hasattr(date_posted, "isoformat"):
                            date_str = date_posted.isoformat()
                        else:
                            date_str = str(date_posted).strip()

                        # Detect date-only values
                        today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                        is_date_only = ('T' not in date_str) or date_str.endswith("T00:00:00") or date_str.endswith("00:00:00+00:00")

                        if is_date_only and date_str[:10] == today_str:
                            posted_at = datetime.now(timezone.utc).isoformat()
                        elif is_date_only:
                            posted_at = date_str[:10] + "T12:00:00+00:00"
                        else:
                            posted_at = date_str
                    except Exception:
                        posted_at = None

                # Description
                desc = str(row.get("description", "")).strip()
                if desc == "nan":
                    desc = None

                if not is_relevant_tech_job(title, desc or ""):
                    continue

                if not is_strict_uae_job(loc, job_url, apply_url, title):
                    logger.info(f"    -> Rejecting non-UAE job: {title} @ {company} [{loc}] [{job_url}]")
                    continue

                job = normalize_job(
                    title=title,
                    company=company,
                    location=loc,
                    url=job_url,
                    source=source,
                    description=desc,
                    posted_at=posted_at,
                    apply_url=apply_url,
                )
                jobs_out.append(job)

        except Exception as e:
            logger.error(f"  JobSpy error for '{search_term}' in '{location}' on {site}: {e}")

    return jobs_out


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------
def run(dry_run: bool = False) -> dict:
    """Run all JobSpy scrapes with incremental upserts and a 42-min graceful time guard."""
    start_time = time.time()
    all_jobs = []
    pending_upsert = []
    seen_hashes = set()
    total_upserted = 0

    for term in SEARCH_TERMS:
        if time.time() - start_time >= MAX_RUNTIME_SECONDS:
            logger.warning("Reached 42-minute time guard; stopping JobSpy loop gracefully so cleanup can run.")
            break
        target_locs = ["UAE", "Dubai"] if term in NON_IT_TERMS else LOCATIONS
        for loc in target_locs:
            if time.time() - start_time >= MAX_RUNTIME_SECONDS:
                break
            combo_jobs = scrape_combo(term, loc)
            for job in combo_jobs:
                if job["job_hash"] not in seen_hashes:
                    seen_hashes.add(job["job_hash"])
                    all_jobs.append(job)
                    pending_upsert.append(job)

            # Incremental flush every 50 jobs so progress is never lost
            if not dry_run and len(pending_upsert) >= 50:
                total_upserted += upsert_jobs(pending_upsert)
                logger.info(f"  Incremental flush: {total_upserted} jobs upserted so far.")
                pending_upsert.clear()

            # Polite delay: 1-2 seconds between queries
            delay = random.uniform(1, 2)
            logger.info(f"  Sleeping {delay:.1f}s...")
            time.sleep(delay)

    # Flush remaining jobs
    if not dry_run and pending_upsert:
        total_upserted += upsert_jobs(pending_upsert)
        pending_upsert.clear()

    # Count per source
    counts = {}
    for j in all_jobs:
        counts[j["source"]] = counts.get(j["source"], 0) + 1

    logger.info(f"JobSpy totals (deduplicated): {len(all_jobs)} jobs")
    for src, cnt in sorted(counts.items()):
        logger.info(f"  {src}: {cnt}")

    if dry_run:
        logger.info("DRY RUN - not writing to database.")
        for j in all_jobs[:5]:
            logger.info(f"  Sample: {j['title']} @ {j['company']} [{j['source']}]")
    else:
        logger.info(f"Upserted {total_upserted} total jobs to Supabase.")

    return counts


if __name__ == "__main__":
    dry = "--dry" in sys.argv
    run(dry_run=dry)
