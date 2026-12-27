"""
career_pages.py - Phase 3: Direct UAE employer career pages via public ATS JSON APIs
(Greenhouse, Lever, SmartRecruiters). No headless browser or paid LLM needed.

Usage:
    python career_pages.py          # scrape and upsert
    python career_pages.py --dry    # dry run
"""

import html
import re
import sys

import requests
from bs4 import BeautifulSoup

from common import is_relevant_tech_job, is_strict_uae_job, logger, normalize_job, upsert_jobs

UAE_LOC_RE = re.compile(
    r"\b(uae|united\s*arab\s*emirates|dubai|abu\s*dhabi|sharjah|ajman|"
    r"ras\s*al[\s\-]?khaimah|fujairah|umm\s*al[\s\-]?quwain|al\s*ain|difc|adgm)\b",
    re.I,
)

GREENHOUSE_BOARDS = [
    ("Bybit", "bybit"),
    ("Binance", "binance"),
    ("Careem", "careem"),
    ("Scale AI", "scaleai"),
    ("OKX", "okx"),
    ("Databricks", "databricks"),
]

LEVER_BOARDS = [
    ("Binance", "binance"),
]

SMARTRECRUITERS_BOARDS = [
    ("Delivery Hero / Talabat", "DeliveryHero"),
]


def _clean_html(raw_html: str) -> str:
    if not raw_html:
        return ""
    return BeautifulSoup(html.unescape(raw_html), "html.parser").get_text("\n", strip=True)


def _fetch_greenhouse(company: str, slug: str) -> list[dict]:
    jobs = []
    try:
        r = requests.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true", timeout=12)
        if r.status_code != 200:
            return jobs
        for item in r.json().get("jobs", []):
            title = (item.get("title") or "").strip()
            loc = ((item.get("location") or {}).get("name") or "").strip()
            url = (item.get("absolute_url") or "").strip()
            if not (title and url and UAE_LOC_RE.search(f"{title} {loc}")):
                continue
            desc = _clean_html(item.get("content") or "")
            if not is_relevant_tech_job(title, desc):
                continue
            if not is_strict_uae_job(loc or "UAE", url, url, title):
                continue
            posted = item.get("updated_at") or None
            jobs.append(
                normalize_job(
                    title=title,
                    company=company,
                    location=loc or "UAE",
                    url=url,
                    apply_url=url,
                    source="career_page",
                    description=desc,
                    posted_at=posted,
                )
            )
    except Exception as e:
        logger.warning(f"  Greenhouse [{company}] err: {e}")
    return jobs


def _fetch_lever(company: str, slug: str) -> list[dict]:
    jobs = []
    try:
        r = requests.get(f"https://api.lever.co/v0/postings/{slug}?mode=json", timeout=12)
        if r.status_code != 200:
            return jobs
        for item in r.json():
            title = (item.get("text") or "").strip()
            cats = item.get("categories") or {}
            loc = (cats.get("location") or "").strip()
            url = (item.get("hostedUrl") or "").strip()
            if not (title and url and UAE_LOC_RE.search(f"{title} {loc}")):
                continue
            desc = (item.get("descriptionPlain") or "").strip() or _clean_html(item.get("description") or "")
            if not is_relevant_tech_job(title, desc):
                continue
            if not is_strict_uae_job(loc or "UAE", url, url, title):
                continue
            jobs.append(
                normalize_job(
                    title=title,
                    company=company,
                    location=loc or "UAE",
                    url=url,
                    apply_url=(item.get("applyUrl") or url).strip(),
                    source="career_page",
                    description=desc,
                )
            )
    except Exception as e:
        logger.warning(f"  Lever [{company}] err: {e}")
    return jobs


def _fetch_smartrecruiters(company: str, slug: str) -> list[dict]:
    jobs = []
    try:
        r = requests.get(
            f"https://api.smartrecruiters.com/v1/companies/{slug}/postings",
            params={"country": "ae", "limit": 100},
            timeout=12,
        )
        if r.status_code != 200:
            return jobs
        for item in r.json().get("content", []):
            title = (item.get("name") or "").strip()
            loc_obj = item.get("location") or {}
            city = (loc_obj.get("city") or "").strip()
            country = (loc_obj.get("country") or "").strip().lower()
            loc = f"{city}, UAE" if city else "UAE"
            if country and country != "ae":
                continue
            pid = item.get("id")
            if not (title and pid):
                continue
            url = f"https://jobs.smartrecruiters.com/{slug}/{pid}"
            if not is_relevant_tech_job(title, ""):
                continue
            if not is_strict_uae_job(loc, url, url, title):
                continue
            jobs.append(
                normalize_job(
                    title=title,
                    company=company,
                    location=loc,
                    url=url,
                    apply_url=url,
                    source="career_page",
                    description=None,
                    posted_at=item.get("releasedDate") or None,
                )
            )
    except Exception as e:
        logger.warning(f"  SmartRecruiters [{company}] err: {e}")
    return jobs


def run(dry_run: bool = False) -> dict:
    """Scrape public ATS career pages for UAE roles."""
    logger.info("=== Career Pages (Public ATS APIs) ===")
    seen_hashes = set()
    all_jobs = []

    raw = []
    for cname, slug in GREENHOUSE_BOARDS:
        raw.extend(_fetch_greenhouse(cname, slug))
    for cname, slug in LEVER_BOARDS:
        raw.extend(_fetch_lever(cname, slug))
    for cname, slug in SMARTRECRUITERS_BOARDS:
        raw.extend(_fetch_smartrecruiters(cname, slug))

    for job in raw:
        if job["job_hash"] not in seen_hashes:
            seen_hashes.add(job["job_hash"])
            all_jobs.append(job)

    counts = {}
    for j in all_jobs:
        counts[j["source"]] = counts.get(j["source"], 0) + 1

    logger.info(f"Career pages totals (deduplicated): {len(all_jobs)} jobs")
    if dry_run:
        logger.info("DRY RUN - not writing to database.")
        for j in all_jobs[:8]:
            logger.info(f"  Sample: {j['title']} @ {j['company']} [{j['location']}]")
    elif all_jobs:
        upserted = upsert_jobs(all_jobs)
        logger.info(f"Upserted {upserted} career_page jobs to Supabase.")

    return counts


if __name__ == "__main__":
    dry = "--dry" in sys.argv
    run(dry_run=dry)
