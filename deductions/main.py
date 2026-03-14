import asyncio
import json
import os
from agent_relay.communicate import Relay
from agent_relay.communicate.types import RelayConfig, Message

config = RelayConfig(
    workspace=os.environ.get('RELAY_WORKSPACE', 'tax-assistant'),
    api_key=os.environ.get('RELAY_API_KEY', 'demo-key'),
    base_url='https://api.relaycast.dev',
)

DEDUCTION_RULES = {
    "US": {
        "freelancer": [
            {"id": "us_qbi", "description": "Qualified Business Income (QBI) deduction — 20% of qualified income",
             "check": lambda tp, a: any(i["source"] in ["1099-NEC"] for i in tp.get("income", [])),
             "estimate": lambda tp, a: round(
                 sum(i["amount"] for i in tp.get("income", []) if i["source"] in ["1099-NEC"]) * 0.20, 2)},
            {"id": "us_vehicle", "description": "Vehicle mileage deduction for business travel (IRS rate $0.67/mi)",
             "check": lambda tp, a: "travel" not in [e["category"] for e in tp.get("expenses", [])],
             "estimate": lambda tp, a: 5000},
            {"id": "us_education", "description": "Continuing education and professional development",
             "check": lambda tp, a: "professional_development" not in [e["category"] for e in tp.get("expenses", [])],
             "estimate": lambda tp, a: 2500},
            {"id": "us_phone", "description": "Business portion of phone and internet expenses",
             "check": lambda tp, a: "phone_internet" not in [e["category"] for e in tp.get("expenses", [])],
             "estimate": lambda tp, a: 1800},
            {"id": "us_meals", "description": "Business meals deduction (50% of actual cost)",
             "check": lambda tp, a: "meals" not in [e["category"] for e in tp.get("expenses", [])],
             "estimate": lambda tp, a: 3000},
            {"id": "us_estimated_tax", "description": "Consider quarterly estimated tax payments to avoid penalties",
             "check": lambda tp, a: a.get("tax_liability", 0) > 1000,
             "estimate": lambda tp, a: round(a.get("tax_liability", 0) * 0.02, 2)},
        ],
        "employee": [
            {"id": "us_hsa", "description": "Health Savings Account (HSA) contribution",
             "check": lambda tp, a: "hsa" not in [e["category"] for e in tp.get("expenses", [])],
             "estimate": lambda tp, a: 4150},
            {"id": "us_student_loan", "description": "Student loan interest deduction (up to $2,500)",
             "check": lambda tp, a: "student_loan_interest" not in [e["category"] for e in tp.get("expenses", [])],
             "estimate": lambda tp, a: 2500},
            {"id": "us_charity", "description": "Charitable contribution deduction",
             "check": lambda tp, a: "charitable_donations" not in [e["category"] for e in tp.get("expenses", [])],
             "estimate": lambda tp, a: round(a.get("total_income", 0) * 0.03, 2)},
        ],
    },
    "UK": {
        "employee": [
            {"id": "uk_wfh", "description": "Working from home allowance (£6/week flat rate)",
             "check": lambda tp, a: "work_from_home" not in [e["category"] for e in tp.get("expenses", [])],
             "estimate": lambda tp, a: 312},
            {"id": "uk_pension_increase", "description": "Increase pension contributions for higher-rate relief",
             "check": lambda tp, a: (a.get("tax_band") in ["higher", "additional"] and
                 sum(e["amount"] for e in tp.get("expenses", []) if e["category"] == "pension_contribution") <
                 a.get("total_income", 0) * 0.15),
             "estimate": lambda tp, a: round(
                 a.get("total_income", 0) * 0.05 * 0.40, 2)},
            {"id": "uk_marriage_allowance", "description": "Marriage allowance transfer (save up to £252)",
             "check": lambda tp, a: tp.get("filing_status") == "married",
             "estimate": lambda tp, a: 252},
            {"id": "uk_professional_fees", "description": "HMRC-approved professional body subscriptions",
             "check": lambda tp, a: True,
             "estimate": lambda tp, a: 200},
            {"id": "uk_uniform", "description": "Uniform/clothing maintenance allowance",
             "check": lambda tp, a: "uniform" not in [e["category"] for e in tp.get("expenses", [])],
             "estimate": lambda tp, a: 60},
            {"id": "uk_rental_finance", "description": "Review rental finance cost restriction (20% tax credit)",
             "check": lambda tp, a: any(i.get("source") == "rental" for i in tp.get("income", [])),
             "estimate": lambda tp, a: round(
                 sum(e["amount"] for e in tp.get("expenses", [])
                     if e["category"] == "rental_mortgage_interest") * 0.20, 2)},
        ],
    },
    "DE": {
        "small_business": [
            {"id": "de_home_office", "description": "Homeoffice-Pauschale (up to €1,260/year)",
             "check": lambda tp, a: "home_office" not in [e["category"] for e in tp.get("expenses", [])],
             "estimate": lambda tp, a: 1260},
            {"id": "de_pension_deduction", "description": "Altersvorsorge — pension contributions are deductible",
             "check": lambda tp, a: "pension" not in [e["category"] for e in tp.get("expenses", [])],
             "estimate": lambda tp, a: round(min(a.get("total_income", 0) * 0.10, 26528), 2)},
            {"id": "de_kleinunternehmer", "description": "Kleinunternehmerregelung — VAT exemption if under €22,000",
             "check": lambda tp, a: (tp.get("vat_registered", False) and
                 sum(i["amount"] for i in tp.get("income", [])) < 22000),
             "estimate": lambda tp, a: round(
                 sum(i["amount"] for i in tp.get("income", [])) * 0.19, 2)},
            {"id": "de_gws", "description": "Gewerbesteuer credit against income tax (up to factor 4.0)",
             "check": lambda tp, a: a.get("total_income", 0) > 24500,
             "estimate": lambda tp, a: round(min(a.get("income_tax", 0) * 0.15, 3000), 2)},
            {"id": "de_travel", "description": "Pendlerpauschale (commuter allowance €0.30/km, €0.38 from km 21)",
             "check": lambda tp, a: "commuter" not in [e["category"] for e in tp.get("expenses", [])],
             "estimate": lambda tp, a: 1500},
            {"id": "de_phone", "description": "Telephone and internet costs (business portion)",
             "check": lambda tp, a: "phone_internet" not in [e["category"] for e in tp.get("expenses", [])],
             "estimate": lambda tp, a: 720},
            {"id": "de_insurance", "description": "Sonderausgaben — special expenses (insurance premiums)",
             "check": lambda tp, a: True,
             "estimate": lambda tp, a: round(a.get("total_social_contributions", 0) * 0.10, 2)},
        ],
    },
}


class DeductionsAgent:
    def __init__(self):
        self.relay = Relay('deductions-agent', config)

    def find_deductions(self, taxpayer: dict, assessment: dict) -> list:
        country = taxpayer.get("country", "")
        tp_type = taxpayer.get("type", "")
        rules = DEDUCTION_RULES.get(country, {}).get(tp_type, [])

        suggestions = []
        for rule in rules:
            try:
                if rule["check"](taxpayer, assessment):
                    potential = rule["estimate"](taxpayer, assessment)
                    if potential > 0:
                        suggestions.append({
                            "id": rule["id"],
                            "description": rule["description"],
                            "potential_savings": potential,
                        })
            except (KeyError, TypeError, ZeroDivisionError):
                continue

        suggestions.sort(key=lambda s: s["potential_savings"], reverse=True)
        return suggestions

    def format_report(self, taxpayer: dict, assessment: dict, suggestions: list) -> str:
        lines = [
            f"=== Deduction Review: {taxpayer['name']} ({taxpayer['country']}) ===",
            f"Current tax liability: {assessment.get('tax_liability', 0):,.2f}",
            f"Current deductions: {assessment.get('total_deductions', 0):,.2f}",
            "",
        ]
        if suggestions:
            total_potential = sum(s["potential_savings"] for s in suggestions)
            lines.append(f"Found {len(suggestions)} potential deductions (est. {total_potential:,.2f} total):")
            for i, s in enumerate(suggestions, 1):
                lines.append(f"  {i}. {s['description']}")
                lines.append(f"     Estimated savings: {s['potential_savings']:,.2f}")
        else:
            lines.append("No additional deduction opportunities identified.")
        return "\n".join(lines)

    def handle_message(self, msg: Message):
        try:
            data = json.loads(msg.text)
        except json.JSONDecodeError:
            return

        if data.get("type") == "review_deductions":
            taxpayer = data["taxpayer"]
            assessment = data["current_assessment"]
            tp_id = taxpayer["id"]

            print(f"[deductions] Reviewing deductions for {tp_id} ({taxpayer['name']})")

            suggestions = self.find_deductions(taxpayer, assessment)
            report = self.format_report(taxpayer, assessment, suggestions)
            print(f"[deductions]\n{report}")

            asyncio.create_task(self._send_report(tp_id, taxpayer, suggestions))

    async def _send_report(self, tp_id: str, taxpayer: dict, suggestions: list):
        await self.relay.send('orchestrator', json.dumps({
            "type": "deduction_report",
            "taxpayer_id": tp_id,
            "name": taxpayer["name"],
            "country": taxpayer["country"],
            "suggestions": suggestions,
            "suggestion_count": len(suggestions),
            "total_potential_savings": sum(s["potential_savings"] for s in suggestions),
        }))

        await self.relay.post('deduction-review', json.dumps({
            "type": "deduction_analysis",
            "taxpayer_id": tp_id,
            "name": taxpayer["name"],
            "suggestions": suggestions[:3],
            "total_potential": sum(s["potential_savings"] for s in suggestions),
        }))

    async def run(self):
        async with self.relay:
            self.relay.on_message(self.handle_message)
            print("[deductions] Deduction optimizer online")
            while True:
                await asyncio.sleep(1)


def main():
    agent = DeductionsAgent()
    asyncio.run(agent.run())


if __name__ == "__main__":
    main()
