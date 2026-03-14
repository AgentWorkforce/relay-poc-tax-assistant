import asyncio
import json
import os
import time
from agent_relay.communicate import Relay
from agent_relay.communicate.types import RelayConfig, Message

config = RelayConfig(
    workspace=os.environ.get('RELAY_WORKSPACE', 'tax-assistant'),
    api_key=os.environ.get('RELAY_API_KEY', 'demo-key'),
    base_url='https://api.relaycast.dev',
)

DEMO_TAXPAYERS = [
    {
        "id": "TP-001",
        "name": "Alice Johnson",
        "country": "US",
        "type": "freelancer",
        "income": [
            {"source": "1099-NEC", "description": "Software consulting", "amount": 125000},
            {"source": "1099-NEC", "description": "Technical writing", "amount": 18000},
            {"source": "1099-INT", "description": "Savings interest", "amount": 850},
        ],
        "expenses": [
            {"category": "home_office", "amount": 4800},
            {"category": "equipment", "amount": 3200},
            {"category": "health_insurance", "amount": 9600},
            {"category": "retirement_sep_ira", "amount": 15000},
            {"category": "software_subscriptions", "amount": 2400},
        ],
        "filing_status": "single",
        "state": "California",
    },
    {
        "id": "TP-002",
        "name": "James Clarke",
        "country": "UK",
        "type": "employee",
        "income": [
            {"source": "PAYE", "description": "Employment at Barclays", "amount": 72000},
            {"source": "dividends", "description": "Stock dividends", "amount": 3500},
            {"source": "rental", "description": "Buy-to-let property", "amount": 12000},
        ],
        "expenses": [
            {"category": "pension_contribution", "amount": 6000},
            {"category": "charitable_donations", "amount": 2400},
            {"category": "professional_subscriptions", "amount": 350},
            {"category": "rental_mortgage_interest", "amount": 4800},
            {"category": "rental_maintenance", "amount": 1200},
        ],
        "filing_status": "single",
        "ni_category": "A",
    },
    {
        "id": "TP-003",
        "name": "Katrin Müller",
        "country": "DE",
        "type": "small_business",
        "income": [
            {"source": "business_revenue", "description": "Graphic design studio", "amount": 95000},
            {"source": "business_revenue", "description": "Online course sales", "amount": 22000},
        ],
        "expenses": [
            {"category": "office_rent", "amount": 9600},
            {"category": "equipment", "amount": 4500},
            {"category": "travel", "amount": 3200},
            {"category": "health_insurance", "amount": 5400},
            {"category": "professional_development", "amount": 1800},
            {"category": "advertising", "amount": 2600},
        ],
        "filing_status": "married",
        "vat_registered": True,
    },
]

AGENTS = ["intake-agent", "us-tax-agent", "uk-tax-agent", "eu-tax-agent", "deductions-agent"]
CHANNELS = ["tax-cases", "results", "deduction-review"]


class Orchestrator:
    def __init__(self):
        self.relay = Relay('orchestrator', config)
        self.results = {}
        self.pending_cases = set()

    async def setup_channels(self):
        for channel in CHANNELS:
            await self.relay.post(channel, json.dumps({
                "type": "channel_init",
                "message": f"Channel '{channel}' initialized by orchestrator",
            }))
        print("[orchestrator] Channels initialized")

    async def wait_for_agents(self, timeout=30):
        print("[orchestrator] Waiting for agents to come online...")
        start = time.time()
        while time.time() - start < timeout:
            agents = await self.relay.agents()
            agent_names = [a.name if hasattr(a, 'name') else str(a) for a in agents]
            if all(name in agent_names for name in AGENTS):
                print(f"[orchestrator] All agents online: {AGENTS}")
                return True
            await asyncio.sleep(1)
        online = [a.name if hasattr(a, 'name') else str(a) for a in await self.relay.agents()]
        print(f"[orchestrator] Timeout. Online: {online}")
        return False

    async def dispatch_taxpayers(self):
        for tp in DEMO_TAXPAYERS:
            tp_id = tp["id"]
            self.pending_cases.add(tp_id)
            payload = json.dumps({"type": "new_case", "taxpayer": tp})
            await self.relay.send('intake-agent', payload)
            await self.relay.post('tax-cases', json.dumps({
                "type": "case_dispatched",
                "taxpayer_id": tp_id,
                "name": tp["name"],
                "country": tp["country"],
            }))
            print(f"[orchestrator] Dispatched case {tp_id} ({tp['name']}) to intake")

    def handle_message(self, msg: Message):
        try:
            data = json.loads(msg.text)
        except json.JSONDecodeError:
            return

        msg_type = data.get("type")

        if msg_type == "tax_assessment":
            tp_id = data.get("taxpayer_id")
            self.results[tp_id] = data
            print(f"[orchestrator] Received assessment for {tp_id} from {msg.sender}")

        elif msg_type == "deduction_report":
            tp_id = data.get("taxpayer_id")
            if tp_id in self.results:
                self.results[tp_id]["deduction_suggestions"] = data.get("suggestions", [])
            self.pending_cases.discard(tp_id)
            print(f"[orchestrator] Case {tp_id} fully complete")

        elif msg_type == "intake_complete":
            tp_id = data.get("taxpayer_id")
            print(f"[orchestrator] Intake complete for {tp_id}, routed to {data.get('routed_to')}")

    async def print_final_report(self):
        print("\n" + "=" * 70)
        print("GLOBAL TAX ASSISTANT — FINAL REPORT")
        print("=" * 70)
        for tp in DEMO_TAXPAYERS:
            tp_id = tp["id"]
            result = self.results.get(tp_id, {})
            print(f"\n--- {tp['name']} ({tp['country']}) [{tp_id}] ---")
            print(f"  Filing type: {tp['type']}")
            print(f"  Total income: {result.get('total_income', 'N/A'):,}")
            print(f"  Total deductions: {result.get('total_deductions', 'N/A'):,}")
            print(f"  Tax liability: {result.get('tax_liability', 'N/A'):,}")
            if result.get("deduction_suggestions"):
                print(f"  Suggested additional deductions:")
                for s in result["deduction_suggestions"]:
                    print(f"    - {s['description']}: {s['potential_savings']:,}")
            print(f"  Effective rate: {result.get('effective_rate', 'N/A')}")
        print("\n" + "=" * 70)

        report = json.dumps({
            "type": "final_report",
            "cases": len(self.results),
            "summaries": {
                tp_id: {
                    "name": r.get("name"),
                    "tax_liability": r.get("tax_liability"),
                    "effective_rate": r.get("effective_rate"),
                }
                for tp_id, r in self.results.items()
            },
        })
        await self.relay.post('results', report)

    async def run(self):
        async with self.relay:
            self.relay.on_message(self.handle_message)
            await self.setup_channels()
            await self.wait_for_agents()
            await self.dispatch_taxpayers()

            timeout = 60
            start = time.time()
            while self.pending_cases and (time.time() - start < timeout):
                await asyncio.sleep(1)

            await self.print_final_report()
            print("[orchestrator] Shutting down")


def main():
    orchestrator = Orchestrator()
    asyncio.run(orchestrator.run())


if __name__ == "__main__":
    main()
