"""
Context Loader — Bridges Nango integrations to agent context.

In demo mode: returns rich simulated data.
In production: fetches real data from Nango-connected services.

Each specialist agent calls get_context(agent_role, customer_id, query) to get
their relevant data. The data comes from different integrations:

  Tax Coordinator  → QuickBooks (income summary) + HubSpot (client profile)
  US Tax Expert    → IRS e-Services (W-2/1099 data) + Stripe (payments)
  EU/Norway Expert → Skatteetaten (A-melding) + Altinn (tax returns)
  Deductions Agent → Expensify (receipts) + Plaid (bank transactions)
  Compliance       → IRS FIRE (filing status) + Avalara (tax rules)
"""
import os
from datetime import datetime, timedelta

NANGO_SECRET = os.environ.get("NANGO_SECRET_KEY")
NANGO_URL = os.environ.get("NANGO_API_URL", "https://api.nango.dev")


def _demo_mode():
    """True if no Nango key configured — use simulated data."""
    return not NANGO_SECRET


async def get_context(agent_role: str, customer_id: str = "default", query: str = "") -> dict:
    """
    Get agent-specific context. Returns:
    {
        "context_text": str,      # formatted text for LLM system prompt
        "sources": list[str],     # which integrations provided data
        "is_live": bool,          # True if from real Nango integrations
    }
    """
    if _demo_mode():
        return _get_demo_context(agent_role, customer_id, query)
    else:
        return await _get_live_context(agent_role, customer_id, query)


def _get_demo_context(role: str, cid: str, query: str) -> dict:
    """Rich simulated context — shows what real data would look like."""
    now = datetime.now()

    if role == "coordinator":
        return {
            "context_text": f"""## Client Profile (via QuickBooks + HubSpot)

### Contact
- Name: {cid}
- Email: {cid.lower().replace(' ', '')}@example.com
- Client since: Mar 2023
- Plan: Premium Tax Advisory
- Satisfaction score: 4.5/5.0

### Filing History (QuickBooks)
| Year | Type | Status | Refund/Owed |
|------|------|--------|-------------|
| 2025 | 1040 | Pending | — |
| 2024 | 1040 | Filed on time | Refund $3,247 |
| 2023 | 1040 | Filed on time | Owed $1,892 |

### Jurisdiction Detection
- Primary: US Federal + State
- Keywords detected: {', '.join(w for w in query.lower().split() if w in ['norway', 'eu', 'europe', 'skatt', 'mva', 'vat', 'irs', 'w-2', '1099', 'deduction', 'freelance', 'self-employed']) or 'standard filing'}
- Recommended routing: based on income source and residency

### HubSpot Notes
- Prefers detailed explanations
- Has international income (Norway consulting)
- Self-employed since 2022""",
            "sources": ["QuickBooks (filing history)", "HubSpot (client CRM)"],
            "is_live": False,
        }

    elif role == "us_tax":
        return {
            "context_text": f"""## IRS Data (via IRS e-Services + Stripe)

### Taxpayer: {cid}
- SSN: ***-**-4521
- Filing Status: Single / Head of Household eligible
- Tax Year: 2025

### W-2 Income (IRS e-Services)
| Employer | Wages | Federal W/H | State W/H | Box 12 |
|----------|-------|-------------|-----------|--------|
| Acme Corp | $95,000 | $14,250 | $4,750 | 401k: $19,500 |

### 1099 Income (IRS e-Services)
| Payer | Type | Amount | Tax W/H |
|-------|------|--------|---------|
| TechConsult LLC | 1099-NEC | $45,000 | $0 |
| Dividend Fund | 1099-DIV | $2,340 | $0 |
| Savings Bank | 1099-INT | $890 | $0 |

### Estimated Tax Payments (Stripe/IRS)
| Quarter | Date | Amount |
|---------|------|--------|
| Q1 2025 | Apr 15 | $3,500 |
| Q2 2025 | Jun 15 | $3,500 |
| Q3 2025 | Sep 15 | $3,500 |
| Q4 2025 | Jan 15 | $3,500 |

### Federal Brackets (2025 Single)
| Bracket | Rate | Applies To |
|---------|------|-----------|
| $0-$11,600 | 10% | First $11,600 |
| $11,601-$47,150 | 12% | Next $35,550 |
| $47,151-$100,525 | 22% | Next $53,375 |
| $100,526-$191,950 | 24% | Next $91,425 |

### Self-Employment Tax
- Net SE income: $45,000 × 92.35% = $41,557.50
- SE tax: $41,557.50 × 15.3% = $6,358.30
- SE deduction (½): $3,179.15

### State: California
- Top bracket: 13.3% (>$1M) — client in 9.3% bracket""",
            "sources": ["IRS e-Services (W-2, 1099)", "Stripe (estimated payments)"],
            "is_live": False,
        }

    elif role == "eu_tax":
        return {
            "context_text": f"""## Norwegian Tax Data (via Skatteetaten + Altinn)

### Taxpayer: {cid}
- Fødselsnummer: ***-**-***21
- Tax Municipality: Oslo (0301)
- Tax Year: 2025

### A-melding (Monthly Income Reports — Skatteetaten)
| Month | Employer | Gross (NOK) | Tax Deducted | Pension |
|-------|----------|-------------|--------------|---------|
| Jan 2025 | Telenor ASA | 65,000 | 22,750 | 1,300 |
| Feb 2025 | Telenor ASA | 65,000 | 22,750 | 1,300 |
| Mar 2025 | Telenor ASA | 68,500 | 23,975 | 1,370 |
| ... | ... | ... | ... | ... |
| YTD Total | — | 780,000 | 273,000 | 15,600 |

### Skattemelding (Tax Return — Altinn)
- Estimated annual salary: 780,000 NOK (~$75,000 USD)
- Bracket tax (trinnskatt):
  - Step 1: 208,050–292,850 NOK @ 1.7%
  - Step 2: 292,850–670,000 NOK @ 4.0%
  - Step 3: 670,000–937,900 NOK @ 13.6%
  - Step 4: 937,900–1,350,000 NOK @ 16.6%
- National insurance (trygdeavgift): 7.9% on salary
- General income tax: 22% flat

### Deductions Available (Skatteetaten)
- Minstefradrag (standard): 104,450 NOK (capped)
- Personfradrag (personal): 79,950 NOK
- Reisefradrag (commute): 23,900 NOK (if >37km each way)
- BSU (youth savings): up to 27,500 NOK saved = 10% credit
- Fagforeningskontingent (union dues): up to 7,700 NOK

### Foreign Income (Tax Treaty NO-US)
- US consulting income: $45,000 (≈467,100 NOK)
- Treaty Article 14: Taxable in US if performed in US
- Credit method: Norway gives credit for US tax paid
- FBAR/FATCA: Required if aggregate foreign accounts >$10,000

### MVA (VAT) Status
- Not VAT registered (below 50,000 NOK threshold for services)
- Consulting may require MVA registration if Norwegian clients""",
            "sources": ["Skatteetaten (A-melding, skattemelding)", "Altinn (tax returns, deductions)"],
            "is_live": False,
        }

    elif role == "deductions":
        return {
            "context_text": f"""## Expense & Deduction Data (via Expensify + Plaid)

### Taxpayer: {cid}
### Tax Year: 2025

### Receipts (Expensify — Auto-categorized)
| Date | Vendor | Category | Amount | Deductible? |
|------|--------|----------|--------|-------------|
| Jan 15 | WeWork | Home Office / Coworking | $350/mo | ✅ Business |
| Feb 3 | Apple | Equipment (MacBook Pro) | $2,499 | ✅ Section 179 |
| Mar 8 | Adobe | Software Subscription | $54.99/mo | ✅ Business |
| Mar 12 | Delta Airlines | Business Travel | $847 | ✅ Business |
| Mar 14 | Whole Foods | Meals (client lunch) | $127 | ⚠️ 50% deductible |
| Monthly | Xfinity | Internet (30% business) | $89.99 × 30% | ✅ Partial |
| Monthly | T-Mobile | Phone (40% business) | $85 × 40% | ✅ Partial |

### Bank Transactions (Plaid — Flagged for deductions)
| Category | Annual Total | Status |
|----------|-------------|--------|
| Health Insurance Premiums | $9,600 | ✅ SE Health deduction |
| SEP-IRA Contributions | $12,500 | ✅ Up to 25% of net SE |
| Student Loan Interest | $2,500 | ✅ Full deduction (under AGI limit) |
| Charitable (cash) | $3,200 | ✅ Verified 501(c)(3) |
| Charitable (goods) | $850 | ⚠️ Need fair market value docs |
| Home Mortgage Interest | $18,400 | ✅ 1098 received |
| Property Tax (SALT) | $8,200 | ⚠️ SALT cap $10,000 |
| State/Local Tax Paid | $4,750 | ⚠️ Combined with property = $12,950 (capped) |

### Deduction Optimization Summary
- Current itemized total: ~$62,471
- Standard deduction (single): $14,600
- Recommendation: ITEMIZE (saves ~$47,871 in deductible amounts)

### Missed Deductions Detected
1. 🔴 No QBI deduction claimed — eligible for 20% on 1099 income ($9,000 savings)
2. 🟡 Vehicle mileage not tracked — estimate 4,200 business miles ($2,793 @ $0.665/mi)
3. 🟡 Professional development courses ($1,200 on Coursera) not categorized
4. 🟢 BSU savings account (Norway) — 2,750 NOK tax credit available""",
            "sources": ["Expensify (receipts, categories)", "Plaid (bank transactions, 1098s)"],
            "is_live": False,
        }

    elif role == "compliance":
        return {
            "context_text": f"""## Compliance Data (via IRS FIRE + Avalara)

### Taxpayer: {cid}
### Tax Year: 2025

### Filing Status (IRS FIRE System)
- Federal return: NOT YET FILED
- Extension filed: No
- Deadline: April 15, 2026
- Prior year status: Filed on time, no issues

### Compliance Checks (Avalara Tax Rules Engine)
| Check | Status | Detail |
|-------|--------|--------|
| Income reported matches W-2/1099 | ✅ Pass | All forms reconciled |
| Self-employment tax calculated | ⚠️ Review | SE tax on 1099-NEC income |
| Estimated payments sufficient | ⚠️ Review | May owe underpayment penalty |
| SALT deduction within cap | ✅ Pass | $10,000 cap applied |
| QBI deduction eligibility | ✅ Eligible | Under $182,100 threshold |
| AMT check | ✅ Pass | Not subject to AMT |
| FBAR required | ⚠️ Review | Foreign accounts detected |
| FATCA Form 8938 | ⚠️ Review | Foreign financial assets |
| Foreign tax credit (Form 1116) | ⚠️ Review | Norway taxes paid |

### Red Flags / Audit Risk
- Mixed W-2 + 1099 income: Moderate audit risk
- Home office deduction: Ensure exclusive-use test met
- Large charitable deductions (>3% AGI): May need documentation
- Foreign income: Ensure proper treaty application

### Penalty Calculations (Avalara)
- Estimated tax underpayment: $14,000 paid vs ~$16,500 owed
- Potential penalty: ~$125 (waivable if within 10% or first time)
- Late filing penalty: $0 (not applicable — before deadline)

### Required Forms
| Form | Purpose | Status |
|------|---------|--------|
| 1040 | Federal return | Pending |
| Schedule C | Self-employment income | Needed |
| Schedule SE | Self-employment tax | Needed |
| Schedule A | Itemized deductions | Recommended |
| Form 8995 | QBI deduction | Needed |
| Form 1116 | Foreign tax credit | Needed |
| FinCEN 114 | FBAR | Needed (due Apr 15) |
| Form 8938 | FATCA | Review threshold |""",
            "sources": ["IRS FIRE (filing status)", "Avalara (tax rules, compliance)"],
            "is_live": False,
        }

    return {"context_text": "No context available", "sources": [], "is_live": False}


async def _get_live_context(role: str, cid: str, query: str) -> dict:
    """
    Fetch real data from Nango-connected services.

    Production flow:
    1. Check which Nango connections are active for this workspace
    2. Fetch relevant data from each connected service
    3. Format into agent context

    When Relayfile is integrated:
    - Data is pre-synced to Relayfile mounts
    - Agent reads from /mnt/tax/irs/w2-data.json etc
    - Much faster than API calls per request
    """
    import httpx

    headers = {"Authorization": f"Bearer {NANGO_SECRET}"}

    if role == "us_tax":
        sources = []
        context_parts = []

        # Try Stripe via Nango for payment data
        try:
            async with httpx.AsyncClient(timeout=10) as c:
                r = await c.get(f"{NANGO_URL}/connection/stripe", headers=headers)
                if r.status_code == 200:
                    charges = await c.get(
                        f"{NANGO_URL}/proxy/v1/charges?limit=10",
                        headers={**headers, "Connection-Id": "stripe", "Provider-Config-Key": "stripe"})
                    if charges.status_code == 200:
                        context_parts.append(f"### Stripe Payments\n```json\n{charges.text[:2000]}\n```")
                        sources.append("Stripe (live)")
        except Exception:
            pass

        if not context_parts:
            demo = _get_demo_context(role, cid, query)
            demo["sources"] = [s + " (demo fallback)" for s in demo["sources"]]
            return demo

        return {"context_text": "\n\n".join(context_parts), "sources": sources, "is_live": True}

    # For other roles, fall back to demo for now
    demo = _get_demo_context(role, cid, query)
    demo["sources"] = [s + " (demo fallback)" for s in demo["sources"]]
    return demo
