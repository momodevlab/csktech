"""Quick connectivity check for all four APIs."""
import os
import sys
import io
import requests
from dotenv import load_dotenv

if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

load_dotenv()

print("\n=== API CONNECTIVITY CHECK ===\n")

# ── Anthropic ──────────────────────────────────────────────────────────────
print("1. Testing Anthropic (Claude)...")
try:
    resp = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={
            "x-api-key": os.getenv("ANTHROPIC_API_KEY"),
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        },
        json={
            "model": "claude-sonnet-4-20250514",
            "max_tokens": 30,
            "messages": [{"role": "user", "content": "Reply with just: ANTHROPIC OK"}],
        },
        timeout=30,
    )
    if resp.status_code == 200:
        text = resp.json()["content"][0]["text"].strip()
        print(f"   PASS — model responded: {text}")
    else:
        print(f"   FAIL — HTTP {resp.status_code}: {resp.text[:300]}")
except Exception as e:
    print(f"   FAIL — {e}")

# ── Perplexity ─────────────────────────────────────────────────────────────
print("\n2. Testing Perplexity (sonar-pro)...")
try:
    resp = requests.post(
        "https://api.perplexity.ai/chat/completions",
        headers={
            "Authorization": f"Bearer {os.getenv('PERPLEXITY_API_KEY')}",
            "Content-Type": "application/json",
        },
        json={
            "model": "sonar-pro",
            "messages": [{"role": "user", "content": "Reply with just: PERPLEXITY OK"}],
            "max_tokens": 20,
        },
        timeout=30,
    )
    if resp.status_code == 200:
        text = resp.json()["choices"][0]["message"]["content"].strip()
        print(f"   PASS — model responded: {text}")
    else:
        print(f"   FAIL — HTTP {resp.status_code}: {resp.text[:300]}")
except Exception as e:
    print(f"   FAIL — {e}")

# ── Slack auth ─────────────────────────────────────────────────────────────
print("\n3. Testing Slack connection...")
try:
    resp = requests.post(
        "https://slack.com/api/auth.test",
        headers={"Authorization": f"Bearer {os.getenv('SLACK_BOT_TOKEN')}"},
        timeout=15,
    )
    data = resp.json()
    if data.get("ok"):
        print(f"   PASS — bot: {data.get('bot_id')}  workspace: {data.get('team')}")
    else:
        print(f"   FAIL — {data.get('error')}")
except Exception as e:
    print(f"   FAIL — {e}")

# ── Slack post ─────────────────────────────────────────────────────────────
print("\n4. Posting test message to #govcontract...")
try:
    resp = requests.post(
        "https://slack.com/api/chat.postMessage",
        headers={
            "Authorization": f"Bearer {os.getenv('SLACK_BOT_TOKEN')}",
            "Content-Type": "application/json",
        },
        json={
            "channel": os.getenv("SLACK_CHANNEL_ID"),
            "text": (
                "✅ GovContract Bot connectivity test — all systems go!\n"
                "Bot is live and will post daily contract opportunities to this channel."
            ),
        },
        timeout=15,
    )
    data = resp.json()
    if data.get("ok"):
        print(f"   PASS — message posted to channel {data.get('channel')}")
    else:
        print(f"   FAIL — {data.get('error')}")
except Exception as e:
    print(f"   FAIL — {e}")

# ── SAM.gov quick ping ─────────────────────────────────────────────────────
print("\n5. Testing SAM.gov API key (single ping)...")
from datetime import datetime, timedelta, timezone
now = datetime.now(timezone.utc)
try:
    resp = requests.get(
        "https://api.sam.gov/prod/opportunities/v2/search",
        params={
            "api_key":    os.getenv("SAM_API_KEY"),
            "ptype":      "o",
            "naicsCode":  "541511",
            "postedFrom": (now - timedelta(days=7)).strftime("%m/%d/%Y"),
            "postedTo":   now.strftime("%m/%d/%Y"),
            "limit":      1,
            "active":     "Yes",
        },
        timeout=90,
    )
    if resp.status_code == 200:
        data = resp.json()
        total = data.get("totalRecords", "?")
        print(f"   PASS — API key valid, totalRecords in range: {total}")
    elif resp.status_code == 429:
        print("   RATE LIMITED — key is valid but daily quota reached (resets at midnight UTC)")
        print("   The daily GitHub Actions run will work fine — it only calls SAM.gov 5x per day.")
    else:
        print(f"   FAIL — HTTP {resp.status_code}: {resp.text[:300]}")
except Exception as e:
    print(f"   FAIL — {e}")

print("\n=== CHECK COMPLETE ===\n")
