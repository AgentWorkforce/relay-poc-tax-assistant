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

DE_TAX_CONFIG = {
    "basic_allowance": 11604,
    "solidarity_surcharge_threshold": 18130,
    "solidarity_rate": 0.055,
    "church_tax_rate": 0.08,
    "brackets": [
        (11604, 0.0),
        (17005, 0.14),
        (66760, 0.2397),
        (277825, 0.42),
        (float('inf'), 0.45),
    ],
    "social_contributions": {
        "health_insurance": 0.073,
        "pension_insurance": 0.093,
        "unemployment_insurance": 0.013,
        "long_term_care": 0.0175,
    },
}

FR_TAX_CONFIG = {
    "brackets": [
        (11294, 0.0),
        (28797, 0.11),
        (82341, 0.30),
        (177106, 0.41),
        (float('inf'), 0.45),
    ],
    "social_charges_rate": 0.172,
}

NL_TAX_CONFIG = {
    "brackets": [
        (75518, 0.3693),
        (float('inf'), 0.495),
    ],
    "general_credit": 3362,
    "labour_credit_max": 5052,
}

VAT_RATES = {
    "DE": {"standard": 0.19, "reduced": 0.07, "threshold": 22000},
    "FR": {"standard": 0.20, "reduced": 0.055, "threshold": 85800},
    "NL": {"standard": 0.21, "reduced": 0.09, "threshold": 20000},
}


class EUTaxAgent:
    def __init__(self):
        self.relay = Relay('eu-tax-agent', config)

    def calculate_german_tax(self, taxpayer: dict) -> dict:
        incomes = taxpayer.get("income", [])
        expenses = taxpayer.get("expenses", [])

        gross_income = sum(i.get("amount", 0) for i in incomes)
        total_expenses = sum(e.get("amount", 0) for e in expenses)
        taxable_income = max(0, gross_income - total_expenses)

        if taxpayer.get("filing_status") == "married":
            per_person = taxable_income / 2
            income_tax = self._apply_brackets(per_person, DE_TAX_CONFIG["brackets"]) * 2
        else:
            income_tax = self._apply_brackets(taxable_income, DE_TAX_CONFIG["brackets"])

        solidarity = 0.0
        if income_tax > DE_TAX_CONFIG["solidarity_surcharge_threshold"]:
            solidarity = round(income_tax * DE_TAX_CONFIG["solidarity_rate"], 2)

        social = {}
        for name, rate in DE_TAX_CONFIG["social_contributions"].items():
            social[name] = round(gross_income * rate, 2)
        total_social = round(sum(social.values()), 2)

        vat_details = self._calculate_vat(taxpayer, "DE")

        total_tax = round(income_tax + solidarity + total_social, 2)
        effective_rate = f"{round((total_tax / gross_income) * 100, 2)}%" if gross_income > 0 else "0%"

        return {
            "type": "tax_assessment",
            "taxpayer_id": taxpayer["id"],
            "name": taxpayer["name"],
            "country": "DE",
            "total_income": gross_income,
            "total_deductions": total_expenses,
            "taxable_income": round(taxable_income, 2),
            "income_tax": round(income_tax, 2),
            "solidarity_surcharge": solidarity,
            "social_contributions": social,
            "total_social_contributions": total_social,
            "vat": vat_details,
            "tax_liability": total_tax,
            "effective_rate": effective_rate,
            "filing_method": "splitting" if taxpayer.get("filing_status") == "married" else "individual",
        }

    def calculate_french_tax(self, taxpayer: dict) -> dict:
        incomes = taxpayer.get("income", [])
        expenses = taxpayer.get("expenses", [])

        gross_income = sum(i.get("amount", 0) for i in incomes)
        total_expenses = sum(e.get("amount", 0) for e in expenses)

        professional_deduction = min(gross_income * 0.10, 14171)
        taxable_income = max(0, gross_income - total_expenses - professional_deduction)

        parts = 2.0 if taxpayer.get("filing_status") == "married" else 1.0
        per_part = taxable_income / parts
        income_tax = round(self._apply_brackets(per_part, FR_TAX_CONFIG["brackets"]) * parts, 2)

        social_charges = round(gross_income * FR_TAX_CONFIG["social_charges_rate"], 2)

        vat_details = self._calculate_vat(taxpayer, "FR")

        total_tax = round(income_tax + social_charges, 2)
        effective_rate = f"{round((total_tax / gross_income) * 100, 2)}%" if gross_income > 0 else "0%"

        return {
            "type": "tax_assessment",
            "taxpayer_id": taxpayer["id"],
            "name": taxpayer["name"],
            "country": "FR",
            "total_income": gross_income,
            "total_deductions": round(total_expenses + professional_deduction, 2),
            "taxable_income": round(taxable_income, 2),
            "income_tax": income_tax,
            "social_charges": social_charges,
            "vat": vat_details,
            "tax_liability": total_tax,
            "effective_rate": effective_rate,
        }

    def calculate_dutch_tax(self, taxpayer: dict) -> dict:
        incomes = taxpayer.get("income", [])
        expenses = taxpayer.get("expenses", [])

        gross_income = sum(i.get("amount", 0) for i in incomes)
        total_expenses = sum(e.get("amount", 0) for e in expenses)
        taxable_income = max(0, gross_income - total_expenses)

        income_tax = self._apply_brackets(taxable_income, NL_TAX_CONFIG["brackets"])
        income_tax -= NL_TAX_CONFIG["general_credit"]
        income_tax -= min(NL_TAX_CONFIG["labour_credit_max"], taxable_income * 0.05)
        income_tax = max(0, round(income_tax, 2))

        vat_details = self._calculate_vat(taxpayer, "NL")

        total_tax = round(income_tax, 2)
        effective_rate = f"{round((total_tax / gross_income) * 100, 2)}%" if gross_income > 0 else "0%"

        return {
            "type": "tax_assessment",
            "taxpayer_id": taxpayer["id"],
            "name": taxpayer["name"],
            "country": "NL",
            "total_income": gross_income,
            "total_deductions": total_expenses,
            "taxable_income": round(taxable_income, 2),
            "income_tax": income_tax,
            "vat": vat_details,
            "tax_liability": total_tax,
            "effective_rate": effective_rate,
        }

    def _apply_brackets(self, income: float, brackets: list) -> float:
        tax = 0.0
        prev_limit = 0
        for limit, rate in brackets:
            if income <= prev_limit:
                break
            bracket_income = min(income, limit) - prev_limit
            tax += bracket_income * rate
            prev_limit = limit
        return round(tax, 2)

    def _calculate_vat(self, taxpayer: dict, country: str) -> dict:
        if not taxpayer.get("vat_registered", False):
            return {"applicable": False, "reason": "Not VAT registered"}

        rates = VAT_RATES.get(country, {})
        revenue = sum(i.get("amount", 0) for i in taxpayer.get("income", [])
                      if i.get("source") in ["business_revenue", "self_employment"])

        if revenue < rates.get("threshold", 0):
            return {
                "applicable": False,
                "reason": f"Below {country} small business threshold ({rates['threshold']:,})",
                "revenue": revenue,
            }

        vat_collected = round(revenue * rates["standard"], 2)
        deductible_expenses = sum(
            e.get("amount", 0) for e in taxpayer.get("expenses", [])
            if e.get("category") in ["equipment", "office_rent", "software_subscriptions",
                                      "advertising", "travel"]
        )
        input_vat = round(deductible_expenses * rates["standard"], 2)
        vat_payable = round(vat_collected - input_vat, 2)

        return {
            "applicable": True,
            "vat_rate": rates["standard"],
            "vat_collected": vat_collected,
            "input_vat_deducted": input_vat,
            "vat_payable": vat_payable,
        }

    def compute_assessment(self, taxpayer: dict) -> dict:
        country = taxpayer.get("country", "DE")
        if country == "DE":
            return self.calculate_german_tax(taxpayer)
        elif country == "FR":
            return self.calculate_french_tax(taxpayer)
        elif country == "NL":
            return self.calculate_dutch_tax(taxpayer)
        return {"type": "error", "message": f"Unsupported EU country: {country}"}

    def handle_message(self, msg: Message):
        try:
            data = json.loads(msg.text)
        except json.JSONDecodeError:
            return

        if data.get("type") == "tax_case":
            taxpayer = data["taxpayer"]
            print(f"[eu-tax] Processing case: {taxpayer['id']} ({taxpayer['name']}, {taxpayer['country']})")

            assessment = self.compute_assessment(taxpayer)
            print(f"[eu-tax] {taxpayer['name']}: liability={assessment.get('tax_liability', 0):,.2f} "
                  f"({assessment.get('country', '??')})")

            asyncio.create_task(self._send_results(taxpayer, assessment))

    async def _send_results(self, taxpayer: dict, assessment: dict):
        await self.relay.send('orchestrator', json.dumps(assessment))
        await self.relay.post('results', json.dumps({
            "type": "assessment_complete",
            "taxpayer_id": taxpayer["id"],
            "jurisdiction": assessment.get("country", "EU"),
            "tax_liability": assessment.get("tax_liability"),
            "effective_rate": assessment.get("effective_rate"),
        }))
        await self.relay.send('deductions-agent', json.dumps({
            "type": "review_deductions",
            "taxpayer": taxpayer,
            "current_assessment": assessment,
        }))

    async def run(self):
        async with self.relay:
            self.relay.on_message(self.handle_message)
            print("[eu-tax] EU tax specialist online (DE/FR/NL)")
            while True:
                await asyncio.sleep(1)


def main():
    agent = EUTaxAgent()
    asyncio.run(agent.run())


if __name__ == "__main__":
    main()
