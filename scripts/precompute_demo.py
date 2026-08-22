"""Precompute demo JSON (HACK_DAY_SPLIT_PLAN B3) so the 90-second demo never depends on live code.

Writes one JSON per demo query into artifacts/demo/, plus an index.json with the question each
answers and the DB the answers came from (stub vs real).

Usage:  uv run python -m scripts.precompute_demo [--out artifacts/demo] [--council "Southend-on-Sea"]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path

from councilgraph import service
from councilgraph.settings import DEMO_DIR, db_path


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=DEMO_DIR)
    ap.add_argument("--council", default=None, help="Demo council; defaults to the one with most signals")
    ap.add_argument("--term-group", default="cuts")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    status = service.data_status()
    if not status.contract_ok:
        raise SystemExit(f"DB at {status.db_path} does not satisfy the contract:\n{json.dumps(status.tables, indent=2)}")

    # pick the demo council: most signals, tie-break by cleanest membership data
    council = args.council
    if not council:
        best = None
        for name in service.list_councils().councils:
            sig = service.find_signals(args.term_group, name, limit=50).count
            comp = service.party_composition(name)
            score = (sig, -comp.unresolved_count, comp.total_observed)
            if best is None or score > best[0]:
                best = (score, name)
        council = best[1] if best else None
    if not council:
        raise SystemExit("No councils in DB")

    queries = {
        "01_party_composition": {
            "question": f"What is the observed party composition of {council}?",
            "tool": "party_composition", "args": {"council": council},
            "result": service.party_composition(council).model_dump(),
        },
        "02_activity_summary": {
            "question": f"How many distinct meetings, decisions and documents does {council} have, and how much text is usable?",
            "tool": "activity_summary", "args": {"council": council},
            "result": service.activity_summary(council).model_dump(),
        },
        "03_signals_cuts": {
            "question": f"Which candidate cuts or closures affecting services has {council} recorded, with the exact sentence and source link?",
            "tool": "find_signals", "args": {"term_group": args.term_group, "council": council, "limit": 10},
            "result": service.find_signals(args.term_group, council, limit=10).model_dump(),
        },
        "04_signals_all_councils": {
            "question": "Across every council in the corpus, what candidate reduction / closure / restructuring signals exist?",
            "tool": "find_signals", "args": {"term_group": "all", "limit": 25},
            "result": service.find_signals("all", None, limit=25).model_dump(),
        },
        "05_activity_all": {
            "question": "Corpus-wide activity: distinct meetings vs document rows (fan-out check).",
            "tool": "activity_summary", "args": {},
            "result": service.activity_summary(None).model_dump(),
        },
    }
    for name, q in queries.items():
        (args.out / f"{name}.json").write_text(json.dumps(q, indent=2, ensure_ascii=False), encoding="utf-8")

    index = {
        "generated_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "db_path": str(db_path()),
        "db_kind": "stub" if "stub" in status.note.lower() or _is_stub() else "real",
        "demo_council": council,
        "files": {name: q["question"] for name, q in queries.items()},
        "note": "Precomputed from the typed service functions; identical to what the MCP tools return.",
    }
    (args.out / "index.json").write_text(json.dumps(index, indent=2), encoding="utf-8")
    print(f"Demo council: {council}")
    for name, q in queries.items():
        r = q["result"]
        summary = r.get("count", r.get("meeting_count", len(r.get("seats_by_party", {}))))
        print(f"  {name:26s} -> {summary}")
    print(f"Wrote {len(queries) + 1} files to {args.out}")


def _is_stub() -> bool:
    import duckdb

    try:
        con = duckdb.connect(str(db_path()), read_only=True)
        try:
            row = con.execute("SELECT kind FROM meta.build_info LIMIT 1").fetchone()
            return bool(row and row[0] == "stub")
        finally:
            con.close()
    except duckdb.Error:
        return False


if __name__ == "__main__":
    main()
