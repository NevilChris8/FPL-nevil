# FPL Proxy for Custom GPT

Small FastAPI that proxies public Fantasy Premier League endpoints so a Custom GPT can read live data.

## Endpoints
- GET /health
- GET /state
- GET /liveboard?league_id=...
- GET /picks?entry_id=...&gw=...
- GET /transfers?entry_id=...
- GET /chipplan?entry_id=...
- GET /edge?entry_id=...&rivals=ID&rivals=ID2

## Quick start
pip install -r requirements.txt
uvicorn fpl_proxy:app --host 0.0.0.0 --port 8000