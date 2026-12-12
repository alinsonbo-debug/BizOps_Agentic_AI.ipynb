"""Convenience launcher.

    python run.py                 # seed (first run), then serve API + dashboard on :8000
    python run.py --reset         # re-seed the database from scratch
    python run.py --report        # run the weekly-report workflow once and print it (no server)
    python run.py --port 8080
"""
from __future__ import annotations

import argparse
import os

os.environ.setdefault("CREWAI_TELEMETRY_OPT_OUT", "true")
os.environ.setdefault("OTEL_SDK_DISABLED", "true")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8000)
    a = ap.parse_args()

    from app import db, workflows
    info = workflows.bootstrap(reset=a.reset)
    if info:
        print("Seeded:", info)
    if a.report:
        r = workflows.weekly_report(requested_by="cli")
        with db.session() as conn:
            print(db.scalar(conn, "SELECT body_markdown FROM reports WHERE report_id=?", (r["report_id"],)))
        print(f"\nstatus={r['status']} mode={r['mode']} checks={r['validation']['checks']}")
        return
    import uvicorn
    print(f"Dashboard: http://localhost:{a.port}/   API docs: http://localhost:{a.port}/docs")
    uvicorn.run("app.api:app", host=a.host, port=a.port)


if __name__ == "__main__":
    main()
