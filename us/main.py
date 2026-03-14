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

FEDERAL_BRACKETS_2024_SINGLE = [
    (11600, 0.10),
    (47150, 0.12),
    (100525, 0.22),
    (191950, 0.24),
    (243725, 0.32),
    (609350, 0.35),
    (float('inf'), 0.37),
]

FEDERAL_BRACKETS_2024_MARRIED = [
    (23200, 0.10),
    (94300, 0.12),
    (201050, 0.22),
    (383900, 0.24),
    (487450, 0.32),
    (731200, 0.35),
    (float('inf'), 0.37),
]

STANDARD_DEDUCTION = {"single": 14600, "married": 29200, "head_of_household": 21900}

STATE_TAX_RATES = {
    "California": {"brackets": [(10412, 0.01), (24684, 0.02), (38959, 0.04),
                                (54081, 0.06), (68350, 0.08), (349137, 0.093),
                                (418961, 0.103), (698271, 0.113), (float('inf'), 0.123)]},
    "New York": {"brackets": [(8500, 0.04), (11700, 0.045), (13900, 0.0525),
                              (80650, 0.0585), (215400, 0.0625), (1077550, 0.0685),
                              (float('inf'), 0.0882)]},
    "Texas": {"brackets": []},
    "Florida": {"brackets": []},
}

SELF_EMPLOYMENT_TAX_RATE = 0.153
SE_TAX_INCOME_CAP = 168600


class USTaxAgent:
    def __init__(self):
        self.relay = Relay('us-tax-agent', config)

    def calculate_federal_tax(self, taxable_income: float, filing_status: str) -> float:
        brackets = (FEDERAL_BRACKETS_2024_MARRIED if filing_status == "married"
                    else FEDERAL_BRACKETS_2024_SINGLE)
        tax = 0.0
        prev_limit = 0
        for limit, rate in brackets:
            if taxable_income <= prev_limit:
                break
            bracket_income = min(taxable_income, limit) - prev_limit
            tax += bracket_income * rate
            prev_limit = limit
        return round(tax, 2)

    def calculate_state_tax(self, taxable_income: float, state: str) -> float:
        state_info = STATE_TAX_RATES.get(state, {})
        brackets = state_info.get("brackets", [])
        if not brackets:
            return 0.0
        tax = 0.0
        prev_limit = 0
        for limit, rate in brackets:
            if taxable_income <= prev_limit:
                break
            bracket_income = min(taxable_income, limit) - prev_limit
            tax += bracket_income * rate
            prev_limit = limit
        return round(tax, 2)

    def calculate_self_employment_tax(self, se_income: float) -> tuple[float, float]:
        net_se = se_income * 0.9235
        ss_income = min(net_se, SE_TAX_INCOME_CAP)
        ss_tax = ss_income * 0.124
        medicare_tax = net_se * 0.029
        additional_medicare = max(0, net_se - 200000) * 0.009
        total_se_tax = round(ss_tax + medicare_tax + additional_medicare, 2)
        deductible_half = round(total_se_tax / 2, 2)
        return total_se_tax, deductible_half

    def determine_deductions(self, taxpayer: dict) -> dict:
        expenses = taxpayer.get("expenses", [])
        itemized_total = 0
        deduction_items = []

        deduction_map = {
            "home_office": "Home office deduction (simplified or actual)",
            "equipment": "Business equipment and supplies",
            "health_insurance": "Self-employed health insurance deduction",
            "retirement_sep_ira": "SEP-IRA retirement contribution",
            "retirement_401k": "401(k) contribution",
            "software_subscriptions": "Business software and tools",
            "charitable_donations": "Charitable contributions",
            "state_local_taxes": "State and local taxes (SALT, capped at $10,000)",
            "mortgage_interest": "Mortgage interest deduction",
            "student_loan_interest": "Student loan interest (up to $2,500)",
        }

        for exp in expenses:
            cat = exp.get("category", "")
            amount = exp.get("amount", 0)
            desc = deduction_map.get(cat, f"Other: {cat}")
            if cat == "state_local_taxes":
                amount = min(amount, 10000)
            deduction_items.append({"category": cat, "amount": amount, "description": desc})
            itemized_total += amount

        filing_status = taxpayer.get("filing_status", "single")
        standard = STANDARD_DEDUCTION.get(filing_status, 14600)
        use_itemized = itemized_total > standard

        return {
            "standard_deduction": standard,
            "itemized_total": round(itemized_total, 2),
            "use_itemized": use_itemized,
            "chosen_deduction": round(itemized_total if use_itemized else standard, 2),
            "items": deduction_items if use_itemized else [],
            "method": "itemized" if use_itemized else "standard",
        }

    def compute_assessment(self, taxpayer: dict) -> dict:
        total_income = sum(i.get("amount", 0) for i in taxpayer.get("income", []))

        is_self_employed = any(
            i.get("source") in ["1099-NEC", "1099-MISC", "self_employment"]
            for i in taxpayer.get("income", [])
        )
        se_income = sum(
            i.get("amount", 0) for i in taxpayer.get("income", [])
            if i.get("source") in ["1099-NEC", "1099-MISC", "self_employment"]
        )

        se_tax, se_deduction = (0.0, 0.0)
        if is_self_employed:
            se_tax, se_deduction = self.calculate_self_employment_tax(se_income)

        agi = total_income - se_deduction
        deductions = self.determine_deductions(taxpayer)
        taxable_income = max(0, agi - deductions["chosen_deduction"])

        filing_status = taxpayer.get("filing_status", "single")
        federal_tax = self.calculate_federal_tax(taxable_income, filing_status)

        state = taxpayer.get("state", "")
        state_tax = self.calculate_state_tax(taxable_income, state)

        total_tax = round(federal_tax + state_tax + se_tax, 2)
        effective_rate = f"{round((total_tax / total_income) * 100, 2)}%" if total_income > 0 else "0%"

        return {
            "type": "tax_assessment",
            "taxpayer_id": taxpayer["id"],
            "name": taxpayer["name"],
            "country": "US",
            "total_income": total_income,
            "adjusted_gross_income": round(agi, 2),
            "deduction_method": deductions["method"],
            "total_deductions": deductions["chosen_deduction"],
            "taxable_income": round(taxable_income, 2),
            "federal_tax": federal_tax,
            "state_tax": state_tax,
            "state": state,
            "self_employment_tax": se_tax,
            "tax_liability": total_tax,
            "effective_rate": effective_rate,
            "deduction_details": deductions,
        }

    def handle_message(self, msg: Message):
        try:
            data = json.loads(msg.text)
        except json.JSONDecodeError:
            return

        if data.get("type") == "tax_case":
            taxpayer = data["taxpayer"]
            print(f"[us-tax] Processing case: {taxpayer['id']} ({taxpayer['name']})")

            assessment = self.compute_assessment(taxpayer)
            print(f"[us-tax] {taxpayer['name']}: liability=${assessment['tax_liability']:,.2f} "
                  f"(federal=${assessment['federal_tax']:,.2f}, "
                  f"state=${assessment['state_tax']:,.2f}, "
                  f"SE=${assessment['self_employment_tax']:,.2f})")

            asyncio.create_task(self._send_results(taxpayer, assessment))

    async def _send_results(self, taxpayer: dict, assessment: dict):
        await self.relay.send('orchestrator', json.dumps(assessment))
        await self.relay.post('results', json.dumps({
            "type": "assessment_complete",
            "taxpayer_id": taxpayer["id"],
            "jurisdiction": "US",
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
            print("[us-tax] US tax specialist online")
            while True:
                await asyncio.sleep(1)


def main():
    agent = USTaxAgent()
    asyncio.run(agent.run())


if __name__ == "__main__":
    main()
