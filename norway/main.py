import asyncio
import json
import os
from agent_relay.communicate import Relay
from agent_relay.communicate.types import RelayConfig, Message

import uuid
from dotenv import load_dotenv
load_dotenv()
RUN_ID = uuid.uuid4().hex[:6]

config = RelayConfig(
    workspace=os.environ.get('RELAY_WORKSPACE', 'tax-assistant'),
    api_key=os.environ.get('RELAY_API_KEY', 'demo-key'),
    base_url=os.environ.get('RELAY_BASE_URL', 'https://api.relaycast.dev'),
)

# ---------------------------------------------------------------------------
# Optional LLM backend (OpenRouter or OpenAI)
# ---------------------------------------------------------------------------

def get_llm_config():
    openrouter_key = os.environ.get('OPENROUTER_API_KEY')
    if openrouter_key:
        return {
            'api_key': openrouter_key,
            'base_url': 'https://openrouter.ai/api/v1',
            'model': os.environ.get('OPENROUTER_MODEL', 'openai/gpt-4o-mini'),
        }
    openai_key = os.environ.get('OPENAI_API_KEY')
    if openai_key:
        return {'api_key': openai_key, 'model': os.environ.get('MODEL', 'gpt-4o-mini')}
    return None

LLM_CONFIG = get_llm_config()

# --- 2024 Norwegian tax rates and thresholds ---

TAX_RATES_2024 = {
    "alminnelig_inntekt_rate": 0.22,  # flat rate on ordinary income

    "trinnskatt": [  # bracket tax on gross personal income
        (208_050, 292_850, 0.017),
        (292_850, 670_000, 0.040),
        (670_000, 937_900, 0.136),
        (937_900, 1_350_000, 0.166),
        (1_350_000, float('inf'), 0.176),
    ],

    "trygdeavgift": {  # social security contributions
        "employee": 0.079,
        "self_employed": 0.111,
    },

    "minstefradrag": {  # minimum standard deduction
        "rate": 0.46,
        "max": 109_950,
        "min": 4_000,
    },

    "personfradrag": 88_250,  # personal allowance (class 1)

    "formueskatt": {  # wealth tax
        "threshold_single": 1_700_000,
        "threshold_couple": 3_400_000,
        "municipal_rate": 0.007,
        "state_rate_low": 0.003,
        "state_high_threshold": 20_000_000,
        "state_rate_high": 0.004,
    },

    "bsu": {  # boligsparing for ungdom (housing savings for youth)
        "max_annual_savings": 27_500,
        "deduction_rate": 0.20,
        "max_deduction": 5_500,
        "age_limit": 34,
    },

    "pendlerfradrag": {  # commuter deduction
        "min_distance_km": 37,
        "rate_per_km": 1.70,
        "max_distance_km": 50_000,
        "threshold": 14_950,  # bunnbeløp
    },
}

# --- 2025 Norwegian tax rates and thresholds ---

TAX_RATES_2025 = {
    "alminnelig_inntekt_rate": 0.22,

    "trinnskatt": [
        (217_400, 306_050, 0.017),
        (306_050, 697_150, 0.040),
        (697_150, 942_400, 0.136),
        (942_400, 1_410_750, 0.166),
        (1_410_750, float('inf'), 0.176),
    ],

    "trygdeavgift": {
        "employee": 0.078,
        "self_employed": 0.111,
    },

    "minstefradrag": {
        "rate": 0.46,
        "max": 114_950,
        "min": 4_000,
    },

    "personfradrag": 90_250,

    "formueskatt": {
        "threshold_single": 1_800_000,
        "threshold_couple": 3_600_000,
        "municipal_rate": 0.007,
        "state_rate_low": 0.003,
        "state_high_threshold": 20_000_000,
        "state_rate_high": 0.004,
    },

    "bsu": {
        "max_annual_savings": 27_500,
        "deduction_rate": 0.20,
        "max_deduction": 5_500,
        "age_limit": 34,
    },

    "pendlerfradrag": {
        "min_distance_km": 37,
        "rate_per_km": 1.70,
        "max_distance_km": 50_000,
        "threshold": 14_950,
    },
}


class NorwayTaxAgent:
    def __init__(self, tax_year: int = 2024):
        self.relay = Relay(f"norway-tax-agent-{RUN_ID}", config)
        self.tax_year = tax_year
        self.rates = TAX_RATES_2024 if tax_year == 2024 else TAX_RATES_2025

    def calculate_minstefradrag(self, gross_income: float) -> float:
        mf = self.rates["minstefradrag"]
        deduction = gross_income * mf["rate"]
        return max(mf["min"], min(deduction, mf["max"]))

    def calculate_trinnskatt(self, personal_income: float) -> dict:
        total = 0.0
        details = []
        for lower, upper, rate in self.rates["trinnskatt"]:
            if personal_income <= lower:
                break
            taxable = min(personal_income, upper) - lower
            tax = taxable * rate
            total += tax
            details.append({"bracket": f"{lower:,}-{upper:,}", "rate": rate, "tax": round(tax, 2)})
        return {"trinnskatt_total": round(total, 2), "brackets": details}

    def calculate_trygdeavgift(self, personal_income: float, is_self_employed: bool) -> float:
        rate_key = "self_employed" if is_self_employed else "employee"
        rate = self.rates["trygdeavgift"][rate_key]
        return round(personal_income * rate, 2)

    def calculate_alminnelig_inntekt_tax(self, net_income: float) -> float:
        taxable = max(0, net_income - self.rates["personfradrag"])
        return round(taxable * self.rates["alminnelig_inntekt_rate"], 2)

    def calculate_formueskatt(self, net_wealth: float, married: bool = False) -> dict:
        fw = self.rates["formueskatt"]
        threshold = fw["threshold_couple"] if married else fw["threshold_single"]
        if net_wealth <= threshold:
            return {"formueskatt": 0, "taxable_wealth": 0}

        taxable = net_wealth - threshold
        municipal = taxable * fw["municipal_rate"]

        if net_wealth > fw["state_high_threshold"]:
            low_portion = fw["state_high_threshold"] - threshold
            high_portion = net_wealth - fw["state_high_threshold"]
            state = (low_portion * fw["state_rate_low"]) + (high_portion * fw["state_rate_high"])
        else:
            state = taxable * fw["state_rate_low"]

        total = round(municipal + state, 2)
        return {"formueskatt": total, "taxable_wealth": round(taxable, 2),
                "municipal": round(municipal, 2), "state": round(state, 2)}

    def calculate_bsu(self, annual_savings: float, age: int) -> dict:
        bsu = self.rates["bsu"]
        if age >= bsu["age_limit"]:
            return {"bsu_deduction": 0, "eligible": False, "reason": "age_limit_exceeded"}
        eligible_savings = min(annual_savings, bsu["max_annual_savings"])
        deduction = min(eligible_savings * bsu["deduction_rate"], bsu["max_deduction"])
        return {"bsu_deduction": round(deduction, 2), "eligible": True,
                "savings_applied": eligible_savings}

    def calculate_pendlerfradrag(self, daily_km: float, work_days: int = 230) -> dict:
        pf = self.rates["pendlerfradrag"]
        if daily_km * 2 < pf["min_distance_km"]:
            return {"pendlerfradrag": 0, "eligible": False}
        annual_km = min(daily_km * 2 * work_days, pf["max_distance_km"])
        gross_deduction = annual_km * pf["rate_per_km"]
        net_deduction = max(0, gross_deduction - pf["threshold"])
        return {"pendlerfradrag": round(net_deduction, 2), "eligible": True,
                "annual_km": round(annual_km, 2)}

    def calculate_renteutgifter(self, mortgage_interest: float) -> dict:
        tax_benefit = round(mortgage_interest * self.rates["alminnelig_inntekt_rate"], 2)
        return {"interest_deduction": mortgage_interest, "tax_benefit": tax_benefit}

    def compute_assessment(self, taxpayer: dict) -> dict:
        incomes = taxpayer.get("income", [])
        expenses = taxpayer.get("expenses", [])
        is_self_employed = taxpayer.get("type") in ("self_employed", "næringsdrivende", "ENK")

        employment_income = sum(i["amount"] for i in incomes
                                if i.get("source") in ("employment", "lønn"))
        business_income = sum(i["amount"] for i in incomes
                              if i.get("source") in ("business_revenue", "næringsinntekt"))
        other_income = sum(i["amount"] for i in incomes
                           if i.get("source") not in ("employment", "lønn",
                                                       "business_revenue", "næringsinntekt"))

        gross_personal_income = employment_income + business_income + other_income

        # Deductions from gross income to compute alminnelig inntekt (ordinary income)
        minstefradrag = 0.0
        business_expenses = 0.0
        if is_self_employed:
            business_expenses = sum(e["amount"] for e in expenses
                                    if e.get("category") not in ("mortgage_interest",
                                                                   "renteutgifter", "bsu",
                                                                   "pendler"))
        else:
            minstefradrag = self.calculate_minstefradrag(employment_income)

        mortgage_interest = sum(e["amount"] for e in expenses
                                if e.get("category") in ("mortgage_interest", "renteutgifter"))
        interest_result = self.calculate_renteutgifter(mortgage_interest)

        pendler_km = taxpayer.get("pendler_km", 0)
        pendler_result = self.calculate_pendlerfradrag(pendler_km)

        bsu_savings = sum(e["amount"] for e in expenses if e.get("category") == "bsu")
        age = taxpayer.get("age", 40)
        bsu_result = self.calculate_bsu(bsu_savings, age)

        net_income = (gross_personal_income - minstefradrag - business_expenses
                      - mortgage_interest - pendler_result["pendlerfradrag"])

        # Trinnskatt on gross personal income
        trinnskatt_result = self.calculate_trinnskatt(gross_personal_income)

        # Trygdeavgift on gross personal income
        trygdeavgift = self.calculate_trygdeavgift(gross_personal_income, is_self_employed)

        # Skatt på alminnelig inntekt (tax on ordinary income)
        alminnelig_tax = self.calculate_alminnelig_inntekt_tax(net_income)

        # BSU reduces tax directly
        total_tax = round(trinnskatt_result["trinnskatt_total"] + trygdeavgift
                          + alminnelig_tax - bsu_result["bsu_deduction"], 2)
        total_tax = max(0, total_tax)

        # Wealth tax (if applicable)
        net_wealth = taxpayer.get("net_wealth", 0)
        married = taxpayer.get("filing_status") == "married"
        wealth_result = self.calculate_formueskatt(net_wealth, married)
        total_tax_with_wealth = round(total_tax + wealth_result["formueskatt"], 2)

        total_deductions = round(minstefradrag + business_expenses + mortgage_interest
                                 + pendler_result["pendlerfradrag"]
                                 + self.rates["personfradrag"], 2)
        effective_rate = (f"{round((total_tax_with_wealth / gross_personal_income) * 100, 2)}%"
                          if gross_personal_income > 0 else "0%")

        filing_type = "næringsdrivende (ENK)" if is_self_employed else "skattemelding (employee)"

        return {
            "type": "tax_assessment",
            "taxpayer_id": taxpayer["id"],
            "name": taxpayer["name"],
            "country": "NO",
            "tax_year": self.tax_year,
            "filing_type": filing_type,
            "total_income": gross_personal_income,
            "minstefradrag": minstefradrag,
            "business_expenses": business_expenses,
            "mortgage_interest_deduction": mortgage_interest,
            "pendlerfradrag": pendler_result["pendlerfradrag"],
            "personfradrag": self.rates["personfradrag"],
            "total_deductions": total_deductions,
            "trinnskatt": trinnskatt_result["trinnskatt_total"],
            "trinnskatt_brackets": trinnskatt_result["brackets"],
            "trygdeavgift": trygdeavgift,
            "alminnelig_inntekt_tax": alminnelig_tax,
            "bsu_deduction": bsu_result["bsu_deduction"],
            "formueskatt": wealth_result["formueskatt"],
            "tax_liability": total_tax_with_wealth,
            "effective_rate": effective_rate,
            "details": {
                "interest": interest_result,
                "bsu": bsu_result,
                "pendler": pendler_result,
                "wealth": wealth_result,
            },
        }

    def handle_message(self, msg: Message):
        try:
            data = json.loads(msg.text)
        except json.JSONDecodeError:
            return

        if data.get("type") == "tax_case":
            taxpayer = data["taxpayer"]
            print(f"[norway-tax] Processing case: {taxpayer['id']} ({taxpayer['name']})")

            assessment = self.compute_assessment(taxpayer)
            print(f"[norway-tax] {taxpayer['name']}: liability={assessment['tax_liability']:,.2f} NOK "
                  f"(trinnskatt={assessment['trinnskatt']:,.2f}, "
                  f"trygdeavgift={assessment['trygdeavgift']:,.2f}, "
                  f"alminnelig={assessment['alminnelig_inntekt_tax']:,.2f})")

            asyncio.create_task(self._send_results(taxpayer, assessment))

    async def _send_results(self, taxpayer: dict, assessment: dict):
        await self.relay.send('orchestrator', json.dumps(assessment))
        await self.relay.post('results', json.dumps({
            "type": "assessment_complete",
            "taxpayer_id": taxpayer["id"],
            "jurisdiction": "NO",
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
            print(f"[norway-tax] Norway tax specialist online (tax year {self.tax_year})")
            while True:
                await asyncio.sleep(1)


def main():
    tax_year = int(os.environ.get('TAX_YEAR', '2024'))
    agent = NorwayTaxAgent(tax_year=tax_year)
    asyncio.run(agent.run())


if __name__ == "__main__":
    main()
