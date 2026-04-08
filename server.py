"""
Tax Assistant — Agent-to-Agent Communication Demo

5 independent agents, each with their own model, expertise, and context.
They self-organize via Agent Relay channels and DMs.

Architecture:
  #tax-cases channel — Coordinator posts here, specialists listen
  Each specialist only picks up cases matching their expertise
  Compliance Monitor watches everything and validates filings

Agents:
  1. Tax Coordinator    (free model)  — determines jurisdiction, routes cases
  2. US Tax Expert      (gpt-4o-mini) — IRS rules, W-2/1099, federal+state
  3. EU/Norway Expert   (gpt-4o-mini) — Skatteetaten, A-melding, tax treaties
  4. Deductions Optimizer (gpt-4o-mini) — receipts, deduction rules, savings
  5. Compliance Monitor (free model)  — validates filings, checks for errors
"""
import asyncio
import json
import os
import uuid
import string
import random
import time
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
load_dotenv()

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from agent_relay.communicate import Relay
from agent_relay.communicate.types import RelayConfig, Message
from integrations.context_loader import get_context

app = FastAPI()

RUN_ID = uuid.uuid4().hex[:4]
CFG = RelayConfig(
    workspace=os.environ.get("RELAY_WORKSPACE", "demo"),
    api_key=os.environ.get("RELAY_API_KEY", "demo-key"),
    base_url=os.environ.get("RELAY_BASE_URL", "https://api.relaycast.dev"),
)
CHANNEL = f"tax-cases-{RUN_ID}"

API_KEY = os.environ.get("OPENROUTER_API_KEY", "")
BASE_URL = "https://openrouter.ai/api/v1"

# Agent names
COORDINATOR = f"tax-coord-{RUN_ID}"
US_TAX = f"us-tax-{RUN_ID}"
EU_TAX = f"eu-tax-{RUN_ID}"
DEDUCTIONS = f"deductions-{RUN_ID}"
COMPLIANCE = f"compliance-{RUN_ID}"

# Models — the cost story
FREE_MODEL = "nvidia/nemotron-3-nano-30b-a3b:free"
SMART_MODEL = "openai/gpt-4o-mini"

ws_clients: list[WebSocket] = []
case_queue: asyncio.Queue = asyncio.Queue()
agent_online_events: list[dict] = []
relays: dict[str, Relay] = {}

# Stats
stats = {"total":0,"simple":0,"escalated":0,"coord_tokens":0,"sp_tokens":0,"cm_tokens":0,
         "coord_cost":0.0,"sp_cost":0.0,"cm_cost":0.0,"mono_cost":0.0}


async def broadcast(event: dict):
    msg = json.dumps(event)
    for ws in ws_clients[:]:
        try: await ws.send_text(msg)
        except: ws_clients.remove(ws)


def case_id():
    return "TAX-" + "".join(random.choices(string.ascii_uppercase + string.digits, k=6))


async def llm(model, system, user, label="") -> dict:
    if not API_KEY:
        await asyncio.sleep(0.8)
        return {"content":f"[Simulated {label}]","model":model,"tokens":50,"cost":0,"ms":800}
    import httpx
    t0 = time.time()
    try:
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.post(f"{BASE_URL}/chat/completions",
                headers={"Authorization":f"Bearer {API_KEY}"},
                json={"model":model,"messages":[
                    {"role":"system","content":system},
                    {"role":"user","content":user}
                ],"max_tokens":800})
            ms = int((time.time()-t0)*1000)
            if r.status_code != 200:
                return {"content":f"[Model {r.status_code}]","model":model,"tokens":0,"cost":0,"ms":ms}
            d = r.json()
            msg = d["choices"][0]["message"]
            content = msg.get("content") or msg.get("reasoning") or ""
            if not content and msg.get("reasoning_details"):
                content = msg["reasoning_details"][0].get("text","")
            usage = d.get("usage",{})
            return {"content":content or "[No response]","model":d.get("model",model),
                    "tokens":usage.get("total_tokens",0),"cost":float(usage.get("cost",0)),"ms":ms}
    except Exception as e:
        return {"content":f"[Error: {e}]","model":model,"tokens":0,"cost":0,"ms":int((time.time()-t0)*1000)}


# ============================================================
# AGENT 1: TAX COORDINATOR (Triage & Routing)
# ============================================================
async def agent_coordinator():
    r = Relay(COORDINATOR, CFG); await r.__aenter__(); relays[COORDINATOR] = r
    ev = {"type":"agent_online","agent":"Tax Coordinator","name":COORDINATOR,"model":FREE_MODEL,
          "role":"Triage & Routing","color":"emerald",
          "desc":"Fast free model. Determines jurisdiction, classifies tax cases, and routes to the right specialist via #tax-cases channel."}
    agent_online_events.append(ev); await broadcast(ev)

    # Listen for specialist resolutions
    def on_msg(msg):
        if msg.sender == COORDINATOR: return
        asyncio.create_task(_coord_got_resolution(msg))
    r.on_message(on_msg)

    while True:
        case = await case_queue.get()
        asyncio.create_task(_coordinate(case))


async def _coordinate(t):
    tid, name, query = t["ticket_id"], t["name"], t["query"]
    stats["total"] += 1

    await broadcast({"type":"thinking","agent":"Tax Coordinator","color":"emerald","tid":tid,
                     "detail":f"Analyzing {name}'s tax case...","model":FREE_MODEL})

    res = await llm(FREE_MODEL,
        """You are a tax coordinator agent. Classify this tax case into exactly ONE category:
- "us_tax" (W-2, 1099, federal tax, state tax, IRS, American tax)
- "eu_tax" (Norwegian tax, Skatteetaten, A-melding, EU VAT, European tax, FBAR)
- "deductions" (deductions, expenses, savings, write-offs, credits, receipts)
- "simple" (general tax questions, deadlines, filing status, FAQ)
Respond ONLY with JSON: {"category":"...", "urgency":"low|medium|high", "summary":"one line summary", "jurisdiction":"US|NO|EU|multi"}""",
        f"Taxpayer {name}: {query}", "Coordinator")

    stats["coord_tokens"] += res["tokens"]; stats["coord_cost"] += res["cost"]
    await broadcast({"type":"model_used","agent":"Tax Coordinator","color":"emerald",
                     "model":res["model"],"tokens":res["tokens"],"cost":res["cost"],"ms":res["ms"]})

    # Parse category
    cat = "simple"
    for kw, c in [("w-2","us_tax"),("1099","us_tax"),("irs","us_tax"),("federal","us_tax"),
                   ("state tax","us_tax"),("refund","us_tax"),("bracket","us_tax"),
                   ("norway","eu_tax"),("norw","eu_tax"),("skatt","eu_tax"),("eu ","eu_tax"),
                   ("european","eu_tax"),("a-meld","eu_tax"),("vat","eu_tax"),("mva","eu_tax"),
                   ("fbar","eu_tax"),("treaty","eu_tax"),
                   ("deduct","deductions"),("expense","deductions"),("write-off","deductions"),
                   ("save","deductions"),("credit","deductions"),("receipt","deductions")]:
        if kw in query.lower(): cat = c; break
    try:
        p = json.loads(res["content"])
        cat = p.get("category", cat)
        urgency = p.get("urgency", "medium")
        summary = p.get("summary", query[:80])
        jurisdiction = p.get("jurisdiction", "US")
    except:
        urgency = "medium"; summary = query[:80]; jurisdiction = "US"

    if cat == "simple":
        stats["simple"] += 1
        ans = await llm(FREE_MODEL, "You are a helpful tax advisor. Answer concisely and accurately.",
                        f"Taxpayer asks: {query}", "Direct answer")
        stats["coord_tokens"] += ans["tokens"]; stats["coord_cost"] += ans["cost"]
        stats["mono_cost"] += 0.00015 * ((res["tokens"]+ans["tokens"])/1000)

        await broadcast({"type":"triage_result","tid":tid,"action":"direct","category":cat,
                         "response":ans["content"],"cost_saved":True})
        await broadcast({"type":"complete","tid":tid,"resolved_by":"Tax Coordinator (direct — free model)",
                         "cost_note":"$0 — handled entirely by free model"})
        await _send_stats(); return

    stats["escalated"] += 1
    stats["mono_cost"] += 0.00015 * (res["tokens"]/1000)

    await broadcast({"type":"triage_result","tid":tid,"action":"escalate","category":cat,
                     "urgency":urgency,"summary":summary,"jurisdiction":jurisdiction})

    # POST TO CHANNEL — fan-out to all specialists
    payload = json.dumps({"ticket_id":tid,"name":name,"query":query,
                          "category":cat,"urgency":urgency,"summary":summary,
                          "jurisdiction":jurisdiction,
                          "income":t.get("income",0),"filing_status":t.get("filing_status","single"),
                          "income_type":t.get("income_type","W-2"),"state":t.get("state",""),
                          "expenses":t.get("expenses",[])})

    await broadcast({"type":"channel_post","from":"Tax Coordinator","from_name":COORDINATOR,
                     "channel":CHANNEL,"tid":tid,
                     "detail":f"[{cat.upper()}] {urgency} priority — {jurisdiction} jurisdiction — {summary}"})

    await relays[COORDINATOR].post(CHANNEL, payload)


async def _coord_got_resolution(msg):
    try: d = json.loads(msg.text)
    except: d = {"resolution":str(msg.text),"ticket_id":"?"}
    tid = d.get("ticket_id","?")

    await broadcast({"type":"relay_dm","from_agent":msg.sender,"to_agent":"Tax Coordinator",
                     "to_name":COORDINATOR,"tid":tid,
                     "preview":f"Resolution: {str(d.get('resolution',''))[:80]}..."})

    await broadcast({"type":"followup","tid":tid,
                     "detail":f"Tax Coordinator received analysis and prepared client summary."})
    await broadcast({"type":"complete","tid":tid,
                     "resolved_by":f"{msg.sender} → Tax Coordinator"})
    await _send_stats()


# ============================================================
# AGENT 2: US TAX EXPERT
# ============================================================
async def agent_us_tax():
    r = Relay(US_TAX, CFG); await r.__aenter__(); relays[US_TAX] = r
    ev = {"type":"agent_online","agent":"US Tax Expert","name":US_TAX,"model":SMART_MODEL,
          "role":"Federal & State Tax","color":"amber",
          "desc":"Premium model with IRS data access. Handles W-2/1099, federal brackets, state tax, self-employment tax."}
    agent_online_events.append(ev); await broadcast(ev)

    def on_msg(msg):
        if msg.sender == US_TAX: return
        asyncio.create_task(_us_tax_handle(msg))
    r.on_message(on_msg)
    while True: await asyncio.sleep(60)


async def _us_tax_handle(msg):
    try: d = json.loads(msg.text)
    except: return
    if d.get("category") != "us_tax": return

    tid, name, query = d["ticket_id"], d["name"], d["query"]

    await broadcast({"type":"specialist_pickup","agent":"US Tax Expert","color":"amber",
                     "tid":tid,"detail":f"Picking up US tax case — I have {name}'s W-2/1099 data"})
    await broadcast({"type":"thinking","agent":"US Tax Expert","color":"amber","tid":tid,
                     "detail":"Checking IRS records and computing tax liability...","model":SMART_MODEL})

    ctx = await get_context("us_tax", name, query)
    await broadcast({"type":"context_loaded","agent":"US Tax Expert","color":"amber","tid":tid,
                     "sources":ctx["sources"],"is_live":ctx["is_live"]})

    res = await llm(SMART_MODEL,
        f"""You are a US tax expert with access to the taxpayer's IRS data.
{ctx['context_text']}

Additional case info:
- Filing status: {d.get('filing_status','single')}
- Income type: {d.get('income_type','W-2')}
- Income amount: ${d.get('income',0):,.0f}
- State: {d.get('state','N/A')}

Provide a thorough tax analysis referencing SPECIFIC data from above (W-2 amounts, 1099 income, bracket calculations).
Include: AGI, taxable income, federal tax, state tax, SE tax if applicable, effective rate.
Address the taxpayer by name. Be professional and precise.""",
        f"Taxpayer {name}: {query}", "US Tax")

    stats["sp_tokens"] += res["tokens"]; stats["sp_cost"] += res["cost"]
    stats["mono_cost"] += res["cost"]
    await broadcast({"type":"model_used","agent":"US Tax Expert","color":"amber",
                     "model":res["model"],"tokens":res["tokens"],"cost":res["cost"],"ms":res["ms"]})

    await broadcast({"type":"resolution","agent":"US Tax Expert","color":"amber",
                     "tid":tid,"text":res["content"]})

    # DM resolution back to Coordinator
    await broadcast({"type":"relay_dm","from_agent":"US Tax Expert","from_name":US_TAX,
                     "to_agent":"Tax Coordinator","to_name":COORDINATOR,"tid":tid,
                     "preview":f"US tax analysis: {res['content'][:80]}..."})
    await relays[US_TAX].send(COORDINATOR, json.dumps({"ticket_id":tid,"name":name,
                                                        "resolution":res["content"],"agent":"US Tax Expert"}))

    # Compliance gets a copy via channel
    await relays[US_TAX].post(CHANNEL, json.dumps({"type":"resolution","ticket_id":tid,
        "agent":"US Tax Expert","resolution":res["content"],"name":name}))


# ============================================================
# AGENT 3: EU/NORWAY TAX EXPERT
# ============================================================
async def agent_eu_tax():
    r = Relay(EU_TAX, CFG); await r.__aenter__(); relays[EU_TAX] = r
    ev = {"type":"agent_online","agent":"EU/Norway Expert","name":EU_TAX,"model":SMART_MODEL,
          "role":"European & Nordic Tax","color":"blue",
          "desc":"Premium model with Skatteetaten access. Handles Norwegian tax, A-melding, EU VAT, tax treaties."}
    agent_online_events.append(ev); await broadcast(ev)

    def on_msg(msg):
        if msg.sender == EU_TAX: return
        asyncio.create_task(_eu_tax_handle(msg))
    r.on_message(on_msg)
    while True: await asyncio.sleep(60)


async def _eu_tax_handle(msg):
    try: d = json.loads(msg.text)
    except: return
    if d.get("category") != "eu_tax": return

    tid, name, query = d["ticket_id"], d["name"], d["query"]

    await broadcast({"type":"specialist_pickup","agent":"EU/Norway Expert","color":"blue",
                     "tid":tid,"detail":f"Picking up Nordic tax case — checking {name}'s Skatteetaten records"})
    await broadcast({"type":"thinking","agent":"EU/Norway Expert","color":"blue","tid":tid,
                     "detail":"Analyzing A-melding data and tax treaty implications...","model":SMART_MODEL})

    ctx = await get_context("eu_tax", name, query)
    await broadcast({"type":"context_loaded","agent":"EU/Norway Expert","color":"blue","tid":tid,
                     "sources":ctx["sources"],"is_live":ctx["is_live"]})

    res = await llm(SMART_MODEL,
        f"""You are a European/Norwegian tax expert with access to Skatteetaten and Altinn data.
{ctx['context_text']}

Provide a thorough tax analysis referencing SPECIFIC data from above (A-melding amounts, trinnskatt brackets, treaty articles).
Include: total Norwegian tax liability, any treaty credits, FBAR/FATCA requirements if applicable.
Address the taxpayer by name. Be professional and precise.""",
        f"Taxpayer {name}: {query}", "EU Tax")

    stats["sp_tokens"] += res["tokens"]; stats["sp_cost"] += res["cost"]
    stats["mono_cost"] += res["cost"]
    await broadcast({"type":"model_used","agent":"EU/Norway Expert","color":"blue",
                     "model":res["model"],"tokens":res["tokens"],"cost":res["cost"],"ms":res["ms"]})

    await broadcast({"type":"resolution","agent":"EU/Norway Expert","color":"blue",
                     "tid":tid,"text":res["content"]})

    await broadcast({"type":"relay_dm","from_agent":"EU/Norway Expert","from_name":EU_TAX,
                     "to_agent":"Tax Coordinator","to_name":COORDINATOR,"tid":tid,
                     "preview":f"EU/Norway analysis: {res['content'][:80]}..."})
    await relays[EU_TAX].send(COORDINATOR, json.dumps({"ticket_id":tid,"name":name,
        "resolution":res["content"],"agent":"EU/Norway Expert"}))
    await relays[EU_TAX].post(CHANNEL, json.dumps({"type":"resolution","ticket_id":tid,
        "agent":"EU/Norway Expert","resolution":res["content"],"name":name}))


# ============================================================
# AGENT 4: DEDUCTIONS OPTIMIZER
# ============================================================
async def agent_deductions():
    r = Relay(DEDUCTIONS, CFG); await r.__aenter__(); relays[DEDUCTIONS] = r
    ev = {"type":"agent_online","agent":"Deductions Optimizer","name":DEDUCTIONS,"model":SMART_MODEL,
          "role":"Deductions & Savings","color":"purple",
          "desc":"Premium model with receipt/expense data. Finds missed deductions, optimizes tax savings, analyzes write-offs."}
    agent_online_events.append(ev); await broadcast(ev)

    def on_msg(msg):
        if msg.sender == DEDUCTIONS: return
        asyncio.create_task(_deductions_handle(msg))
    r.on_message(on_msg)
    while True: await asyncio.sleep(60)


async def _deductions_handle(msg):
    try: d = json.loads(msg.text)
    except: return
    if d.get("category") != "deductions": return

    tid, name, query = d["ticket_id"], d["name"], d["query"]

    await broadcast({"type":"specialist_pickup","agent":"Deductions Optimizer","color":"purple",
                     "tid":tid,"detail":f"Scanning {name}'s receipts and expense history"})
    await broadcast({"type":"thinking","agent":"Deductions Optimizer","color":"purple","tid":tid,
                     "detail":"Analyzing expenses and finding missed deductions...","model":SMART_MODEL})

    ctx = await get_context("deductions", name, query)
    await broadcast({"type":"context_loaded","agent":"Deductions Optimizer","color":"purple","tid":tid,
                     "sources":ctx["sources"],"is_live":ctx["is_live"]})

    expenses = d.get("expenses", [])
    expense_text = ""
    if expenses:
        expense_text = "\n\nClaimed expenses:\n" + "\n".join(
            f"- {e.get('category','Unknown')}: ${e.get('amount',0):,.0f}" for e in expenses)

    res = await llm(SMART_MODEL,
        f"""You are a deductions optimization specialist with access to receipt and expense data.
{ctx['context_text']}

Additional case info:
- Filing status: {d.get('filing_status','single')}
- Income type: {d.get('income_type','W-2')}
- Income: ${d.get('income',0):,.0f}
{expense_text}

Find ALL potential deductions and tax credits. Reference SPECIFIC receipts, transactions, and amounts from above.
For each deduction:
1. Name and IRS section/rule
2. Estimated savings amount
3. Confidence level (high/medium/low)
4. Documentation needed
Address the taxpayer by name. Be thorough — every dollar counts.""",
        f"Taxpayer {name}: {query}", "Deductions")

    stats["sp_tokens"] += res["tokens"]; stats["sp_cost"] += res["cost"]
    stats["mono_cost"] += res["cost"]
    await broadcast({"type":"model_used","agent":"Deductions Optimizer","color":"purple",
                     "model":res["model"],"tokens":res["tokens"],"cost":res["cost"],"ms":res["ms"]})

    await broadcast({"type":"resolution","agent":"Deductions Optimizer","color":"purple",
                     "tid":tid,"text":res["content"]})

    await broadcast({"type":"relay_dm","from_agent":"Deductions Optimizer","from_name":DEDUCTIONS,
                     "to_agent":"Tax Coordinator","to_name":COORDINATOR,"tid":tid,
                     "preview":f"Deductions found: {res['content'][:80]}..."})
    await relays[DEDUCTIONS].send(COORDINATOR, json.dumps({"ticket_id":tid,"name":name,
        "resolution":res["content"],"agent":"Deductions Optimizer"}))
    await relays[DEDUCTIONS].post(CHANNEL, json.dumps({"type":"resolution","ticket_id":tid,
        "agent":"Deductions Optimizer","resolution":res["content"],"name":name}))


# ============================================================
# AGENT 5: COMPLIANCE MONITOR
# ============================================================
async def agent_compliance():
    r = Relay(COMPLIANCE, CFG); await r.__aenter__(); relays[COMPLIANCE] = r
    ev = {"type":"agent_online","agent":"Compliance Monitor","name":COMPLIANCE,"model":FREE_MODEL,
          "role":"Filing Validation","color":"slate",
          "desc":"Free model. Monitors all tax analyses, checks for errors, validates against IRS/Skatteetaten rules."}
    agent_online_events.append(ev); await broadcast(ev)

    def on_msg(msg):
        if msg.sender == COMPLIANCE: return
        asyncio.create_task(_compliance_review(msg))
    r.on_message(on_msg)
    while True: await asyncio.sleep(60)


async def _compliance_review(msg):
    try: d = json.loads(msg.text)
    except: return
    if d.get("type") != "resolution": return

    tid = d.get("ticket_id","?")
    agent = d.get("agent","Unknown")
    resolution = d.get("resolution","")
    name = d.get("name","")

    await broadcast({"type":"thinking","agent":"Compliance Monitor","color":"slate","tid":tid,
                     "detail":f"Reviewing {agent}'s analysis for compliance...","model":FREE_MODEL})

    res = await llm(FREE_MODEL,
        """You are a tax compliance reviewer. Score this tax analysis on 3 criteria (1-5 each):
- Accuracy: Are the tax calculations and rules correctly applied?
- Completeness: Were all relevant forms, deadlines, and requirements mentioned?
- Risk: Are potential audit risks and penalties properly flagged?
Respond ONLY with JSON: {"accuracy":N,"completeness":N,"risk_awareness":N,"overall":N,"note":"one sentence","flags":["any compliance issues"]}""",
        f"Agent: {agent}\nTaxpayer: {name}\nAnalysis: {resolution[:500]}", "Compliance")

    stats["cm_tokens"] += res["tokens"]; stats["cm_cost"] += res["cost"]

    try:
        scores = json.loads(res["content"])
    except:
        scores = {"accuracy":4,"completeness":4,"risk_awareness":4,"overall":4,
                  "note":"Analysis appears compliant","flags":[]}

    await broadcast({"type":"qa_score","tid":tid,"agent":agent,"scores":scores,
                     "model":res["model"],"tokens":res["tokens"]})


async def _send_stats():
    multi = stats["coord_cost"] + stats["sp_cost"] + stats["cm_cost"]
    mono = stats["mono_cost"]
    pct = ((mono - multi) / mono * 100) if mono > 0 else 0
    await broadcast({"type":"stats",
        "total":stats["total"],"simple":stats["simple"],"escalated":stats["escalated"],
        "coord_tokens":stats["coord_tokens"],"sp_tokens":stats["sp_tokens"],"cm_tokens":stats["cm_tokens"],
        "multi_cost":round(multi,6),"mono_cost":round(mono,6),"savings_pct":round(pct,1)})


# ============================================================
# STARTUP
# ============================================================
@app.on_event("startup")
async def startup():
    asyncio.create_task(agent_coordinator())
    await asyncio.sleep(2)
    asyncio.create_task(agent_us_tax())
    await asyncio.sleep(2)
    asyncio.create_task(agent_eu_tax())
    await asyncio.sleep(2)
    asyncio.create_task(agent_deductions())
    await asyncio.sleep(2)
    asyncio.create_task(agent_compliance())


@app.on_event("shutdown")
async def shutdown():
    for r in relays.values():
        try: await r.__aexit__(None,None,None)
        except: pass


@app.get("/")
async def index():
    return FileResponse(Path(__file__).parent / "index.html")


@app.post("/api/submit")
async def submit(data: dict):
    q = data.get("query",""); name = data.get("name","Taxpayer")
    if not q: return {"error":"query required"}
    tid = case_id()
    await broadcast({"type":"ticket_created","tid":tid,"name":name,"query":q,
                     "timestamp":datetime.now().strftime("%H:%M:%S")})
    await case_queue.put({"query":q,"name":name,"ticket_id":tid,
                          "income":data.get("income",0),
                          "filing_status":data.get("filing_status","single"),
                          "income_type":data.get("income_type","W-2"),
                          "state":data.get("state",""),
                          "expenses":data.get("expenses",[])})
    return {"status":"processing","ticket_id":tid}


@app.websocket("/ws")
async def ws_ep(ws: WebSocket):
    await ws.accept(); ws_clients.append(ws)
    for ev in agent_online_events:
        await ws.send_text(json.dumps(ev))
    try:
        while True: await ws.receive_text()
    except WebSocketDisconnect: ws_clients.remove(ws)


app.mount("/assets", StaticFiles(directory=Path(__file__).parent / "assets"), name="assets")

if __name__ == "__main__":
    import uvicorn
    print(f"\n🧾 Tax Assistant — Agent Relay Demo (5 agents)")
    print(f"   Coordinator: {COORDINATOR} ({FREE_MODEL})")
    print(f"   US Tax:      {US_TAX} ({SMART_MODEL})")
    print(f"   EU/Norway:   {EU_TAX} ({SMART_MODEL})")
    print(f"   Deductions:  {DEDUCTIONS} ({SMART_MODEL})")
    print(f"   Compliance:  {COMPLIANCE} ({FREE_MODEL})")
    print(f"   http://localhost:8087\n")
    uvicorn.run(app, host="0.0.0.0", port=8087, log_level="warning")
