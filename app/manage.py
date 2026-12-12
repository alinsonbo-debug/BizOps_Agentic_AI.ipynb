"""Operational CLI - used by Kubernetes Jobs/CronJobs on OKE, Docker Compose and CI.

    python -m app.manage migrate            # schema + agent registry + views (idempotent)
    python -m app.manage seed [--reset]     # demo dataset (skipped if data exists unless --reset)
    python -m app.manage report             # run the weekly-report workflow (CronJob)
    python -m app.manage check              # readiness check: DB reachable + schema present
"""
from __future__ import annotations

import argparse
import json
import os
import sys

os.environ.setdefault("CREWAI_TELEMETRY_OPT_OUT", "true")
os.environ.setdefault("OTEL_SDK_DISABLED", "true")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.manage")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate")
    s = sub.add_parser("seed")
    s.add_argument("--reset", action="store_true")
    r = sub.add_parser("report")
    r.add_argument("--week-end", default=None)
    sub.add_parser("check")
    a = ap.parse_args(argv)

    from . import db, workflows
    from .logging_setup import configure
    configure()

    if a.cmd == "migrate":
        with db.setup_lock():
            workflows.migrate()
        print(json.dumps({"migrated": True, "dialect": db.dialect()}))
    elif a.cmd == "seed":
        with db.setup_lock():
            workflows.migrate()
            seeded = workflows.seed_demo(reset=a.reset)
        print(json.dumps({"seeded": seeded or "skipped (data present)"}))
    elif a.cmd == "report":
        r = workflows.weekly_report(a.week_end, requested_by="cronjob")
        print(json.dumps({k: r[k] for k in ("run_id", "report_id", "status", "mode", "writer", "archive_uri")}))
        return 0 if r["status"] in ("published", "validated") else 2
    elif a.cmd == "check":
        ok = db.ping()
        print(json.dumps({"database": "ok" if ok else "unreachable", "dialect": db.dialect()}))
        return 0 if ok else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
