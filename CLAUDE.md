# CSK Tech Solutions — Government Contract Automation

## Project Overview
This system automatically pulls federal contract opportunities from SAM.gov that align with CSK Tech Solutions' capabilities, scores and researches them using Perplexity AI, writes proposals using Claude (Anthropic), saves everything to organized folders, and posts daily summaries to the #govcontract Slack channel. It runs automatically every day at 7:00 AM CST via GitHub Actions.

---

## Company Profile

**Company:** CSK Tech Solutions
**Business Type:** Technology services, AI, automation, data, and engineering

**Core Capabilities:**
- Artificial Intelligence & Machine Learning (model development, fine-tuning, deployment)
- Data Migration (legacy system migrations, cloud migrations, ETL pipelines)
- Data Warehousing (architecture, design, implementation, optimization)
- Automation (workflow automation, RPA, process optimization)
- Software Development & Custom Coding (full-stack, APIs, integrations)
- Cloud Computing (infrastructure, architecture, DevOps, cloud-native development)
- Finance & FinTech Solutions (financial systems, reporting, compliance tools)
- Business Intelligence & Analytics (dashboards, reporting, data visualization)
- Cybersecurity & Data Governance
- System Integration & API Development

**Value Proposition:** We bring deep technical expertise across the full technology stack — from raw data infrastructure to intelligent automation and AI — with the business acumen to tie every solution directly to measurable outcomes.

---

## NAICS Codes to Target on SAM.gov

| Code | Description |
|------|-------------|
| 541511 | Custom Computer Programming Services |
| 541512 | Computer Systems Design Services |
| 541513 | Computer Facilities Management Services |
| 541519 | Other Computer Related Services |
| 541611 | Administrative Management & General Management Consulting |
| 541715 | Research & Development in the Physical, Engineering, and Life Sciences |
| 518210 | Data Processing, Hosting, and Related Services |
| 519290 | Web Search Portals, Libraries, Archives, and Other Info Services |
| 541690 | Other Scientific & Technical Consulting Services |
| 541990 | All Other Professional, Scientific & Technical Services |
| 561499 | All Other Business Support Services |
| 522390 | Other Activities Related to Credit Intermediation |

---

## Keywords to Search on SAM.gov

**AI & Machine Learning:**
- artificial intelligence
- machine learning
- natural language processing
- predictive analytics
- computer vision
- AI model development
- deep learning

**Data:**
- data migration
- data warehousing
- data engineering
- ETL pipeline
- data lake
- business intelligence
- data analytics
- database modernization
- legacy system migration
- cloud migration

**Automation:**
- robotic process automation
- RPA
- workflow automation
- process automation
- intelligent automation

**Software & Cloud:**
- software development
- custom software
- cloud computing
- DevOps
- API development
- system integration
- microservices
- SaaS development

**Finance & Compliance:**
- financial systems
- financial technology
- FinTech
- compliance automation
- audit automation
- reporting automation

---

## Contract Types to Target

- **Solicitations** (ptype: o) — Active RFPs we can bid on
- **Pre-solicitations** (ptype: p) — Upcoming contracts to prepare for
- **Combined Synopsis** (ptype: k) — Simplified acquisitions
- **Sources Sought** (ptype: r) — Market research notices (respond to get on radar)

**Preferred Agencies:**
- Department of Defense (DoD)
- Department of Veterans Affairs (VA)
- Department of Homeland Security (DHS)
- General Services Administration (GSA)
- Department of Treasury
- Small Business Administration (SBA)
- Department of Health and Human Services (HHS)
- Federal Aviation Administration (FAA)
- Department of Energy (DOE)
- NASA

**Set-Aside Preferences to Watch:**
- Small Business
- Woman-Owned Small Business (WOSB)
- HUBZone
- 8(a) Business Development
- Total Small Business Set-Aside

---

## Scoring Criteria (1–10 scale)

Score each contract on the following:

1. **NAICS Match** — Does our NAICS code directly match? (0 or 3 points)
2. **Capability Match** — How closely does the work align with our core capabilities? (0–3 points)
3. **Contract Value** — Is the contract size realistic and worth pursuing? (0–2 points)
4. **Set-Aside Eligibility** — Are we eligible for the set-aside type? (0–2 points)

**Only pursue contracts scoring 6 or higher.**

**Contract Value Sweet Spot:** $250,000 — $10,000,000
Flag anything over $10M as requiring a teaming partner.

---

## Research Pipeline (Perplexity)

For each qualifying contract, use the Perplexity API to research:

1. **Agency Background** — Mission, size, budget, tech modernization priorities
2. **Past Contract Awards** — Who has won similar contracts, award amounts, incumbents
3. **Budget History** — Typical IT/tech spend for this agency and contract category
4. **Competition Landscape** — Which companies typically compete and win in this space
5. **Agency IT Priorities** — Current digital transformation, cloud, or AI initiatives
6. **Contracting Officer Info** — Name, email, phone if publicly available on SAM.gov
7. **Incumbent Risk** — Is there a current vendor? How long have they held the contract?

Save all research to `research.md` in the contract folder.

---

## Proposal Writing Guidelines (Anthropic/Claude)

Claude reads the Perplexity research and writes a full proposal draft. Every proposal must include:

1. **Executive Summary** — Who CSK Tech Solutions is, what we're proposing, and why we win
2. **Technical Approach** — Specific, detailed plan for fulfilling the contract requirements using our tech stack
3. **Management Plan** — Team structure, project management methodology (Agile/Scrum preferred), communication cadence, risk mitigation
4. **Past Performance** — Reference relevant projects across AI, data, automation, and software development
5. **Staffing Plan** — Key personnel, roles, qualifications
6. **Pricing Narrative** — Transparent, competitive, value-based pricing rationale
7. **Key Differentiators:**
   - Full-stack technical depth from data infrastructure to AI/ML
   - Business and finance acumen — we tie every solution to ROI
   - Agile delivery with clear milestones and measurable outcomes
   - Deep experience across both public and private sector technology challenges
   - Small business agility with enterprise-level technical capability

**Tone:** Technical, precise, confident, and outcome-focused. Avoid generic buzzwords — be specific about our approach and methods.

Save proposal to `proposal_draft.md` in the contract folder.

---

## Slack Message Format

Post to **#govcontract** channel using this exact format for each qualifying opportunity:

```
🏛️ NEW GOV CONTRACT OPPORTUNITY [⚠️ URGENT - X DAYS LEFT] (add if under 7 days)

📋 Title: [Contract Title]
🏢 Agency: [Agency Name]
💰 Estimated Value: [Dollar Amount or "Not disclosed"]
📅 Posted: [Posted Date]
⏰ Deadline: [Response Deadline]
🔗 SAM.gov Link: [Direct URL]
📊 Match Score: [X/10]
📁 NAICS: [Code — Description]
🏷️ Set-Aside: [Type or "Full & Open"]
🔧 Capability Match: [Which CSK capabilities are needed]

📝 SUMMARY
[2–3 sentence summary of what the agency needs]

✅ WHY WE QUALIFY
• [Reason 1]
• [Reason 2]
• [Reason 3]

⚠️ TEAMING NEEDED: Yes/No (flag if contract > $10M or requires clearance)

📄 FILES SAVED
• /govcontracts/[ContractID]/contract_details.md
• /govcontracts/[ContractID]/research.md
• /govcontracts/[ContractID]/proposal_draft.md
```

If no qualifying contracts are found that day, post:
```
📋 GovContract Daily Run — [Date]
No new qualifying contracts found today. Next check tomorrow at 7AM CST.
```

---

## File Structure

```
/govcontracts/
  └── [ContractID]/
        ├── contract_details.md     # Raw contract info pulled from SAM.gov
        ├── research.md             # Perplexity agency research
        ├── proposal_draft.md       # Claude-written proposal draft
        └── attachments/            # Any downloaded contract documents
govcontract_bot.py                  # Main automation script
govcontract.log                     # Daily run logs
requirements.txt                    # Python dependencies
.env                                # API keys (never commit this)
.env.example                        # Key template (safe to commit)
.github/
  └── workflows/
        └── daily_run.yml           # GitHub Actions schedule
README.md                           # Setup instructions
```

---

## API Configuration

### SAM.gov
**Endpoint:** `https://api.sam.gov/prod/opportunities/v2/search`
**Key Parameters:**
- `api_key` — from .env
- `ptype` — o, p, k, r
- `naicsCode` — codes listed above
- `postedFrom` / `postedTo` — yesterday to today
- `limit` — 25
- `active` — Yes

**Rate Limits:**
- Registered non-federal: 1,000 requests/day
- Register at sam.gov for higher limits

### Perplexity
**Model:** `sonar-pro`
**Use:** Agency research, past awards, incumbent analysis, competition landscape
**API Base:** `https://api.perplexity.ai`

### Anthropic
**Model:** `claude-sonnet-4-20250514`
**Use:** Proposal writing, opportunity scoring, executive summary generation
**Max Tokens:** 4000 per proposal

### Slack
**Method:** Slack Web API — `chat.postMessage`
**Channel:** #govcontract
**Required Scopes:** `chat:write`, `files:write`

---

## Environment Variables

Store in `.env` locally. Store as GitHub Secrets for automated runs.

```
SAM_API_KEY=your_sam_gov_api_key
ANTHROPIC_API_KEY=your_anthropic_api_key
PERPLEXITY_API_KEY=your_perplexity_api_key
SLACK_BOT_TOKEN=your_slack_bot_token (starts with xoxb-)
SLACK_CHANNEL_ID=your_govcontract_channel_id
```

---

## GitHub Actions Schedule

**File:** `.github/workflows/daily_run.yml`
**Schedule:** Every day at 7:00 AM CST = **13:00 UTC**
**Trigger:** Scheduled (cron) + manual trigger available
**Artifacts:** `/govcontracts/` folder uploaded after each run so proposals can be downloaded directly from GitHub Actions

---

## Daily Run Flow

1. Pull contracts from SAM.gov posted in last 24 hours
2. Filter by NAICS codes and keywords
3. Score each contract 1–10
4. Skip anything below 6
5. Flag contracts over $10M as requiring teaming partner
6. For 6+ contracts: run Perplexity research
7. Pass research to Claude to write full proposal draft
8. Save all files to `/govcontracts/[ContractID]/`
9. Post Slack summary to #govcontract
10. Log everything to `govcontract.log`
11. Upload `/govcontracts/` as GitHub Actions artifact

---

## Important Rules

- **Never submit a proposal without human review** — Claude drafts, humans approve
- **Always verify on SAM.gov** before submitting — attachments may contain requirements Claude cannot access
- **Deadlines are critical** — flag URGENT for anything under 7 days remaining
- **Contracts over $10M** — flag as needing a teaming partner in Slack message
- **Security clearance requirements** — flag any contract requiring clearance as needing review
- **Register CSK Tech Solutions on SAM.gov** (sam.gov/register) to be eligible to bid
- **Never commit `.env`** to GitHub — use GitHub Secrets for all API keys
