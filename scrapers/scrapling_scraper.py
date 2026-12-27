"""
scrapling_scraper.py - Phase 2: Scrape Naukrigulf and GulfTalent using Scrapling and HTTP fallback.
Uses Fetcher with realistic browser headers to bypass basic bot protection.

Usage:
    python scrapling_scraper.py          # scrape and upsert
    python scrapling_scraper.py --dry    # scrape and print, no DB write
"""

import sys
import time
import random
import re
import requests
from datetime import datetime, timezone

from common import normalize_job, upsert_jobs, logger, is_relevant_tech_job, clean_string, clean_location

DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

# ---------------------------------------------------------------------------
# Naukrigulf scraper
# ---------------------------------------------------------------------------
def scrape_naukrigulf() -> list[dict]:
    """Scrape Naukrigulf UAE IT & AI jobs."""
    jobs = []
    search_terms = [
        # AI & Automation (Primary)
        "AI+engineer",
        "junior+AI+engineer",
        "AI+intern",
        "AI+developer",
        "generative+AI",
        "LLM+engineer",
        "prompt+engineer",
        "machine+learning+engineer",
        "deep+learning",
        "NLP+engineer",
        "computer+vision",
        "MLOps+engineer",
        "AI+automation",
        "RPA+developer",
        "data+scientist",
        "junior+data+scientist",
        "data+engineer",
        "data+analyst",
        "AI+architect",
        # IT Jobs (Secondary)
        "software+engineer",
        "junior+software+engineer",
        "frontend+developer",
        "backend+developer",
        "full+stack+developer",
        "python+developer",
        "java+developer",
        "cloud+engineer",
        "DevOps+engineer",
        "cybersecurity",
        "IT+support",
        "system+administrator",
        # Product & Business Analysis
        "business+analyst",
        "product+manager",
        "product+owner",
    ]

    try:
        from scrapling import Fetcher
        fetcher = Fetcher(auto_match=False)
    except Exception:
        fetcher = None

    consecutive_fails = 0
    for term in search_terms:
        try:
            url = f"https://www.naukrigulf.com/jobs-in-uae?searchQuery={term}&sort=date"
            logger.info(f"  Naukrigulf: fetching '{term}'")

            html_content = ""
            if fetcher:
                try:
                    page = fetcher.get(url, timeout=5, headers=DEFAULT_HEADERS)
                    if page and page.status == 200:
                        html_content = page.html
                except Exception as e:
                    logger.debug(f"    Scrapling fetcher error: {e}")

            if not html_content:
                try:
                    resp = requests.get(url, headers=DEFAULT_HEADERS, timeout=5)
                    if resp.status_code == 200:
                        html_content = resp.text
                except Exception as e:
                    logger.debug(f"    Direct HTTP error: {e}")

            cards_found = False
            if html_content:
                from bs4 import BeautifulSoup
                soup = BeautifulSoup(html_content, "html.parser")
                cards = soup.select(".srp-tuple, article.tuple, .tuple, .job-tuple")
                if cards:
                    cards_found = True
                    consecutive_fails = 0
                    logger.info(f"    -> {len(cards)} direct cards found")
                    for card in cards:
                        try:
                            title_el = card.select_one(".desig, .designation, h2 a, .tuple-title a")
                            company_el = card.select_one(".comp-name, .company-name, .tuple-header a, .info-org")
                            location_el = card.select_one(".loc, .location, .tuple-footer span, .info-loc")
                            link_el = card.select_one("a[href]")
                            desc_el = card.select_one(".job-desc, .tuple-desc, .job-description, .job-snippet, .content")

                            title = title_el.get_text(strip=True) if title_el else None
                            company = company_el.get_text(strip=True) if company_el else None
                            loc = location_el.get_text(strip=True) if location_el else "UAE"
                            href = link_el.get("href", "") if link_el else ""
                            desc = desc_el.get_text(strip=True) if desc_el else None

                            if not title or not company or not href:
                                continue

                            if not is_relevant_tech_job(title, desc or ""):
                                continue

                            if not href.startswith("http"):
                                href = f"https://www.naukrigulf.com{href}"

                            job = normalize_job(
                                title=title,
                                company=company,
                                location=loc,
                                url=href,
                                apply_url=href,
                                source="naukrigulf",
                                description=desc,
                            )
                            jobs.append(job)
                        except Exception:
                            continue

            if not cards_found:
                consecutive_fails += 1
                if consecutive_fails >= 3:
                    logger.warning("  Naukrigulf blocked/timed out 3 consecutive times; skipping remaining queries cleanly.")
                    break

            time.sleep(random.uniform(0.5, 1.0))

        except Exception as e:
            logger.error(f"  Naukrigulf error for '{term}': {e}")
            continue

    return jobs


# ---------------------------------------------------------------------------
# GulfTalent scraper
# ---------------------------------------------------------------------------
def scrape_gulftalent() -> list[dict]:
    """Scrape GulfTalent UAE IT & AI jobs."""
    jobs = []
    search_terms = [
        # AI & Automation (Primary) - consolidated overlapping terms
        "artificial-intelligence",
        "generative-ai",
        "machine-learning",
        "data-science",
        "data-engineer",
        "nlp-computer-vision",
        "mlops",
        # IT Jobs (Secondary)
        "software-engineer",
        "cloud-devops-engineer",
        "cybersecurity",
        "full-stack-developer",
        "python-developer",
        # Product & Business Analysis
        "business-analyst",
        "product-manager",
        "product-owner",
    ]

    try:
        from scrapling import Fetcher
        fetcher = Fetcher(auto_match=False)
    except Exception:
        fetcher = None

    consecutive_fails = 0
    for term in search_terms:
        try:
            url = f"https://www.gulftalent.com/uae/jobs/s/{term}"
            logger.info(f"  GulfTalent: fetching '{term}'")

            html_content = ""
            if fetcher:
                try:
                    page = fetcher.get(url, timeout=5, headers=DEFAULT_HEADERS)
                    if page and page.status == 200:
                        html_content = page.html
                except Exception as e:
                    logger.debug(f"    Scrapling fetcher error: {e}")

            if not html_content:
                try:
                    resp = requests.get(url, headers=DEFAULT_HEADERS, timeout=5)
                    if resp.status_code == 200:
                        html_content = resp.text
                except Exception as e:
                    logger.debug(f"    Direct HTTP error: {e}")

            cards_found = False
            if html_content:
                from bs4 import BeautifulSoup
                soup = BeautifulSoup(html_content, "html.parser")
                cards = soup.select(".job-listing, .result-item, .job-card, tr.job-row")
                if cards:
                    cards_found = True
                    consecutive_fails = 0
                    logger.info(f"    -> {len(cards)} direct cards found")
                    for card in cards:
                        try:
                            title_el = card.select_one("h2 a, .job-title a, a.title, td a")
                            company_el = card.select_one(".company, .employer, .company-name")
                            location_el = card.select_one(".location, .loc")
                            link_el = card.select_one("a[href]")
                            desc_el = card.select_one(".job-desc, .job-description, .job-snippet, .description, .content")

                            title = title_el.get_text(strip=True) if title_el else None
                            company = company_el.get_text(strip=True) if company_el else None
                            loc = location_el.get_text(strip=True) if location_el else "UAE"
                            href = link_el.get("href", "") if link_el else ""
                            desc = desc_el.get_text(strip=True) if desc_el else None

                            if not title or not company or not href:
                                continue

                            if not is_relevant_tech_job(title, desc or ""):
                                continue

                            if not href.startswith("http"):
                                href = f"https://www.gulftalent.com{href}"

                            job = normalize_job(
                                title=title,
                                company=company,
                                location=loc,
                                url=href,
                                apply_url=href,
                                source="gulftalent",
                                description=desc,
                            )
                            jobs.append(job)
                        except Exception:
                            continue

            if not cards_found:
                consecutive_fails += 1
                if consecutive_fails >= 3:
                    logger.warning("  GulfTalent blocked/returned 0 cards 3 consecutive times; skipping remaining queries cleanly.")
                    break

            time.sleep(random.uniform(0.5, 1.0))

        except Exception as e:
            logger.error(f"  GulfTalent error for '{term}': {e}")
            continue

    return jobs


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------
def run(dry_run: bool = False) -> dict:
    """Run all Scrapling-based scrapers. Returns {source: count}."""
    all_jobs = []
    seen_hashes = set()

    # Naukrigulf
    logger.info("=== Naukrigulf ===")
    try:
        naukri_jobs = scrape_naukrigulf()
        for job in naukri_jobs:
            if job["job_hash"] not in seen_hashes:
                seen_hashes.add(job["job_hash"])
                all_jobs.append(job)
    except Exception as e:
        logger.error(f"Naukrigulf scraper crashed: {e}")

    # GulfTalent
    logger.info("=== GulfTalent ===")
    try:
        gulf_jobs = scrape_gulftalent()
        for job in gulf_jobs:
            if job["job_hash"] not in seen_hashes:
                seen_hashes.add(job["job_hash"])
                all_jobs.append(job)
    except Exception as e:
        logger.error(f"GulfTalent scraper crashed: {e}")

    # Count per source
    counts = {}
    for j in all_jobs:
        counts[j["source"]] = counts.get(j["source"], 0) + 1

    logger.info(f"Scrapling totals: {len(all_jobs)} jobs")
    for src, cnt in sorted(counts.items()):
        logger.info(f"  {src}: {cnt}")

    if dry_run:
        logger.info("DRY RUN - not writing to database.")
        for j in all_jobs[:5]:
            logger.info(f"  Sample: {j['title']} @ {j['company']} [{j['source']}]")
    else:
        upserted = upsert_jobs(all_jobs)
        logger.info(f"Upserted {upserted} jobs to Supabase.")

    return counts


if __name__ == "__main__":
    dry = "--dry" in sys.argv
    run(dry_run=dry)
