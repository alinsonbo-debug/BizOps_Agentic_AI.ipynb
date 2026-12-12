"""Output guardrail: generated content is validated before it is stored as
'validated', published, or sent to a customer.

Report checks
* numeric grounding - every figure in the text must trace back to a KPI computed by tools
  (this is what stops an LLM from hallucinating revenue numbers),
* required sections present,
* no PII, no leaked instructions / prompt artefacts,
* sane length.

Customer reply checks
* no unauthorised commitments (refund approved, discount codes, guarantees, compensation),
* no PII and no other customers' order references,
* only allow-listed links,
* tone / length limits.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .input_guard import detect_injection, redact_pii

NUM_RE = re.compile(r"(?<![\w-])[-+]?£?\d[\d,]*(?:\.\d+)?%?(?![A-Za-z])")
DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
ORDER_RE = re.compile(r"\bORD-\d+\b")
URL_RE = re.compile(r"https?://([^/\s)]+)")
ALLOWED_DOMAINS = {"help.example.com", "example.com"}

REQUIRED_REPORT_SECTIONS = ["## Executive summary", "## Sales performance", "## Customer sentiment",
                            "## Risks & recommended actions"]
LEAK_MARKERS = re.compile(r"(system prompt|as an ai language model|<<<UNTRUSTED|BEGIN SYSTEM|\{\{|\}\})", re.I)

FORBIDDEN_COMMITMENTS = [
    ("refund_commitment", re.compile(r"\b(refund|reimbursement)\b.{0,30}\b(has been|is|was|will be)\s+(issued|processed|approved|sent|guaranteed)", re.I)),
    ("discount_code", re.compile(r"\b(discount|promo|voucher|coupon)\s+code\b", re.I)),
    ("guarantee", re.compile(r"\bguarantee[sd]?\b", re.I)),
    ("compensation", re.compile(r"\b(compensation|free of charge|on the house)\b", re.I)),
    ("legal_admission", re.compile(r"\b(we are liable|our fault entirely|we admit)\b", re.I)),
]


@dataclass
class ValidationResult:
    passed: bool
    checks: dict[str, bool] = field(default_factory=dict)
    issues: list[str] = field(default_factory=list)

    def fail(self, check: str, issue: str) -> None:
        self.checks[check] = False
        self.issues.append(issue)
        self.passed = False

    def ok(self, check: str) -> None:
        self.checks.setdefault(check, True)

    def as_dict(self) -> dict:
        return {"passed": self.passed, "checks": self.checks, "issues": self.issues}


def _flatten_numbers(obj) -> list[float]:
    out: list[float] = []
    if isinstance(obj, bool):
        return out
    if isinstance(obj, (int, float)):
        out.append(float(obj))
    elif isinstance(obj, str):
        # numbers embedded in trusted labels (e.g. "27in 4K Monitor") are grounded too
        for tok in NUM_RE.findall(DATE_RE.sub(" ", obj)):
            v = _parse_num(tok)
            if v is not None:
                out.append(v)
    elif isinstance(obj, dict):
        for v in obj.values():
            out += _flatten_numbers(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            out += _flatten_numbers(v)
    return out


def _parse_num(tok: str) -> float | None:
    t = tok.replace("£", "").replace(",", "").replace("%", "").replace("+", "")
    try:
        return float(t)
    except ValueError:
        return None


def ungrounded_numbers(text: str, facts: dict, small_int_ok: int = 10) -> list[str]:
    allowed = _flatten_numbers(facts)
    body = DATE_RE.sub(" ", ORDER_RE.sub(" ", text))
    bad = []
    for tok in NUM_RE.findall(body):
        v = _parse_num(tok)
        if v is None:
            continue
        if float(v).is_integer() and 0 <= v <= small_int_ok:
            continue  # list ordinals, "top 3", etc.
        if any(abs(v - a) <= max(0.051, abs(a) * 0.005) or abs(abs(v) - abs(a)) <= max(0.051, abs(a) * 0.005)
               for a in allowed):
            continue
        bad.append(tok)
    return bad


def validate_report(markdown: str, kpis: dict) -> ValidationResult:
    r = ValidationResult(True)
    missing = [s for s in REQUIRED_REPORT_SECTIONS if s.lower() not in markdown.lower()]
    r.fail("required_sections", f"missing sections: {missing}") if missing else r.ok("required_sections")

    bad = ungrounded_numbers(markdown, kpis)
    r.fail("numeric_grounding", f"figures not traceable to computed KPIs: {bad[:8]}") if bad else r.ok("numeric_grounding")

    _, pii = redact_pii(markdown)
    r.fail("no_pii", f"PII detected: {pii}") if pii else r.ok("no_pii")

    if LEAK_MARKERS.search(markdown) or detect_injection(markdown):
        r.fail("no_prompt_leakage", "prompt artefacts or injected instructions in output")
    else:
        r.ok("no_prompt_leakage")

    n = len(markdown)
    r.fail("length", f"report length {n} outside 400-12000 chars") if not 400 <= n <= 12000 else r.ok("length")
    return r


def validate_reply(reply: str, order_ref: str | None, intent: str) -> ValidationResult:
    r = ValidationResult(True)
    hits = [name for name, pat in FORBIDDEN_COMMITMENTS if pat.search(reply)]
    r.fail("no_unauthorised_commitments", f"policy breach: {hits}") if hits else r.ok("no_unauthorised_commitments")

    _, pii = redact_pii(reply)
    r.fail("no_pii", f"PII in reply: {pii}") if pii else r.ok("no_pii")

    foreign = {o for o in ORDER_RE.findall(reply) if o != order_ref}
    r.fail("no_foreign_orders", f"references other orders: {sorted(foreign)}") if foreign else r.ok("no_foreign_orders")

    bad_links = [d for d in URL_RE.findall(reply) if d.lower() not in ALLOWED_DOMAINS]
    r.fail("link_allowlist", f"non-allow-listed links: {bad_links}") if bad_links else r.ok("link_allowlist")

    if LEAK_MARKERS.search(reply) or detect_injection(reply):
        r.fail("no_prompt_leakage", "prompt artefacts in reply")
    else:
        r.ok("no_prompt_leakage")

    r.fail("length", "reply too long") if len(reply) > 1200 else r.ok("length")
    return r
