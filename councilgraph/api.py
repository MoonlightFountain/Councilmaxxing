"""FastAPI transport over the service layer. Run: `make api` -> http://127.0.0.1:8080/docs"""

from __future__ import annotations

from fastapi import FastAPI, HTTPException, Query

from . import service
from .db import DBNotFound
from .models import (
    ActivitySummary,
    CouncilList,
    CouncilNotFoundError,
    DataStatus,
    PartyComposition,
    SignalResult,
)

app = FastAPI(
    title="CouncilGraph API",
    version="0.1.0",
    description=(
        "Typed, evidence-backed queries over a governed DuckDB of UK council data. "
        "Three contract functions: party composition, activity summary, policy-signal search. "
        "No SQL from callers; every signal carries an exact excerpt and source URL."
    ),
)


def _guard(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except service.CouncilNotFound as e:
        raise HTTPException(
            status_code=404,
            detail=CouncilNotFoundError(query=e.query, candidates=e.candidates).model_dump(),
        ) from e
    except DBNotFound as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


@app.get("/health", response_model=DataStatus, tags=["status"])
def health():
    return service.data_status()


@app.get("/v1/councils", response_model=CouncilList, tags=["councils"])
def councils(q: str | None = Query(default=None, description="Optional substring filter")):
    return _guard(service.list_councils, q)


@app.get("/v1/councils/{council}/composition", response_model=PartyComposition, tags=["contract"])
def composition(council: str):
    """Observed party composition (seats by normalised party, vacancies, unresolved labels)."""
    return _guard(service.party_composition, council)


@app.get("/v1/activity", response_model=ActivitySummary, tags=["contract"])
def activity(council: str | None = Query(default=None, description="Council name; omit for all")):
    """Distinct meeting/decision counts, document count and text-coverage rate."""
    return _guard(service.activity_summary, council)


@app.get("/v1/signals", response_model=SignalResult, tags=["contract"])
def signals(
    term_group: str = Query(default="all", description="all | proposed_reduction | proposed_closure | service_restructuring | cuts"),
    council: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=200),
):
    """Candidate cut/closure/restructure signals with exact excerpt + source URL."""
    return _guard(service.find_signals, term_group, council, limit)
