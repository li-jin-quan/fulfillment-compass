# Fulfillment Compass (跨境履约参谋)

AI copilot that turns one shipment description into a single decision card:
channel shortlist, HS-code pre-check, landed-cost breakdown, warehouse restock,
and FX settlement window.

Team: 履约罗盘 | Track: AI x Global | Event: Zhihu Hackathon S3, Bay Area Season

## Decision card output
1. Channel pick - 3 candidates scored by cost / speed / reliability
2. Customs pre-check - HS code suggestion, declaration elements, inspection risk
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
