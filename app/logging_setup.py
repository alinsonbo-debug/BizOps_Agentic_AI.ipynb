"""Structured logging. In containers set ``BIZOPS_LOG_FORMAT=json`` so stdout lines are
parsed as fields by OCI Logging (OKE container logs) and are easy to query/alert on."""
from __future__ import annotations

import json
import logging
import sys
import time

from . import config


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + "Z",
               "level": record.levelname, "logger": record.name, "msg": record.getMessage()}
        for k in ("request_id", "method", "path", "status", "duration_ms", "role"):
            if hasattr(record, k):
                out[k] = getattr(record, k)
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out)


def configure() -> None:
    root = logging.getLogger()
    if getattr(root, "_bizops_configured", False):
        return
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(JsonFormatter() if config.LOG_FORMAT == "json"
                   else logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root.handlers = [h]
    root.setLevel(logging.INFO)
    root._bizops_configured = True  # type: ignore[attr-defined]
