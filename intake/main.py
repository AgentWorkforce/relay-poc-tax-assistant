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

JURISDICTION_MAP = {
    "US": "us-tax-agent",
    "UK": "uk-tax-agent",
    "DE": "eu-tax-agent",
    "FR": "eu-tax-agent",
    "NL": "eu-tax-agent",
}

REQUIRED_FIELDS = {
    "base": ["name", "country", "type", "income", "filing_status"],
    "US": ["state"],
    "UK": ["ni_category"],
    "DE": ["vat_registered"],
}

INCOME_CATEGORIES = {
    "US": ["W-2", "1099-NEC", "1099-INT", "1099-DIV", "1099-B", "rental", "other"],
    "UK": ["PAYE", "self_employment", "dividends", "rental", "savings", "other"],
    "DE": ["business_revenue", "employment", "capital_gains", "rental", "other"],
}


class IntakeAgent:
    def __init__(self):
        self.relay = Relay('intake-agent', config)
        self.processed_cases = {}

    def validate_taxpayer(self, taxpayer: dict) -> tuple[bool, list[str]]:
        errors = []
        for field in REQUIRED_FIELDS["base"]:
            if field not in taxpayer:
                errors.append(f"Missing required field: {field}")

        country = taxpayer.get("country", "")
        for field in REQUIRED_FIELDS.get(country, []):
            if field not in taxpayer:
                errors.append(f"Missing {country}-specific field: {field}")

        if "income" in taxpayer:
            valid_sources = INCOME_CATEGORIES.get(country, [])
            for item in taxpayer["income"]:
                if "amount" not in item:
                    errors.append(f"Income item missing amount: {item.get('description', 'unknown')}")
                if item.get("amount", 0) < 0:
                    errors.append(f"Negative income not allowed: {item.get('description')}")
                if valid_sources and item.get("source") not in valid_sources:
                    errors.append(f"Unknown income source '{item.get('source')}' for {country}")

        if "expenses" in taxpayer:
            for exp in taxpayer["expenses"]:
                if "amount" not in exp or "category" not in exp:
                    errors.append(f"Expense missing amount or category")
                if exp.get("amount", 0) < 0:
                    errors.append(f"Negative expense not allowed: {exp.get('category')}")

        return len(errors) == 0, errors

    def compute_summary(self, taxpayer: dict) -> dict:
        total_income = sum(i.get("amount", 0) for i in taxpayer.get("income", []))
        total_expenses = sum(e.get("amount", 0) for e in taxpayer.get("expenses", []))
        income_sources = len(taxpayer.get("income", []))
        expense_categories = list(set(e.get("category", "") for e in taxpayer.get("expenses", [])))

        return {
            "taxpayer_id": taxpayer["id"],
            "name": taxpayer["name"],
            "country": taxpayer["country"],
            "taxpayer_type": taxpayer["type"],
            "filing_status": taxpayer.get("filing_status", "unknown"),
            "total_income": total_income,
            "total_expenses": total_expenses,
            "income_sources_count": income_sources,
            "expense_categories": expense_categories,
            "needs_self_assessment": taxpayer["country"] == "UK" and any(
                s.get("source") in ["self_employment", "rental", "dividends"]
                for s in taxpayer.get("income", [])
            ),
            "needs_vat": taxpayer.get("vat_registered", False),
        }

    async def route_to_specialist(self, taxpayer: dict, summary: dict):
        country = taxpayer["country"]
        specialist = JURISDICTION_MAP.get(country)
        if not specialist:
            await self.relay.send('orchestrator', json.dumps({
                "type": "error",
                "taxpayer_id": taxpayer["id"],
                "message": f"No specialist available for country: {country}",
            }))
            return

        payload = json.dumps({
            "type": "tax_case",
            "taxpayer": taxpayer,
            "summary": summary,
        })
        await self.relay.send(specialist, payload)

        await self.relay.post('tax-cases', json.dumps({
            "type": "case_routed",
            "taxpayer_id": taxpayer["id"],
            "name": taxpayer["name"],
            "routed_to": specialist,
            "summary": {
                "total_income": summary["total_income"],
                "total_expenses": summary["total_expenses"],
            },
        }))

        await self.relay.send('orchestrator', json.dumps({
            "type": "intake_complete",
            "taxpayer_id": taxpayer["id"],
            "routed_to": specialist,
        }))

        print(f"[intake] Routed {taxpayer['id']} ({taxpayer['name']}) -> {specialist}")

    def handle_message(self, msg: Message):
        try:
            data = json.loads(msg.text)
        except json.JSONDecodeError:
            return

        if data.get("type") == "new_case":
            taxpayer = data["taxpayer"]
            tp_id = taxpayer.get("id", "unknown")

            if tp_id in self.processed_cases:
                print(f"[intake] Duplicate case {tp_id}, skipping")
                return

            print(f"[intake] Processing new case: {tp_id} ({taxpayer.get('name')})")

            valid, errors = self.validate_taxpayer(taxpayer)
            if not valid:
                print(f"[intake] Validation errors for {tp_id}: {errors}")
                asyncio.create_task(self.relay.send('orchestrator', json.dumps({
                    "type": "validation_error",
                    "taxpayer_id": tp_id,
                    "errors": errors,
                })))
                return

            summary = self.compute_summary(taxpayer)
            self.processed_cases[tp_id] = summary

            asyncio.create_task(self.route_to_specialist(taxpayer, summary))

    async def run(self):
        async with self.relay:
            self.relay.on_message(self.handle_message)
            print("[intake] Intake agent online, waiting for cases...")
            while True:
                await asyncio.sleep(1)


def main():
    agent = IntakeAgent()
    asyncio.run(agent.run())


if __name__ == "__main__":
    main()
