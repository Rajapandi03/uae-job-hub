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
CORE_TERMS = [
    # Broad umbrella queries guaranteeing full IT, AI, Product, Finance, HR, Sales, Engineering & Healthcare coverage every run
    "AI engineer",
    "machine learning engineer",
    "data scientist",
    "software engineer",
    "full stack developer",
    "backend developer",
    "frontend developer",
    "DevOps engineer",
    "cybersecurity",
    "data analyst",
    "business analyst",
    "product manager",
    "QA engineer",
    "accountant",
    "HR",
    "sales executive",
    "digital marketing",
    "civil engineer",
    "supply chain",
    "registered nurse",
]

SEARCH_TERMS = CORE_TERMS + [
    # --- AI & Automation Specialized ---
    "generative AI engineer",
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
    # --- Software, Cloud, Data, Support & Enterprise IT ---
    "senior software engineer",
    "cloud engineer",
    "cloud architect",
    "python developer",
    "java developer",
    ".net developer",
    "react developer",
    "flutter developer",
    "mobile developer",
    "test automation engineer",
    "cybersecurity analyst",
    "network engineer",
    "system administrator",
    "IT support engineer",
    "IT specialist",
    "Power BI developer",
    "SAP consultant",
    "Oracle developer",
    "Salesforce developer",
    "UI UX designer",
    "IT project manager",
    "scrum master",
    "tech lead",
    "solutions architect",
    "product owner",
    # --- High-Demand UAE Non-IT Specialized ---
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
    "business development manager",
    "real estate agent",
    "store manager",
    "graphic designer",
    "logistics coordinator",
    "procurement officer",
    "warehouse supervisor",
    "MEP engineer",
    "quantity surveyor",
    "safety officer",
    "facilities manager",
    "pharmacist",
    "operations manager",
    "hotel manager",
    "teacher",
]

NON_IT_TERMS = {
    "accountant", "senior accountant", "accounts payable", "financial analyst", "auditor",
    "HR", "HR manager", "HR executive", "recruiter", "document controller", "office administrator",
    "customer service", "receptionist", "sales executive", "business development manager",
    "real estate agent", "store manager", "digital marketing", "graphic designer",
    "supply chain", "logistics coordinator", "procurement officer", "warehouse supervisor",
    "civil engineer", "MEP engineer", "quantity surveyor", "safety officer",
    "facilities manager", "registered nurse", "pharmacist", "operations manager",
    "hotel manager", "teacher",
}

LOCATIONS = [
    "UAE", "Dubai", "Abu Dhabi"
]

# Sites supported by JobSpy for UAE ('google' removed as it returns 0 UAE jobs and slows runs)
SITES = ["indeed", "linkedin", "bayt"]

HOURS_OLD = 96          # jobs posted in the last 4 days (pairs cleanly with 7-day DB retention)
RESULTS_PER_QUERY = 25  # per site per search term for higher IT & Non-IT volume
MAX_RUNTIME_SECONDS = 40 * 60  # graceful stop at 40m so Phase 2-4 always finish before 60m limit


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
    """Run core umbrella queries + rotating specialized wave within the 40-min time budget."""
    start_time = time.time()
    all_jobs = []
    pending_upsert = []
    seen_hashes = set()
    total_upserted = 0

    # Every run starts with CORE_TERMS across all categories, then executes 1 of 3 specialized waves
    specialized = [t for t in SEARCH_TERMS if t not in CORE_TERMS]
    wave_idx = datetime.now(timezone.utc).hour % 3
    wave_terms = [t for idx, t in enumerate(specialized) if idx % 3 == wave_idx]
    active_terms = CORE_TERMS + wave_terms
    logger.info(f"JobSpy plan: {len(CORE_TERMS)} core terms + {len(wave_terms)} wave-{wave_idx} terms = {len(active_terms)} queries")

    for term in active_terms:
        if time.time() - start_time >= MAX_RUNTIME_SECONDS:
            logger.warning("Reached 40-minute time guard; stopping JobSpy loop gracefully so cleanup can run.")
            break
        # Core terms query whole UAE directly (fastest broad sweep); specialized waves cover UAE & Dubai
        if term in CORE_TERMS:
            target_locs = ["UAE"]
        elif term in NON_IT_TERMS:
            target_locs = ["UAE", "Dubai"]
        else:
            target_locs = LOCATIONS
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

            # Polite delay: 0.6-1.2 seconds between queries
            time.sleep(random.uniform(0.6, 1.2))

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
