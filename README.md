# CSK Tech Solutions — Government Contract Automation Bot

Automatically pulls federal contract opportunities from SAM.gov, scores them, researches the agency and competition landscape with Perplexity AI, writes full proposal drafts with Claude (Anthropic), saves everything to organized folders, and posts daily summaries to your Slack channel — every day at 7:00 AM CST.

---

## What It Does

1. **Pulls** contract opportunities from SAM.gov posted in the last 24 hours, filtered by your NAICS codes and keywords
2. **Scores** each contract 1–10 using the criteria in `CLAUDE.md`
3. **Skips** anything below a score of 6
4. **Flags** contracts over $10M as requiring a teaming partner
5. **Flags** contracts with deadlines under 7 days as URGENT
6. **Researches** qualifying contracts using Perplexity AI (agency background, past awards, competition)
7. **Writes** a full proposal draft using Anthropic Claude
8. **Saves** three files per contract: `contract_details.md`, `research.md`, `proposal_draft.md`
9. **Posts** a formatted summary to the `#govcontract` Slack channel
10. **Logs** all activity to `govcontract.log`

---

## Prerequisites

- Python 3.11 or higher
- pip
- A GitHub account (for automated daily runs)
- API accounts for: SAM.gov, Anthropic, Perplexity, and Slack

---

## Step 1 — Get Your API Keys

### SAM.gov API Key
1. Go to [sam.gov](https://sam.gov) and create an account (or log in)
2. Navigate to **Profile → API Keys** (or visit `https://sam.gov/profile/Details`)
3. Click **Generate New Key**
4. Copy the key — it looks like a long alphanumeric string
5. Free tier: 1,000 requests/day (sufficient for daily runs)

> **Tip:** Register CSK Tech Solutions as an entity on SAM.gov (`sam.gov/register`) — you must be registered to bid on federal contracts.

### Anthropic (Claude) API Key
1. Go to [console.anthropic.com](https://console.anthropic.com)
2. Sign up or log in
3. Navigate to **Settings → API Keys**
4. Click **Create Key**, give it a name (e.g., `govcontract-bot`), and copy it
5. The key starts with `sk-ant-`
6. Add billing credits at **Settings → Billing** ($5–10 will cover hundreds of proposals)

### Perplexity API Key
1. Go to [perplexity.ai](https://www.perplexity.ai)
2. Sign up or log in
3. Navigate to **Settings → API**
4. Click **Generate** to create a new API key
5. The sonar-pro model used costs approximately $0.003/1K tokens for research queries

### Slack Bot Token
1. Go to [api.slack.com/apps](https://api.slack.com/apps)
2. Click **Create New App → From Scratch**
3. Name it `GovContract Bot` and select your workspace
4. Go to **OAuth & Permissions** in the sidebar
5. Under **Bot Token Scopes**, add: `chat:write`, `channels:read`
6. Click **Install to Workspace** and authorize
7. Copy the **Bot User OAuth Token** — it starts with `xoxb-`
8. Invite the bot to your `#govcontract` channel by typing `/invite @GovContract Bot` in that channel

### Slack Channel ID
1. In Slack, right-click the `#govcontract` channel name
2. Select **Copy Link** — the URL contains the channel ID
3. The channel ID is the last part of the URL (starts with `C`, e.g., `C0123456789`)
4. Alternatively: open the channel, click the channel name at the top, and scroll to the bottom of the modal to see the Channel ID

---

## Step 2 — Local Setup

```bash
# Clone the repository
git clone https://github.com/YOUR_USERNAME/YOUR_REPO_NAME.git
cd YOUR_REPO_NAME

# Create a virtual environment
python -m venv venv

# Activate it
# On Windows:
venv\Scripts\activate
# On Mac/Linux:
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt

# Create your .env file from the template
cp .env.example .env
```

Now open `.env` in a text editor and fill in all five API keys:

```
SAM_API_KEY=your_actual_sam_gov_key
ANTHROPIC_API_KEY=sk-ant-your_actual_key
PERPLEXITY_API_KEY=pplx-your_actual_key
SLACK_BOT_TOKEN=xoxb-your-actual-token
SLACK_CHANNEL_ID=C0123456789
```

> ⚠️ **Never commit `.env` to GitHub.** It is already in `.gitignore`.

---

## Step 3 — Run a Test Locally

Test the system without making real API calls using 3 mock contracts:

```bash
python govcontract_bot.py --test
```

This will:
- Score 3 mock contracts
- Generate mock research and proposal drafts
- Save files to `govcontracts/` folder
- Print the exact Slack message format to your terminal
- Write to `govcontract.log`

---

## Step 4 — Run Live Locally

Once your API keys are configured, run the live version:

```bash
python govcontract_bot.py
```

This makes real API calls to SAM.gov, Perplexity, Claude, and Slack. Contract files will appear in `govcontracts/[ContractID]/`.

---

## Step 5 — Set Up GitHub Actions (Automated Daily Runs)

### 5a. Push to GitHub

```bash
git init   # if not already a git repo
git add .
git commit -m "Initial commit — GovContract Bot"
git remote add origin https://github.com/YOUR_USERNAME/YOUR_REPO.git
git push -u origin main
```

> Make sure `.env` is in `.gitignore` before pushing!

### 5b. Add Secrets to GitHub

1. Go to your GitHub repository
2. Click **Settings → Secrets and variables → Actions**
3. Click **New repository secret** for each of the following:

| Secret Name | Value |
|-------------|-------|
| `SAM_API_KEY` | Your SAM.gov API key |
| `ANTHROPIC_API_KEY` | Your Anthropic API key (starts with `sk-ant-`) |
| `PERPLEXITY_API_KEY` | Your Perplexity API key |
| `SLACK_BOT_TOKEN` | Your Slack bot token (starts with `xoxb-`) |
| `SLACK_CHANNEL_ID` | Your Slack channel ID (starts with `C`) |

### 5c. Enable the Workflow

1. Go to the **Actions** tab in your GitHub repository
2. If prompted, click **I understand my workflows, go ahead and enable them**
3. The workflow will now run automatically at 13:00 UTC (7:00 AM CST) every day

### 5d. Trigger a Manual Run

1. Go to **Actions → GovContract Daily Run**
2. Click **Run workflow**
3. Optionally select **test_mode: true** to run without real API calls
4. Click **Run workflow** to execute immediately

### 5e. Download Contract Files

After each run:
1. Go to **Actions → GovContract Daily Run → [most recent run]**
2. Scroll down to **Artifacts**
3. Click `govcontracts-[run-id]` to download a zip of all contract files
4. The zip contains all `contract_details.md`, `research.md`, and `proposal_draft.md` files

---

## File Structure

```
govcontracts/
  └── [ContractID]/
        ├── contract_details.md     # Raw contract info + scoring breakdown
        ├── research.md             # Perplexity agency research
        ├── proposal_draft.md       # Claude-written proposal draft
        └── attachments/            # Reserved for downloaded contract documents
govcontract_bot.py                  # Main automation script
govcontract.log                     # Run logs
requirements.txt                    # Python dependencies
.env                                # API keys (never commit this)
.env.example                        # Key template (safe to commit)
.github/
  └── workflows/
        └── daily_run.yml           # GitHub Actions schedule
CLAUDE.md                           # Company profile, NAICS codes, scoring rules
README.md                           # This file
```

---

## Scoring System

Each contract is scored 1–10:

| Category | Points |
|----------|--------|
| NAICS code direct match | 0 or 3 |
| Capability keyword match | 0–3 |
| Contract value in $250K–$10M range | 0–2 |
| Set-aside eligibility | 0–2 |

**Only contracts scoring 6+ are researched and drafted.**

---

## Important Rules

- **Never submit a proposal without human review** — Claude drafts, humans approve
- **Always verify on SAM.gov** before submitting — attachments may contain requirements not in the API data
- **Deadlines are critical** — anything under 7 days is flagged URGENT in Slack
- **Contracts over $10M** require identifying a teaming partner before submission
- **Register CSK Tech Solutions on SAM.gov** at `sam.gov/register` to be eligible to bid
- **Never commit `.env`** to GitHub — use GitHub Secrets for all API keys

---

## Troubleshooting

**SAM.gov returns 0 results:**
- Verify your `SAM_API_KEY` is valid and not expired
- Check that the date range is correct (the API uses MM/DD/YYYY format)
- SAM.gov API rate limit: 1,000 requests/day — the bot makes ~50 requests per run

**Slack message not appearing:**
- Confirm the bot is invited to the `#govcontract` channel
- Verify `SLACK_CHANNEL_ID` is the channel ID (not the name)
- Check that the bot token has `chat:write` scope

**Claude API error:**
- Verify your `ANTHROPIC_API_KEY` is valid
- Check your billing balance at `console.anthropic.com`
- The model `claude-sonnet-4-20250514` requires an active API subscription

**Perplexity API error:**
- Verify your `PERPLEXITY_API_KEY` is valid
- Confirm the `sonar-pro` model is available on your plan at `perplexity.ai/settings/api`

**GitHub Actions not running:**
- Go to **Settings → Actions → General** and ensure Actions are enabled
- Check that the workflow file is at `.github/workflows/daily_run.yml`
- Verify all 5 secrets are added under **Settings → Secrets and variables → Actions**

---

## Cost Estimates (Monthly)

| Service | Estimated Cost |
|---------|---------------|
| SAM.gov API | Free (1,000 req/day) |
| Anthropic Claude | ~$5–15/month (depends on proposals written) |
| Perplexity sonar-pro | ~$3–8/month (research queries) |
| Slack | Free (standard workspace) |
| GitHub Actions | Free (public repo or 2,000 min/month free tier) |
| **Total** | **~$8–23/month** |

---

*Built for CSK Tech Solutions — Government Contract Automation*
