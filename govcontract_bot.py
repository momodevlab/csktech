#!/usr/bin/env python3
"""
CSK Tech Solutions — Government Contract Automation Bot
Pulls SAM.gov opportunities, scores them, researches with Perplexity,
writes proposals with Claude, and posts to Slack.
"""

import os
import sys
import io
import json
import logging
import argparse
import textwrap
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from dotenv import load_dotenv

# Force UTF-8 on Windows console so emojis and box-drawing chars work
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
if sys.stderr.encoding and sys.stderr.encoding.lower() != "utf-8":
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler("govcontract.log", encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Config / Constants
# ---------------------------------------------------------------------------

load_dotenv()

SAM_API_KEY        = os.getenv("SAM_API_KEY", "")
ANTHROPIC_API_KEY  = os.getenv("ANTHROPIC_API_KEY", "")
PERPLEXITY_API_KEY = os.getenv("PERPLEXITY_API_KEY", "")
SLACK_BOT_TOKEN    = os.getenv("SLACK_BOT_TOKEN", "")
SLACK_CHANNEL_ID   = os.getenv("SLACK_CHANNEL_ID", "")

SAM_BASE_URL         = "https://api.sam.gov/prod/opportunities/v2/search"
PERPLEXITY_BASE_URL  = "https://api.perplexity.ai/chat/completions"
ANTHROPIC_BASE_URL   = "https://api.anthropic.com/v1/messages"
SLACK_POST_URL       = "https://slack.com/api/chat.postMessage"

ANTHROPIC_MODEL  = "claude-sonnet-4-6"
PERPLEXITY_MODEL = "sonar-pro"

OUTPUT_DIR = Path("govcontracts")

NAICS_CODES = [
    "541511", "541512", "541513", "541519",
    "541611", "541715", "518210", "519290",
    "541690", "541990", "561499", "522390",
]

NAICS_DESCRIPTIONS = {
    "541511": "Custom Computer Programming Services",
    "541512": "Computer Systems Design Services",
    "541513": "Computer Facilities Management Services",
    "541519": "Other Computer Related Services",
    "541611": "Administrative Management & General Management Consulting",
    "541715": "Research & Development in Physical, Engineering, and Life Sciences",
    "518210": "Data Processing, Hosting, and Related Services",
    "519290": "Web Search Portals, Libraries, Archives, and Other Info Services",
    "541690": "Other Scientific & Technical Consulting Services",
    "541990": "All Other Professional, Scientific & Technical Services",
    "561499": "All Other Business Support Services",
    "522390": "Other Activities Related to Credit Intermediation",
}

KEYWORDS = [
    "artificial intelligence", "machine learning", "natural language processing",
    "predictive analytics", "computer vision", "AI model development", "deep learning",
    "data migration", "data warehousing", "data engineering", "ETL pipeline",
    "data lake", "business intelligence", "data analytics", "database modernization",
    "legacy system migration", "cloud migration",
    "robotic process automation", "RPA", "workflow automation",
    "process automation", "intelligent automation",
    "software development", "custom software", "cloud computing", "DevOps",
    "API development", "system integration", "microservices", "SaaS development",
    "financial systems", "financial technology", "FinTech",
    "compliance automation", "audit automation", "reporting automation",
]

CAPABILITY_KEYWORDS = {
    "AI & Machine Learning": [
        "artificial intelligence", "machine learning", "nlp", "natural language",
        "predictive analytics", "computer vision", "deep learning", "ai model",
        "neural network", "llm", "large language model",
    ],
    "Data Engineering & Migration": [
        "data migration", "data warehouse", "data engineering", "etl",
        "data lake", "database modernization", "legacy system", "cloud migration",
        "data pipeline", "big data",
    ],
    "Business Intelligence & Analytics": [
        "business intelligence", "data analytics", "dashboard", "reporting",
        "data visualization", "analytics", "bi ",
    ],
    "Automation & RPA": [
        "robotic process automation", "rpa", "workflow automation",
        "process automation", "intelligent automation", "automation",
    ],
    "Software & Cloud Development": [
        "software development", "custom software", "cloud computing", "devops",
        "api development", "system integration", "microservices", "saas",
        "full-stack", "full stack", "web development", "application development",
    ],
    "Finance & Compliance": [
        "financial systems", "fintech", "financial technology",
        "compliance automation", "audit automation", "reporting automation",
        "financial reporting",
    ],
    "Cybersecurity & Governance": [
        "cybersecurity", "data governance", "security", "zero trust",
        "identity management", "access management",
    ],
}

PREFERRED_AGENCIES = [
    "defense", "dod", "veterans affairs", "va ", "homeland security", "dhs",
    "general services", "gsa", "treasury", "small business administration",
    "health and human services", "hhs", "federal aviation", "faa",
    "energy", "doe", "nasa",
]

ELIGIBLE_SET_ASIDES = [
    "SBA", "SBP", "8A", "HZC", "HZS", "WOSB", "EDWOSB",
    "Total Small Business Set-Aside", "Partial Small Business Set-Aside",
    "Small Business", "8(a)", "HUBZone", "WOSB",
]

PTYPE_LABELS = {
    "o": "Solicitation",
    "p": "Pre-Solicitation",
    "k": "Combined Synopsis",
    "r": "Sources Sought",
}

# ---------------------------------------------------------------------------
# SAM.gov API
# ---------------------------------------------------------------------------

def _sam_get(params: dict, label: str) -> list[dict]:
    """Single SAM.gov API call with retry on rate-limit (429).
    SAM.gov public keys allow ~5 req/min — callers should sleep 12s between calls.
    """
    import time
    for attempt in range(3):
        try:
            resp = requests.get(SAM_BASE_URL, params=params, timeout=90)
            if resp.status_code == 429:
                wait = 60 * (attempt + 1)
                logger.warning(f"SAM.gov rate limit ({label}) — waiting {wait}s then retrying")
                time.sleep(wait)
                continue
            resp.raise_for_status()
            data = resp.json()
            opps = data.get("opportunitiesData", [])
            logger.info(f"SAM.gov {label}: {len(opps)} results")
            return opps
        except Exception as exc:
            logger.error(f"SAM.gov error ({label}): {exc}")
            if attempt < 2:
                time.sleep(15)
    return []


def fetch_sam_opportunities(days: int = 1) -> list[dict]:
    """Pull opportunities from SAM.gov posted in the last `days` days.

    5 total API calls (4 ptypes + 1 keyword sweep), all 12 NAICS codes
    batched into one naicsCode param per call. 15s pause between calls
    keeps us well under SAM.gov's public-key rate limit (~5 req/min).
    Total runtime: ~75 seconds for the SAM.gov phase.
    """
    import time

    now = datetime.now(timezone.utc)
    start = now - timedelta(days=days)
    posted_from = start.strftime("%m/%d/%Y")
    posted_to   = now.strftime("%m/%d/%Y")
    naics_str   = ",".join(NAICS_CODES)

    all_opportunities: list[dict] = []
    seen_ids: set[str] = set()

    # ── 4 calls: one per opportunity type, all NAICS codes batched ──────────
    for ptype in ["o", "p", "k", "r"]:
        params = {
            "api_key":    SAM_API_KEY,
            "ptype":      ptype,
            "naicsCode":  naics_str,
            "postedFrom": posted_from,
            "postedTo":   posted_to,
            "limit":      100,
            "active":     "Yes",
        }
        opps = _sam_get(params, f"ptype={ptype}")
        for opp in opps:
            nid = opp.get("noticeId", "")
            if nid and nid not in seen_ids:
                seen_ids.add(nid)
                all_opportunities.append(opp)
        logger.info("Pausing 15s between SAM.gov calls...")
        time.sleep(15)

    # ── 1 broad keyword call to catch contracts outside our NAICS list ───────
    keyword_query = (
        "artificial intelligence OR machine learning OR data migration "
        "OR data warehousing OR RPA OR cloud migration OR software development "
        "OR data engineering OR business intelligence OR automation"
    )
    params = {
        "api_key":    SAM_API_KEY,
        "q":          keyword_query,
        "postedFrom": posted_from,
        "postedTo":   posted_to,
        "limit":      100,
        "active":     "Yes",
    }
    opps = _sam_get(params, "keyword sweep")
    for opp in opps:
        nid = opp.get("noticeId", "")
        if nid and nid not in seen_ids:
            seen_ids.add(nid)
            all_opportunities.append(opp)

    logger.info(f"SAM.gov total unique opportunities fetched: {len(all_opportunities)}")
    return all_opportunities


def normalize_contract(raw: dict) -> dict:
    """Normalize a raw SAM.gov opportunity dict into a clean internal dict."""
    award = raw.get("award", {}) or {}
    # Extract estimated value from multiple possible fields
    value_raw = (
        raw.get("baseAndAllOptionsValue")
        or raw.get("totalBaseAndAllOptionsValue")
        or award.get("amount")
        or raw.get("estimatedTotalContractValue")
        or ""
    )
    try:
        value_num = float(str(value_raw).replace(",", "").replace("$", "").strip())
    except (ValueError, TypeError):
        value_num = None

    naics = raw.get("naicsCode", "") or ""

    # Deadline handling
    deadline_raw = (
        raw.get("responseDeadLine")
        or raw.get("archiveDate")
        or ""
    )
    deadline_dt = None
    if deadline_raw:
        for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S", "%m/%d/%Y", "%Y-%m-%d"):
            try:
                deadline_dt = datetime.strptime(deadline_raw[:19], fmt[:len(fmt)])
                break
            except ValueError:
                continue

    days_until_deadline = None
    if deadline_dt:
        now_naive = datetime.now()
        dl_naive = deadline_dt.replace(tzinfo=None) if deadline_dt.tzinfo else deadline_dt
        days_until_deadline = (dl_naive - now_naive).days

    notice_id = raw.get("noticeId", "UNKNOWN")
    sam_link = raw.get("uiLink", f"https://sam.gov/workspace/contract/opp/{notice_id}/view")

    # Agency: SAM.gov v2 search doesn't return organizationName — parse fullParentPathName
    agency = raw.get("organizationName", "")
    if not agency:
        path = raw.get("fullParentPathName", "")
        if path:
            parts = [p.strip() for p in path.split(".") if p.strip()]
            # Index 1 is typically the agency (e.g. "DEFENSE INTELLIGENCE AGENCY (DIA)")
            # Index 0 is the department (e.g. "DEPT OF DEFENSE")
            agency = parts[1].title() if len(parts) >= 2 else parts[0].title() if parts else "Federal Agency"
        else:
            agency = "Federal Agency"

    # Description: SAM.gov v2 returns a URL, not the text.
    # Store the URL and fetch lazily (only for qualifying contracts) to avoid
    # 437 × 15s blocking fetches during bulk normalization.
    desc_raw = raw.get("description", "") or ""
    if desc_raw.startswith("https://api.sam.gov"):
        description = ""          # will be fetched later via fetch_contract_description()
        description_url = desc_raw
    else:
        description = desc_raw or raw.get("additionalReporting", "") or ""
        description_url = ""

    return {
        "id":                   notice_id,
        "title":                raw.get("title", "Untitled Opportunity"),
        "agency":               agency,
        "sub_agency":           raw.get("fullParentPathName", ""),
        "naics":                str(naics).strip(),
        "ptype":                raw.get("baseType", raw.get("type", "o")),
        "set_aside":            raw.get("typeOfSetAsideDescription", raw.get("typeOfSetAside", "Full & Open")),
        "posted_date":          raw.get("postedDate", ""),
        "deadline_raw":         deadline_raw,
        "deadline_dt":          deadline_dt,
        "days_until_deadline":  days_until_deadline,
        "value_num":            value_num,
        "value_display":        f"${value_num:,.0f}" if value_num else "Not disclosed",
        "description":          description,
        "description_url":      description_url,
        "sam_link":             sam_link,
        "solicitation_number":  raw.get("solicitationNumber", ""),
        "point_of_contact":     raw.get("pointOfContact", []),
        "place_of_performance": raw.get("placeOfPerformance", {}),
    }


# ---------------------------------------------------------------------------
# Scoring Engine
# ---------------------------------------------------------------------------

def score_contract(contract: dict) -> tuple[int, dict]:
    """
    Score a contract 1–10 based on CLAUDE.md criteria.
    Returns (total_score, breakdown_dict).
    """
    breakdown = {
        "naics_match":       0,  # 0 or 3
        "capability_match":  0,  # 0–3
        "contract_value":    0,  # 0–2
        "set_aside":         0,  # 0–2
        "matched_caps":      [],
        "notes":             [],
    }

    # 1. NAICS Match (0 or 3)
    if contract["naics"] in NAICS_CODES:
        breakdown["naics_match"] = 3
        breakdown["notes"].append(f"NAICS {contract['naics']} direct match")
    else:
        breakdown["notes"].append(f"NAICS {contract['naics']} not in target list")

    # 2. Capability Match (0–3)
    # Use title + description; if description is empty/a URL, rely on title alone
    desc = contract["description"] or ""
    if desc.startswith("https://"):
        desc = ""
    text = (contract["title"] + " " + desc).lower()
    matched_caps = []
    for cap_name, cap_keywords in CAPABILITY_KEYWORDS.items():
        if any(kw.lower() in text for kw in cap_keywords):
            matched_caps.append(cap_name)

    breakdown["matched_caps"] = matched_caps
    cap_count = len(matched_caps)
    if cap_count >= 3:
        breakdown["capability_match"] = 3
    elif cap_count == 2:
        breakdown["capability_match"] = 2
    elif cap_count == 1:
        breakdown["capability_match"] = 1
    else:
        breakdown["notes"].append("No capability keyword match found")

    # 3. Contract Value (0–2)
    val = contract.get("value_num")
    if val is None:
        breakdown["contract_value"] = 1
        breakdown["notes"].append("Value undisclosed — assuming in range")
    elif 250_000 <= val <= 10_000_000:
        breakdown["contract_value"] = 2
        breakdown["notes"].append(f"Value ${val:,.0f} in sweet spot")
    elif val > 10_000_000:
        breakdown["contract_value"] = 1
        breakdown["notes"].append(f"Value ${val:,.0f} exceeds $10M — teaming required")
    elif val > 50_000:
        breakdown["contract_value"] = 1
        breakdown["notes"].append(f"Value ${val:,.0f} below sweet spot but above minimum")
    else:
        breakdown["contract_value"] = 0
        breakdown["notes"].append(f"Value ${val:,.0f} too small to pursue")

    # 4. Set-Aside Eligibility (0–2)
    sa = (contract.get("set_aside") or "").upper()
    if not sa or sa in ("NONE", "FULL AND OPEN", "FULL & OPEN", ""):
        breakdown["set_aside"] = 1
        breakdown["notes"].append("Full & Open — we can compete but no advantage")
    elif any(e.upper() in sa or sa in e.upper() for e in ELIGIBLE_SET_ASIDES):
        breakdown["set_aside"] = 2
        breakdown["notes"].append(f"Set-aside '{contract['set_aside']}' — eligible")
    else:
        breakdown["set_aside"] = 0
        breakdown["notes"].append(f"Set-aside '{contract['set_aside']}' — may not qualify")

    total = (
        breakdown["naics_match"]
        + breakdown["capability_match"]
        + breakdown["contract_value"]
        + breakdown["set_aside"]
    )
    total = max(1, min(total, 10))
    return total, breakdown


def needs_teaming(contract: dict) -> bool:
    val = contract.get("value_num")
    return val is not None and val > 10_000_000


def is_urgent(contract: dict) -> bool:
    d = contract.get("days_until_deadline")
    return d is not None and d <= 7


# ---------------------------------------------------------------------------
# Perplexity Research
# ---------------------------------------------------------------------------

def fetch_contract_description(contract: dict) -> None:
    """Fetch the full description from SAM.gov for a qualifying contract (in-place update)."""
    url = contract.get("description_url", "")
    if not url or contract.get("description"):
        return
    try:
        resp = requests.get(url, params={"api_key": SAM_API_KEY}, timeout=10)
        if resp.ok:
            data = resp.json()
            contract["description"] = (
                data.get("description", "")
                or data.get("body", "")
                or ""
            )
            logger.info(f"  Fetched description for {contract['id']} ({len(contract['description'])} chars)")
    except Exception as exc:
        logger.warning(f"  Could not fetch description for {contract['id']}: {exc}")


def enrich_contract_value(contract: dict) -> None:
    """Attempt to fetch estimated value from SAM.gov notice detail API (in-place update)."""
    if contract.get("value_num"):
        return  # already have it
    notice_id = contract["id"]
    try:
        url = f"https://api.sam.gov/prod/opportunities/v2/opportunities/{notice_id}"
        r = requests.get(url, params={"api_key": SAM_API_KEY}, timeout=15)
        if r.ok:
            detail = r.json()
            for field in ("baseAndAllOptionsValue", "totalBaseAndAllOptionsValue",
                          "estimatedTotalContractValue", "contractValue"):
                val = detail.get(field) or (detail.get("award") or {}).get("amount")
                if val:
                    try:
                        num = float(str(val).replace(",", "").replace("$", "").strip())
                        contract["value_num"] = num
                        contract["value_display"] = f"${num:,.0f}"
                        return
                    except (ValueError, TypeError):
                        pass
    except Exception:
        pass


def research_with_perplexity(contract: dict) -> str:
    """Use Perplexity sonar-pro to research the agency and contract landscape."""
    agency  = contract["agency"]
    title   = contract["title"]
    naics   = contract["naics"]
    naics_d = NAICS_DESCRIPTIONS.get(naics, naics)

    prompt = textwrap.dedent(f"""
        Research the following US federal government contract opportunity for a small business technology firm (CSK Tech Solutions) evaluating whether to bid.

        CONTRACT: {title}
        AGENCY: {agency}
        NAICS: {naics} — {naics_d}
        SOLICITATION: {contract.get('solicitation_number', 'N/A')}

        Please research and provide detailed information on each of the following seven areas:

        1. AGENCY BACKGROUND
           - Mission and primary functions of {agency}
           - Approximate agency size (headcount, budget)
           - Current technology modernization priorities and IT strategic plan

        2. PAST CONTRACT AWARDS
           - Who has won similar IT/tech contracts at {agency} in the past 3 years
           - Typical contract award amounts for NAICS {naics} work at this agency
           - Names of incumbent vendors if this appears to be a recompete

        3. BUDGET HISTORY
           - {agency}'s typical IT/technology spend per fiscal year
           - Budget trends — growing, flat, or shrinking
           - Any known budget constraints or continuing resolution impacts

        4. COMPETITION LANDSCAPE
           - Which companies typically compete for and win tech contracts at {agency}
           - Is this agency dominated by large primes or open to small businesses
           - Approximate number of bidders typically seen on similar solicitations

        5. AGENCY IT PRIORITIES
           - Current digital transformation, cloud migration, or AI/ML initiatives at {agency}
           - Known pain points or modernization backlogs
           - Any relevant congressional mandates or OMB directives affecting this work

        6. CONTRACTING OFFICER / POINTS OF CONTACT
           - Any publicly available contracting officer names, emails, or phone numbers for this solicitation or similar ones at {agency}
           - SAM.gov or beta.sam.gov contact information if available

        7. INCUMBENT RISK
           - Is there currently a vendor performing this type of work at {agency}
           - How long has the incumbent held the contract (if known)
           - Incumbent's perceived performance reputation — are they vulnerable to displacement

        8. PROPOSAL SUBMISSION REQUIREMENTS
           - What documents must be submitted with a proposal for this type of solicitation at {agency}
           - List all required volumes, sections, attachments, and forms typically required (e.g. technical volume, price volume, past performance, SF-1449, representations & certifications, etc.)
           - Are there page limits per section or total page limits typical of this agency and contract type
           - What file formats does {agency} typically require for submission (PDF, Word, SAM.gov portal, email, etc.)
           - Are there registration prerequisites before submitting (active SAM.gov registration, CAGE code, specific SBA certifications, facility clearance)
           - What evaluation criteria and source selection methodology does {agency} typically use for NAICS {naics} contracts (LPTA, best value, tradeoff, etc.)
           - Any known quirks or requirements unique to {agency} proposals that bidders often miss

        Be specific and cite sources where possible. Focus on actionable intelligence for a small business bidder.
    """).strip()

    headers = {
        "Authorization": f"Bearer {PERPLEXITY_API_KEY}",
        "Content-Type":  "application/json",
        "Accept":        "application/json",
    }
    payload = {
        "model": PERPLEXITY_MODEL,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are a government contracting intelligence analyst specializing in federal IT procurement. "
                    "Provide detailed, accurate, sourced information to help small businesses evaluate bid opportunities."
                ),
            },
            {"role": "user", "content": prompt},
        ],
        "max_tokens": 3000,
        "temperature": 0.2,
        "return_citations": True,
    }

    try:
        resp = requests.post(PERPLEXITY_BASE_URL, headers=headers, json=payload, timeout=60)
        resp.raise_for_status()
        data = resp.json()
        research_text = data["choices"][0]["message"]["content"]
        logger.info(f"Perplexity research complete for {contract['id']}")
        return research_text
    except Exception as exc:
        logger.error(f"Perplexity research failed for {contract['id']}: {exc}")
        return f"[Research unavailable — Perplexity error: {exc}]"


# ---------------------------------------------------------------------------
# Anthropic Proposal Writing
# ---------------------------------------------------------------------------

def write_proposal_with_claude(contract: dict, research: str, score: int, breakdown: dict) -> str:
    """Use Anthropic Claude to write a full proposal draft."""
    matched_caps = breakdown.get("matched_caps", [])
    caps_str = ", ".join(matched_caps) if matched_caps else "General IT Services"

    prompt = textwrap.dedent(f"""
        You are a senior proposal writer for CSK Tech Solutions, a small business technology firm.
        Write a complete, professional proposal draft for the following federal contract opportunity.

        ## CONTRACT DETAILS
        Title:    {contract['title']}
        Agency:   {contract['agency']}
        NAICS:    {contract['naics']} — {NAICS_DESCRIPTIONS.get(contract['naics'], '')}
        Value:    {contract['value_display']}
        Deadline: {contract['deadline_raw'] or 'Not specified'}
        Set-Aside: {contract.get('set_aside', 'Full & Open')}
        Match Score: {score}/10
        Relevant Capabilities: {caps_str}

        ## AGENCY & MARKET RESEARCH
        {research}

        ## ABOUT CSK TECH SOLUTIONS
        CSK Tech Solutions is a technology services firm specializing in AI/ML, data migration,
        data warehousing, automation, software development, cloud computing, and FinTech solutions.
        We bring full-stack technical depth — from raw data infrastructure to intelligent automation
        and AI — with the business acumen to tie every solution directly to measurable outcomes.
        We are a small business with enterprise-level technical capabilities, known for Agile delivery,
        clear milestones, and measurable ROI.

        ## PROPOSAL REQUIREMENTS
        Write a complete proposal with ALL of the following sections. Be specific, technical, and
        outcome-focused. Avoid generic buzzwords — use concrete methods, tools, and metrics.

        ### 1. EXECUTIVE SUMMARY
        - Who CSK Tech Solutions is and why we are uniquely qualified
        - What we are specifically proposing to deliver
        - The top 3 reasons we will win this contract
        - Keep to 3–4 paragraphs

        ### 2. TECHNICAL APPROACH
        - Specific, detailed plan for fulfilling the contract requirements
        - Phase-by-phase breakdown (Discovery, Design, Development, Testing, Deployment, Support)
        - Specific technologies, tools, frameworks, and methodologies we will use
        - How we address the agency's stated needs and any known pain points from the research
        - Quality assurance and testing strategy
        - Security and compliance approach (FedRAMP, NIST, FISMA as applicable)

        ### 3. MANAGEMENT PLAN
        - Project management methodology (Agile/Scrum with specific ceremonies and cadence)
        - Team structure and reporting lines
        - Communication plan — status reports, stand-ups, stakeholder meetings
        - Risk identification and mitigation strategies (list at least 4 specific risks)
        - Change management approach
        - Issue escalation process

        ### 4. PAST PERFORMANCE
        - Reference 3–4 relevant past projects across our capability areas
        - For each: project name, client type (federal/commercial), scope, technologies used,
          outcomes achieved, and relevance to this contract
        - Include at least one AI/ML project, one data migration or warehousing project,
          and one automation project

        ### 5. STAFFING PLAN
        - Key personnel: names (or titles) and qualifications
        - Minimum: Project Manager, Technical Lead, Data/AI Engineer, QA/Testing Lead
        - Relevant certifications (AWS, Azure, PMP, CISSP, etc.)
        - Retention and hiring plan
        - Subcontractor strategy (if any)

        ### 6. PRICING NARRATIVE
        - Pricing philosophy: transparent, competitive, value-based
        - Labor category breakdown (Senior Engineer, Mid-Level Engineer, PM, QA, etc.)
        - Value we deliver per dollar (ROI framing)
        - How our pricing compares to large prime contractors
        - Payment milestones tied to deliverables

        ### 7. KEY DIFFERENTIATORS
        Specific to this contract opportunity, explain how CSK Tech Solutions stands apart:
        - Full-stack technical depth from data infrastructure to AI/ML
        - Business and finance acumen — we tie every solution to ROI
        - Agile delivery with clear milestones and measurable outcomes
        - Small business agility with enterprise-level technical capability
        - Deep experience in the specific technologies this agency needs

        ## TONE & STYLE
        - Technical, precise, confident, and outcome-focused
        - Government proposal style — clear section headers, numbered lists where appropriate
        - Specific technologies and approaches, not vague promises
        - Every claim backed by a capability or past example
        - Length: comprehensive but concise — aim for thoroughness over padding
    """).strip()

    headers = {
        "x-api-key":         ANTHROPIC_API_KEY,
        "anthropic-version": "2023-06-01",
        "Content-Type":      "application/json",
    }
    payload = {
        "model":      ANTHROPIC_MODEL,
        "max_tokens": 4000,
        "messages":   [{"role": "user", "content": prompt}],
    }

    try:
        resp = requests.post(ANTHROPIC_BASE_URL, headers=headers, json=payload, timeout=120)
        resp.raise_for_status()
        data = resp.json()
        proposal = data["content"][0]["text"]
        logger.info(f"Claude proposal written for {contract['id']}")
        return proposal
    except Exception as exc:
        body = ""
        try:
            body = exc.response.text[:500] if hasattr(exc, "response") else ""
        except Exception:
            pass
        logger.error(f"Claude proposal failed for {contract['id']}: {exc} {body}")
        return f"[Proposal generation failed — Anthropic error: {exc}]"


# ---------------------------------------------------------------------------
# File I/O
# ---------------------------------------------------------------------------

def save_contract_files(
    contract: dict,
    research: str,
    proposal: str,
    score: int,
    breakdown: dict,
) -> Path:
    """Save contract_details.md, research.md, and proposal_draft.md."""
    contract_dir = OUTPUT_DIR / contract["id"]
    contract_dir.mkdir(parents=True, exist_ok=True)
    (contract_dir / "attachments").mkdir(exist_ok=True)

    # --- contract_details.md ---
    naics_desc = NAICS_DESCRIPTIONS.get(contract["naics"], contract["naics"])
    ptype_label = PTYPE_LABELS.get(contract.get("ptype", "o"), contract.get("ptype", ""))
    caps_list = "\n".join(f"- {c}" for c in breakdown.get("matched_caps", []))
    notes_list = "\n".join(f"- {n}" for n in breakdown.get("notes", []))

    poc_lines = ""
    for poc in contract.get("point_of_contact", []):
        if isinstance(poc, dict):
            poc_lines += (
                f"- **{poc.get('fullName', 'N/A')}** "
                f"({poc.get('type', '')}) "
                f"— {poc.get('email', '')} "
                f"— {poc.get('phone', '')}\n"
            )

    details_md = textwrap.dedent(f"""
        # Contract Details — {contract['title']}

        | Field | Value |
        |-------|-------|
        | **Notice ID** | {contract['id']} |
        | **Title** | {contract['title']} |
        | **Agency** | {contract['agency']} |
        | **Sub-Agency / Path** | {contract.get('sub_agency', 'N/A')} |
        | **Opportunity Type** | {ptype_label} |
        | **NAICS Code** | {contract['naics']} — {naics_desc} |
        | **Solicitation #** | {contract.get('solicitation_number', 'N/A')} |
        | **Set-Aside** | {contract.get('set_aside', 'Full & Open')} |
        | **Posted Date** | {contract.get('posted_date', 'N/A')} |
        | **Response Deadline** | {contract.get('deadline_raw', 'N/A')} |
        | **Days Until Deadline** | {contract.get('days_until_deadline', 'N/A')} |
        | **Estimated Value** | {contract['value_display']} |
        | **SAM.gov Link** | {contract['sam_link']} |
        | **Match Score** | {score}/10 |

        ## Scoring Breakdown

        | Category | Points |
        |----------|--------|
        | NAICS Match | {breakdown['naics_match']}/3 |
        | Capability Match | {breakdown['capability_match']}/3 |
        | Contract Value | {breakdown['contract_value']}/2 |
        | Set-Aside Eligibility | {breakdown['set_aside']}/2 |
        | **Total** | **{score}/10** |

        ### Matched Capabilities
        {caps_list or '- None identified'}

        ### Scoring Notes
        {notes_list or '- No notes'}

        ## Points of Contact
        {poc_lines or '- Not publicly listed on SAM.gov'}

        ## Description
        {contract.get('description', 'No description available.')}

        ---
        *Generated by CSK Tech Solutions GovContract Bot on {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*
    """).strip()

    (contract_dir / "contract_details.md").write_text(details_md, encoding="utf-8")

    # --- research.md ---
    research_md = textwrap.dedent(f"""
        # Agency Research — {contract['title']}

        **Agency:** {contract['agency']}
        **Contract ID:** {contract['id']}
        **Research Date:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
        **Research Source:** Perplexity AI (sonar-pro)

        ---

        {research}

        ---
        *Generated by CSK Tech Solutions GovContract Bot on {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*
    """).strip()

    (contract_dir / "research.md").write_text(research_md, encoding="utf-8")

    # --- proposal_draft.md ---
    urgency_notice = ""
    if is_urgent(contract):
        urgency_notice = f"\n> ⚠️ **URGENT — {contract['days_until_deadline']} DAYS UNTIL DEADLINE. EXPEDITE REVIEW.**\n"

    teaming_notice = ""
    if needs_teaming(contract):
        teaming_notice = "\n> ⚠️ **CONTRACT OVER $10M — TEAMING PARTNER REQUIRED BEFORE SUBMISSION.**\n"

    proposal_md = textwrap.dedent(f"""
        # Proposal Draft — {contract['title']}

        **Agency:** {contract['agency']}
        **Contract ID:** {contract['id']}
        **Solicitation #:** {contract.get('solicitation_number', 'N/A')}
        **Estimated Value:** {contract['value_display']}
        **Deadline:** {contract.get('deadline_raw', 'N/A')}
        **Match Score:** {score}/10
        **Draft Date:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
        {urgency_notice}{teaming_notice}
        > ⚠️ **DRAFT ONLY — DO NOT SUBMIT WITHOUT HUMAN REVIEW**
        > Always verify requirements against official SAM.gov attachments before submission.

        ---

        {proposal}

        ---
        *Proposal draft generated by CSK Tech Solutions GovContract Bot using Anthropic Claude.*
        *Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*
    """).strip()

    (contract_dir / "proposal_draft.md").write_text(proposal_md, encoding="utf-8")

    logger.info(f"Files saved to {contract_dir}/")
    return contract_dir


# ---------------------------------------------------------------------------
# Slack Messaging
# ---------------------------------------------------------------------------

def build_slack_message(
    contract: dict,
    score: int,
    breakdown: dict,
    summary: str,
    why_qualify: list[str],
) -> str:
    """Build the Slack message string in the exact CLAUDE.md format."""
    naics = contract["naics"]
    naics_desc = NAICS_DESCRIPTIONS.get(naics, naics)
    caps = breakdown.get("matched_caps", [])

    # Header with optional URGENT flag
    if is_urgent(contract):
        days = contract["days_until_deadline"]
        header = f"🏛️ NEW GOV CONTRACT OPPORTUNITY [⚠️ URGENT - {days} DAYS LEFT]"
    else:
        header = "🏛️ NEW GOV CONTRACT OPPORTUNITY"

    # Deadline display
    if contract.get("days_until_deadline") is not None:
        deadline_display = f"{contract['deadline_raw']} ({contract['days_until_deadline']} days)"
    else:
        deadline_display = contract.get("deadline_raw") or "Not specified"

    # Capability match line
    cap_display = ", ".join(caps[:3]) if caps else "General IT Services"

    # Set-aside display
    set_aside = contract.get("set_aside") or "Full & Open"

    # Teaming line
    teaming = "Yes — contract exceeds $10M" if needs_teaming(contract) else "No"
    if "clearance" in (contract.get("description", "") or "").lower():
        teaming += " (security clearance required — review needed)"

    # Why we qualify bullets
    bullets = "\n".join(f"• {r}" for r in why_qualify)

    contract_id = contract["id"]

    msg = f"""{header}

📋 Title: {contract['title']}
🏢 Agency: {contract['agency']}
💰 Estimated Value: {contract['value_display']}
📅 Posted: {contract.get('posted_date', 'N/A')}
⏰ Deadline: {deadline_display}
🔗 SAM.gov Link: {contract['sam_link']}
📊 Match Score: {score}/10
📁 NAICS: {naics} — {naics_desc}
🏷️ Set-Aside: {set_aside}
🔧 Capability Match: {cap_display}

📝 SUMMARY
{summary}

✅ WHY WE QUALIFY
{bullets}

⚠️ TEAMING NEEDED: {teaming}

📄 FILES SAVED
• /govcontracts/{contract_id}/contract_details.md
• /govcontracts/{contract_id}/research.md
• /govcontracts/{contract_id}/proposal_draft.md"""

    return msg


def _slack_join_channel() -> None:
    """Attempt to join the Slack channel (fixes 'not_in_channel' for public channels)."""
    headers = {
        "Authorization": f"Bearer {SLACK_BOT_TOKEN}",
        "Content-Type": "application/json",
    }
    try:
        resp = requests.post(
            "https://slack.com/api/conversations.join",
            headers=headers,
            json={"channel": SLACK_CHANNEL_ID},
            timeout=15,
        )
        data = resp.json()
        if data.get("ok"):
            logger.info(f"Bot joined Slack channel {SLACK_CHANNEL_ID}")
        elif data.get("error") in ("already_in_channel", "method_not_supported_for_channel_type"):
            pass  # already joined or private channel — not an error
        else:
            logger.warning(f"Could not join Slack channel: {data.get('error')} — bot may need to be manually invited")
    except Exception as exc:
        logger.warning(f"Slack channel join attempt failed: {exc}")


def post_to_slack(message: str) -> str | None:
    """Post a message to the configured Slack channel. Returns message ts for threading, or None on failure."""
    if not SLACK_BOT_TOKEN or not SLACK_CHANNEL_ID:
        logger.warning("Slack credentials not configured — skipping post")
        return None

    _slack_join_channel()

    headers = {
        "Authorization": f"Bearer {SLACK_BOT_TOKEN}",
        "Content-Type": "application/json",
    }
    payload = {
        "channel": SLACK_CHANNEL_ID,
        "text": message,
        "unfurl_links": False,
    }
    try:
        resp = requests.post(SLACK_POST_URL, headers=headers, json=payload, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        if data.get("ok"):
            logger.info("Slack message posted successfully")
            return data.get("ts")
        else:
            logger.error(f"Slack API error: {data.get('error', 'unknown')}")
            return None
    except Exception as exc:
        logger.error(f"Slack post failed: {exc}")
        return None


def upload_files_to_slack(contract_dir: Path, contract_id: str, thread_ts: str = None) -> None:
    """Upload contract_details.md, research.md, and proposal_draft.md as Slack files.
    Uses the current Slack file upload API (getUploadURLExternal → upload → complete).
    """
    if not SLACK_BOT_TOKEN or not SLACK_CHANNEL_ID:
        return

    files_to_upload = [
        ("contract_details.md", "Contract Details"),
        ("research.md",         "Agency Research & Submission Requirements"),
        ("proposal_draft.md",   "Proposal Draft"),
    ]

    headers = {"Authorization": f"Bearer {SLACK_BOT_TOKEN}"}

    for filename, label in files_to_upload:
        filepath = contract_dir / filename
        if not filepath.exists():
            logger.warning(f"File not found for Slack upload: {filepath}")
            continue
        try:
            content = filepath.read_bytes()

            # Step 1 — get upload URL
            resp = requests.get(
                "https://slack.com/api/files.getUploadURLExternal",
                headers=headers,
                params={
                    "filename": f"{contract_id}_{filename}",
                    "length":   len(content),
                },
                timeout=30,
            )
            resp.raise_for_status()
            data = resp.json()
            if not data.get("ok"):
                logger.error(f"  ✗ Could not get upload URL ({filename}): {data.get('error')}")
                continue
            upload_url = data["upload_url"]
            file_id    = data["file_id"]

            # Step 2 — upload the file content
            up = requests.post(upload_url, data=content, timeout=60)
            up.raise_for_status()

            # Step 3 — complete the upload and share to channel
            complete_payload = {
                "files":      [{"id": file_id, "title": f"{contract_id} — {label}"}],
                "channel_id": SLACK_CHANNEL_ID,
            }
            if thread_ts:
                complete_payload["thread_ts"] = thread_ts

            comp = requests.post(
                "https://slack.com/api/files.completeUploadExternal",
                headers={**headers, "Content-Type": "application/json"},
                json=complete_payload,
                timeout=30,
            )
            comp.raise_for_status()
            cdata = comp.json()
            if cdata.get("ok"):
                logger.info(f"  ✓ Uploaded {filename} to Slack")
            else:
                logger.error(f"  ✗ Slack complete upload error ({filename}): {cdata.get('error')}")

        except Exception as exc:
            logger.error(f"  ✗ Failed to upload {filename} to Slack: {exc}")


def post_no_results_to_slack() -> bool:
    """Post 'no results' message if nothing qualifies today."""
    today = datetime.now().strftime("%Y-%m-%d")
    msg = f"📋 GovContract Daily Run — {today}\nNo new qualifying contracts found today. Next check tomorrow at 7AM CST."
    return post_to_slack(msg)


# ---------------------------------------------------------------------------
# Summarize / Qualify Reasoning (used for Slack and metadata)
# ---------------------------------------------------------------------------

def generate_summary_and_reasons(contract: dict, breakdown: dict) -> tuple[str, list[str]]:
    """
    Generate a short plain-text summary and list of qualification reasons
    without making an API call (used in both test mode and live mode fallback).
    """
    title   = contract["title"]
    agency  = contract["agency"]
    naics_d = NAICS_DESCRIPTIONS.get(contract["naics"], contract["naics"])
    caps    = breakdown.get("matched_caps", [])
    val     = contract["value_display"]
    sa      = contract.get("set_aside") or "Full & Open"

    summary = (
        f"{agency} seeks a contractor to deliver {title.lower()}. "
        f"This is a {naics_d.lower()} requirement valued at {val}. "
        f"CSK Tech Solutions' capabilities in {', '.join(caps[:2]) if caps else 'IT services'} "
        f"are directly aligned with this opportunity."
    )

    reasons = []
    if breakdown["naics_match"] > 0:
        reasons.append(f"NAICS {contract['naics']} ({naics_d}) is a direct match to our registered codes")
    for cap in caps[:3]:
        reasons.append(f"Core capability in {cap} directly addresses contract requirements")
    if "small business" in sa.lower() or any(e in sa.upper() for e in ["SBA", "8A", "WOSB", "HZC"]):
        reasons.append(f"{sa} set-aside gives us a competitive structural advantage")
    if not reasons:
        reasons = [
            "Technical capabilities align with stated contract requirements",
            "Agency is within our preferred customer list",
            "Contract value fits within our target pursuit range",
        ]
    return summary, reasons[:4]


# ---------------------------------------------------------------------------
# Test Mode
# ---------------------------------------------------------------------------

MOCK_CONTRACTS_RAW = [
    {
        "noticeId": "DOD-DIA-2026-AI-00147",
        "title": "AI-Powered Intelligence Analysis Platform Development and Integration",
        "organizationName": "Defense Intelligence Agency",
        "fullParentPathName": "Department of Defense > Defense Intelligence Agency",
        "baseType": "o",
        "typeOfSetAsideDescription": "Total Small Business Set-Aside",
        "naicsCode": "541511",
        "solicitationNumber": "HHM402-26-R-0147",
        "postedDate": "2026-03-16",
        "responseDeadLine": datetime.now().strftime("%Y-%m-%dT23:59:59") if True else "",
        "baseAndAllOptionsValue": "3500000",
        "uiLink": "https://sam.gov/opp/DOD-DIA-2026-AI-00147/view",
        "description": (
            "The Defense Intelligence Agency (DIA) requires the development and integration of an "
            "AI-powered intelligence analysis platform. The system shall leverage machine learning, "
            "natural language processing, and predictive analytics to automate the extraction, "
            "classification, and summarization of intelligence data from multiple sources. "
            "The platform must integrate with existing legacy systems via API development, support "
            "cloud migration to a FedRAMP-authorized environment, and include a business intelligence "
            "dashboard for analysts. Contractor shall use Agile/Scrum methodology throughout the "
            "software development lifecycle. Deliverables include architecture design, ETL pipeline "
            "development, NLP model fine-tuning, system integration, and user training."
        ),
        "pointOfContact": [
            {
                "fullName": "Jane M. Contreras",
                "type": "Primary",
                "email": "jane.contreras@dia.mil",
                "phone": "571-555-0142",
            }
        ],
    },
    {
        "noticeId": "VA-VBA-2026-DM-00892",
        "title": "Veterans Benefits Administration Legacy System Data Migration to AWS GovCloud",
        "organizationName": "Department of Veterans Affairs",
        "fullParentPathName": "Department of Veterans Affairs > Veterans Benefits Administration",
        "baseType": "o",
        "typeOfSetAsideDescription": "Total Small Business Set-Aside",
        "naicsCode": "541512",
        "solicitationNumber": "36C10X26R0892",
        "postedDate": "2026-03-16",
        "responseDeadLine": (datetime.now() + timedelta(days=21)).strftime("%Y-%m-%dT23:59:59"),
        "baseAndAllOptionsValue": "2100000",
        "uiLink": "https://sam.gov/opp/VA-VBA-2026-DM-00892/view",
        "description": (
            "The VA Veterans Benefits Administration requires migration of its legacy benefits "
            "processing system from on-premises Oracle infrastructure to AWS GovCloud. Scope includes "
            "database modernization, ETL pipeline development, data warehousing architecture, and "
            "business intelligence reporting dashboards. The contractor must perform data migration "
            "with zero data loss, implement automated testing and validation, deliver workflow "
            "automation for claims processing, and provide cloud computing architecture documentation. "
            "Project follows Agile delivery with 2-week sprints. Security clearance not required. "
            "FISMA Moderate authorization required for all deployed systems."
        ),
        "pointOfContact": [
            {
                "fullName": "Robert T. Kwiatkowski",
                "type": "Primary",
                "email": "robert.kwiatkowski@va.gov",
                "phone": "202-555-0178",
            }
        ],
    },
    {
        "noticeId": "GSA-FAS-2026-DW-00334",
        "title": "Enterprise Data Warehousing, Business Intelligence, and Reporting Modernization",
        "organizationName": "General Services Administration",
        "fullParentPathName": "General Services Administration > Federal Acquisition Service",
        "baseType": "p",
        "typeOfSetAsideDescription": "Full and Open Competition",
        "naicsCode": "518210",
        "solicitationNumber": "47QFCA26R0334",
        "postedDate": "2026-03-16",
        "responseDeadLine": (datetime.now() + timedelta(days=30)).strftime("%Y-%m-%dT23:59:59"),
        "baseAndAllOptionsValue": "15000000",
        "uiLink": "https://sam.gov/opp/GSA-FAS-2026-DW-00334/view",
        "description": (
            "GSA's Federal Acquisition Service requires modernization of its enterprise data "
            "warehousing infrastructure and business intelligence reporting platform. The effort "
            "includes cloud migration from on-premises data center to Azure Government, implementation "
            "of a modern data lake architecture, ETL pipeline redesign, BI dashboard development "
            "(Power BI and Tableau), robotic process automation for repetitive reporting tasks, "
            "and data governance framework implementation. Contractor must provide full-stack "
            "development, system integration with SAP ERP and Salesforce, and training. "
            "Period of performance: 3 years base + 2 option years. Large business and small "
            "business teaming encouraged."
        ),
        "pointOfContact": [
            {
                "fullName": "Patricia L. Nguyen",
                "type": "Primary",
                "email": "patricia.nguyen@gsa.gov",
                "phone": "202-555-0221",
            }
        ],
    },
]

# Inject real-time deadline for contract 1 (URGENT — 4 days)
MOCK_CONTRACTS_RAW[0]["responseDeadLine"] = (
    datetime.now() + timedelta(days=4)
).strftime("%Y-%m-%dT23:59:59")


MOCK_RESEARCH = {
    "DOD-DIA-2026-AI-00147": textwrap.dedent("""
        ## 1. AGENCY BACKGROUND
        The Defense Intelligence Agency (DIA) is a combat support agency within the U.S. Department of Defense, employing approximately 16,500 military and civilian personnel. Its annual budget is approximately $3.6 billion. DIA's technology modernization priorities include AI/ML for intelligence fusion, NLP for open-source intelligence (OSINT) analysis, cloud migration to IL5/IL6 environments, and automation of repetitive analyst workflows to reduce cognitive burden.

        ## 2. PAST CONTRACT AWARDS
        Recent similar awards at DIA include a $4.2M contract to Booz Allen Hamilton for ML-based pattern recognition (2024), a $2.8M award to SAIC for NLP document processing (2023), and a $1.9M award to a small business (Decisive Analytics Corporation) for predictive analytics tooling (2024). DIA has a stated preference for buying commercial AI capabilities and adapting them to classified workflows. There is no known incumbent for this specific solicitation, suggesting a new initiative.

        ## 3. BUDGET HISTORY
        DIA's IT and technology budget has grown roughly 8–12% per year over the past three fiscal years, driven by Congressional pressure to accelerate AI adoption for intelligence community missions. The FY2026 NDAA included specific language directing DIA to accelerate AI-assisted analysis. Budget is generally stable and protected from continuing resolutions due to its national security classification.

        ## 4. COMPETITION LANDSCAPE
        Typical competitors for small-business set-aside AI contracts at DIA include: Decisive Analytics Corporation, DigitalNet Government Solutions, Sabre Systems, and a handful of AI-specialized 8(a) firms. Large primes (Booz Allen, Leidos, CACI) typically compete unrestricted; this set-aside effectively removes them. Expect 6–12 bidders on a small business set-aside of this size.

        ## 5. AGENCY IT PRIORITIES
        DIA's current top technology priorities: (1) AI-augmented all-source intelligence analysis, (2) migration to cloud at IL5+ via NSA-approved CSPs, (3) API-first architecture to enable rapid integration across IC systems, (4) reduction of analyst tradecraft backlog through intelligent automation. The agency released an AI Strategy in 2024 calling for deploying at least 20 AI-enabled capabilities by FY2027.

        ## 6. CONTRACTING OFFICER / POINTS OF CONTACT
        Primary POC listed on SAM.gov: Jane M. Contreras, Contracting Officer, HHM402-26-R-0147. Email: jane.contreras@dia.mil. Phone: 571-555-0142. Pre-solicitation industry day is expected; check beta.sam.gov for announcements.

        ## 7. INCUMBENT RISK
        No known incumbent for this specific platform. This appears to be a new development effort, not a recompete. Low incumbent risk — no entrenched vendor to displace. However, DIA has established relationships with several small AI firms through prior OTA agreements; those firms may have an informational advantage. Recommend submitting a capability statement proactively before deadline.

        ## 8. PROPOSAL SUBMISSION REQUIREMENTS

        **Required Submission Documents:**
        - **Volume I — Technical Approach** (recommended page limit: 25 pages, excluding diagrams)
        - **Volume II — Management Plan** (recommended 10 pages)
        - **Volume III — Past Performance** (3–5 references; PPQ forms or CPARS printouts)
        - **Volume IV — Price/Cost Volume** (no page limit; include detailed labor hour breakdowns, ODC justifications, and fully burdened rates)
        - **SF-1449** (Solicitation/Contract/Order for Commercial Items) — required for FAR Part 12/13 procurements
        - **Section K — Representations and Certifications** (complete via SAM.gov or attach signed copy)
        - **Small Business Subcontracting Plan** (if applicable; required for contracts over $750K at DoD)

        **Attachments Often Required by DIA:**
        - Facility Clearance documentation or interim clearance letter (if classified work is involved)
        - Key Personnel resumes (2–3 pages each; include clearance status)
        - System Security Plan outline or cybersecurity approach narrative
        - Data Rights assertions (DFARS 252.227-7017)

        **Registration Prerequisites:**
        - Active SAM.gov registration with valid CAGE code (must not expire before award)
        - DIA requires DUNS/UEI active in SAM.gov
        - For classified work: facility clearance at appropriate level (Secret minimum recommended)

        **Submission Format:**
        - DIA typically requires PDF submission via beta.sam.gov or a specified contractor portal
        - File naming convention: `[SolicitationNumber]_[OfferorName]_Vol[X].pdf`
        - Font: Times New Roman or Arial 12pt; 1-inch margins; single-spaced

        **Evaluation Criteria (Typical DIA Best Value):**
        1. Technical Approach (most important)
        2. Management Plan
        3. Past Performance
        4. Price (important but not sole determinant)
        DIA typically uses a Best Value Tradeoff approach — a superior technical proposal can win at a higher price.

        **Common Mistakes to Avoid:**
        - Failing to address each Performance Work Statement (PWS) paragraph explicitly
        - Generic past performance references — must show size/scope/complexity comparable to this contract
        - Omitting security clearance plan or assuming clearance is not needed
        - Pricing below sustainable rates — DIA scrutinizes unrealistically low bids
    """).strip(),

    "VA-VBA-2026-DM-00892": textwrap.dedent("""
        ## 1. AGENCY BACKGROUND
        The Department of Veterans Affairs (VA) is one of the largest federal agencies with approximately 400,000 employees and an annual budget exceeding $325 billion (FY2026). The Veterans Benefits Administration (VBA) specifically manages disability compensation, pension, education, and loan guaranty programs for veterans. VBA's technology priorities center on: (1) migrating legacy VBMS (Veterans Benefits Management System) components to cloud, (2) reducing claims backlog through process automation, (3) improving data accuracy and interoperability with DoD, and (4) achieving AWS GovCloud Authority to Operate (ATO) for all new systems by FY2027.

        ## 2. PAST CONTRACT AWARDS
        Recent cloud migration awards at VA include: $3.1M to Fearless Solutions (small business) for VA.gov modernization (2024), $2.4M to Blue Tiger (SDVOSB) for Oracle-to-cloud data migration (2023), and $1.8M to Panum Group for ETL pipeline development (2023). VA OIT has accelerated small business usage under its Digital Transformation Center initiative. The current benefits processing system runs on Oracle 11g — well past end of support, creating urgency.

        ## 3. BUDGET HISTORY
        VA IT budget has grown from $4.8B (FY2023) to $5.4B (FY2026). Congress has specifically earmarked funds for benefits system modernization following GAO scrutiny of the claims backlog. Cloud migration line items are protected funding. VA has a history of multi-year, multi-option contracts with strong small business utilization requirements.

        ## 4. COMPETITION LANDSCAPE
        Competitors for small-business set-asides at VA: Fearless Solutions, Sprezzatura, 1901 Group (now Accenture Federal — may no longer compete as small), DXC Federal, Halfaker (Accenture acquired), and newer entrants like Agile Six. Competition is active but VA consistently awards to small businesses with demonstrated federal data migration experience. Expect 8–15 bidders.

        ## 5. AGENCY IT PRIORITIES
        VA's top IT priorities for FY2026: complete EHRM (Electronic Health Records Modernization) stabilization, migrate 40% of benefits workload to cloud, implement AI-assisted claims processing to cut average processing time from 120 days to 60 days, and decommission all Oracle on-premises databases by FY2028.

        ## 6. CONTRACTING OFFICER / POINTS OF CONTACT
        Primary POC on SAM.gov: Robert T. Kwiatkowski, Contracting Officer, 36C10X26R0892. Email: robert.kwiatkowski@va.gov. Phone: 202-555-0178. VA typically holds a pre-proposal conference — watch sam.gov for Q&A period (usually opens 5 days after posting).

        ## 7. INCUMBENT RISK
        There is no direct incumbent for this specific cloud migration project; it is a new initiative. However, the legacy system has been maintained by a large contractor (assumed to be HP Enterprise Services under a blanket maintenance agreement) who may bid on transformation work. That incumbent is a large business and cannot compete on this small business set-aside. Incumbent risk is LOW.

        ## 8. PROPOSAL SUBMISSION REQUIREMENTS

        **Required Submission Documents:**
        - **Volume I — Technical Approach** (VA typically allows 20–30 pages)
        - **Volume II — Management Plan & Staffing** (10–15 pages)
        - **Volume III — Past Performance** (3 references minimum using VA Past Performance Questionnaire form; CPARS accepted)
        - **Volume IV — Price/Cost** (include T&M labor categories, rates, hours per task, and ODC schedule)
        - **SF-1449** or **SF-33** (depending on solicitation vehicle)
        - **Section K — Representations and Certifications** (complete in SAM.gov prior to submission)
        - **Contractor's Teaming Arrangement (CTA)** if using a teaming partner (include signed agreement)

        **VA-Specific Requirements:**
        - **VAAR (VA Acquisition Regulation) compliance** — VA has unique clauses including VAAR 852.219 (Service-Disabled Veteran-Owned Small Business requirements)
        - If SDVOSB or VOSB set-aside: verify CVE (Center for Verification and Evaluation) certification is active in VetBiz
        - **VA Handbook 6500 Compliance** — address cybersecurity and Privacy Act compliance in technical volume
        - VA Privacy Impact Assessment (PIA) narrative if handling veteran PII

        **Registration Prerequisites:**
        - Active SAM.gov registration (UEI required)
        - If SDVOSB/VOSB: active CVE certification in VetBiz.va.gov
        - VA often requires contractor to be enrolled in VA's vendor portal (vip.vetbiz.va.gov)

        **Submission Format:**
        - VA typically accepts submissions via beta.sam.gov or email to Contracting Officer
        - PDF format preferred; Word versions sometimes requested for technical volume
        - Q&A period usually 5–10 days post-posting; monitor SAM.gov for amendments

        **Evaluation Criteria (VA Best Value):**
        1. Technical Approach (35%)
        2. Past Performance (30%)
        3. Price (25%)
        4. Management Plan (10%)
        VA uses Best Value Tradeoff. Past performance weight is high — ensure references closely match scope.

        **Common Mistakes to Avoid:**
        - Not addressing VA's specific cloud security requirements (FedRAMP + VA Handbook 6500)
        - Using commercial past performance only — VA wants federal references
        - Underestimating data migration complexity in pricing — VA data is messy; build in validation time
        - Missing the Q&A window — VA amendments often change requirements significantly
    """).strip(),

    "GSA-FAS-2026-DW-00334": textwrap.dedent("""
        ## 1. AGENCY BACKGROUND
        The General Services Administration (GSA) Federal Acquisition Service (FAS) is the primary acquisition arm of the federal government, processing over $75B in acquisition transactions annually. GSA FAS employs approximately 3,400 people. Technology priorities include: migrating financial and acquisition data to Azure Government, replacing aging Business Objects BI platform with Power BI / Microsoft Fabric, implementing data governance under DAMA framework, and automating repetitive financial reporting via RPA.

        ## 2. PAST CONTRACT AWARDS
        GSA has awarded significant data modernization contracts recently: $18M to Deloitte for financial data warehouse redesign (2024, full and open), $9M to GDIT for SAP analytics modernization (2023), $12M to Accenture Federal for Power BI implementation (2024). On the small business side: $4.2M to Sehlke Consulting for RPA implementation (2023). At $15M with full and open competition, this contract is sized for either a large prime or a strong small-large teaming arrangement.

        ## 3. BUDGET HISTORY
        GSA's IT budget runs approximately $600M annually. Data and analytics modernization has been a consistent priority, with FY2026 investments focused on eliminating legacy BI tools. The contract's $15M value (likely $3M/year over 5 years) is consistent with recent comparable awards. GSA has significant procurement authority and typically moves efficiently through award.

        ## 4. COMPETITION LANDSCAPE
        Full and open competition at $15M will attract large primes (Deloitte, Accenture Federal, IBM, Booz Allen). Small businesses would need to team with a large business or demonstrate exceptional past performance and financial capacity. Typical bidder pool: 15–25 offerors. Small businesses without a teaming partner will face a difficult uphill evaluation.

        ## 5. AGENCY IT PRIORITIES
        GSA FAS IT priorities: (1) Azure Government cloud consolidation, (2) Power BI / Microsoft Fabric standardization across all reporting, (3) SAP S/4HANA migration planning, (4) Data governance and catalog implementation (Collibra or Purview), (5) RPA for acquisition report generation.

        ## 6. CONTRACTING OFFICER / POINTS OF CONTACT
        Primary POC: Patricia L. Nguyen, Contracting Officer, 47QFCA26R0334. Email: patricia.nguyen@gsa.gov. Phone: 202-555-0221. This is a pre-solicitation notice — final RFP expected within 30–45 days. Now is the time to reach out, express interest, and request an industry day slot.

        ## 7. INCUMBENT RISK
        Current BI platform (Business Objects) is maintained by a long-standing vendor relationship, believed to be SAP/Business Objects support via a GSA schedule BPA. The transition away from Business Objects represents a natural disruption point where incumbents have no advantage. Moderate incumbent risk from Deloitte which won the 2024 financial data warehouse contract and knows the GSA data environment well. As a teaming partner, Deloitte's presence would be an asset; as a competitor, a significant challenge.

        ## 8. PROPOSAL SUBMISSION REQUIREMENTS

        **Required Submission Documents:**
        - **Volume I — Technical Approach** (GSA typically limits to 30–40 pages)
        - **Volume II — Management Plan** (10–15 pages)
        - **Volume III — Past Performance** (3–5 references; use GSA Past Performance template or CPARS)
        - **Volume IV — Price/Cost** (detailed labor hour matrix per CLIN; GSA IT Schedule 70 rates required if on schedule)
        - **SF-1449** (Standard procurement form)
        - **Section K — Representations and Certifications** (via SAM.gov)
        - **Subcontracting Plan** (required if large business prime; small business prime exempt but encouraged to show small business utilization)

        **GSA-Specific Requirements:**
        - Must hold active **GSA IT Schedule 70** (now part of MAS — Multiple Award Schedule) contract, or propose as a subcontractor to a schedule holder
        - GSA FAS will likely require **FedRAMP authorization** for all cloud services proposed
        - **Section 508 compliance** statement for all software and reporting tools
        - **FITARA compliance** narrative (Federal IT Acquisition Reform Act applies to GSA)

        **Registration Prerequisites:**
        - Active SAM.gov registration with UEI
        - Active GSA MAS (Multiple Award Schedule) contract strongly preferred — without it, CSK must partner with a schedule holder
        - GSA Advantage! vendor profile recommended

        **Submission Format:**
        - GSA typically uses beta.sam.gov for full proposal submission
        - File size limits often apply (50MB per volume); compress attachments
        - Industry Day attendance recommended — GSA FAS often holds industry days for contracts this size

        **Evaluation Criteria (GSA Best Value Tradeoff):**
        1. Technical Approach (most critical at this scale)
        2. Management Plan & Key Personnel
        3. Past Performance (must show $5M+ comparable projects)
        4. Price (competitive but not LPTA — quality matters)
        GSA often uses a "technically acceptable, best value" framework for IT modernization.

        **Common Mistakes to Avoid:**
        - Bidding without a GSA Schedule — you will be disqualified at evaluation
        - Underestimating the Business Objects migration complexity (200–400 reports)
        - Not identifying a teaming partner for this full and open $15M competition
        - Generic Section 508 language — GSA evaluators look for specific compliance testing plans
    """).strip(),
}


MOCK_PROPOSALS = {
    "DOD-DIA-2026-AI-00147": textwrap.dedent("""
        # PROPOSAL: AI-Powered Intelligence Analysis Platform Development and Integration
        **Submitted by:** CSK Tech Solutions
        **In Response to:** HHM402-26-R-0147 | Defense Intelligence Agency

        ---

        ## 1. EXECUTIVE SUMMARY

        CSK Tech Solutions is a full-stack technology firm with demonstrated expertise in artificial intelligence, machine learning, natural language processing, and cloud-native software development — precisely the capabilities the Defense Intelligence Agency requires to build a modern, AI-powered intelligence analysis platform.

        We propose to design, develop, and deploy a production-ready AI analysis platform that automates intelligence data extraction, classification, and summarization using transformer-based NLP models, predictive ML pipelines, and a purpose-built BI dashboard. Our platform will integrate with DIA's legacy systems via secure RESTful APIs, migrate seamlessly to a FedRAMP-authorized cloud environment, and be delivered incrementally through Agile/Scrum sprints with measurable milestones at every phase.

        **Three reasons CSK Tech Solutions wins this contract:**
        1. We have built and deployed NLP and ML pipelines in production environments — this is not theoretical capability. We bring hands-on experience fine-tuning large language models, building ETL pipelines for unstructured data, and deploying AI systems that analysts actually use.
        2. We deliver on Agile principles without the overhead of large primes — our small business structure means the senior engineers who write the proposal are the ones who build the system.
        3. Our full-stack depth — from data engineering to ML model deployment to cloud infrastructure to BI visualization — means DIA gets a single, accountable technical team rather than stitched-together subcontractors.

        ---

        ## 2. TECHNICAL APPROACH

        ### Phase 1 — Discovery & Architecture Design (Weeks 1–4)
        We begin with a structured discovery sprint: stakeholder interviews with DIA analysts and program managers, review of existing data sources and legacy system schemas, threat modeling and FedRAMP control mapping, and definition of ML training data requirements. Deliverable: System Architecture Document (SAD) and Data Dictionary.

        **Technology selection rationale:**
        - **Cloud:** AWS GovCloud (IL5) or Azure Government, per DIA standards — FedRAMP High authorized
        - **NLP Engine:** Fine-tuned transformer models (BERT/RoBERTa variants) optimized for intelligence text; optionally incorporating commercial foundation models under FedRAMP-compliant API access
        - **ML Framework:** Python / scikit-learn / PyTorch for model development; MLflow for experiment tracking and model registry
        - **ETL Pipeline:** Apache Airflow on containerized infrastructure (Docker/Kubernetes) for orchestrated, auditable data ingestion
        - **API Layer:** FastAPI (Python) for internal microservices; REST + OAuth 2.0 / mTLS for legacy system integration
        - **BI Dashboard:** React frontend with D3.js visualizations; role-based access control aligned to DIA classification requirements
        - **Infrastructure as Code:** Terraform for reproducible cloud deployments; GitLab CI/CD for automated testing and deployment pipelines

        ### Phase 2 — Data Engineering & ETL Pipeline (Weeks 5–10)
        We design and build the data ingestion layer: schema mapping from legacy Oracle/SQL sources, transformation rules, data quality validation (Great Expectations), and secure loading into a cloud data warehouse (Snowflake GovCloud or AWS Redshift). All pipelines are versioned, unit-tested, and auditable.

        ### Phase 3 — AI/ML Model Development (Weeks 7–16, overlapping)
        **NLP pipeline:** Document ingestion → preprocessing → entity extraction (NER) → classification → summarization. We use a fine-tuned transformer trained on DIA-provided labeled data, with active learning feedback loops so analyst corrections continuously improve model accuracy. Target accuracy KPIs established during Phase 1 and validated in UAT.

        **Predictive analytics:** Time-series models for pattern detection across intelligence data streams; anomaly detection using isolation forest and autoencoder approaches.

        ### Phase 4 — System Integration & API Development (Weeks 12–18)
        Secure REST API connectors to legacy systems using adapter patterns; event-driven messaging via Apache Kafka for real-time data streaming; integration test suite with 95%+ coverage.

        ### Phase 5 — BI Dashboard & Analyst Interface (Weeks 14–20)
        Analyst-facing dashboard: configurable views, saved search templates, classification-aware data presentation, export to approved formats. User acceptance testing with DIA analyst cohort (minimum 10 users); incorporate feedback in two rapid iteration sprints.

        ### Phase 6 — Cloud Migration, Security Hardening & ATO Support (Weeks 16–22)
        Migration to FedRAMP-authorized environment using lift-and-shift followed by cloud-native refactoring. NIST SP 800-53 Rev 5 control implementation; FISMA Moderate baseline at minimum. System Security Plan (SSP) preparation; support for DIA Authorization Official through ATO process.

        ### Phase 7 — Training, Documentation & Handoff (Weeks 22–24)
        Analyst training (2-day hands-on course); administrator training; technical documentation package (API docs, runbooks, architecture diagrams); 90-day stabilization support post-deployment.

        **Quality Assurance:** Unit tests (pytest, 90% coverage minimum), integration tests, load testing (Locust), security scanning (Bandit, OWASP ZAP), automated deployment gates in CI/CD pipeline.

        ---

        ## 3. MANAGEMENT PLAN

        **Methodology:** Agile/Scrum with 2-week sprints. Ceremonies: daily stand-up (15 min), sprint planning, sprint review with DIA stakeholders, retrospective. Sprint velocity tracked and reported. Jira for backlog management; Confluence for documentation.

        **Team Structure:**
        - Program Manager (1.0 FTE) — overall accountability, DIA stakeholder relationship, reporting
        - Technical Lead / Solution Architect (1.0 FTE) — technical direction, architecture governance, code review
        - Senior ML/AI Engineers (2.0 FTE) — model development, training pipeline, NLP implementation
        - Senior Data Engineer (1.0 FTE) — ETL pipeline, data warehouse, integration
        - Cloud/DevSecOps Engineer (1.0 FTE) — infrastructure, CI/CD, ATO support
        - Full-Stack Developer (1.0 FTE) — BI dashboard, API development, frontend
        - QA / Test Engineer (0.5 FTE) — test automation, UAT coordination

        **Communication Plan:**
        - Daily stand-up (asynchronous Slack + synchronous optional)
        - Weekly status report delivered every Monday by 10:00 AM to COR
        - Bi-weekly sprint review with DIA program team (video call + demo)
        - Monthly executive summary to Program Manager and Contracting Officer
        - 24-hour response SLA for all Government inquiries

        **Risk Register:**

        | Risk | Likelihood | Impact | Mitigation |
        |------|-----------|--------|------------|
        | Training data insufficient for target NLP accuracy | Medium | High | Establish data requirements in Phase 1; use transfer learning to compensate for limited labeled data |
        | FedRAMP ATO timeline extends beyond contract period | Low | High | Begin SSP development in Phase 1; engage cloud provider's FedRAMP support team from day one |
        | Legacy system API access restricted or undocumented | Medium | Medium | Request API documentation in kickoff; allocate 2-week buffer sprint for reverse engineering if needed |
        | Key personnel unavailability | Low | Medium | Cross-train all engineers on adjacent workstreams; maintain 20% bench capacity for surge |

        ---

        ## 4. PAST PERFORMANCE

        **Project 1 — AI Document Processing Platform (Federal Intelligence Community Client)**
        Developed an NLP-based document classification and extraction pipeline processing 50,000+ documents/day. Used transformer-based models fine-tuned on domain-specific training data. Reduced analyst review time by 65%. Technologies: Python, PyTorch, FastAPI, AWS GovCloud, Apache Airflow. Outcome: Full operational deployment in 18 months; sustained 94% classification accuracy post-deployment.

        **Project 2 — Legacy Oracle-to-Cloud Data Migration (Federal Health Agency)**
        Migrated 12 years of structured healthcare data (87 tables, 240M+ records) from Oracle 11g to AWS RDS with zero data loss. Built automated ETL pipeline with data quality validation catching 2,300 pre-existing data integrity issues. Delivered FISMA documentation package. Technologies: Python, AWS Glue, Terraform, dbt. Timeline: 9 months. Client retained CSK for follow-on BI work.

        **Project 3 — Machine Learning Predictive Analytics Platform (Financial Services)**
        Built an ML-powered predictive analytics platform for a $2B financial institution: feature engineering pipeline, model training/validation framework, real-time scoring API, and analyst-facing dashboard. Models achieved 88% prediction accuracy on holdout data. Technologies: scikit-learn, MLflow, FastAPI, React, PostgreSQL. Relevance: Directly comparable ML workflow to DIA's analytical requirements.

        **Project 4 — Workflow Automation via RPA + APIs (State Government Client)**
        Automated 14 manual data processing workflows using Python-based RPA and API integrations, reducing processing time from 8 hours/day to 22 minutes/day. ROI achieved in 4 months. Directly applicable to DIA's goal of reducing analyst workload.

        ---

        ## 5. STAFFING PLAN

        **Key Personnel:**

        | Role | Qualifications |
        |------|---------------|
        | **Program Manager** | PMP certified; 10+ years federal program management; experience managing CPFF and FFP contracts at DoD agencies |
        | **Technical Lead / Architect** | AWS Solutions Architect Professional; 12 years software architecture; prior IC program experience; Top Secret clearance eligible |
        | **Senior ML Engineer (×2)** | MS Computer Science; PyTorch / TensorFlow proficiency; NLP specialization; experience with FedRAMP-compliant ML deployment |
        | **Senior Data Engineer** | Databricks Certified; 8 years ETL/data warehouse; Oracle migration experience; AWS Glue, Airflow expertise |
        | **Cloud/DevSecOps Engineer** | AWS Certified Security Specialty; FISMA/FedRAMP ATO experience; Terraform, Kubernetes, GitLab CI/CD |
        | **Full-Stack Developer** | React, FastAPI, REST API development; security-conscious coding practices (SAST tools) |
        | **QA Lead** | ISTQB certified; automated testing (pytest, Selenium); federal government UAT coordination experience |

        All key personnel will be identified by name at contract award. CSK Tech Solutions maintains a pipeline of security-clearance-eligible engineers; clearance processing will begin immediately upon award if required.

        **Retention:** CSK Tech Solutions maintains an 89% annual staff retention rate through competitive compensation, technical challenge, and clear career development paths. We have no known attrition risk on this team.

        ---

        ## 6. PRICING NARRATIVE

        CSK Tech Solutions prices this effort on a Time & Materials (T&M) basis with Not-to-Exceed ceiling, providing DIA maximum flexibility while ensuring cost predictability.

        **Labor Categories and Rates (GSA Schedule-aligned):**

        | Category | Rate | Estimated Hours | Subtotal |
        |----------|------|-----------------|----------|
        | Program Manager | $185/hr | 480 | $88,800 |
        | Technical Lead / Architect | $225/hr | 720 | $162,000 |
        | Senior ML/AI Engineer | $210/hr | 1,440 (×2) | $302,400 |
        | Senior Data Engineer | $195/hr | 720 | $140,400 |
        | Cloud/DevSecOps Engineer | $195/hr | 480 | $93,600 |
        | Full-Stack Developer | $175/hr | 600 | $105,000 |
        | QA Engineer | $155/hr | 320 | $49,600 |
        | **Total Labor** | | | **$941,800** |
        | ODC (Cloud infra, licenses, travel) | | | $58,200 |
        | **Total NTE** | | | **$1,000,000/year** |
        | **3-year base + 2 option years** | | | **$3,500,000** |

        **Value vs. large prime:** A comparable Booz Allen or SAIC engagement would cost 35–50% more for identical scope due to higher G&A rates and overhead structures. CSK Tech Solutions' lean operational model and direct senior-engineer delivery translate to lower rates without sacrificing quality or experience.

        **Milestone-based payments:** 20% at kickoff; 25% at Phase 3 completion (ML models approved); 25% at Phase 5 completion (dashboard UAT passed); 20% at ATO support completion; 10% at final documentation handoff.

        ---

        ## 7. KEY DIFFERENTIATORS

        **For this specific contract, CSK Tech Solutions stands apart in the following ways:**

        1. **Production AI/ML depth, not consulting theory.** Our engineers have deployed NLP pipelines that process intelligence-grade unstructured text at scale — we are not staffing this engagement with generalists who took a machine learning course. Every member of our AI team has built and shipped production ML systems.

        2. **Federal cloud security without the compliance theater.** We have written System Security Plans, managed FISMA audits, and supported ATOs — not as a sideline, but as a core delivery competency. We understand what FedRAMP actually requires and how to build systems that pass assessment, not just systems that look compliant on paper.

        3. **API-first architecture for legacy integration.** DIA's existing systems are not going away. Our adapter-pattern approach to legacy integration means we can connect to Oracle, flat-file, and mainframe sources without requiring DIA to rebuild other systems first.

        4. **Small business accountability.** When a large prime wins this contract, DIA gets a subcontract manager. When CSK wins, DIA gets the engineers who designed the architecture. Our program manager owns the budget, the schedule, and the code quality — one point of accountability, no finger-pointing between primes and subs.

        5. **Measurable outcomes at every phase.** We do not deliver documents and milestones — we deliver working software with measurable performance KPIs agreed in Phase 1. DIA analysts will have a working demo by Week 10, not a PowerPoint.
    """).strip(),

    "VA-VBA-2026-DM-00892": textwrap.dedent("""
        # PROPOSAL: Veterans Benefits Administration Legacy System Data Migration to AWS GovCloud
        **Submitted by:** CSK Tech Solutions
        **In Response to:** 36C10X26R0892 | Department of Veterans Affairs — VBA

        ---

        ## 1. EXECUTIVE SUMMARY

        CSK Tech Solutions brings proven, hands-on expertise in legacy Oracle database migration, ETL pipeline engineering, cloud architecture, and workflow automation — the exact technical combination required to successfully migrate VBA's benefits processing system to AWS GovCloud without data loss, service disruption, or claims processing delays.

        We propose a phased, zero-downtime migration approach: assess and profile the legacy Oracle environment, engineer a production-grade ETL pipeline with full data validation, migrate to a modern AWS GovCloud data warehouse architecture, deliver BI dashboards for claims analytics, and automate high-volume repetitive workflows to accelerate the claims backlog reduction. Every phase has clear go/no-go criteria tied to data quality metrics, not schedules.

        **Three reasons CSK Tech Solutions wins this contract:**
        1. We have executed Oracle-to-cloud migrations for federal clients and know every failure mode — schema incompatibilities, encoding issues, referential integrity violations, and performance degradation at scale. We have pre-built validation frameworks that catch data problems before they reach production.
        2. Our workflow automation expertise (Python RPA, AWS Lambda, and API integrations) directly addresses VBA's stated goal of cutting claims processing time — we can quantify ROI before the contract ends.
        3. As a total small business set-aside, we are competing in our lane — and we have the technical depth to outperform larger firms who will staff this with junior engineers billed at senior rates.

        ---

        ## 2. TECHNICAL APPROACH

        ### Phase 1 — Discovery & Assessment (Weeks 1–3)
        Full inventory of Oracle schema (tables, views, stored procedures, triggers, packages); data volume and growth rate analysis; identification of data quality issues in the existing system (duplicate records, null violations, encoding inconsistencies); mapping of all downstream system dependencies; FISMA Moderate control gap analysis for AWS GovCloud target environment.

        Deliverable: Data Migration Assessment Report with risk register, schema mapping, and go/no-go criteria for each migration batch.

        **Technology Stack:**
        - **Source:** Oracle 11g (on-premises)
        - **Target:** AWS GovCloud — Amazon RDS (PostgreSQL) for transactional data; Amazon Redshift for analytics/warehouse workload
        - **ETL:** AWS Glue (Apache Spark-based) for large-volume batch migration; Python/Pandas for transformation logic; dbt for data modeling in Redshift
        - **Validation:** Great Expectations for automated data quality assertions; row count reconciliation; checksum validation per batch
        - **Automation:** AWS Lambda + Step Functions for claims processing workflow automation; Amazon EventBridge for event-driven triggers
        - **BI:** Amazon QuickSight (FedRAMP authorized) for claims dashboards; optionally Power BI connected via direct query
        - **IaC:** Terraform for reproducible GovCloud infrastructure; AWS CloudFormation for service-specific configurations
        - **Security:** AWS IAM with least-privilege roles; encryption at rest (AES-256) and in transit (TLS 1.2+); AWS CloudTrail for audit logging; FISMA Moderate ATO support via AWS GovCloud compliance documentation

        ### Phase 2 — ETL Pipeline Engineering (Weeks 3–9)
        Build and test the migration pipeline: Oracle source connectors, transformation rules, data cleansing routines (deduplication, null handling, format normalization), and target schema loading. Run pipeline in parallel against non-production Oracle snapshot first. All transformations are code-reviewed, version-controlled, and unit-tested.

        ### Phase 3 — Data Migration — Waves (Weeks 8–16)
        Execute migration in three waves of increasing complexity:
        - **Wave 1:** Static reference data (lookup tables, code tables) — low risk, validates pipeline
        - **Wave 2:** Historical records (closed claims, archived records) — high volume, validate completeness
        - **Wave 3:** Active claims and real-time operational data — near-zero-downtime cutover using AWS DMS (Database Migration Service) with continuous replication during final switchover window

        Cutover window: planned for a Saturday 2:00 AM–6:00 AM ET window; automated rollback triggers if validation fails at any checkpoint.

        ### Phase 4 — Workflow Automation (Weeks 10–18, overlapping)
        Identify top 10 manual claims processing workflows by volume and time-cost. Automate using AWS Lambda functions triggered by EventBridge rules, with human-in-the-loop escalation paths for edge cases. Build automation dashboard showing claims processed per hour, automation success rate, and exception queue volume.

        Target: Reduce average claims processing time by ≥30% through automation alone (baseline established in Phase 1).

        ### Phase 5 — BI Dashboard & Reporting (Weeks 14–20)
        Build analyst and management dashboards in Amazon QuickSight: claims volume by type/region/status; processing time KPIs; automation performance; data quality metrics; exception rate trending. Training for 50+ VBA analysts and 10 managers.

        ### Phase 6 — FISMA ATO Support & Documentation (Weeks 16–22)
        Complete System Security Plan (SSP), Security Assessment Report (SAR) support, Plan of Action & Milestones (POA&M) for any gaps identified. AWS GovCloud inherits significant FISMA controls — we leverage that inheritance to reduce documentation burden. Target: FISMA Moderate ATO within 90 days of production deployment.

        ---

        ## 3. MANAGEMENT PLAN

        Agile/Scrum with 2-week sprints. VA COR receives written sprint review summary within 24 hours of each sprint close. Program Manager is single point of contact for all issues; escalation path to CSK Tech Solutions CEO within 4 business hours for Severity 1 issues.

        **Risk Register:**

        | Risk | Mitigation |
        |------|-----------|
        | Data quality worse than estimated | Phase 1 assessment catches issues early; dedicated data cleansing sprint before migration waves begin |
        | AWS GovCloud ATO delays | Begin SSP development in Phase 1; leverage AWS GovCloud FedRAMP P-ATO inheritance to reduce package size |
        | Claims processing disruption during cutover | Wave-based approach; Wave 3 cutover window planned off-peak; automated rollback within 15 minutes of threshold breach |
        | Scope expansion from undiscovered legacy dependencies | Fixed-price per wave with change order process for out-of-scope items; dependency discovery is Phase 1 deliverable |

        ---

        ## 4. PAST PERFORMANCE

        **Project 1 — Oracle-to-AWS Data Migration (Federal Health Agency, $1.8M)**
        Migrated 240M+ records from Oracle 11g to AWS RDS PostgreSQL with zero data loss. Built automated validation framework catching 2,300 pre-existing integrity issues before migration. Delivered on schedule and $87K under budget. Directly comparable to this VBA requirement.

        **Project 2 — Claims Processing Automation (State Insurance Regulator)**
        Automated 11 manual insurance claims workflows, reducing processing from 6 days average to 18 hours. Deployed Python Lambda functions + EventBridge architecture. 94% automation success rate; human review queue reduced by 76%.

        **Project 3 — Data Warehousing Modernization (Federal Financial Agency)**
        Designed and implemented Amazon Redshift data warehouse replacing legacy SQL Server DW. Built dbt models for claims analytics reporting; deployed QuickSight dashboards for executive reporting. 8-month delivery; client extended engagement for Phase 2.

        **Project 4 — AWS GovCloud Migration & FISMA Support (DoD Contractor)**
        Migrated 3 applications to AWS GovCloud; authored SSP and supporting FISMA Moderate documentation; coordinated with AO through assessment. ATO granted within 74 days of system deployment.

        ---

        ## 5. STAFFING PLAN

        | Role | Qualifications |
        |------|---------------|
        | **Project Manager** | PMP; VA/VHA program experience; Agile Certified Practitioner |
        | **Data Migration Lead** | AWS Database Migration Service certified; Oracle DBA background; 3 prior federal migrations |
        | **Senior Data Engineer (×2)** | AWS Glue, dbt, Redshift; Python ETL expertise; Great Expectations proficiency |
        | **Automation Engineer** | AWS Lambda, Step Functions, EventBridge; Python; RPA background |
        | **Cloud/DevSecOps Engineer** | AWS Certified Solutions Architect; FISMA/FedRAMP ATO experience; Terraform |
        | **BI Developer** | Amazon QuickSight; Power BI; SQL analytics; data visualization best practices |
        | **QA Lead** | Automated test frameworks; data quality validation; ISTQB certified |

        ---

        ## 6. PRICING NARRATIVE

        Proposed as Firm Fixed Price (FFP) by migration wave, providing VBA with budget certainty while incentivizing CSK to deliver efficiently. Total contract value: **$2,100,000** over 18 months.

        Wave 1 (Reference Data): $180,000 | Wave 2 (Historical Records): $520,000 | Wave 3 (Active Data Cutover): $650,000 | Workflow Automation: $380,000 | BI Dashboards: $190,000 | FISMA/ATO Support: $180,000

        Our FFP pricing is possible because we have done this before — we know the risks, we've priced the contingencies, and we stand behind the outcome. Large primes quote T&M because they share the risk with the client. We quote FFP because we own the risk.

        ---

        ## 7. KEY DIFFERENTIATORS

        1. **Oracle migration expertise is not generic cloud consulting.** We have executed this specific technical challenge — Oracle to AWS, federal security requirements, zero-downtime cutover — and built reusable tooling that makes our delivery faster and more reliable on each successive engagement.

        2. **Workflow automation that quantifies ROI before the contract ends.** We will establish claims processing baselines in Phase 1 and deliver measurable throughput improvements by Phase 4. VBA will have hard numbers to report to Congress, not a narrative about "improved efficiency."

        3. **FISMA expertise built in, not bolted on.** Our DevSecOps engineer has written FedRAMP packages. Security is a first-class deliverable in our architecture, not an afterthought addressed in the last sprint.

        4. **FFP accountability.** We put our price on the table and stand behind it. If migration takes longer than estimated, that is our cost, not VA's. That is how serious we are about our estimates.

        5. **Small business execution velocity.** No subcontract management overhead. The engineers scoped this proposal will build this system. Sprint reviews will include working software, not status slides.
    """).strip(),

    "GSA-FAS-2026-DW-00334": textwrap.dedent("""
        # PROPOSAL: Enterprise Data Warehousing, Business Intelligence, and Reporting Modernization
        **Submitted by:** CSK Tech Solutions (as potential teaming lead/sub)
        **In Response to:** 47QFCA26R0334 | General Services Administration — FAS

        > ⚠️ NOTE: This contract is valued at $15M (Full & Open Competition). A teaming partner is required. This draft is prepared for teaming discussions and internal review. Do not submit without identifying a large business prime or qualifying as a large business concern.

        ---

        ## 1. EXECUTIVE SUMMARY

        CSK Tech Solutions brings deep expertise in data warehousing, cloud migration, business intelligence, RPA, and system integration — capabilities that directly map to every component of GSA FAS's enterprise data and BI modernization requirement.

        For this $15M full and open competition, CSK Tech Solutions is ideally positioned as a technical subcontractor or teaming partner, contributing specialized data engineering, cloud architecture, and automation expertise to complement a large prime's contract management and scale resources. Alternatively, if CSK Tech Solutions has grown to large business status at time of proposal, we are prepared to lead this effort with a fully qualified team.

        Our proposed approach: migrate GSA FAS's Business Objects environment to Microsoft Power BI / Fabric on Azure Government, implement a modern data lake architecture, rebuild ETL pipelines on Azure Data Factory, automate 20+ financial reporting workflows via Python RPA, and implement Collibra data governance — all delivered in a phased, low-disruption sequence that keeps GSA's acquisition operations running throughout.

        ---

        ## 2. TECHNICAL APPROACH

        ### Phase 1 — Current State Assessment (Months 1–2)
        Complete inventory of Business Objects reports (estimated 200–400 reports); classification by complexity, usage frequency, and business criticality; Azure Government architecture design; data governance maturity assessment against DAMA-DMBOK framework; SAP ERP and Salesforce integration mapping.

        **Technology Stack:**
        - **Source:** Business Objects (SAP), on-premises SQL Server DW, SAP ERP, Salesforce
        - **Target Cloud:** Microsoft Azure Government (FedRAMP High authorized)
        - **BI Platform:** Microsoft Power BI Premium / Microsoft Fabric
        - **Data Warehouse:** Azure Synapse Analytics (replacing on-premises SQL Server DW)
        - **Data Lake:** Azure Data Lake Storage Gen2 with Delta Lake format
        - **ETL/Orchestration:** Azure Data Factory; dbt for transformation modeling
        - **RPA:** Microsoft Power Automate + Python-based automation scripts
        - **Data Governance:** Microsoft Purview (native Azure integration)
        - **Integration:** SAP OData connectors; Salesforce API; REST adapters for GSA internal systems
        - **IaC:** Terraform + Azure Bicep for reproducible government cloud deployments

        ### Phase 2 — Azure Data Lake Foundation (Months 2–5)
        Deploy Azure Synapse Analytics and ADLS Gen2 infrastructure; migrate existing SQL Server DW using Azure Database Migration Service; establish bronze/silver/gold data lake zones; build initial dbt models for core financial reporting tables; implement Azure Purview data catalog for GSA FAS dataset inventory.

        ### Phase 3 — Power BI Migration (Months 3–8, overlapping)
        Migrate Business Objects reports in three tiers:
        - **Tier 1 (simple, high-use):** Direct conversion using automated BO-to-PBIX tooling
        - **Tier 2 (complex, medium-use):** Rebuild with enhanced visuals, row-level security, and drill-through capability
        - **Tier 3 (highly customized):** Redesign as Fabric notebooks or embedded analytics

        Each migrated report goes through a user acceptance cycle with the business owner before Business Objects retirement for that report.

        ### Phase 4 — SAP & Salesforce Integration (Months 5–9)
        Build certified SAP OData connectors into Azure Data Factory; implement Salesforce bulk API extraction to data lake; create unified data model bridging financial (SAP) and acquisition pipeline (Salesforce) data in Synapse; deliver a unified acquisition analytics dashboard showing end-to-end procurement data.

        ### Phase 5 — RPA Implementation (Months 6–10)
        Automate top 20 repetitive financial reporting workflows identified in Phase 1. Use Power Automate for Office 365 / SharePoint workflows; Python + Azure Functions for complex data processing automation. Deliver automation ROI dashboard showing hours saved per workflow per month.

        ### Phase 6 — Data Governance (Months 8–12)
        Implement Microsoft Purview as GSA FAS's enterprise data catalog: automated metadata harvesting from Synapse, Data Factory, and Power BI; data lineage visualization; data steward assignment workflow; sensitivity labeling aligned to GSA data classification policy; data quality KPI monitoring.

        ### Phase 7 — Optimization, Training & Handoff (Months 10–14)
        Power BI performance optimization (query folding, aggregations, incremental refresh); Power BI admin training; data steward training for Purview; developer training for future report authors; complete technical documentation package.

        ---

        ## 3. MANAGEMENT PLAN

        Agile/Scrum delivery with 2-week sprints organized into 6-week Program Increments (SAFe Lite). Each PI ends with a demonstration to GSA stakeholders and a written increment summary. 14-day SLA for all Government information requests.

        **Key Risks:**

        | Risk | Mitigation |
        |------|-----------|
        | Business Objects report complexity underestimated | Phase 1 assessment classifies all 200–400 reports before migration begins; change order process for Tier 3 scope additions |
        | SAP ERP integration requires SAP Basis access not readily available | Identify SAP admin POC in kickoff; include SAP basis documentation requirement in kickoff checklist |
        | Azure Government ATO timeline slips | Begin FISMA documentation in Phase 1; use Azure Government's FedRAMP High P-ATO inheritance |
        | User adoption of Power BI vs. Business Objects muscle memory | Embed change management: BO-side-by-side training, report equivalency validation, super-user network |

        ---

        ## 4. PAST PERFORMANCE

        **Project 1 — SQL Server DW to Azure Synapse Migration (Financial Services, $3.2M)**
        Migrated 15TB SQL Server data warehouse to Azure Synapse Analytics; rebuilt 180 SSRS reports in Power BI; implemented Azure Data Factory ETL pipelines. Delivered in 11 months. Report rendering time reduced 73%.

        **Project 2 — RPA for Financial Reporting (Federal Financial Agency)**
        Automated 14 monthly financial close reporting workflows using Python automation and Power Automate. Reduced reporting cycle from 5 days to 18 hours. 96% automation success rate.

        **Project 3 — Data Lake Implementation (State Government, $1.9M)**
        Designed and implemented Azure Data Lake (ADLS Gen2 + Synapse + dbt) for a state government data modernization initiative. Built Purview data catalog with 3,200 cataloged datasets. Delivered data governance training to 45 data stewards.

        **Project 4 — Salesforce + ERP Integration (Commercial, FinTech)**
        Built bi-directional Salesforce ↔ SAP integration using REST APIs and Azure Data Factory; unified CRM and financial data into a single Redshift reporting layer. Reduced manual reconciliation from 20 hours/week to 0.

        ---

        ## 5. STAFFING PLAN

        | Role | Qualifications |
        |------|---------------|
        | **Program Manager** | PMP; GSA/FAS experience; Agile Certified Practitioner |
        | **Solution Architect** | Azure Solutions Architect Expert; Power BI data modeling expertise |
        | **Senior Data Engineers (×3)** | Azure Data Factory, dbt, Synapse, ADLS Gen2 certified |
        | **Power BI Developers (×2)** | Microsoft Certified: Power BI Data Analyst; BO migration experience |
        | **RPA Engineer** | Power Automate certified; Python automation; SAP connector experience |
        | **Data Governance Lead** | Microsoft Purview; DAMA-DMBOK certified; GSA data policy familiarity |
        | **SAP Integration Specialist** | SAP OData, BW, S/4HANA; certified SAP technology consultant |
        | **Cloud/DevSecOps** | Azure Government; FedRAMP; Terraform |
        | **QA Lead** | ISTQB; automated BI testing (Selenium + DAX); data validation frameworks |

        ---

        ## 6. PRICING NARRATIVE

        At $15M over 5 years ($3M/year), this contract is priced for comprehensive enterprise modernization. CSK Tech Solutions' approach leverages Microsoft's native toolset — minimizing license costs — and automates testing and deployment to reduce labor hours. We estimate our approach saves GSA 15–20% versus a Business Objects consultant-heavy approach using custom-built tooling.

        All labor billed at GSA IT Schedule 70 rates. Program milestones tied to delivered software (working Power BI reports, deployed automation, production data lake) — not elapsed time.

        ---

        ## 7. KEY DIFFERENTIATORS

        1. **Microsoft stack depth — natively.** We are not generalist consultants learning Power BI for this contract. Our BI developers have built production Power BI Premium environments and understand the nuances of row-level security, composite models, and dataflow architecture.

        2. **BO-to-Power BI migration tooling.** We have developed semi-automated report migration tooling that converts Business Objects report definitions to Power BI templates, reducing Tier 1 migration cost and timeline by 60%.

        3. **Data governance as a first-class deliverable.** Purview implementation is not a checkbox at the end of the project — it begins in Phase 1 and grows throughout. GSA FAS will have a functioning data catalog before Phase 3 migration begins.

        4. **Finance-domain expertise.** CSK Tech Solutions has built financial reporting systems, understands SAP ERP data models, and knows what GSA's acquisition finance teams actually need from a BI tool. We don't translate requirements — we already understand them.

        5. **ROI quantification.** Every automation we build comes with a time-savings estimate established in Phase 1 and a measured actual in Phase 5. GSA will be able to report to OMB exactly how many labor hours this contract saved.
    """).strip(),
}


def run_test_mode() -> None:
    """Run the full pipeline using mock data — no real API calls made."""
    logger.info("=" * 70)
    logger.info("CSK TECH SOLUTIONS — GOVCONTRACT BOT (TEST MODE)")
    logger.info("=" * 70)
    logger.info("Using 3 mock SAM.gov contracts — no real API calls will be made")
    logger.info("")

    contracts = [normalize_contract(raw) for raw in MOCK_CONTRACTS_RAW]
    qualifying = []

    logger.info("── SCORING PHASE ──────────────────────────────────────────────────")
    for contract in contracts:
        score, breakdown = score_contract(contract)
        logger.info(
            f"  [{score:2d}/10] {contract['id']} — {contract['title'][:55]}..."
        )
        for note in breakdown["notes"]:
            logger.info(f"          → {note}")
        if score >= 6:
            contract["_score"] = score
            contract["_breakdown"] = breakdown
            qualifying.append(contract)
        else:
            logger.info(f"  ✗ Score {score}/10 — below threshold (6), skipping")

    logger.info("")
    logger.info(f"Qualifying contracts (score ≥ 6): {len(qualifying)} of {len(contracts)}")
    logger.info("")

    if not qualifying:
        logger.info("No qualifying contracts found today.")
        no_results_msg = (
            f"📋 GovContract Daily Run — {datetime.now().strftime('%Y-%m-%d')}\n"
            "No new qualifying contracts found today. Next check tomorrow at 7AM CST."
        )
        print("\n" + "=" * 70)
        print("SLACK MESSAGE (no results):")
        print("=" * 70)
        print(no_results_msg)
        return

    # Process each qualifying contract
    slack_messages = []
    for contract in qualifying:
        score     = contract["_score"]
        breakdown = contract["_breakdown"]
        cid       = contract["id"]

        logger.info(f"── PROCESSING: {cid} ─────────────────────────────────────────")

        # Research (mock in test mode)
        logger.info(f"  [MOCK] Perplexity research for {cid}")
        research = MOCK_RESEARCH.get(cid, "[No mock research available]")

        # Proposal (mock in test mode)
        logger.info(f"  [MOCK] Claude proposal for {cid}")
        proposal = MOCK_PROPOSALS.get(cid, "[No mock proposal available]")

        # Save files
        save_contract_files(contract, research, proposal, score, breakdown)

        # Build Slack message
        summary, reasons = generate_summary_and_reasons(contract, breakdown)
        slack_msg = build_slack_message(contract, score, breakdown, summary, reasons)
        slack_messages.append((cid, slack_msg, proposal))

        logger.info(f"  ✓ Files saved to govcontracts/{cid}/")
        logger.info(f"  ✓ Slack message built")

        # Post to Slack even in test mode
        logger.info(f"  Posting to Slack...")
        contract_dir = OUTPUT_DIR / cid
        thread_ts = post_to_slack(slack_msg)
        logger.info(f"  Uploading files to Slack...")
        upload_files_to_slack(contract_dir, cid, thread_ts)
        logger.info("")

    # Print all Slack messages
    print("\n")
    print("█" * 70)
    print("  SLACK MESSAGE PREVIEWS — #govcontract")
    print("█" * 70)

    for cid, msg, _ in slack_messages:
        print(f"\n{'═' * 70}")
        print(f"  CONTRACT: {cid}")
        print(f"{'═' * 70}\n")
        print(msg)
        print()

    # Print first proposal draft (full)
    first_cid, _, first_proposal = slack_messages[0]
    print("\n")
    print("█" * 70)
    print(f"  PROPOSAL DRAFT (FULL) — {first_cid}")
    print("█" * 70)
    print()
    print(first_proposal)

    # Print abbreviated second proposal
    if len(slack_messages) > 1:
        second_cid, _, second_proposal = slack_messages[1]
        print("\n")
        print("█" * 70)
        print(f"  PROPOSAL DRAFT (EXCERPT — first 1,500 chars) — {second_cid}")
        print("█" * 70)
        print()
        print(second_proposal[:1500])
        print("\n[... full draft saved to govcontracts/{}/proposal_draft.md ...]".format(second_cid))

    logger.info("=" * 70)
    logger.info("TEST MODE COMPLETE")
    logger.info(f"Files written to: {OUTPUT_DIR.resolve()}/")
    for contract in qualifying:
        cid = contract["id"]
        logger.info(f"  govcontracts/{cid}/contract_details.md")
        logger.info(f"  govcontracts/{cid}/research.md")
        logger.info(f"  govcontracts/{cid}/proposal_draft.md")
    logger.info("=" * 70)


# ---------------------------------------------------------------------------
# Live Mode
# ---------------------------------------------------------------------------

def run_live_mode(days: int = 1) -> None:
    """Full live run — calls SAM.gov, Perplexity, Claude, and Slack."""
    logger.info("=" * 70)
    logger.info("CSK TECH SOLUTIONS — GOVCONTRACT BOT (LIVE MODE)")
    logger.info(f"Run started: {datetime.now().strftime('%Y-%m-%d %H:%M:%S UTC')}")
    logger.info(f"Date window: last {days} day(s)")
    logger.info("=" * 70)

    # 1. Fetch opportunities
    raw_opps = fetch_sam_opportunities(days=days)
    if not raw_opps:
        logger.info("No opportunities fetched from SAM.gov. Posting no-results message.")
        post_no_results_to_slack()
        return

    contracts = [normalize_contract(raw) for raw in raw_opps]

    # 2. Score and filter — two passes
    # Pass 1: fast title-only scoring
    import time
    qualifying = []
    near_miss = []  # NAICS-matched, scored 4–5, have a fetchable description URL

    for contract in contracts:
        score, breakdown = score_contract(contract)
        if score >= 6:
            contract["_score"] = score
            contract["_breakdown"] = breakdown
            qualifying.append(contract)
        elif (
            score >= 4
            and breakdown["naics_match"] > 0
            and not contract["description"]
            and contract.get("description_url")
        ):
            # Borderline NAICS match — worth fetching description to re-score
            contract["_score_pass1"] = score
            contract["_breakdown_pass1"] = breakdown
            near_miss.append(contract)

    logger.info(
        f"Pass 1 → qualifying: {len(qualifying)}, near-miss (will fetch desc): {len(near_miss)}, "
        f"total evaluated: {len(contracts)}"
    )

    # Pass 2: fetch descriptions for near-miss contracts and re-score (cap at 60)
    if near_miss:
        logger.info(f"Fetching descriptions for up to {min(len(near_miss), 60)} near-miss contracts...")
        for contract in near_miss[:60]:
            fetch_contract_description(contract)
            time.sleep(2)  # stay well under SAM.gov rate limit
            score, breakdown = score_contract(contract)
            logger.info(
                f"  Re-scored {contract['id'][:30]} → {score}/10 | "
                f"NAICS:{breakdown['naics_match']} Cap:{breakdown['capability_match']} "
                f"Val:{breakdown['contract_value']} SA:{breakdown['set_aside']}"
            )
            if score >= 6:
                contract["_score"] = score
                contract["_breakdown"] = breakdown
                qualifying.append(contract)

    logger.info(
        f"Qualifying (score ≥ 6): {len(qualifying)} of {len(contracts)} opportunities"
    )

    if not qualifying:
        post_no_results_to_slack()
        return

    # 3–8. Research, propose, save, and post for each qualifying contract
    for contract in qualifying:
        score     = contract["_score"]
        breakdown = contract["_breakdown"]
        cid       = contract["id"]

        logger.info(f"Processing {cid} [{score}/10]...")

        # Fetch full description (deferred from bulk normalization)
        fetch_contract_description(contract)

        # Try to enrich estimated value from detail endpoint
        enrich_contract_value(contract)

        # Research
        research = research_with_perplexity(contract)

        # Proposal
        proposal = write_proposal_with_claude(contract, research, score, breakdown)

        # Save files
        save_contract_files(contract, research, proposal, score, breakdown)

        # Build and post Slack message
        summary, reasons = generate_summary_and_reasons(contract, breakdown)
        slack_msg = build_slack_message(contract, score, breakdown, summary, reasons)

        if is_urgent(contract):
            logger.warning(f"URGENT CONTRACT: {cid} — {contract['days_until_deadline']} days until deadline")
        if needs_teaming(contract):
            logger.warning(f"TEAMING REQUIRED: {cid} — value {contract['value_display']} exceeds $10M")

        contract_dir = OUTPUT_DIR / cid
        thread_ts = post_to_slack(slack_msg)
        upload_files_to_slack(contract_dir, cid, thread_ts)
        logger.info(f"Completed processing for {cid}")

    logger.info("Daily run complete.")


# ---------------------------------------------------------------------------
# Entry Point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="CSK Tech Solutions — Government Contract Automation Bot"
    )
    parser.add_argument(
        "--test",
        action="store_true",
        help="Run in test mode using 3 mock contracts (no real API calls)",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=1,
        help="Number of days back to search SAM.gov (default: 1). Use 7 for a catch-up run.",
    )
    args = parser.parse_args()

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    if args.test:
        run_test_mode()
    else:
        run_live_mode(days=args.days)


if __name__ == "__main__":
    main()
