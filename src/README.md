# src/

- `agents/` — four specialist agents (channel / customs / warehouse / FX)
- `cost_engine.py` — landed-cost rollup
- `main.py` — FastAPI entry point, one `/api/decide` endpoint

Each agent takes a structured shipment dict and returns a structured result
dict. Keep outputs JSON-serializable so the cost engine can trace every number.
