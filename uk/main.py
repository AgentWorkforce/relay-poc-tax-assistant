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

PERSONAL_ALLOWANCE = 12570
PERSONAL_ALLOWANCE_TAPER_THRESHOLD = 100000

INCOME_TAX_BRACKETS = [
    (12570, 0.0),
    (50270, 0.20),
    (125140, 0.40),
    (float('inf'), 0.45),
]

NI_THRESHOLDS = {
    "A": {
        "primary_threshold": 12570,
        "upper_earnings_limit": 50270,
        "rate_main": 0.08,
        "rate_upper": 0.02,
    },
}

DIVIDEND_ALLOWANCE = 1000
DIVIDEND_RATES = {"basic": 0.0875, "higher": 0.3375, "additional": 0.3935}

SAVINGS_ALLOWANCE = {"basic": 1000, "higher": 500, "additional": 0}

RENTAL_PROPERTY_ALLOWANCE = 1000


class UKTaxAgent:
    def __init__(self):
        self.relay = Relay('uk-tax-agent', config)

    def get_personal_allowance(self, total_income: float) -> float:
        if total_income <= PERSONAL_ALLOWANCE_TAPER_THRESHOLD:
            return PERSONAL_ALLOWANCE
        excess = total_income - PERSONAL_ALLOWANCE_TAPER_THRESHOLD
        reduced = PERSONAL_ALLOWANCE - (excess / 2)
        return max(0, reduced)

    def get_tax_band(self, taxable_income: float) -> str:
        if taxable_income <= 37700:
            return "basic"
        elif taxable_income <= 125140:
            return "higher"
        return "additional"

    def calculate_income_tax(self, total_income: float, personal_allowance: float,
                             dividends: float = 0, savings_interest: float = 0) -> dict:
        non_savings_income = total_income - dividends - savings_interest
        tax_band = self.get_tax_band(total_income - personal_allowance)

        income_tax = 0.0
        prev_limit = 0
        remaining = max(0, non_savings_income - personal_allowance)
        band_details = []

        for limit, rate in INCOME_TAX_BRACKETS:
            if remaining <= 0:
                break
            bracket_size = limit - prev_limit
            taxed = min(remaining, bracket_size)
            band_tax = taxed * rate
            if taxed > 0 and rate > 0:
                band_details.append({"band": f"{int(rate*100)}%", "income": round(taxed, 2),
                                     "tax": round(band_tax, 2)})
            income_tax += band_tax
            remaining -= taxed
            prev_limit = limit

        savings_allowance = SAVINGS_ALLOWANCE.get(tax_band, 0)
        taxable_savings = max(0, savings_interest - savings_allowance)
        savings_rate = {"basic": 0.20, "higher": 0.40, "additional": 0.45}.get(tax_band, 0.20)
        savings_tax = round(taxable_savings * savings_rate, 2)

        taxable_dividends = max(0, dividends - DIVIDEND_ALLOWANCE)
        dividend_rate = DIVIDEND_RATES.get(tax_band, 0.0875)
        dividend_tax = round(taxable_dividends * dividend_rate, 2)

        return {
            "income_tax": round(income_tax, 2),
            "savings_tax": savings_tax,
            "dividend_tax": dividend_tax,
            "total_income_tax": round(income_tax + savings_tax + dividend_tax, 2),
            "band_details": band_details,
            "tax_band": tax_band,
        }

    def calculate_ni(self, employment_income: float, ni_category: str = "A") -> dict:
        thresholds = NI_THRESHOLDS.get(ni_category, NI_THRESHOLDS["A"])
        pt = thresholds["primary_threshold"]
        uel = thresholds["upper_earnings_limit"]

        if employment_income <= pt:
            return {"ni_contributions": 0.0, "category": ni_category}

        main_band = min(employment_income, uel) - pt
        upper_band = max(0, employment_income - uel)

        ni = (main_band * thresholds["rate_main"]) + (upper_band * thresholds["rate_upper"])

        return {
            "ni_contributions": round(ni, 2),
            "category": ni_category,
            "main_band_earnings": round(main_band, 2),
            "upper_band_earnings": round(upper_band, 2),
        }

    def calculate_rental_profit(self, rental_income: float, expenses: list) -> dict:
        rental_expenses = sum(
            e.get("amount", 0) for e in expenses
            if e.get("category", "").startswith("rental_")
        )
        if rental_income <= RENTAL_PROPERTY_ALLOWANCE and rental_expenses == 0:
            return {"taxable_rental": 0, "method": "property_allowance"}

        profit = max(0, rental_income - rental_expenses)
        return {
            "rental_income": rental_income,
            "rental_expenses": round(rental_expenses, 2),
            "taxable_rental": round(profit, 2),
            "method": "actual_expenses",
        }

    def compute_assessment(self, taxpayer: dict) -> dict:
        incomes = taxpayer.get("income", [])
        expenses = taxpayer.get("expenses", [])

        employment_income = sum(i["amount"] for i in incomes if i.get("source") == "PAYE")
        dividend_income = sum(i["amount"] for i in incomes if i.get("source") == "dividends")
        rental_income = sum(i["amount"] for i in incomes if i.get("source") == "rental")
        other_income = sum(i["amount"] for i in incomes
                          if i.get("source") not in ["PAYE", "dividends", "rental"])

        rental = self.calculate_rental_profit(rental_income, expenses)
        total_income = employment_income + dividend_income + rental.get("taxable_rental", 0) + other_income

        pension = sum(e["amount"] for e in expenses if e.get("category") == "pension_contribution")
        charity = sum(e["amount"] for e in expenses if e.get("category") == "charitable_donations")
        gift_aid_gross = charity * 1.25
        gift_aid_relief = gift_aid_gross - charity

        adjusted_income = total_income - pension
        personal_allowance = self.get_personal_allowance(adjusted_income)

        tax_result = self.calculate_income_tax(
            adjusted_income, personal_allowance,
            dividends=dividend_income, savings_interest=0
        )

        ni_result = self.calculate_ni(employment_income, taxpayer.get("ni_category", "A"))

        higher_rate_charity_relief = 0
        if tax_result["tax_band"] in ["higher", "additional"]:
            extra_rate = 0.20 if tax_result["tax_band"] == "higher" else 0.25
            higher_rate_charity_relief = round(gift_aid_gross * extra_rate, 2)

        total_tax = round(tax_result["total_income_tax"] + ni_result["ni_contributions"]
                          - higher_rate_charity_relief, 2)
        total_deductions = round(pension + charity + personal_allowance, 2)
        effective_rate = f"{round((total_tax / total_income) * 100, 2)}%" if total_income > 0 else "0%"

        needs_self_assessment = (dividend_income > 0 or rental_income > 0
                                 or total_income > 150000)

        return {
            "type": "tax_assessment",
            "taxpayer_id": taxpayer["id"],
            "name": taxpayer["name"],
            "country": "UK",
            "total_income": total_income,
            "personal_allowance": personal_allowance,
            "total_deductions": total_deductions,
            "income_tax": tax_result["total_income_tax"],
            "ni_contributions": ni_result["ni_contributions"],
            "charity_relief": higher_rate_charity_relief,
            "tax_liability": total_tax,
            "effective_rate": effective_rate,
            "needs_self_assessment": needs_self_assessment,
            "rental_details": rental,
            "tax_band": tax_result["tax_band"],
        }

    def handle_message(self, msg: Message):
        try:
            data = json.loads(msg.text)
        except json.JSONDecodeError:
            return

        if data.get("type") == "tax_case":
            taxpayer = data["taxpayer"]
            print(f"[uk-tax] Processing case: {taxpayer['id']} ({taxpayer['name']})")

            assessment = self.compute_assessment(taxpayer)
            print(f"[uk-tax] {taxpayer['name']}: liability=£{assessment['tax_liability']:,.2f} "
                  f"(income tax=£{assessment['income_tax']:,.2f}, "
                  f"NI=£{assessment['ni_contributions']:,.2f})")

            asyncio.create_task(self._send_results(taxpayer, assessment))

    async def _send_results(self, taxpayer: dict, assessment: dict):
        await self.relay.send('orchestrator', json.dumps(assessment))
        await self.relay.post('results', json.dumps({
            "type": "assessment_complete",
            "taxpayer_id": taxpayer["id"],
            "jurisdiction": "UK",
            "tax_liability": assessment["tax_liability"],
            "effective_rate": assessment["effective_rate"],
        }))
        await self.relay.send('deductions-agent', json.dumps({
            "type": "review_deductions",
            "taxpayer": taxpayer,
            "current_assessment": assessment,
        }))

    async def run(self):
        async with self.relay:
            self.relay.on_message(self.handle_message)
            print("[uk-tax] UK tax specialist online")
            while True:
                await asyncio.sleep(1)


def main():
    agent = UKTaxAgent()
    asyncio.run(agent.run())


if __name__ == "__main__":
    main()
