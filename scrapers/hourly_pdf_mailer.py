"""
hourly_pdf_mailer.py - 24/7 Cloud Profile-Based UAE Hourly Job Scraper, Contact Enricher,
PDF Generator, and Gmail SMTP Mailer.

Reads recipient profile routing from EMAIL_PROFILES_JSON env var (GitHub Secret)
or local gitignored email_profiles.local.json. Never stores secrets or personal
recipient data in source code.

Usage:
    python hourly_pdf_mailer.py --dry          # Scrape, enrich & build PDFs locally without emailing
    python hourly_pdf_mailer.py                # Full hourly run + send emails + persist state
    python hourly_pdf_mailer.py --email x@y    # Test/run only one configured email profile
"""

import argparse
import html
import json
import os
import re
import smtplib
import ssl
import sys
import time
import unicodedata
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formatdate, make_msgid
from html import unescape as html_unescape
from urllib.parse import parse_qs, unquote, urlparse
from xml.sax.saxutils import escape

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from jobspy import scrape_jobs
from pypdf import PdfReader
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    HRFlowable,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Table,
    TableStyle,
)
from supabase import create_client

from common import html_to_text, is_relevant_tech_job, is_strict_uae_job, logger, normalize_job, upsert_jobs
from uae_company_contacts import (
    AI_HUBS_DIRECTORY,
    AUH_ECOSYSTEM_HUBS,
    BA_BFSI_HUBS_DIRECTORY,
    FITOUT_CIVIL_HUBS_DIRECTORY,
    TECH_HUBS_DIRECTORY,
    enrich_company_online,
    extract_contacts_from_text,
    lookup_company_contacts,
)

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(ROOT_DIR, ".env"))

STATE_BUCKET = "hourly-mailer-state"
STATE_BLOB = "state_v1.json"
PROFILES_BLOB = "profiles_v1.json"
MAX_INITIAL_JOBS_PER_PROFILE = 25
MAX_HOURLY_JOBS_PER_PROFILE = 50
STATE_RETENTION_DAYS = 45
GST_TZ = timezone(timedelta(hours=4), name="GST")
IST_TZ = timezone(timedelta(hours=5, minutes=30), name="IST")

HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

# ---------------------------------------------------------------------------
# Classification & Experience Patterns
# ---------------------------------------------------------------------------
PAT_NON_UAE = re.compile(
    r"\b(qatar|doha|saudi|riyadh|jeddah|neom|dammam|khobar|oman|muscat|kuwait|bahrain|manama|"
    r"egypt|cairo|jordan|amman|india|bengaluru|bangalore|mumbai|delhi|hyderabad|pakistan|karachi|"
    r"lahore|uk|london|usa|united states|new york|philippines|manila|south africa|angola|morocco|"
    r"mauritius|malaysia|kuala\s*lumpur|hong\s*kong|indonesia|jakarta|singapore|thailand|bangkok|"
    r"vietnam|taiwan|china|japan|tokyo|korea|seoul|kenya|nigeria|lagos|nairobi|ghana|canada|"
    r"toronto|germany|berlin|munich|france|paris|spain|madrid|ireland|dublin|australia|sydney)\b",
    re.I,
)
PAT_UAE = re.compile(
    r"\b(uae|united\s*arab\s*emirates|dubai|abu\s*dhabi|sharjah|ajman|ras\s*al[\s\-]?khaimah|"
    r"fujairah|umm\s*al[\s\-]?quwain|al\s*ain|difc|adgm|masdar\s*city|dubai\s*internet\s*city|"
    r"dubai\s*silicon\s*oasis|business\s*bay)\b",
    re.I,
)
PAT_ABU_DHABI = re.compile(
    r"\b(abu\s*dhabi|al\s*ain|masdar\s*city|adgm|al\s*maryah|al\s*reem|yas\s*island|"
    r"saadiyat|khalifa\s*city|mussafah|ruwais|kizad)\b",
    re.I,
)

PAT_AI_TITLE = re.compile(
    r"\b(ai|artificial\s*intelligence|machine\s*learning|ml\s*engineer|mlops|llmops|"
    r"deep\s*learning|genai|generative\s*ai|llm|large\s*language|agentic|nlp|"
    r"natural\s*language|computer\s*vision|ocr|rag|prompt\s*engineer|data\s*scientist|"
    r"robotics|voice\s*ai|copilot|ai\s*trainer|ai\s*evaluator|applied\s*ai|ai\s*agent|"
    r"ai\s*architect|ai\s*developer|ai\s*engineer|ai\s*solutions|ai\s*specialist)\b",
    re.I,
)
PAT_AI_TIER2 = re.compile(
    r"(product\s*(?:manager|owner|designer).*ai|vp[\s,]*ai|ai\s*value\s*delivery|"
    r"solution\s*advisor|security\s*engineer.*ai|ai\s*trainer|ai\s*evaluator|"
    r"ai\s*governance|ai\s*policy|ai\s*adoption|ai\s*consult|faculty.*ai|ai\s*product)",
    re.I,
)
PAT_AI_NOISE_CORE = re.compile(
    r"\b(sales\s*(?:executive|representative|manager)|"
    r"marketing\s*(?:executive|coordinator)|recruiter|hr\b|accountant|civil\s*engineer|"
    r"mechanical\s*engineer|electrical\s*engineer|nurse|pharmacist|driver|cleaner|chef|"
    r"kids\s*robotics|teacher|receptionist|customer\s*service|tutor|air\s*traffic|"
    r"office\s*assistant|office\s*boy|uae\s*national|graphic\s*designer|video\s*editor|"
    r"food\s*delivery\s*ai\s*response)\b",
    re.I,
)
PAT_AI_INTERN_NOISE = re.compile(r"\b(intern|internship|working\s*student)\b", re.I)

PAT_CRM_TITLE = re.compile(
    r"(\bcrm\b.*(?:developer|engineer|consultant|architect|specialist|programmer)|"
    r"\b(?:salesforce|dynamics\s*365|ms\s*dynamics|zoho|hubspot|odoo)\b.*(?:developer|engineer|consultant|architect))",
    re.I,
)

PAT_FS_TITLE = re.compile(
    r"(full[\s\-]*stack|fullstack|front[\s\-]*end|frontend|"
    r"software\s*(?:developer|engineer|engineering)|"
    r"web\s*(?:developer|engineer|designer|development|application\s*developer)|"
    r"\breact(?:\.?js)?\b|\bangular(?:\.?js)?\b|\bvue(?:\.?js|js)?\b|\bnext(?:\.?js|js)?\b|"
    r"\bnode(?:\.?js|js)?\b|\btypescript\b|\bjavascript\b|\bmern\b|\bmean\b|"
    r"ui[\s\/\-]*(?:ux\s*)?(?:developer|engineer)|flutter\s*(?:developer|engineer)|"
    r"react\s*native|mobile\s*(?:app\s*|and\s*web\s*)?(?:developer|engineer)|"
    r"shopify\s*(?:developer|engineer)|wordpress\s*(?:developer|engineer)|"
    r"webflow\s*(?:developer|designer)|\.net\s*(?:full[\s\-]*stack|software|web)\s*(?:developer|engineer)|"
    r"java\s*full[\s\-]*stack|application\s*(?:developer|engineer)|"
    r"php\s*(?:developer|engineer)|laravel\s*(?:developer|engineer)|python\s*(?:developer|engineer))",
    re.I,
)
PAT_FS_TIER1 = re.compile(
    r"(full[\s\-]*stack|fullstack|front[\s\-]*end|frontend|react|next\.?js|angular|vue|"
    r"node\.?js|typescript|mern|mean|flutter|react\s*native|web\s*developer|shopify|wordpress)",
    re.I,
)
PAT_FS_NOISE = re.compile(
    r"\b(intern|internship|working\s*student|sales|marketing\s*manager|digital\s*marketing|"
    r"seo\s*executive|recruiter|hr\b|accountant|civil|mechanical|electrical|nurse|pharmacist|"
    r"driver|cleaner|chef|teacher|lecturer|professor|receptionist|customer\s*service|inventory|"
    r"procurement|purchase\s*officer|tutor|embedded|firmware|game\s*developer|godot|unity|unreal|"
    r"erp\s*consultant|oracle\s*erp|sap\s*abap|devops|sre\b|qa\b|quality\s*control|qa/qc|"
    r"test\s*automation|manual\s*tester|testing\s*engineer|sdet\b|security\s*engineer|"
    r"cloud\s*security|tableau|power\s*bi|uae\s*national|project\s*coordinator|scrum\s*master|"
    r"graphic\s*designer|ui/ux\s*designer|ux\s*designer|product\s*designer|structural\s*engineer)\b",
    re.I,
)

PAT_JAVA_LEAD_TITLE = re.compile(
    r"(\bjava\b|\bspring\s*boot\b|\bj2ee\b|\bjvm\b|\btech\s*lead\b|\btechnical\s*lead\b|"
    r"\blead\s*(?:software|backend|java|engineering|platform|application|developer)\b|"
    r"\bprincipal\s*(?:software|backend|java|engineer|developer)\b|"
    r"\bstaff\s*(?:software|backend|java|engineer)\b|"
    r"\b(?:java|backend|software|solutions)\s*architect\b|"
    r"\bengineering\s*manager\b|"
    r"\b(?:senior|sr\.?)\s*(?:backend|java|software\s*engineer|software\s*developer)\b|"
    r"\bdistributed\s*systems\b|\bmicroservices\b)",
    re.I,
)
PAT_JAVA_LEAD_TIER1 = re.compile(
    r"(\bjava\b|\bspring\s*boot\b|\bj2ee\b|\btech\s*lead\b|\btechnical\s*lead\b|"
    r"\blead\s*(?:software|backend|java|engineering|platform|developer)\b|"
    r"\bprincipal\s*(?:software|backend|java|engineer)\b|\bjava\s*architect\b|"
    r"\bbackend\s*architect\b|\bengineering\s*manager\b)",
    re.I,
)
PAT_JAVA_LEAD_NOISE = re.compile(
    r"\b(intern|internship|working\s*student|fresh\s*graduate|fresher|junior|jr\.?|"
    r"front[\s\-]*end|frontend|react\.?js|angular|vue\.?js|wordpress|shopify|webflow|"
    r"ui/ux|ux\s*designer|graphic\s*designer|mobile\s*app|flutter|react\s*native|"
    r"ios\s*developer|android\s*developer|manual\s*tester|qa\s*engineer|test\s*automation|"
    r"sdet\b|power\s*bi|tableau|sales|marketing|recruiter|hr\b|civil|mechanical|electrical|"
    r"accountant|nurse|driver|cleaner|teacher|uae\s*national|support\s*specialist)\b",
    re.I,
)

PAT_BA_CORE = re.compile(
    r"\b((?:lead|senior|sr\.?|principal|staff|it|technical|data|business\s*systems?|systems?|functional|process|digital|enterprise|insurance|financial|banking|erp)?\s*"
    r"(?:business\s*analyst|business\s*data\s*analyst|technical\s*data\s*business\s*analyst|"
    r"business\s*systems?\s*analyst|systems?\s*analyst|functional\s*analyst|process\s*analyst|"
    r"integration\s*(?:senior\s*)?analyst|product\s*(?:owner\s*[/\-]\s*)?business\s*analyst)|"
    r"business\s*analyst\s*(?:lead|manager|consultant))\b",
    re.I,
)
PAT_BA_ADJ = re.compile(
    r"\b(product\s*owner|functional\s*(?:lead|consultant).*(?:erp|oracle|sap|dynamics|insurance|banking|healthcare)|"
    r"senior\s*(?:business\s*intelligence|data|bi|reporting)\s*(?:analyst|lead)|"
    r"solutions?\s*(?:analyst|architect).*(?:insurance|healthcare|banking|erp|data|integration)|"
    r"scrum\s*master\s*/\s*ba|business\s*solutions?\s*(?:partner|analyst|lead))\b",
    re.I,
)
PAT_BA_NOISE = re.compile(
    r"\b(junior|jr\.?|intern|internship|trainee|graduate|fresher|entry[\s\-]*level|"
    r"business\s*development|sales\s*executive|account\s*manager|marketing\s*analyst|seo\b|"
    r"procurement|buyer|hr\s*analyst|payroll|civil|mechanical|electrical|nurse|pharmacist|teacher|driver|chef|"
    r"cybersecurity|networking|data\s*center|data\s*entry)\b",
    re.I,
)
PAT_UAEN = re.compile(
    r"\b(uae\s*national|uaen|emirati|emiratization|emiratisation|khulasat\s*al\s*qaid|family\s*book)\b",
    re.I,
)
PAT_BA_DOMAIN_BONUS = re.compile(
    r"\b(insurance|healthcare|health\s*care|banking|bfsi|fintech|axa|aig|erp|databricks|oracle|etl|tableau|agile|scrum|brd|frd)\b",
    re.I,
)

PAT_CIVIL_QC_TITLE = re.compile(
    r"(\b(?:qa[\s/\-]*qc|qc|quality\s*control|quality\s*assurance)\s*(?:engineer|inspector|controller|manager|lead|specialist|coordinator|officer|supervisor|technician)\b|"
    r"\b(?:civil|fit[\s\-]*out|fitout|joinery|interior|architectural|material|id|mep|structural|finishing)\s*(?:qc|qa[\s/\-]*qc|quality|inspector)\b|"
    r"\b(?:qa[\s/\-]*qc|qc|civil|fit[\s\-]*out|interior|construction|engineering|e&i)\s*document\s*controller\b|"
    r"\b(?:fit[\s\-]*out|fitout|joinery|interior)\s*(?:coordinator|supervisor|project\s*engineer)\b|"
    r"\bquality\s*controller\b|\bdocument\s*controller\b)",
    re.I,
)
PAT_CIVIL_QC_TIER1 = re.compile(
    r"\b(fit[\s\-]*out|fitout|joinery|interior|millwork|architectural|civil|material\s*inspector|"
    r"finishing|snag|masonry|tiling|stone|gypsum|id\s*inspector|"
    r"(?:qa[\s/\-]*qc|qc|quality\s*control).*(?:civil|fit[\s\-]*out|fitout|interior|joinery|construction|building)|"
    r"(?:qa[\s/\-]*qc|construction|civil|fit[\s\-]*out)\s*document\s*controller)\b",
    re.I,
)
PAT_CIVIL_QC_DOMAIN = re.compile(
    r"\b(civil|fit[\s\-]*out|fitout|joinery|interior|millwork|architectural|construction|building|"
    r"contractor|contracting|mep|boq|snag|ncr|concrete|finishing|villa|real\s*estate|site\s*quality)\b",
    re.I,
)
PAT_CIVIL_QC_NOISE = re.compile(
    r"\b(software|selenium|playwright|cypress|sdet|test\s*automation|manual\s*tester|"
    r"app\s*testing|api\s*testing|cybersecurity|cloud|react|java\b|python|salesforce|"
    r"credit\s*controller|financial\s*controller|cost\s*controller|inventory\s*controller|"
    r"food\s*safety|haccp|hygiene|pest\s*control|restaurant|catering|chef|kitchen|barista|"
    r"housekeeping|laundry|hotel|automotive|car\s*inspector|vehicle\s*inspector|air\s*traffic|"
    r"nurse|doctor|pharmacist|clinical|medical|hr\s*(?:manager|executive)|recruiter|"
    r"sales\s*(?:executive|representative|manager)|telemarketer|accountant|bank\s*teller|"
    r"uae\s*national|emirati|security\s*guard|driver|cleaner)\b",
    re.I,
)

PAT_DM_TITLE = re.compile(
    r"(\bdigital\s*marketing\b|\bperformance\s*marketing\b|\bgrowth\s*marketing\b|"
    r"\bpaid\s*(?:media|social|search|ads)\b|\bmedia\s*buyer\b|\bppc\b|\bsem\b|\bseo\b|"
    r"\bsearch\s*engine\s*(?:marketing|optimization|optimisation)\b|\bgoogle\s*ads\b|\bmeta\s*ads\b|"
    r"\bsocial\s*media\s*(?:specialist|executive|coordinator|strategist|manager|marketing)\b|"
    r"\bmarketing\s*automation\b|\bemail\s*marketing\b|\baffiliate\s*marketing\b|"
    r"\be[\-\s]?commerce\s*marketing\b|\bonline\s*marketing\b|\bcontent\s*(?:and|&)\s*digital\s*marketing\b)",
    re.I,
)
PAT_DM_TIER1 = re.compile(
    r"\b(digital\s*marketing|performance\s*marketing|growth\s*marketing|"
    r"paid\s*(?:media|social|search|ads)|media\s*buyer|ppc|sem\b|seo\b|"
    r"google\s*ads|meta\s*ads|marketing\s*automation)\b",
    re.I,
)
PAT_DM_NOISE = re.compile(
    r"\b(intern|internship|working\s*student|telecaller|telesales|telemarketing|cold\s*calling|"
    r"door[\s\-]*to[\s\-]*door|field\s*sales|real\s*estate\s*(?:agent|broker)|property\s*consultant|"
    r"promoter|merchandiser|driver|cashier|waiter|receptionist|secretary|nurse|doctor|teacher|"
    r"accountant|civil|mechanical|uae\s*national|emirati|video\s*editor\s*only|graphic\s*designer\s*only)\b",
    re.I,
)

PAT_DE_TITLE = re.compile(
    r"(\bdata\s*entry\b|\bdata\s*processing\b|\bdata\s*(?:operator|clerk|typist|capturer|capture|input)\b|"
    r"\bmaster\s*data\s*(?:clerk|specialist|coordinator|executive|operator|assistant)\b|"
    r"\bcrm\s*data\s*(?:entry|specialist|operator|coordinator|executive)\b|"
    r"\bback[\s\-]*office\b|\bmis\s*executive\b|\btyping\s*clerk\b|\btypist\b|"
    r"\bfile\s*clerk\b|\bmedical\s*records\b|\badministrative\s*records\b|"
    r"\b(?:records|filing|archives?|billing|invoicing|order\s*processing)\s*(?:clerk|coordinator|executive|assistant|specialist|officer)\b|"
    r"\bdocument(?:ation)?\s*(?:controller|coordinator|executive|assistant|specialist|clerk|officer)\b|"
    r"\b(?:admin|administrative|office)\s*(?:assistant|executive|coordinator|officer|clerk|administrator|secretary)\b|"
    r"\badministrator\b)",
    re.I,
)
PAT_DE_TIER1 = re.compile(
    r"(\bdata\s*entry\b|\bdata\s*processing\b|\bdata\s*(?:operator|clerk|typist|capturer|capture|input)\b|"
    r"\bmaster\s*data\b|\bcrm\s*data\b|\bback[\s\-]*office\b|\bmis\s*executive\b|\btyping\s*clerk\b|\btypist\b|"
    r"\bfile\s*clerk\b|\bmedical\s*records\b|\badministrative\s*records\b|"
    r"\b(?:records|filing|archives?|billing|invoicing|order\s*processing)\s*(?:clerk|coordinator|executive|assistant|specialist|officer)\b)",
    re.I,
)
PAT_DE_NOISE = re.compile(
    r"\b(intern|internship|working\s*student|front\s*(?:office|desk)|"
    r"barista|chef|cook|kitchen|waiter|waitress|steward|housekeeping|"
    r"cleaner|maid|nanny|hair|salon|spa|beauty|therapist|stylist|nurse|doctor|pharmacist|dentist|"
    r"physiotherapist|veterinarian|driver|delivery|rider|security\s*guard|watchman|"
    r"telesales|telemarketing|cold\s*calling|real\s*estate\s*(?:agent|broker)|property\s*consultant|"
    r"leasing\s*(?:agent|consultant)|promoter|merchandiser|cashier|sales\s*(?:executive|representative|manager)|"
    r"business\s*development|recruiter|talent\s*acquisition|accountant|chartered\s*accountant|auditor|"
    r"software|developer|programmer|full[\s\-]*stack|devops|cloud|cybersecurity|"
    r"system\s*admin(?:istrator)?|network\s*admin(?:istrator)?|database\s*admin(?:istrator)?|"
    r"it\s*admin(?:istrator)?|linux|windows\s*server|salesforce|sap\b|oracle|azure|aws\b|"
    r"data\s*(?:scientist|engineer|architect)|data\s*center|machine\s*learning|"
    r"qa[\s/\-]*qc|fit[\s\-]*out|fitout|aconex|construction|site\s*based|"
    r"civil|mechanical|electrical|mep|structural|architect|cad|bim|revit|"
    r"uae\s*national|emirati)\b",
    re.I,
)

PAT_COMPANY_AGE = re.compile(
    r"\b(?:company|firm|organization|we\s+have|established|founded|heritage|legacy|"
    r"for\s+over|more\s+than)\s+(?:over\s+)?\d+\s*\+?\s*(?:years?|yrs?)\b",
    re.I,
)
PAT_EXP_RANGE = re.compile(r"\b(\d{1,2})\s*\+?\s*(?:to|-|–)\s*(\d{1,2})\s*\+?\s*(?:years?|yrs?)\b", re.I)
PAT_EXP_SINGLE = re.compile(
    r"(?:minimum|min\.?|at\s*least|with|requires?|having|around|approx\.?)?\s*(\d{1,2})\s*\+?\s*(?:years?|yrs?)\s*(?:of\s+)?(?:relevant\s+|industry\s+|practical\s+|hands-on\s+)?(?:experience|exp)?\b",
    re.I,
)
PAT_JUNIOR_TITLE = re.compile(r"\b(junior|jr\.?|entry[\s\-]*level|associate|graduate|early\s*career|mid[\s\-]*level)\b", re.I)
PAT_SENIOR_GUARD = re.compile(
    r"\b(principal|staff|director|vp|vice\s*president|head\s*of|chief|cto|lead|architect|senior\s*manager|senior|sr\.?)\b",
    re.I,
)
PAT_EXEC_BLOCK = re.compile(
    r"\b(principal|staff|director|vp|vice\s*president|head\s*of|chief|cto|senior\s*manager|senior|sr\.?)\b",
    re.I,
)


def nfkc(val: str) -> str:
    return unicodedata.normalize("NFKC", str(val or "")).strip()


_WINANSI_TRANS = str.maketrans({
    "\u2014": " -- ", "\u2013": "-", "\u2012": "-",
    "\u2018": "'", "\u2019": "'", "\u201a": "'",
    "\u201c": '"', "\u201d": '"', "\u201e": '"',
    "\u2022": "-", "\u25cf": "-", "\u25aa": "-", "\u25ab": "-", "\u25cb": "-",
    "\u25a0": "-", "\u25a1": "-", "\u25c6": "-", "\u25ba": "->", "\u25b8": "-",
    "\u2026": "...", "\u00a0": " ", "\u200b": "", "\u200c": "", "\u200d": "",
    "\ufeff": "", "\u2192": "->", "\u2190": "<-", "\u2265": ">=", "\u2264": "<=",
})
_PAT_NONLATIN_SCRIPT = re.compile(r"[\u3000-\u9fff\uac00-\ud7af\u0600-\u06ff\uf900-\ufaff\uff00-\uffef]")


def _is_winansi_char(ch: str) -> bool:
    code = ord(ch)
    if 0x20 <= code <= 0x7E or ch in "\r\n\t":
        return True
    if 0xA0 <= code <= 0xFF:
        return True
    try:
        ch.encode("cp1252")
        return True
    except UnicodeEncodeError:
        return False


def _pdf_safe_str(val: str) -> str:
    """Strip CJK/emoji/non-WinAnsi glyphs so Helvetica never renders black tofu squares."""
    if not val:
        return ""
    s = html_unescape(nfkc(val)).translate(_WINANSI_TRANS)
    out_lines = []
    for orig_ln in s.splitlines():
        nonlatin_cnt = len(_PAT_NONLATIN_SCRIPT.findall(orig_ln))
        cleaned = "".join(ch if _is_winansi_char(ch) else " " for ch in orig_ln)
        cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", "", cleaned)
        cleaned = re.sub(r"[ \t]+", " ", cleaned).strip()
        if nonlatin_cnt >= 4:
            latin_chars = len(re.findall(r"[A-Za-z0-9]", cleaned))
            if nonlatin_cnt > latin_chars:
                continue
        cleaned = re.sub(r"^[,;:|/]+\s*(?=\S)", "", cleaned).strip()
        cleaned = re.sub(r"^-\s*[,;:|]+\s*", "- ", cleaned).strip()
        cleaned = re.sub(r"\s*[,;:]\s*([,;:])", r"\1", cleaned).strip()
        if not cleaned:
            if out_lines and out_lines[-1] != "":
                out_lines.append("")
            continue
        if re.fullmatch(r"[,.;:!?\-\–—|/\\()\[\]{}\s]{1,6}", cleaned):
            continue
        out_lines.append(cleaned)
    while out_lines and out_lines[-1] == "":
        out_lines.pop()
    return "\n".join(out_lines)


def norm_comp(company: str) -> str:
    c = nfkc(company).lower()
    if "delivery hero" in c or "talabat" in c:
        return "delivery_hero_talabat"
    if "alpha algorithms" in c:
        return "alpha algorithms"
    if c in ("bankfab", "fab") or "first abu dhabi" in c:
        return "first abu dhabi"
    c = re.sub(r"\(.*?\)", "", c)
    c = re.sub(
        r"\b(llc|l\.l\.c\.?|inc\.?|ltd\.?|limited|fze|fzco|llp|co\.?|pjsc|ventures|group|se|"
        r"corporation|corp\.?|plc|solutions|technologies|technology|services)\b",
        "",
        c,
    )
    return re.sub(r"\s+", " ", c).strip()


def norm_title(title: str) -> str:
    t = nfkc(title).lower()
    t = re.sub(r"\s*-\s*(?:dubai|abu dhabi|uae)$", "", t)
    return re.sub(r"\s+", " ", t).strip()


def clean_url(url: str) -> str:
    if not url or str(url).strip().lower() in ("nan", "none", ""):
        return ""
    u = str(url).strip()
    if "linkedin.com/signup/cold-join" in u and "session_redirect=" in u:
        try:
            qs = parse_qs(urlparse(u).query)
            redir = qs.get("session_redirect", [""])[0]
            if redir:
                u = unquote(redir).split("?")[0]
        except Exception:
            pass
    if "linkedin.com/jobs/view/" in u:
        m = re.search(r"/view/(?:[^/?]*-)?(\d{8,12})", u)
        u = f"https://www.linkedin.com/jobs/view/{m.group(1)}" if m else u.split("?")[0]
    if "ae.indeed.com" in u:
        if u.startswith("http://"):
            u = "https://" + u[len("http://"):]
        m_jk = re.search(r"[?&]jk=([a-f0-9]+)", u, re.I) or re.search(
            r"-([a-f0-9]{16})(?:$|[/?])", u, re.I
        )
        if m_jk:
            u = f"https://ae.indeed.com/viewjob?jk={m_jk.group(1).lower()}"
    return u if u.startswith(("http://", "https://")) and " " not in u else ""


def extract_li_id(url: str) -> str:
    m = re.search(r"/view/(?:[^/?]*-)?(\d{8,12})", str(url or "")) or re.search(
        r"-(\d{8,12})(?:\?|$)", str(url or "")
    )
    return m.group(1) if m else ""


def extract_jk(url: str) -> str:
    m = re.search(r"[?&]jk=([a-f0-9]+)", str(url or ""), re.I) or re.search(
        r"-([a-f0-9]{16})(?:$|[/?])", str(url or ""), re.I
    )
    return m.group(1).lower() if m else ""


def job_identity_tokens(job: dict) -> tuple[str, str, str]:
    au = clean_url(job.get("apply_url") or "")
    u = clean_url(job.get("url") or "")
    jid = str(job.get("id") or extract_li_id(u) or extract_li_id(au) or extract_jk(au) or extract_jk(u) or "")
    best_url = (au or u).rstrip("/").lower()
    key = f"{norm_title(job.get('title', ''))}||{norm_comp(job.get('company', ''))}"
    return jid, best_url, key


def _is_candidate_title(title: str) -> bool:
    return bool(
        PAT_AI_TITLE.search(title)
        or PAT_FS_TITLE.search(title)
        or PAT_JAVA_LEAD_TITLE.search(title)
        or PAT_CRM_TITLE.search(title)
        or PAT_BA_CORE.search(title)
        or PAT_BA_ADJ.search(title)
        or PAT_CIVIL_QC_TITLE.search(title)
        or PAT_DM_TITLE.search(title)
        or PAT_DE_TITLE.search(title)
    )


def analyze_experience(title: str, description: str, max_allowed: int = 4) -> dict:
    """
    Extract realistic minimum required years of experience for experience-capped filtering.
    Unconditionally excludes executive/senior/principal/staff titles and any role
    requiring > max_allowed years in the description.
    """
    t = nfkc(title)
    if PAT_EXEC_BLOCK.search(t) or re.search(r"\blead\b", t, re.I) or (max_allowed <= 2 and re.search(r"\b(architect|manager)\b", t, re.I)):
        return {"min_years": max(6, max_allowed + 2), "exp_label": "Senior / Lead / Principal", "under_cap": False, "verified_under_cap": False}

    d_clean = PAT_COMPANY_AGE.sub(" ", nfkc(description))
    text_blob = f"{t} {d_clean}"
    candidates = []

    def _blank_span(m):
        lo, hi = int(m.group(1)), int(m.group(2))
        if 0 <= lo <= 20 and lo <= hi <= 25:
            candidates.append((lo, f"{lo}-{hi} yrs"))
        return " "

    text_no_ranges = PAT_EXP_RANGE.sub(_blank_span, text_blob)

    for m in PAT_EXP_SINGLE.finditer(text_no_ranges):
        val = int(m.group(1))
        if 0 <= val <= 20:
            candidates.append((val, f"{val}+ yrs"))

    if candidates:
        highest_req = max(c[0] for c in candidates)
        lowest_req = min(c[0] for c in candidates)
        if highest_req > max_allowed:
            hit_label = next(c[1] for c in candidates if c[0] == highest_req)
            return {"min_years": highest_req, "exp_label": hit_label, "under_cap": False, "verified_under_cap": False}
        hit_label = next(c[1] for c in candidates if c[0] == lowest_req)
        return {"min_years": lowest_req, "exp_label": hit_label, "under_cap": True, "verified_under_cap": True}

    if PAT_JUNIOR_TITLE.search(t) or re.search(r"\b(intern|internship|trainee|research\s*assistant)\b", t, re.I):
        return {"min_years": 0, "exp_label": "Junior / Entry-Level", "under_cap": True, "verified_under_cap": True}

    return {"min_years": None, "exp_label": f"Not specified (<={max_allowed}yr open)", "under_cap": True, "verified_under_cap": False}


# ---------------------------------------------------------------------------
# Multi-Source UAE Job Collectors
# ---------------------------------------------------------------------------
def is_valid_uae_record(title: str, location: str, desc: str, url: str, apply_url: str) -> bool:
    if PAT_NON_UAE.search(title) and not PAT_UAE.search(title):
        return False
    combined_loc = f"{title} {location}"
    if PAT_NON_UAE.search(combined_loc) and not PAT_UAE.search(location):
        return False
    if "uae national" in (desc or "")[:500].lower() and "only" in (desc or "")[:500].lower():
        return False
    return is_strict_uae_job(location or "UAE", url, apply_url, title)


def collect_from_supabase(sb) -> list[dict]:
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=72)).isoformat()
    rows_by_hash = {}
    for col in ("first_seen", "posted_at"):
        try:
            res = (
                sb.table("jobs")
                .select("*")
                .eq("active", True)
                .gte(col, cutoff)
                .order(col, desc=True)
                .limit(1500)
                .execute()
            )
            for row in (res.data or []):
                jh = str(row.get("job_hash") or "")
                if jh and jh not in rows_by_hash:
                    rows_by_hash[jh] = row
        except Exception as e:
            logger.warning(f"Supabase fetch ({col}) error: {e}")

    out = []
    for dj in rows_by_hash.values():
        t = nfkc(dj.get("title") or "")
        c = nfkc(dj.get("company") or "") or "Confidential Employer (UAE)"
        loc = nfkc(dj.get("location") or "UAE")
        d = nfkc(dj.get("description") or "")
        u = clean_url(dj.get("url") or "")
        au = clean_url(dj.get("apply_url") or "") or u
        if not t or not au or not is_valid_uae_record(t, loc, d, u, au):
            continue
        em, ph, wa = extract_contacts_from_text(d)
        dt = (dj.get("posted_at") or dj.get("first_seen") or "")[:10]
        out.append({
            "id": extract_li_id(u) or extract_jk(u) or str(dj.get("job_hash") or ""),
            "source": dj.get("source") or "supabase",
            "title": t,
            "company": c,
            "location": loc,
            "posted": dt or datetime.now(GST_TZ).strftime("%Y-%m-%d"),
            "url": u or au,
            "apply_url": au,
            "company_url": "",
            "description": d,
            "emails": em,
            "phones": ph,
            "whatsapp": wa,
            "recruiter": "",
            "recruiter_url": "",
            "link_status": "Supabase Index",
        })
    logger.info(f"Collected {len(out)} active 72h jobs from Supabase.")
    return out


def collect_from_ats() -> list[dict]:
    out = []
    for cname, slug in [("Bybit", "bybit"), ("OKX", "okx"), ("Tabby", "tabby"), ("Careem", "careem")]:
        try:
            r = requests.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true", timeout=8)
            if r.status_code != 200:
                continue
            for j in r.json().get("jobs", []):
                t = nfkc(j.get("title", ""))
                loc = nfkc((j.get("location") or {}).get("name", ""))
                u = clean_url(j.get("absolute_url", ""))
                dt = (j.get("updated_at") or "")[:10]
                if not (t and u and PAT_UAE.search(f"{t} {loc}")):
                    continue
                if not _is_candidate_title(t):
                    continue
                desc = nfkc(html_to_text(j.get("content", "")))
                em, ph, wa = extract_contacts_from_text(desc)
                out.append({
                    "id": str(j.get("id", "")),
                    "source": "career_page",
                    "title": t,
                    "company": cname,
                    "location": loc or "UAE",
                    "posted": dt or datetime.now(GST_TZ).strftime("%Y-%m-%d"),
                    "url": u,
                    "apply_url": u,
                    "company_url": f"https://boards.greenhouse.io/{slug}",
                    "description": desc,
                    "emails": em,
                    "phones": ph,
                    "whatsapp": wa,
                    "recruiter": "",
                    "recruiter_url": "",
                    "link_status": "LIVE_200",
                })
        except Exception:
            continue

    try:
        ra = requests.get("https://api.ashbyhq.com/posting-api/job-board/brain.co", timeout=8)
        if ra.status_code == 200:
            for j in ra.json().get("jobs", []):
                t = nfkc(j.get("title", ""))
                loc = nfkc(j.get("location", ""))
                u = clean_url(j.get("jobUrl", ""))
                dt = (j.get("publishedAt") or "")[:10]
                if t and u and PAT_UAE.search(f"{t} {loc}") and _is_candidate_title(t):
                    desc = nfkc(html_to_text(j.get("descriptionHtml", "") or j.get("descriptionPlain", "")))
                    em, ph, wa = extract_contacts_from_text(desc)
                    out.append({
                        "id": str(j.get("id", "")),
                        "source": "career_page",
                        "title": t,
                        "company": "Brain Co.",
                        "location": loc or "UAE",
                        "posted": dt or datetime.now(GST_TZ).strftime("%Y-%m-%d"),
                        "url": u,
                        "apply_url": u,
                        "company_url": "https://jobs.ashbyhq.com/brain.co",
                        "description": desc,
                        "emails": em,
                        "phones": ph,
                        "whatsapp": wa,
                        "recruiter": "",
                        "recruiter_url": "",
                        "link_status": "LIVE_200",
                    })
    except Exception:
        pass
    logger.info(f"Collected {len(out)} direct ATS jobs (Greenhouse/Ashby).")
    return out


def collect_from_linkedin_guest() -> list[dict]:
    keywords = [
        "AI Engineer",
        "Generative AI",
        "Machine Learning Engineer",
        "Data Scientist",
        "Computer Vision",
        "LLM Engineer",
        "Full Stack Developer",
        "Frontend Developer",
        "Software Engineer",
        "Software Developer",
        "Java Developer",
        "Tech Lead",
        "Senior Backend Developer",
        "CRM Developer",
        "Salesforce Developer",
        "Junior AI Engineer",
        "AI Intern",
        "Lead Business Analyst",
        "Senior Business Analyst",
        "Technical Business Analyst",
        "Civil QC Inspector",
        "QA QC Engineer Civil",
        "Fit Out Quality Control",
        "Joinery QC Inspector",
        "Material Inspector",
        "QA QC Document Controller",
        "Digital Marketing Specialist",
        "Performance Marketing Specialist",
        "SEO Specialist",
        "Social Media Specialist",
        "Digital Marketing Executive",
        "Data Entry Operator",
        "Data Entry Clerk",
        "Back Office Executive",
        "Data Processing",
        "Administrative Assistant",
        "Office Assistant",
        "Document Controller",
    ]
    seen = {}
    for kw in keywords:
        for attempt in range(3):
            try:
                r = requests.get(
                    "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search",
                    params={
                        "keywords": kw,
                        "location": "United Arab Emirates",
                        "f_TPR": "r86400",
                        "start": 0,
                    },
                    headers=HTTP_HEADERS,
                    timeout=12,
                )
                if r.status_code == 429:
                    time.sleep(4 + attempt * 4)
                    continue
                if r.status_code != 200 or not r.text.strip():
                    break
                soup = BeautifulSoup(r.text, "html.parser")
                for card in soup.select("li"):
                    a = card.select_one("a.base-card__full-link")
                    href = a.get("href", "") if a else ""
                    m_id = re.search(r"-(\d+)\?", href) or re.search(r"/view/(\d+)", href)
                    jid = m_id.group(1) if m_id else ""
                    if not jid or jid in seen:
                        continue
                    t_el = card.select_one("h3.base-search-card__title")
                    co_el = card.select_one("h4.base-search-card__subtitle")
                    loc_el = card.select_one("span.job-search-card__location")
                    dt_el = card.select_one("time")
                    title = nfkc(t_el.get_text(strip=True)) if t_el else ""
                    company = nfkc(co_el.get_text(strip=True)) if co_el else "Confidential Employer (UAE)"
                    loc = nfkc(loc_el.get_text(strip=True)) if loc_el else "UAE"
                    posted_dt = (dt_el.get("datetime", "") if dt_el else "")[:10]
                    jurl = f"https://www.linkedin.com/jobs/view/{jid}"
                    if not title or not is_valid_uae_record(title, loc, "", jurl, jurl):
                        continue
                    if not _is_candidate_title(title):
                        continue
                    seen[jid] = {
                        "id": jid,
                        "source": "linkedin",
                        "title": title,
                        "company": company,
                        "location": loc,
                        "posted": posted_dt or datetime.now(GST_TZ).strftime("%Y-%m-%d"),
                        "url": jurl,
                        "apply_url": jurl,
                        "company_url": "",
                        "description": "",
                        "emails": [],
                        "phones": [],
                        "whatsapp": [],
                        "recruiter": "",
                        "recruiter_url": "",
                        "link_status": "",
                    }
                break
            except Exception:
                break
        time.sleep(1.0)
    logger.info(f"Collected {len(seen)} unique 24h jobs from LinkedIn Guest API.")
    return list(seen.values())


def collect_from_jobspy(max_seconds: int = 340) -> list[dict]:
    queries = [
        ("indeed", "United Arab Emirates", "AI engineer"),
        ("indeed", "United Arab Emirates", "machine learning"),
        ("indeed", "United Arab Emirates", "generative AI"),
        ("indeed", "United Arab Emirates", "data scientist"),
        ("indeed", "United Arab Emirates", "full stack developer"),
        ("indeed", "United Arab Emirates", "frontend developer"),
        ("indeed", "United Arab Emirates", "software engineer"),
        ("indeed", "United Arab Emirates", "java developer"),
        ("indeed", "United Arab Emirates", "tech lead"),
        ("indeed", "United Arab Emirates", "CRM developer"),
        ("indeed", "United Arab Emirates", "junior AI engineer"),
        ("indeed", "United Arab Emirates", "senior business analyst"),
        ("indeed", "United Arab Emirates", "business analyst"),
        ("indeed", "United Arab Emirates", "QA QC civil"),
        ("indeed", "United Arab Emirates", "fit out inspector"),
        ("indeed", "United Arab Emirates", "quality controller civil"),
        ("indeed", "United Arab Emirates", "joinery QC"),
        ("indeed", "United Arab Emirates", "QA QC document controller"),
        ("indeed", "United Arab Emirates", "digital marketing specialist"),
        ("indeed", "United Arab Emirates", "performance marketing"),
        ("indeed", "United Arab Emirates", "SEO specialist"),
        ("indeed", "United Arab Emirates", "social media marketing"),
        ("indeed", "United Arab Emirates", "data entry"),
        ("indeed", "United Arab Emirates", "back office executive"),
        ("indeed", "United Arab Emirates", "administrative assistant"),
        ("indeed", "United Arab Emirates", "document controller"),
        ("bayt", "UAE", "AI engineer"),
        ("bayt", "UAE", "data scientist"),
        ("bayt", "UAE", "full stack developer"),
        ("bayt", "UAE", "software engineer"),
        ("bayt", "UAE", "java developer"),
        ("bayt", "UAE", "CRM developer"),
        ("bayt", "UAE", "business analyst"),
        ("bayt", "UAE", "QA QC civil"),
        ("bayt", "UAE", "fit out quality"),
        ("bayt", "UAE", "document controller"),
        ("bayt", "UAE", "digital marketing specialist"),
        ("bayt", "UAE", "SEO specialist"),
        ("bayt", "UAE", "data entry"),
        ("bayt", "UAE", "back office"),
        ("bayt", "UAE", "admin assistant"),
    ]
    out = []
    t0 = time.time()
    for site, loc_q, term in queries:
        if time.time() - t0 >= max_seconds:
            logger.warning("JobSpy hourly budget reached; continuing with collected rows.")
            break
        try:
            df = scrape_jobs(
                site_name=[site],
                search_term=term,
                location=loc_q,
                results_wanted=20,
                hours_old=24,
                country_indeed="United Arab Emirates",
                fetch_description=True,
                verbose=0,
            )
            if df is None or df.empty:
                continue
            for _, row in df.iterrows():
                title = nfkc(row.get("title", ""))
                company = nfkc(row.get("company", ""))
                if not title or title.lower() == "nan":
                    continue
                if not company or company.lower() == "nan":
                    company = "Confidential Employer (UAE)"
                country = nfkc(row.get("country", ""))
                if country and country.lower() not in ("nan", "none", "", "united arab emirates", "uae", "ae"):
                    continue
                city = nfkc(row.get("city", ""))
                state = nfkc(row.get("state", ""))
                loc_s = ", ".join(p for p in (city, state) if p and p.lower() != "nan") or "UAE"
                desc = nfkc(row.get("description", ""))
                if desc.lower() == "nan":
                    desc = ""
                jurl = clean_url(row.get("job_url", ""))
                durl = clean_url(row.get("job_url_direct", "")) or jurl
                if not durl or not is_valid_uae_record(title, loc_s, desc, jurl, durl):
                    continue
                if not _is_candidate_title(title):
                    continue
                dt = nfkc(row.get("date_posted", ""))[:10]
                if dt.lower() == "nan":
                    dt = ""
                em, ph, wa = extract_contacts_from_text(desc)
                out.append({
                    "id": extract_jk(durl) or extract_jk(jurl) or "",
                    "source": site,
                    "title": title,
                    "company": company,
                    "location": loc_s,
                    "posted": dt or datetime.now(GST_TZ).strftime("%Y-%m-%d"),
                    "url": jurl or durl,
                    "apply_url": durl,
                    "company_url": clean_url(row.get("company_url_direct", "") or row.get("company_url", "")),
                    "description": desc,
                    "emails": em,
                    "phones": ph,
                    "whatsapp": wa,
                    "recruiter": "",
                    "recruiter_url": "",
                    "link_status": "Live ViewJob" if "indeed.com" in durl else "Live Portal",
                })
        except Exception as e:
            logger.warning(f"JobSpy [{site}] '{term}' err: {e}")
        time.sleep(0.5)
    logger.info(f"Collected {len(out)} 24h jobs from JobSpy (Indeed/Bayt).")
    return out


def merge_jobs(items: list[dict]) -> list[dict]:
    merged = {}
    jk_map, li_map = {}, {}
    for item in items:
        t = nfkc(item.get("title", ""))
        c = nfkc(item.get("company", ""))
        if not t:
            continue
        au = clean_url(item.get("apply_url", ""))
        u = clean_url(item.get("url", "")) or au
        if not (u or au):
            continue
        item["url"] = u
        item["apply_url"] = au or u
        jk = extract_jk(u) or extract_jk(au)
        lid = extract_li_id(u) or extract_li_id(au)
        key = (norm_title(t), norm_comp(c))
        if jk and jk in jk_map:
            key = jk_map[jk]
        elif lid and lid in li_map:
            key = li_map[lid]
        if jk:
            jk_map[jk] = key
        if lid:
            li_map[lid] = key

        if key not in merged:
            merged[key] = dict(item)
        else:
            cur = merged[key]
            if "confidential" in cur["company"].lower() and "confidential" not in c.lower():
                cur["company"] = c
            srcs = [s.strip() for s in (cur["source"] + "," + item["source"]).split(",") if s.strip()]
            cur["source"] = ", ".join(dict.fromkeys(srcs))
            if len(item.get("description", "")) > len(cur.get("description", "")):
                cur["description"] = item["description"]
            if au and "linkedin.com" in cur["apply_url"] and "linkedin.com" not in au:
                cur["apply_url"] = au
            for fld in ("emails", "phones", "whatsapp"):
                cur[fld] = sorted(set((cur.get(fld) or []) + (item.get(fld) or [])))
            for fld in ("recruiter", "recruiter_url", "company_url"):
                if not cur.get(fld) and item.get(fld):
                    cur[fld] = item[fld]
            if (item.get("posted") or "") > (cur.get("posted") or ""):
                cur["posted"] = item["posted"]
    return list(merged.values())


# ---------------------------------------------------------------------------
# Profile Matching, Priority Scoring & Contact Verification
# ---------------------------------------------------------------------------
def matches_profile(job: dict, profile: dict) -> tuple[bool, int, str]:
    """
    Evaluate whether a job matches a recipient's profile.
    Returns (matched, tier_num, tag_note).
    """
    track = profile.get("track", "ai_ml")
    title = job["title"]
    company = job["company"]
    desc = job.get("description", "")
    loc = job.get("location", "")
    blob_tc = f"{title} {company}"

    if track == "ai_ml":
        if PAT_AI_NOISE_CORE.search(blob_tc):
            return False, 0, ""
        if not profile.get("allow_intern") and PAT_AI_INTERN_NOISE.search(blob_tc):
            return False, 0, ""
        is_ai = bool(
            PAT_AI_TITLE.search(title)
            or (profile.get("include_all") and ("agentic ai" in desc.lower() or "artificial intelligence" in desc[:600].lower()))
        )
        if not is_ai:
            return False, 0, ""
        if not profile.get("include_all") and PAT_AI_TIER2.search(title) and not re.search(
            r"\b(ai engineer|machine learning|mlops|llm|genai|data scientist|computer vision|nlp|robotics)\b",
            title,
            re.I,
        ):
            tier = 2
        else:
            tier = 2 if PAT_AI_TIER2.search(title) else 1

        # Priority City (Abu Dhabi priority profile)
        if (profile.get("priority_city") or "").lower() == "abu dhabi":
            is_auh = bool(PAT_ABU_DHABI.search(f"{title} {loc} {desc[:400]}"))
            return True, (1 if is_auh else 2), ("Abu Dhabi Priority" if is_auh else "Other UAE Emirate")

        # Experience-capped profile (<5 yrs or Junior <=2 yrs)
        max_exp = profile.get("max_exp_years")
        if max_exp is not None:
            exp_info = analyze_experience(title, desc, max_allowed=int(max_exp))
            job["exp_info"] = exp_info
            if not exp_info["under_cap"]:
                return False, 0, ""
            return True, (1 if exp_info["verified_under_cap"] else 2), exp_info["exp_label"]

        return True, tier, "Core AI" if tier == 1 else "AI Product / Advisory"

    if track == "fullstack_swe":
        if PAT_FS_NOISE.search(blob_tc):
            return False, 0, ""
        is_crm = bool(profile.get("include_crm") and PAT_CRM_TITLE.search(title))
        if not (PAT_FS_TITLE.search(title) or is_crm):
            return False, 0, ""
        tier = 1 if (is_crm or PAT_FS_TIER1.search(title)) else 2
        tag = "CRM / Software Dev Priority" if is_crm else ("Full Stack / Frontend / Mobile" if tier == 1 else "Software Engineer / App Dev")
        return True, tier, tag

    if track == "tech_lead_java_backend":
        if PAT_JAVA_LEAD_NOISE.search(blob_tc):
            return False, 0, ""
        if not PAT_JAVA_LEAD_TITLE.search(title):
            return False, 0, ""
        desc_java = bool(re.search(r"\b(java|spring\s*boot|j2ee|jvm|microservices|hibernate|kafka)\b", desc, re.I))
        # Plain Senior Software Engineer (without lead/java/backend in title) only matches if JD explicitly mentions Java/Spring/Microservices
        if re.search(r"\b(?:senior|sr\.?)\s*software\s*(?:engineer|developer)\b", title, re.I) and not (
            PAT_JAVA_LEAD_TIER1.search(title) or re.search(r"\bbackend\b", title, re.I) or desc_java
        ):
            return False, 0, ""
        tier = 1 if (PAT_JAVA_LEAD_TIER1.search(title) or desc_java) else 2
        return True, tier, "Tech Lead / Java Backend Priority" if tier == 1 else "Senior Backend / Lead Systems"

    if track == "lead_senior_ba":
        if PAT_BA_NOISE.search(blob_tc) or PAT_UAEN.search(title) or PAT_UAEN.search(desc[:900]):
            return False, 0, ""
        is_core = bool(PAT_BA_CORE.search(title))
        is_adj = bool(PAT_BA_ADJ.search(title))
        if not (is_core or is_adj):
            return False, 0, ""
        has_senior_signal = bool(re.search(r"\b(lead|senior|sr\.?|principal|staff|it|technical|data|systems?|integration|insurance|banking|erp|healthcare)\b", title, re.I))
        tier = 1 if (is_core and has_senior_signal) else (1 if is_core and PAT_BA_DOMAIN_BONUS.search(desc[:1200]) else 2)
        tag = "Lead / Senior / Technical BA" if tier == 1 else "BA / Product Owner / ERP Adjacent"
        return True, tier, tag

    if track == "civil_fitout_qc":
        if (
            PAT_CIVIL_QC_NOISE.search(blob_tc)
            or re.search(r"\b(selenium|playwright|cypress|sdet|software\s*testing|manual\s*testing|automation\s*testing|jira)\b", desc[:600], re.I)
            or PAT_UAEN.search(title)
            or PAT_UAEN.search(desc[:900])
        ):
            return False, 0, ""
        if not PAT_CIVIL_QC_TITLE.search(title):
            return False, 0, ""
        # Require construction/fit-out/civil/engineering domain context for generic "Quality Controller" or "Document Controller"
        if not re.search(r"\b(civil|fit[\s\-]*out|fitout|joinery|interior|architectural|material|mep|qa[\s/\-]*qc|construction)\b", title, re.I):
            if not PAT_CIVIL_QC_DOMAIN.search(f"{company} {desc[:1200]}"):
                return False, 0, ""
        is_t1 = bool(PAT_CIVIL_QC_TIER1.search(f"{title} {company}") or re.search(r"\b(fit[\s\-]*out|fitout|joinery|interior|civil\s*qc|material\s*inspector|snag)\b", desc[:1000], re.I))
        tier = 1 if is_t1 else 2
        tag = "Civil / Fit-Out / Joinery / Material QC" if tier == 1 else "MEP / E&I / Construction QA-QC"
        return True, tier, tag

    if track == "digital_marketing":
        if PAT_DM_NOISE.search(blob_tc) or PAT_UAEN.search(title) or PAT_UAEN.search(desc[:900]):
            return False, 0, ""
        if not PAT_DM_TITLE.search(title):
            return False, 0, ""
        tier = 1 if PAT_DM_TIER1.search(title) else 2
        tag = "Digital / Performance / SEO / Paid Media" if tier == 1 else "Social Media / Content / E-Commerce Marketing"
        return True, tier, tag

    if track == "data_entry":
        if (
            PAT_DE_NOISE.search(blob_tc)
            or PAT_UAEN.search(title)
            or PAT_UAEN.search(desc[:900])
            or re.search(r"\b(aconex|submittal|rfi\b|fit[\s\-]*out|fitout|construction\s*document)\b", desc[:600], re.I)
        ):
            return False, 0, ""
        if not PAT_DE_TITLE.search(title):
            return False, 0, ""
        tier = 1 if PAT_DE_TIER1.search(title) else 2
        tag = "Data Entry / Back Office / Data Processing" if tier == 1 else "Admin Operations / Document Control / Office Support"
        return True, tier, tag

    if track == "custom":
        inc_pat = profile.get("include_pattern") or ""
        exc_pat = profile.get("exclude_pattern") or ""
        if exc_pat and re.search(exc_pat, blob_tc, re.I):
            return False, 0, ""
        if inc_pat and not re.search(inc_pat, title, re.I):
            return False, 0, ""
        max_exp = profile.get("max_exp_years")
        if max_exp is not None:
            exp_info = analyze_experience(title, desc, max_allowed=int(max_exp))
            job["exp_info"] = exp_info
            if not exp_info["under_cap"]:
                return False, 0, ""
        pcity = (profile.get("priority_city") or "").strip().lower()
        if pcity:
            hit_city = pcity in f"{title} {loc}".lower()
            return True, (1 if hit_city else 2), (profile.get("priority_city") + " Priority" if hit_city else "Other UAE")
        return True, 1, profile.get("label", "Custom Role")

    return False, 0, ""


def verify_and_enrich_job(job: dict, company_cache: dict, online_lookup_budget: list[int]) -> bool:
    """
    Verify live LinkedIn/Portal status, pull full JD + recruiter + direct apply link,
    extract phone/WhatsApp/email, and enrich UAE office contacts. Returns False if expired.
    """
    if job.get("_enriched"):
        return not job.get("_expired", False)
    job["_enriched"] = True

    lid = extract_li_id(job.get("url")) or extract_li_id(job.get("apply_url"))
    if lid:
        for attempt in range(3):
            try:
                r = requests.get(
                    f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{lid}",
                    headers=HTTP_HEADERS,
                    timeout=12,
                )
                if r.status_code == 429:
                    time.sleep(3 + attempt * 3)
                    continue
                if r.status_code == 404 or "No longer accepting applications" in r.text or "closed-job" in r.text:
                    job["_expired"] = True
                    return False
                if r.status_code == 200:
                    job["link_status"] = "Verified Live (HTTP 200)"
                    soup = BeautifulSoup(r.text, "html.parser")
                    de = soup.select_one(".show-more-less-html__markup, .description__text")
                    if de:
                        dn = nfkc(html_to_text(de.decode_contents()))
                        if len(dn) > len(job.get("description", "")):
                            job["description"] = dn
                    rec_el = soup.select_one(".message-the-recruiter__content h3, .base-main-card__title")
                    if rec_el and not job.get("recruiter"):
                        job["recruiter"] = nfkc(rec_el.get_text(strip=True))
                    rec_a = soup.select_one(
                        ".message-the-recruiter__content a[href*='linkedin.com/in/'], "
                        ".base-main-card a[href*='linkedin.com/in/']"
                    )
                    if rec_a and rec_a.get("href") and not job.get("recruiter_url"):
                        job["recruiter_url"] = rec_a.get("href").split("?")[0]
                    comp_a = soup.select_one("a.topcard__org-name-link")
                    if comp_a and comp_a.get("href") and not job.get("company_url"):
                        job["company_url"] = comp_a.get("href").split("?")[0]
                    ac = soup.select_one("code#applyUrl")
                    if ac:
                        m_ac = re.search(r'"(https?://[^"]+)"', ac.decode_contents())
                        if m_ac:
                            cu = clean_url(m_ac.group(1))
                            if cu:
                                job["apply_url"] = cu
                    if not job.get("apply_url") or job["apply_url"] == job["url"]:
                        ae = soup.select_one("a.apply-button, a[data-tracking-control-name*='apply']")
                        if ae and ae.get("href"):
                            cu = clean_url(ae.get("href"))
                            if cu:
                                job["apply_url"] = cu
                break
            except Exception:
                break
        time.sleep(0.5)
        if not job.get("link_status"):
            job["link_status"] = "LinkedIn Live Check"
    elif not job.get("link_status"):
        au = job["apply_url"]
        if "ae.indeed.com" in au:
            job["link_status"] = "Indeed Live Index (viewjob)"
        else:
            try:
                rx = requests.get(au, headers=HTTP_HEADERS, timeout=8, allow_redirects=True)
                if 400 <= rx.status_code < 500:
                    job["_expired"] = True
                    return False
                job["link_status"] = f"Verified Active (HTTP {rx.status_code})"
            except Exception:
                job["link_status"] = "Direct Portal Link"

    if "uae national" in (job.get("description") or "")[:500].lower() and "only" in (job.get("description") or "")[:500].lower():
        job["_expired"] = True
        return False

    em, ph, wa = extract_contacts_from_text(job.get("description", ""))
    job["emails"] = sorted(set((job.get("emails") or []) + em))
    job["phones"] = sorted(set((job.get("phones") or []) + ph))
    job["whatsapp"] = sorted(set((job.get("whatsapp") or []) + wa))

    static_hit = lookup_company_contacts(job["company"])
    if static_hit and (any(c.isdigit() for c in static_hit.get("phone", "")) or "@" in static_hit.get("email", "")):
        info = static_hit
    elif online_lookup_budget[0] > 0:
        online_lookup_budget[0] -= 1
        info = enrich_company_online(
            job["company"],
            location=job.get("location", "UAE"),
            apply_url=job.get("apply_url", ""),
            company_url=job.get("company_url", ""),
            cache=company_cache,
        )
    else:
        info = static_hit

    job["addr"] = info.get("addr", "")
    job["comp_phone"] = info.get("phone", "")
    job["comp_email"] = info.get("email", "")
    return True


def score_job(job: dict, tier: int, profile: dict) -> tuple:
    s = 0
    if tier == 1:
        s += 500
    if (profile.get("priority_city") or "").lower() == "abu dhabi" and PAT_ABU_DHABI.search(
        f"{job['title']} {job['location']}"
    ):
        s += 300
    if profile.get("max_exp_years") is not None and (job.get("exp_info") or {}).get("verified_under_cap"):
        s += 250
    if profile.get("include_crm") and PAT_CRM_TITLE.search(job.get("title", "")):
        s += 200
    if profile.get("track") == "lead_senior_ba" and PAT_BA_DOMAIN_BONUS.search(f"{job.get('title', '')} {job.get('description', '')[:1200]}"):
        s += 200
    if profile.get("track") == "civil_fitout_qc" and PAT_CIVIL_QC_TIER1.search(f"{job.get('title', '')} {job.get('company', '')} {job.get('description', '')[:800]}"):
        s += 200
    if profile.get("track") == "digital_marketing" and PAT_DM_TIER1.search(job.get("title", "")):
        s += 200
        if "digital marketing specialist" in job.get("title", "").lower():
            s += 100
    if profile.get("track") == "data_entry" and PAT_DE_TIER1.search(job.get("title", "")):
        s += 200
        t_low = job.get("title", "").lower()
        if "data entry" in t_low or "back office" in t_low:
            s += 150
    if job.get("phones") or job.get("whatsapp"):
        s += 95
    if job.get("emails"):
        s += 90
    if job.get("recruiter"):
        s += 75
    if job.get("comp_phone") and ("+" in job["comp_phone"] or "800" in job["comp_phone"] or "600 " in job["comp_phone"]):
        s += 50
    if job.get("comp_email") and "@" in job["comp_email"]:
        s += 40
    return (s, job.get("posted", ""), job.get("title", ""))


# ---------------------------------------------------------------------------
# State Persistence in Private Supabase Storage Bucket
# ---------------------------------------------------------------------------
def load_state(sb) -> dict:
    try:
        sb.storage.create_bucket(STATE_BUCKET, options={"public": False})
    except Exception:
        pass
    try:
        raw = sb.storage.from_(STATE_BUCKET).download(STATE_BLOB)
        data = json.loads(raw.decode("utf-8"))
        if isinstance(data, dict):
            data.setdefault("profiles", {})
            data.setdefault("company_cache", {})
            return data
    except Exception:
        pass
    return {"profiles": {}, "company_cache": {}, "last_run_utc": ""}


def prune_state(state: dict) -> dict:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=STATE_RETENTION_DAYS)).isoformat()
    for pdata in state.get("profiles", {}).values():
        for bucket_key in ("sent_ids", "sent_urls", "sent_keys"):
            d = pdata.get(bucket_key, {})
            if isinstance(d, dict):
                kept = {k: v for k, v in d.items() if str(v) >= cutoff}
                if len(kept) > 15000:
                    kept = dict(sorted(kept.items(), key=lambda kv: kv[1], reverse=True)[:15000])
                pdata[bucket_key] = kept
    cc = state.get("company_cache", {})
    if len(cc) > 1000:
        state["company_cache"] = dict(list(cc.items())[-1000:])
    return state


def save_state(sb, state: dict, update_batch_stamp: bool = True):
    state = prune_state(state)
    if update_batch_stamp:
        state["last_run_utc"] = datetime.now(timezone.utc).isoformat()
    payload = json.dumps(state, ensure_ascii=False).encode("utf-8")
    sb.storage.from_(STATE_BUCKET).upload(
        STATE_BLOB,
        payload,
        file_options={"content-type": "application/json", "upsert": "true"},
    )


def is_already_sent(job: dict, pstate: dict) -> bool:
    jid, best_url, key = job_identity_tokens(job)
    if jid and jid in pstate.get("sent_ids", {}):
        return True
    if best_url and best_url in pstate.get("sent_urls", {}):
        return True
    if key and key in pstate.get("sent_keys", {}):
        return True
    return False


def mark_sent(jobs: list[dict], pstate: dict, stamp: str):
    for key_name in ("sent_ids", "sent_urls", "sent_keys"):
        pstate.setdefault(key_name, {})
    for j in jobs:
        jid, best_url, key = job_identity_tokens(j)
        if jid:
            pstate["sent_ids"][jid] = stamp
        if best_url:
            pstate["sent_urls"][best_url] = stamp
        if key:
            pstate["sent_keys"][key] = stamp


# ---------------------------------------------------------------------------
# ReportLab PDF Generator
# ---------------------------------------------------------------------------
def _xml_clean(val: str) -> str:
    if not val:
        return ""
    return escape(_pdf_safe_str(val).replace("\n", " "))


def _link_tag(url: str, label: str = "") -> str:
    u = clean_url(url) or (url or "").strip()
    if not u:
        return ""
    return f"<link href='{escape(u)}' color='#2563EB'><u>{_xml_clean(label or u)}</u></link>"


def _stitch_broken_lines(raw_lines: list[str]) -> list[str]:
    """Rejoin single-word/punctuation wraps from earlier HTML scrapes while keeping bullets & headings."""
    out = []
    for ln in raw_lines:
        if not ln:
            if out and out[-1] != "":
                out.append("")
            continue
        if not out or out[-1] == "":
            out.append(ln)
            continue
        prev = out[-1]
        is_bullet = bool(re.match(r"^[-*]\s+", ln))
        no_space_punct = bool(re.match(r"^[,.;:!?\)\]]", ln))
        if no_space_punct:
            out[-1] = prev + ln
            continue
        if not is_bullet and (
            prev in ("(", "[", "&", "/")
            or prev.endswith(("(", "[", "/", " &", ","))
            or ln in ("&", "/", "-", ")")
            or (ln[:1].islower() and not prev.endswith((".", "!", "?", ":")))
        ):
            joiner = "" if prev.endswith(("(", "[")) else " "
            out[-1] = prev + joiner + ln
            continue
        out.append(ln)
    while out and out[-1] == "":
        out.pop()
    return out


def _fmt_desc_blocks(desc: str, desc_st: ParagraphStyle, hdr_st: ParagraphStyle) -> list[Paragraph]:
    """Return flowable Paragraph chunks so ReportLab splits pages cleanly instead of leaving half-blank pages."""
    if not desc:
        return [Paragraph("<b>Job Description:</b> <i>Full description hosted on employer/portal link -- open Apply Link above.</i>", desc_st)]
    d = _pdf_safe_str(desc).replace(r"\*", "*").replace(r"\-", "-").replace(r"\&", "&")
    d = re.sub(r"\n?\s*Show more\s*\n?\s*Show less\s*$", "", d, flags=re.I)
    d = re.sub(r"\n?\s*Show more\s*$", "", d, flags=re.I)
    stitched = _stitch_broken_lines([ln.strip() for ln in d.splitlines()])

    capped, total_chars, truncated = [], 0, False
    for ln in stitched:
        if not ln:
            if capped and capped[-1] != "":
                capped.append("")
            continue
        if len(capped) >= 90 or (total_chars + len(ln) > 6000 and len(capped) >= 15):
            truncated = True
            break
        capped.append(ln)
        total_chars += len(ln)
    if truncated:
        capped.append("__TRUNCATED__")

    # Group lines into paragraph blocks (break on blank lines or every 5 lines max for smooth page flow)
    blocks, cur = [], []
    for ln in capped:
        if ln == "":
            if cur:
                blocks.append(cur)
                cur = []
        else:
            cur.append(ln)
            if len(cur) >= 5:
                blocks.append(cur)
                cur = []
    if cur:
        blocks.append(cur)

    flowables = [Paragraph("<b>Job Description:</b>", hdr_st)]
    for b_idx, blk in enumerate(blocks):
        rendered_lines = []
        for ln in blk:
            if ln == "__TRUNCATED__":
                rendered_lines.append("<i>... (Full description available on Apply Link above)</i>")
            else:
                esc_ln = escape(ln)
                esc_ln = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", esc_ln).replace("**", "")
                rendered_lines.append(esc_ln)
        flowables.append(Paragraph("<br/>".join(rendered_lines), desc_st))
    return flowables


def generate_profile_pdf(pdf_path: str, profile: dict, sec1: list[dict], sec2: list[dict], now_utc: datetime) -> int:
    os.makedirs(os.path.dirname(pdf_path), exist_ok=True)
    all_jobs = sec1 + sec2
    gst_str = now_utc.astimezone(GST_TZ).strftime("%d %b %Y %H:%M GST")
    ist_str = now_utc.astimezone(IST_TZ).strftime("%H:%M IST")

    styles = getSampleStyleSheet()
    title_st = ParagraphStyle("T", parent=styles["Heading1"], fontSize=13.5, leading=17, textColor=colors.HexColor("#0F172A"), spaceAfter=4, keepWithNext=True)
    sub_st = ParagraphStyle("S", parent=styles["Normal"], fontSize=8.1, leading=11.2, textColor=colors.HexColor("#334155"), spaceAfter=6)
    sec_st = ParagraphStyle("H", parent=styles["Heading2"], fontSize=11.0, leading=13.8, textColor=colors.HexColor("#1E3A8A"), spaceBefore=6, spaceAfter=4, keepWithNext=True)
    jt_st = ParagraphStyle("JT", parent=styles["Heading3"], fontSize=9.8, leading=12.4, textColor=colors.HexColor("#0F172A"), spaceBefore=5, spaceAfter=2, keepWithNext=True)
    meta_st = ParagraphStyle("M", parent=styles["Normal"], fontSize=7.8, leading=10.4, textColor=colors.HexColor("#334155"), spaceAfter=3, keepWithNext=True)
    desc_hdr_st = ParagraphStyle("DH", parent=styles["Normal"], fontSize=7.8, leading=10.4, textColor=colors.HexColor("#0F172A"), spaceAfter=1, keepWithNext=True)
    desc_st = ParagraphStyle("D", parent=styles["Normal"], fontSize=7.8, leading=10.6, textColor=colors.HexColor("#1E293B"), spaceAfter=2.5)
    th_st = ParagraphStyle("TH", parent=styles["Normal"], fontSize=6.8, leading=8.4, textColor=colors.white, fontName="Helvetica-Bold")
    cell_st = ParagraphStyle("C", parent=styles["Normal"], fontSize=6.5, leading=8.1, textColor=colors.HexColor("#0F172A"))

    with_phone = sum(
        1 for j in all_jobs
        if j.get("phones") or j.get("whatsapp") or any(c.isdigit() for c in (j.get("comp_phone") or ""))
    )
    with_contact = sum(
        1 for j in all_jobs
        if j.get("emails") or j.get("phones") or j.get("whatsapp") or j.get("recruiter")
        or "@" in (j.get("comp_email") or "") or any(c.isdigit() for c in (j.get("comp_phone") or ""))
    )
    src_counts = Counter(s.strip() for j in all_jobs for s in (j.get("source") or "").split(",") if s.strip())
    src_summary = " + ".join(f"{k.title()} ({v})" for k, v in src_counts.most_common()) or "Multi-Source"

    if (profile.get("priority_city") or "").lower() == "abu dhabi":
        s1_title = f"Section 1 (Priority): Abu Dhabi & Al Ain AI Roles ({len(sec1)})"
        s2_title = f"Section 2: Dubai, Sharjah & Other UAE AI Roles ({len(sec2)})"
        hubs_title = "Direct UAE & Abu Dhabi AI Hubs Directory"
        hubs_rows = AUH_ECOSYSTEM_HUBS[:12]
    elif profile.get("max_exp_years") is not None and int(profile.get("max_exp_years")) <= 2:
        s1_title = f"Section 1 (Priority): Verified Junior / Entry-Level / Graduate / Intern AI Roles ({len(sec1)})"
        s2_title = f"Section 2: Early-Career Open AI Roles (No 3+ Yr Gate Stated) ({len(sec2)})"
        hubs_title = "Top UAE AI Labs & Talent Hubs Directory"
        hubs_rows = AI_HUBS_DIRECTORY[:12]
    elif profile.get("max_exp_years") is not None:
        s1_title = f"Section 1 (Priority): Verified Under-5 Years / Junior / Early Career AI Roles ({len(sec1)})"
        s2_title = f"Section 2: General / Mid-Level AI Roles (No 5+ Yr Gate Stated) ({len(sec2)})"
        hubs_title = "Top UAE AI Labs & Talent Hubs Directory"
        hubs_rows = AI_HUBS_DIRECTORY[:12]
    elif profile.get("track") == "fullstack_swe" and profile.get("include_crm"):
        s1_title = f"Section 1 (Priority): CRM Developers (Salesforce/Dynamics/Zoho) & Full Stack ({len(sec1)})"
        s2_title = f"Section 2: Software Developers & Software Engineers ({len(sec2)})"
        hubs_title = "Top UAE Software & CRM Engineering Hubs"
        hubs_rows = TECH_HUBS_DIRECTORY
    elif profile.get("track") == "fullstack_swe":
        s1_title = f"Section 1: Full Stack, Frontend & Mobile Developer Roles ({len(sec1)})"
        s2_title = f"Section 2: Software Engineers & Application Developers ({len(sec2)})"
        hubs_title = "Top UAE Software & Full Stack Engineering Hubs"
        hubs_rows = TECH_HUBS_DIRECTORY
    elif profile.get("track") == "tech_lead_java_backend":
        s1_title = f"Section 1 (Priority): Tech Lead, Senior Java & Spring Boot Backend Roles ({len(sec1)})"
        s2_title = f"Section 2: Senior Backend, Principal & Distributed Systems Roles ({len(sec2)})"
        hubs_title = "Top UAE Software & Backend Engineering Hubs"
        hubs_rows = TECH_HUBS_DIRECTORY
    elif profile.get("track") == "lead_senior_ba":
        s1_title = f"Section 1 (Priority): Lead & Senior Business Analyst / BFSI / Insurance / Healthcare / Technical Data BA ({len(sec1)})"
        s2_title = f"Section 2: Business Analyst, Product Owner & ERP Transformation Roles ({len(sec2)})"
        hubs_title = "UAE Insurance, Healthcare & BFSI Business Analysis Hubs Directory"
        hubs_rows = BA_BFSI_HUBS_DIRECTORY
    elif profile.get("track") == "civil_fitout_qc":
        s1_title = f"Section 1 (Priority): Civil, Fit-Out, Joinery, Architectural & Material QA-QC / Doc Controller ({len(sec1)})"
        s2_title = f"Section 2: MEP, E&I & Construction Site QA-QC / Document Controller ({len(sec2)})"
        hubs_title = "Top UAE Fit-Out, Joinery & Civil Contracting HR Directory"
        hubs_rows = FITOUT_CIVIL_HUBS_DIRECTORY
    elif profile.get("track") == "digital_marketing":
        s1_title = f"Section 1 (Priority): Digital Marketing Specialist, Performance Marketing, SEO/SEM & Paid Ads ({len(sec1)})"
        s2_title = f"Section 2: Social Media, Content, Email & E-Commerce Marketing ({len(sec2)})"
        hubs_title = ""
        hubs_rows = []
    elif profile.get("track") == "data_entry":
        s1_title = f"Section 1 (Priority): Data Entry, Back Office, Data Processing & MIS Roles ({len(sec1)})"
        s2_title = f"Section 2: Document Control, Admin Support & Office Operations Roles ({len(sec2)})"
        hubs_title = ""
        hubs_rows = []
    elif profile.get("track") == "custom":
        s1_title = f"Section 1 (Priority): {profile.get('label', 'Target Roles')} ({len(sec1)})"
        s2_title = f"Section 2: Additional Matching Roles ({len(sec2)})"
        hubs_title = "Top UAE Tech & AI Employers Directory"
        hubs_rows = TECH_HUBS_DIRECTORY
    else:
        s1_title = f"Section 1: Core AI Engineering, GenAI, LLM, ML & Data Science ({len(sec1)})"
        s2_title = f"Section 2: AI Product, Advisory, Trainer & Adjacent Roles ({len(sec2)})"
        hubs_title = "Top UAE AI Research Labs & Enterprise Hubs Directory"
        hubs_rows = AI_HUBS_DIRECTORY[:15]

    doc = SimpleDocTemplate(
        pdf_path,
        pagesize=A4,
        rightMargin=11 * mm,
        leftMargin=11 * mm,
        topMargin=12 * mm,
        bottomMargin=12 * mm,
        title=f"{profile.get('label', 'UAE Jobs Hourly Alert')} - {gst_str}",
    )
    story = []
    story.append(Paragraph(f"UAE Hourly Jobs Digest — {_xml_clean(profile.get('label', 'Custom Profile'))}", title_st))
    story.append(Paragraph(
        f"<b>Generated:</b> {_xml_clean(gst_str)} ({_xml_clean(ist_str)}) &nbsp;|&nbsp; "
        f"<b>New Unseen Jobs:</b> {len(all_jobs)} ({len(sec1)} Priority/Sec 1 + {len(sec2)} Sec 2)<br/>"
        f"<b>Sources:</b> {_xml_clean(src_summary)}<br/>"
        f"<b>Contact Coverage:</b> <b>{with_contact}/{len(all_jobs)}</b> enriched with phone/email/recruiter/company HR "
        f"(<b>{with_phone}</b> with direct or corporate UAE phone)",
        sub_st,
    ))
    story.append(HRFlowable(width="100%", thickness=1, color=colors.HexColor("#CBD5E1"), spaceAfter=5))

    # Directory A: Active Employers & Contacts in this digest
    story.append(Paragraph("Active Employers & Direct Contact Summary", sec_st))
    ct_rows = [[
        Paragraph("Company", th_st),
        Paragraph("Role(s)", th_st),
        Paragraph("UAE Address", th_st),
        Paragraph("Phone / WhatsApp / Email / Recruiter", th_st),
    ]]
    comp_map = {}
    for j in all_jobs:
        nc = norm_comp(j["company"])
        g = comp_map.setdefault(nc, {
            "company": j["company"], "roles": [], "addr": j.get("addr") or j["location"],
            "emails": set(), "phones": set(), "rec": [],
            "comp_phone": j.get("comp_phone", ""), "comp_email": j.get("comp_email", ""),
        })
        if j["title"] not in g["roles"]:
            g["roles"].append(j["title"])
        g["emails"].update(j.get("emails") or [])
        g["phones"].update((j.get("phones") or []) + (j.get("whatsapp") or []))
        if j.get("recruiter"):
            rs = f"HR: {j['recruiter']}" + (f" ({j['recruiter_url']})" if j.get("recruiter_url") else "")
            if rs not in g["rec"]:
                g["rec"].append(rs)

    for g in comp_map.values():
        parts = []
        if g["phones"]:
            parts.append("Ph/WA: " + ", ".join(sorted(g["phones"])))
        if g["emails"]:
            parts.append("Email: " + ", ".join(sorted(g["emails"])))
        parts.extend(g["rec"])
        if g["comp_phone"] and g["comp_phone"] not in " ".join(parts):
            parts.append("Tel: " + g["comp_phone"])
        if g["comp_email"] and g["comp_email"] not in " ".join(parts):
            parts.append("Co.: " + g["comp_email"])
        roles_s = "; ".join(g["roles"][:3]) + (f" (+{len(g['roles'])-3})" if len(g["roles"]) > 3 else "")
        ct_rows.append([
            Paragraph(f"<b>{_xml_clean(g['company'])}</b>", cell_st),
            Paragraph(_xml_clean(roles_s), cell_st),
            Paragraph(_xml_clean(g["addr"]), cell_st),
            Paragraph(_xml_clean(" | ".join(parts) or "Apply Direct via Link"), cell_st),
        ])
    ctbl = Table(ct_rows, colWidths=[34 * mm, 38 * mm, 46 * mm, 70 * mm], repeatRows=1)
    ctbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#065F46")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#CBD5E1")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F0FDF4")]),
        ("TOPPADDING", (0, 0), (-1, -1), 2.2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2.2),
    ]))
    story.append(ctbl)

    def render_section(heading: str, rows: list[dict], hdr_hex: str):
        if not rows:
            return
        story.append(PageBreak())
        story.append(Paragraph(heading, sec_st))
        tbl_rows = [[
            Paragraph("#", th_st),
            Paragraph("Job Title", th_st),
            Paragraph("Company", th_st),
            Paragraph("Location / Tag", th_st),
            Paragraph("Source", th_st),
            Paragraph("Phone / Email / HR Contact", th_st),
        ]]
        for idx, j in enumerate(rows, 1):
            c_parts = []
            if j.get("phones"):
                c_parts.append(j["phones"][0])
            if j.get("emails"):
                c_parts.append(j["emails"][0])
            if j.get("recruiter"):
                c_parts.append(f"HR: {j['recruiter']}")
            if not c_parts and j.get("comp_phone"):
                c_parts.append(j["comp_phone"].split("|")[0].strip())
            if len(c_parts) < 2 and j.get("comp_email") and "@" in j["comp_email"]:
                c_parts.append(j["comp_email"].split("|")[0].strip())
            loc_tag = j["location"]
            if j.get("_tag"):
                loc_tag = f"{j['location']} ({j['_tag']})"
            src_disp = (j.get("source", "") or "").replace("career_page", "Direct ATS")[:18]
            tbl_rows.append([
                Paragraph(str(idx), cell_st),
                Paragraph(_xml_clean(j["title"]), cell_st),
                Paragraph(_xml_clean(j["company"]), cell_st),
                Paragraph(_xml_clean(loc_tag), cell_st),
                Paragraph(_xml_clean(src_disp), cell_st),
                Paragraph(_xml_clean(" | ".join(c_parts[:2]) or "Portal Apply"), cell_st),
            ])
        t = Table(tbl_rows, colWidths=[8 * mm, 46 * mm, 36 * mm, 33 * mm, 19 * mm, 46 * mm], repeatRows=1)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(hdr_hex)),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#CBD5E1")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
            ("TOPPADDING", (0, 0), (-1, -1), 2.2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2.2),
        ]))
        story.append(t)
        story.append(PageBreak())

        story.append(Paragraph(f"{heading} -- Full Job Details, Contacts &amp; Descriptions", sec_st))
        for idx, j in enumerate(rows, 1):
            story.append(Paragraph(f"{idx}. {_xml_clean(j['title'])}", jt_st))
            meta = [
                f"<b>Company:</b> {_xml_clean(j['company'])} &nbsp;|&nbsp; <b>Location:</b> {_xml_clean(j['location'])}"
                + (f" ({_xml_clean(j['_tag'])})" if j.get("_tag") else "")
                + f" &nbsp;|&nbsp; <b>Source:</b> {_xml_clean(j.get('source', ''))} &nbsp;|&nbsp; "
                f"<b>Posted:</b> {_xml_clean(j.get('posted', ''))} &nbsp;|&nbsp; <b>Status:</b> {_xml_clean(j.get('link_status', ''))}"
            ]
            if j.get("addr"):
                meta.append(f"<b>UAE Office Address:</b> {_xml_clean(j['addr'])}")
            if j.get("recruiter"):
                rl = f"<b>LinkedIn Recruiter / HR:</b> {_xml_clean(j['recruiter'])}"
                if j.get("recruiter_url"):
                    rl += f" ({_link_tag(j['recruiter_url'])})"
                meta.append(rl)
            if j.get("emails"):
                meta.append(f"<b>Direct Email:</b> <font color='#047857'><b>{_xml_clean(', '.join(j['emails']))}</b></font>")
            if j.get("phones") or j.get("whatsapp"):
                ph_str = ", ".join((j.get("phones") or []) + (j.get("whatsapp") or []))
                meta.append(f"<b>Direct Phone / WhatsApp:</b> <font color='#047857'><b>{_xml_clean(ph_str)}</b></font>")
            if j.get("comp_phone") or j.get("comp_email"):
                ch = " &nbsp;|&nbsp; ".join(
                    x for x in [
                        f"Tel/Mob: {j['comp_phone']}" if j.get("comp_phone") else "",
                        f"HR/Co. Contact: {j['comp_email']}" if j.get("comp_email") else "",
                    ] if x
                )
                meta.append(f"<b>Verified UAE Office Contact:</b> <font color='#047857'>{_xml_clean(ch)}</font>")
            meta.append(f"<b>Apply Link:</b> {_link_tag(j['apply_url'])}")
            if j.get("url") and clean_url(j["url"]) != clean_url(j["apply_url"]):
                meta.append(f"<b>Alternate Link:</b> {_link_tag(j['url'])}")
            story.append(Paragraph("<br/>".join(meta), meta_st))
            story.extend(_fmt_desc_blocks(j.get("description", ""), desc_st, desc_hdr_st))
            story.append(HRFlowable(width="100%", thickness=0.4, color=colors.HexColor("#E2E8F0"), spaceBefore=2, spaceAfter=4))

    render_section(s1_title, sec1, "#1E3A8A")
    render_section(s2_title, sec2, "#334155")

    if hubs_rows:
        story.append(PageBreak())
        story.append(Paragraph(hubs_title, sec_st))
        hrows = [[
            Paragraph("Organization", th_st),
            Paragraph("Focus", th_st),
            Paragraph("UAE Address", th_st),
            Paragraph("Phone / HR / Careers", th_st),
        ]]
        for name, focus, addr, ph, em in hubs_rows:
            hrows.append([
                Paragraph(f"<b>{_xml_clean(name)}</b>", cell_st),
                Paragraph(_xml_clean(focus), cell_st),
                Paragraph(_xml_clean(addr), cell_st),
                Paragraph(_xml_clean(f"{ph} | {em}"), cell_st),
            ])
        htbl = Table(hrows, colWidths=[36 * mm, 36 * mm, 52 * mm, 64 * mm], repeatRows=1)
        htbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0F172A")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#CBD5E1")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
            ("TOPPADDING", (0, 0), (-1, -1), 2.2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2.2),
        ]))
        story.append(htbl)

    doc.build(story)
    return len(PdfReader(pdf_path).pages)


# ---------------------------------------------------------------------------
# Gmail SMTP Delivery
# ---------------------------------------------------------------------------
def send_pdf_email(
    smtp_user: str,
    smtp_pass: str,
    to_email: str,
    profile: dict,
    pdf_path: str,
    sec1: list[dict],
    sec2: list[dict],
    pages: int,
    now_utc: datetime,
):
    total = len(sec1) + len(sec2)
    gst_label = now_utc.astimezone(GST_TZ).strftime("%d %b %Y, %H:%M GST")
    ist_label = now_utc.astimezone(IST_TZ).strftime("%H:%M IST")
    label = profile.get("label", "UAE Job Digest")

    msg = MIMEMultipart("mixed")
    msg["From"] = f"Hini UAE JobHub <{smtp_user}>"
    msg["Reply-To"] = smtp_user
    msg["To"] = to_email
    msg["Date"] = formatdate(localtime=False)
    msg["Message-ID"] = make_msgid(domain="gmail.com")
    msg["Subject"] = f"UAE JobHub Digest: {label} ({total} New Jobs - {gst_label})"

    top_jobs = (sec1 + sec2)[:10]
    plain_lines = [
        f"{label}",
        f"Generated: {gst_label} ({ist_label})",
        f"New unseen openings: {total} ({len(sec1)} Priority / {len(sec2)} Secondary) | PDF: {pages} pages",
        "",
        "Top highlights in the attached PDF:",
    ]
    for idx, j in enumerate(top_jobs, 1):
        ph = (j.get("phones") or [j.get("comp_phone", "")])[0] if (j.get("phones") or any(c.isdigit() for c in j.get("comp_phone", ""))) else ""
        ph_part = f" | Tel: {ph}" if ph else ""
        plain_lines.append(f"{idx}. {j['title']} - {j['company']} ({j['location']}){ph_part}\n   Apply: {j['apply_url']}")
    plain_lines.append("\nAutomated UAE JobHub digest (only new unseen jobs since your last email).")
    body_text = "\n".join(plain_lines)

    top_lines = "".join(
        f"<li><b>{html.escape(j['title'])}</b> &mdash; {html.escape(j['company'])} ({html.escape(j['location'])}) "
        + (f"| Tel: {html.escape((j.get('phones') or [j.get('comp_phone', '')])[0])}" if (j.get("phones") or any(c.isdigit() for c in j.get("comp_phone", ""))) else "")
        + f" &mdash; <a href='{html.escape(j['apply_url'])}'>Apply</a></li>"
        for j in top_jobs
    )
    body_html = f"""
    <div style="font-family:Segoe UI,Arial,sans-serif;color:#0F172A;line-height:1.5;">
      <h2 style="color:#1E3A8A;margin-bottom:4px;">{html.escape(label)}</h2>
      <p style="color:#475569;margin-top:0;">Generated: <b>{html.escape(gst_label)}</b> ({html.escape(ist_label)}) &nbsp;|&nbsp;
      <b>{total}</b> brand-new unseen openings ({len(sec1)} Priority / {len(sec2)} Secondary) &nbsp;|&nbsp; Attached PDF: <b>{pages} pages</b></p>
      <p>Your attached PDF includes full job descriptions, verified apply links, extracted mobile/WhatsApp numbers, direct emails, LinkedIn recruiters, and UAE corporate contacts.</p>
      <h4 style="margin-bottom:6px;color:#065F46;">Top Highlights in This PDF:</h4>
      <ul>{top_lines}</ul>
      <p style="font-size:12px;color:#64748B;">Automated UAE JobHub update &mdash; only newly matched jobs since your last digest.</p>
    </div>
    """
    alt = MIMEMultipart("alternative")
    alt.attach(MIMEText(body_text, "plain", "utf-8"))
    alt.attach(MIMEText(body_html, "html", "utf-8"))
    msg.attach(alt)

    with open(pdf_path, "rb") as pf:
        part = MIMEApplication(pf.read(), _subtype="pdf")
        part.add_header("Content-Disposition", "attachment", filename=os.path.basename(pdf_path))
        msg.attach(part)

    with smtplib.SMTP("smtp.gmail.com", 587, timeout=30) as server:
        server.ehlo()
        server.starttls(context=ssl.create_default_context())
        server.ehlo()
        server.login(smtp_user, smtp_pass)
        refused = server.sendmail(smtp_user, [to_email], msg.as_string())
        if refused:
            raise smtplib.SMTPRecipientsRefused(refused)


# ---------------------------------------------------------------------------
# Profile Loader & Orchestrator
# ---------------------------------------------------------------------------
def load_profiles(sb=None) -> list[dict]:
    """Load recipient profiles from private Supabase Storage first, then env var, then local file."""
    if sb is not None:
        try:
            raw = sb.storage.from_(STATE_BUCKET).download(PROFILES_BLOB)
            data = json.loads(raw.decode("utf-8"))
            if isinstance(data, list) and data:
                logger.info(f"Loaded {len(data)} profiles from Supabase Storage ({STATE_BUCKET}/{PROFILES_BLOB}).")
                return data
        except Exception:
            pass

    raw_env = os.environ.get("EMAIL_PROFILES_JSON", "").strip()
    if raw_env:
        data = json.loads(raw_env)
        if not isinstance(data, list):
            raise ValueError("EMAIL_PROFILES_JSON must be a JSON array of profile objects.")
        return data

    local_path = os.path.join(ROOT_DIR, "email_profiles.local.json")
    if os.path.exists(local_path):
        with open(local_path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return data
    raise FileNotFoundError(
        "No profiles found in Supabase Storage, EMAIL_PROFILES_JSON, or email_profiles.local.json."
    )


def sync_local_profiles_to_supabase(sb):
    """Upload gitignored email_profiles.local.json into private Supabase Storage bucket."""
    local_path = os.path.join(ROOT_DIR, "email_profiles.local.json")
    if not os.path.exists(local_path):
        raise FileNotFoundError(f"Missing {local_path}")
    with open(local_path, "rb") as f:
        payload = f.read()
    json.loads(payload.decode("utf-8"))  # validate JSON before upload
    try:
        sb.storage.create_bucket(STATE_BUCKET, options={"public": False})
    except Exception:
        pass
    sb.storage.from_(STATE_BUCKET).upload(
        PROFILES_BLOB,
        payload,
        file_options={"content-type": "application/json", "upsert": "true"},
    )
    logger.info(f"Uploaded {local_path} -> Supabase Storage {STATE_BUCKET}/{PROFILES_BLOB}.")


def upsert_fresh_to_supabase(jobs: list[dict]):
    by_hash = {}
    for j in jobs:
        if j.get("source") == "supabase":
            continue
        if not is_relevant_tech_job(j["title"], j.get("description", "")):
            continue
        item = normalize_job(
            title=j["title"],
            company=j["company"],
            location=j.get("location", "UAE"),
            url=j["url"],
            source=j.get("source", "career_page").split(",")[0].strip(),
            description=j.get("description"),
            posted_at=None,
            apply_url=j["apply_url"],
        )
        jh = item["job_hash"]
        if jh not in by_hash or len(item.get("description") or "") > len(by_hash[jh].get("description") or ""):
            by_hash[jh] = item
    normed = list(by_hash.values())
    if normed:
        try:
            upserted = upsert_jobs(normed)
            logger.info(f"Synced {upserted} fresh hourly jobs back into Supabase.")
        except Exception as e:
            logger.warning(f"Supabase backfill upsert warning (continuing): {e}")


def main():
    parser = argparse.ArgumentParser(description="UAE Hourly Role-Based PDF Scraper & Gmail Mailer")
    parser.add_argument("--dry", action="store_true", help="Generate PDFs only without emailing or updating sent state")
    parser.add_argument("--email", default="", help="Only process one matching recipient email")
    parser.add_argument("--skip-live-scrape", action="store_true", help="Use only Supabase + ATS (fast local test)")
    parser.add_argument("--sync-profiles", action="store_true", help="Sync email_profiles.local.json to Supabase Storage and exit")
    parser.add_argument("--min-gap-hours", type=float, default=0.0, help="Skip run if last successful state update was fewer than N hours ago")
    args = parser.parse_args()

    supa_url = os.environ.get("SUPABASE_URL", "").strip()
    supa_key = os.environ.get("SUPABASE_SERVICE_KEY", "").strip()
    if not supa_url or not supa_key:
        raise EnvironmentError("SUPABASE_URL and SUPABASE_SERVICE_KEY must be set.")
    sb = create_client(supa_url, supa_key)

    if args.sync_profiles:
        sync_local_profiles_to_supabase(sb)
        return

    now_utc = datetime.now(timezone.utc)
    state = load_state(sb)
    if args.min_gap_hours > 0 and not args.dry and state.get("last_run_utc"):
        try:
            last_dt = datetime.fromisoformat(state["last_run_utc"].replace("Z", "+00:00"))
            elapsed_h = (now_utc - last_dt).total_seconds() / 3600.0
            if elapsed_h < args.min_gap_hours:
                logger.info(
                    f"Skipping automated run: last email batch ran {elapsed_h:.2f}h ago "
                    f"(< --min-gap-hours {args.min_gap_hours:.1f}h)."
                )
                return
        except Exception as e:
            logger.warning(f"Ignoring invalid last_run_utc timestamp ({e}); proceeding.")

    profiles = load_profiles(sb)
    if args.email:
        profiles = [p for p in profiles if p.get("email", "").lower() == args.email.lower()]
        if not profiles:
            raise SystemExit(f"No profile found matching --email {args.email}")

    smtp_user = (os.environ.get("SMTP_USER") or os.environ.get("mail_id") or "").strip()
    smtp_pass = (os.environ.get("SMTP_PASS") or os.environ.get("app_password") or "").replace(" ", "").strip()
    if not args.dry and (not smtp_user or not smtp_pass):
        raise EnvironmentError("SMTP_USER/mail_id and SMTP_PASS/app_password are required unless --dry is set.")

    company_cache = state.setdefault("company_cache", {})

    raw_pool = collect_from_supabase(sb) + collect_from_ats()
    if not args.skip_live_scrape:
        live_jobs = collect_from_linkedin_guest() + collect_from_jobspy(max_seconds=340)
        if not args.dry:
            upsert_fresh_to_supabase(live_jobs)
        raw_pool.extend(live_jobs)

    pool = merge_jobs(raw_pool)
    logger.info(f"Merged deduplicated UAE candidate pool: {len(pool)} active jobs.")

    out_dir = os.path.join(ROOT_DIR, "hourly_pdfs")
    os.makedirs(out_dir, exist_ok=True)
    online_budget = [25]  # cap DDG lookups per hourly run to keep latency fast & polite
    sent_count = 0

    for idx, prof in enumerate(profiles, 1):
        email_addr = prof["email"].strip()
        pstate = state["profiles"].setdefault(email_addr, {"sent_ids": {}, "sent_urls": {}, "sent_keys": {}})
        is_first_run = not (pstate.get("sent_ids") or pstate.get("sent_urls") or pstate.get("sent_keys"))
        cap = MAX_INITIAL_JOBS_PER_PROFILE if is_first_run else MAX_HOURLY_JOBS_PER_PROFILE

        matched = []
        for j in pool:
            if is_already_sent(j, pstate):
                continue
            ok, tier, tag = matches_profile(j, prof)
            if ok:
                matched.append((j, tier, tag))

        if not matched:
            logger.info(f"[{idx}/{len(profiles)}] {email_addr} ({prof.get('label')}): 0 new unseen matching jobs -> skipped.")
            continue

        # Sort preliminary pool BEFORE live HTTP enrichment so we verify top candidates first
        matched.sort(key=lambda item: score_job(item[0], item[1], prof), reverse=True)
        verified_sec1, verified_sec2 = [], []
        scan_limit = cap + 40 if prof.get("max_exp_years") is not None else cap + 15
        for j, tier, tag in matched[:scan_limit]:
            if len(verified_sec1) + len(verified_sec2) >= cap:
                break
            if not verify_and_enrich_job(j, company_cache, online_budget):
                continue
            # Re-check strict <5yr filter after fetching full LinkedIn description!
            ok_after, final_tier, final_tag = matches_profile(j, prof)
            if not ok_after:
                continue
            j_copy = dict(j)
            j_copy["_tag"] = final_tag
            if final_tier == 1:
                verified_sec1.append(j_copy)
            else:
                verified_sec2.append(j_copy)

        verified_sec1.sort(key=lambda j: score_job(j, 1, prof), reverse=True)
        verified_sec2.sort(key=lambda j: score_job(j, 2, prof), reverse=True)
        total_jobs = len(verified_sec1) + len(verified_sec2)
        if total_jobs == 0:
            logger.info(f"[{idx}/{len(profiles)}] {email_addr}: 0 live verified jobs after full-JD check -> skipped.")
            continue

        slug = re.sub(r"[^a-z0-9]+", "_", (prof.get("slug") or prof.get("label") or f"profile_{idx}").lower()).strip("_")
        stamp_file = now_utc.astimezone(GST_TZ).strftime("%Y%m%d_%H%M_GST")
        pdf_path = os.path.join(out_dir, f"UAE_{slug}_{stamp_file}.pdf")
        pages = generate_profile_pdf(pdf_path, prof, verified_sec1, verified_sec2, now_utc)
        logger.info(
            f"[{idx}/{len(profiles)}] Built PDF for {email_addr}: {pdf_path} "
            f"({total_jobs} jobs: Sec1={len(verified_sec1)}, Sec2={len(verified_sec2)} | {pages} pages)"
        )

        if args.dry:
            continue

        try:
            send_pdf_email(smtp_user, smtp_pass, email_addr, prof, pdf_path, verified_sec1, verified_sec2, pages, now_utc)
            mark_sent(verified_sec1 + verified_sec2, pstate, now_utc.isoformat())
            sent_count += 1
            logger.info(f"  -> Sent email successfully to {email_addr}")
        except Exception as e:
            logger.error(f"  -> FAILED sending email to {email_addr}: {type(e).__name__}: {e}")

    if not args.dry and sent_count > 0:
        save_state(sb, state, update_batch_stamp=not bool(args.email))
        logger.info(f"Updated Supabase Storage state ({STATE_BUCKET}/{STATE_BLOB}) after sending {sent_count} emails.")
    elif args.dry:
        logger.info("DRY RUN complete: 0 emails sent, 0 state mutated.")


if __name__ == "__main__":
    main()
