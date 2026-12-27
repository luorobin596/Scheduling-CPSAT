"""Private IAM-only service. Each request owns its complete in-memory store."""
from uuid import uuid4
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse

from .ephemeral import EphemeralGuestStore
from .report_service import ReportService
from .run_views import CreateGuestRun, _format_run_view
from .runner import RunExecutor

app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)


@app.get("/healthz")
def health():
    return {"ok": True}


@app.post("/_internal/guest-solve")
def solve(body: CreateGuestRun, idempotency_key: str = Header(min_length=1)):
    budget = body.budget_ms or 45000
    if budget > 45000:
        raise HTTPException(422, "budgetMs exceeds 45000")
    store = EphemeralGuestStore()
    scope = str(uuid4())
    store.create_guest_run(scope, configuration_model=body.configuration, key=idempotency_key,
                           budget_ms=budget, seed=body.seed,
                           accept_missing_requests=body.accept_missing_requests,
                           confirmed_missing_staff_ids=body.confirmed_missing_staff_ids)
    claimed = store.claim_next_queued_run()
    if not claimed:
        raise HTTPException(503)
    _, run = claimed
    RunExecutor(store)._execute_claimed_run(store, None, scope, run)
    final = store.get_run(scope, run["runId"])
    if not final or final["outcome"] == "INTERNAL_ERROR":
        raise HTTPException(503)
    html = None
    if final["hasFinalSolution"]:
        ReportService(store).ensure_report_for_run(scope, run["runId"])
        report = store.get_report_by_result(scope, final["resultId"], include_html=True)
        if not report or not report["html"]:
            raise HTTPException(503)
        html = report["html"]
    return JSONResponse({"runView": _format_run_view(final, store=store, scope=scope), "reportHtml": html},
                        headers={"Cache-Control": "no-store"})
