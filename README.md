# Fulfillment Compass (跨境履约参谋)

AI copilot that turns one shipment description into one decision card:
channel shortlist, HS-code pre-check, landed-cost breakdown, warehouse restock,
and FX settlement window.

Team: 履约罗盘 | Track: AI x Global | Event: Zhihu Hackathon S3, Bay Area Season

## Run it on your machine

```bash
pip install -r requirements.txt
uvicorn src.main:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000`. The page and the API run in the same process.
Drag the slide puzzle into place, then sign in with `admin` and the on-site
password (see `docs/DEMO.md`). The token stays in the browser tab. `/stats`
uses the same gate.
No API key needed. It runs on local rules.

Command line works too:

```bash
python src/main.py "1000件蓝牙耳机 货值5万美元 200kg 发美国"
python src/main.py --file data/test_invoice.xlsx
```

## Where to start reading

Read in this order. Each step builds on the last one.

1. `src/main.py` - `decide()`. The whole flow, about 20 lines.
2. `src/agents/parser_agent.py` - turn one sentence into a cargo profile.
3. `src/agents/channel_agent.py` - hard filters first (battery, weight), then score.
4. `src/agents/customs_agent.py` - HS code, certs, inspection risk, and the
   four customs documents check. LLM helps with classification only.
5. `src/cost_engine.py` - landed cost. Pure math, no LLM.
6. `src/agents/ops_agent.py` - restock amount and FX window.
7. `src/agents/doc_agent.py` - xlsx / pdf / csv / txt / image import.
8. `src/config.py` - startup validation. Production refuses to boot without a
   password hash and a session secret.
9. `src/guard.py` - the gate: slide puzzle, login lock, rate limit, LLM budget, cache.
10. `src/session.py` and `src/audit.py` - server-side sessions you can revoke,
    plus JSON Lines security audit.
11. `web/index.html` - four agent cards. One file, no build step.

One rule to keep in mind: language understanding goes to the LLM. Money math
stays in code. If the LLM fails, the card still comes out from local rules.

## Run the checks

```bash
python tests/test_pipeline.py
python tests/test_api.py
```

40 pipeline checks + 47 API checks. No API key needed. The image test uses a mock.

## Demo safety

Do not put a real LLM key on a public demo. Local rules finish the whole flow.
`LLM_DAILY_LIMIT` caps model calls. When the budget runs out, the app switches
to local rules and the page still works. See `docs/DEMO.md` for the full setup.

## Decision card output

1. Channel pick - candidates scored by cost / speed / reliability
2. Customs pre-check - HS code suggestion, declaration elements, inspection risk,
   plus a four-document completeness check
3. Landed-cost breakdown - freight, duty, storage, last mile, FX loss
4. Warehouse restock - how much and when
5. FX settlement - rate position and suggested window

## Honest scope

Advisory only. Does not replace a licensed customs broker, does not issue legally
binding declarations, and does not guarantee duty outcomes. Every suggestion
carries its source basis.

## Architecture

Input -> parser agent -> [channel / customs / warehouse / FX] agents -> cost
engine -> one-page decision card with source trace.

## Timeline

- Build modules on weekday evenings, runnable version before 2026-12-04
- Submission window 2026-12-05 10:00 to 2026-12-07 10:00 (upload only)
- Finalist notice 2026-12-11, Shenzhen pitch 2026-12-19
