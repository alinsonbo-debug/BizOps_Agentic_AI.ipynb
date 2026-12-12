"""Governed agent tools.

Every tool:
* declares the permission it needs (``tool:<name>``) and checks it against the identity
  bound to the current execution context (``identity.acting_as``),
* is timed and written to ``agent_task_logs``,
* only touches the database through parameterised SQL or the read-only SQL guard.

The same functions are used directly by the deterministic orchestrator and wrapped as
CrewAI ``BaseTool`` objects (see ``app/crew.py``) when an LLM is configured.
"""
from __future__ import annotations

import functools
import json
import time
from collections import Counter
from datetime import date, timedelta
from statistics import mean

from . import db, ml
from .guardrails import audit, identity, output_guard, sql_guard
from .guardrails.identity import PermissionDenied


def governed(tool_name: str):
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            ident = identity.authorize(f"tool:{tool_name}")
            run_id = identity.current_run() or "adhoc"
            t0 = time.perf_counter()
            try:
                out = fn(*args, **kwargs)
            except PermissionDenied:
                audit.log_task(run_id, "tool", ident.agent_id, tool_name, "tool_call", "denied", kwargs or args)
                raise
            except Exception as e:
                audit.log_task(run_id, "tool", ident.agent_id, tool_name, "tool_call", "failure",
                               kwargs or args, repr(e), int((time.perf_counter() - t0) * 1000))
                raise
            audit.log_task(run_id, "tool", ident.agent_id, tool_name, "tool_call", "success", kwargs or args,
                           _summary(out), int((time.perf_counter() - t0) * 1000))
            return out
        wrapper.tool_name = tool_name
        return wrapper
    return deco


def _summary(out) -> str:
    if isinstance(out, dict):
        return "keys=" + ",".join(list(out)[:10])
    if isinstance(out, list):
        return f"{len(out)} items"
    return str(out)[:200]


def _pct(cur: float, prev: float) -> float | None:
    return round((cur - prev) / prev * 100, 1) if prev else None


# ============================================================ research agent tools
@governed("fetch_sales")
def fetch_sales(period_start: str, period_end: str) -> dict:
    """Aggregated sales facts for an inclusive date range (YYYY-MM-DD)."""
    identity.authorize("read:sales_transactions")
    end_excl = (date.fromisoformat(period_end) + timedelta(days=1)).isoformat()
    p = (period_start, end_excl)
    conn = db.connect_ro()
    try:
        base = "FROM sales_transactions s JOIN products p ON p.product_id = s.product_id " \
               "WHERE s.transaction_ts >= ? AND s.transaction_ts < ?"
        totals = db.rows(conn, f"""SELECT COUNT(*) AS orders, COALESCE(SUM(s.revenue),0) AS revenue,
            COALESCE(SUM(CASE WHEN s.status NOT IN ('refunded','cancelled') THEN s.quantity END),0) AS units,
            COALESCE(SUM(CASE WHEN s.status='refunded' THEN 1 ELSE 0 END),0) AS refunded,
            COALESCE(SUM(CASE WHEN s.status='cancelled' THEN 1 ELSE 0 END),0) AS cancelled {base}""", p)[0]
        daily = db.rows(conn, f"""SELECT substr(s.transaction_ts,1,10) AS day, ROUND(SUM(s.revenue),2) AS revenue,
            COUNT(*) AS orders {base} GROUP BY substr(s.transaction_ts,1,10) ORDER BY day""", p)
        products = db.rows(conn, f"""SELECT p.name AS name, p.category AS category, ROUND(SUM(s.revenue),2) AS revenue,
            SUM(s.quantity) AS units {base} GROUP BY p.name, p.category ORDER BY revenue DESC, name""", p)
        regions = db.rows(conn, f"""SELECT s.region AS region, ROUND(SUM(s.revenue),2) AS revenue, COUNT(*) AS orders
            {base} GROUP BY s.region ORDER BY revenue DESC, region""", p)
        channels = db.rows(conn, f"""SELECT s.channel AS channel, ROUND(SUM(s.revenue),2) AS revenue, COUNT(*) AS orders
            {base} GROUP BY s.channel ORDER BY revenue DESC, channel""", p)
    finally:
        conn.close()
    return {"period_start": period_start, "period_end": period_end, "totals": totals, "daily": daily,
            "products": products, "regions": regions, "channels": channels}


@governed("fetch_feedback")
def fetch_feedback(period_start: str, period_end: str) -> list[dict]:
    identity.authorize("read:customer_feedback")
    end_excl = (date.fromisoformat(period_end) + timedelta(days=1)).isoformat()
    conn = db.connect_ro()
    try:
        return db.rows(conn, """SELECT feedback_id, rating, feedback_text, sentiment_score, sentiment_label,
               keywords, topic, pii_redacted, flagged FROM customer_feedback
               WHERE submitted_at >= ? AND submitted_at < ? ORDER BY submitted_at""", (period_start, end_excl))
    finally:
        conn.close()


@governed("run_readonly_sql")
def run_readonly_sql(query: str) -> list[dict]:
    """Ad-hoc analytical query, enforced by the SQL guardrail (SELECT only, allow-listed tables)."""
    return sql_guard.run_readonly(query)


@governed("lookup_order")
def lookup_order(order_ref: str, customer_email: str | None = None) -> dict:
    """Order facts for a service enquiry. Ownership is verified against the enquirer's email;
    if it does not match, no order details are disclosed."""
    identity.authorize("read:sales_transactions")
    conn = db.connect_ro()
    try:
        r = db.rows(conn, """SELECT s.order_ref AS order_ref, s.status AS status, s.quantity AS quantity,
                s.transaction_ts AS transaction_ts, s.channel AS channel, p.name AS product, c.email AS email
                FROM sales_transactions s JOIN products p ON p.product_id = s.product_id
                JOIN customers c ON c.customer_id = s.customer_id WHERE s.order_ref = ?""", (order_ref,))
    finally:
        conn.close()
    if not r:
        return {"found": False, "verified": False}
    row = r[0]
    verified = bool(customer_email) and customer_email.strip().lower() == row.pop("email").lower()
    row.pop("email", None)
    if not verified:
        return {"found": True, "verified": False}
    return {"found": True, "verified": True, **row}


# ============================================================ analysis agent tools
@governed("compute_kpis")
def compute_kpis(sales_cur: dict, sales_prev: dict, fb_cur: list[dict], fb_prev: list[dict]) -> dict:
    tc, tp = sales_cur["totals"], sales_prev["totals"]
    rev_c, rev_p = round(tc["revenue"], 2), round(tp["revenue"], 2)
    aov_c = round(rev_c / tc["orders"], 2) if tc["orders"] else 0.0
    aov_p = round(rev_p / tp["orders"], 2) if tp["orders"] else 0.0
    refund_rate = round((tc["refunded"] or 0) / tc["orders"] * 100, 1) if tc["orders"] else 0.0
    refund_rate_prev = round((tp["refunded"] or 0) / tp["orders"] * 100, 1) if tp["orders"] else 0.0

    daily = sales_cur["daily"]
    avg_day = round(mean(d["revenue"] for d in daily), 2) if daily else 0.0
    worst = min(daily, key=lambda d: d["revenue"]) if daily else None
    best = max(daily, key=lambda d: d["revenue"]) if daily else None

    def share(items, key):
        tot = sum(i["revenue"] for i in items) or 1
        return [{key: i[key], "revenue": i["revenue"], "share_pct": round(i["revenue"] / tot * 100, 1)} for i in items]

    def sent_stats(fb):
        if not fb:
            return {"responses": 0, "avg_score": 0.0, "avg_rating": 0.0, "positive_pct": 0.0,
                    "neutral_pct": 0.0, "negative_pct": 0.0}
        lab = Counter(f["sentiment_label"] for f in fb)
        n = len(fb)
        return {"responses": n, "avg_score": round(mean(f["sentiment_score"] for f in fb), 3),
                "avg_rating": round(mean(f["rating"] for f in fb if f["rating"]), 2),
                "positive_pct": round(lab["positive"] / n * 100, 1), "neutral_pct": round(lab["neutral"] / n * 100, 1),
                "negative_pct": round(lab["negative"] / n * 100, 1)}

    s_c, s_p = sent_stats(fb_cur), sent_stats(fb_prev)
    kw = Counter(k for f in fb_cur for k in (f["keywords"] or "").split(",") if k)
    neg = [f for f in fb_cur if f["sentiment_label"] == "negative"]
    neg_topics = Counter(f["topic"] for f in neg)

    anomalies = []
    if worst and avg_day and worst["revenue"] < 0.7 * avg_day:
        anomalies.append({"type": "revenue_dip", "date": worst["day"], "revenue": worst["revenue"],
                          "vs_avg_pct": _pct(worst["revenue"], avg_day)})
    if s_p["responses"] and s_c["negative_pct"] - s_p["negative_pct"] >= 8:
        anomalies.append({"type": "negative_sentiment_spike", "negative_pct": s_c["negative_pct"],
                          "previous_negative_pct": s_p["negative_pct"]})
    if refund_rate >= 6:
        anomalies.append({"type": "high_refund_rate", "refund_rate_pct": refund_rate})

    return {
        "period": {"start": sales_cur["period_start"], "end": sales_cur["period_end"],
                   "previous_start": sales_prev["period_start"], "previous_end": sales_prev["period_end"]},
        "revenue": {"current": rev_c, "previous": rev_p, "change_pct": _pct(rev_c, rev_p)},
        "orders": {"current": tc["orders"], "previous": tp["orders"], "change_pct": _pct(tc["orders"], tp["orders"])},
        "aov": {"current": aov_c, "previous": aov_p, "change_pct": _pct(aov_c, aov_p)},
        "units": tc["units"],
        "refund_rate_pct": {"current": refund_rate, "previous": refund_rate_prev},
        "daily": {"average": avg_day,
                  "best": {"date": best["day"], "revenue": best["revenue"]} if best else None,
                  "worst": {"date": worst["day"], "revenue": worst["revenue"]} if worst else None,
                  "series": [{"date": d["day"], "revenue": d["revenue"]} for d in daily]},
        "top_products": share(sales_cur["products"], "name")[:3],
        "regions": share(sales_cur["regions"], "region"),
        "channels": share(sales_cur["channels"], "channel"),
        "sentiment": {"current": s_c, "previous": s_p,
                      "change": round(s_c["avg_score"] - s_p["avg_score"], 3)},
        "top_keywords": [{"term": k, "count": c} for k, c in kw.most_common(8)],
        "negative_topics": [{"topic": t, "count": c, "share_pct": round(c / len(neg) * 100, 1)}
                            for t, c in neg_topics.most_common(4)] if neg else [],
        "guardrails": {"feedback_pii_redacted": sum(f["pii_redacted"] for f in fb_cur),
                       "feedback_flagged": sum(f["flagged"] for f in fb_cur)},
        "anomalies": anomalies,
    }


@governed("analyse_sentiment")
def analyse_sentiment(text: str) -> dict:
    s = ml.sentiment(text)
    return {"score": s.score, "label": s.label, "keywords": ml.keywords(text), "topic": ml.topic(text)}


@governed("classify_intent")
def classify_intent(text: str) -> dict:
    label, conf = ml.classify_intent(text)
    return {"intent": label, "confidence": conf}


# ============================================================ reporting agent tools
def _gbp(v: float) -> str:
    return f"£{v:,.2f}"


def _chg(v: float | None) -> str:
    return "n/a" if v is None else f"{v:+.1f}%"


def recommendations(k: dict) -> list[str]:
    recs = []
    rev = k["revenue"]["change_pct"]
    if rev is not None and rev < -5:
        recs.append("Revenue fell week on week: review the lowest-revenue day for operational incidents and "
                    "confirm checkout and payment availability.")
    for a in k["anomalies"]:
        if a["type"] == "revenue_dip":
            recs.append(f"Investigate the revenue dip on {a['date']} ({_gbp(a['revenue'])}, {_chg(a['vs_avg_pct'])} "
                        "vs the daily average) against incident and outage logs.")
        if a["type"] == "negative_sentiment_spike":
            recs.append("Negative feedback share rose sharply: prioritise follow-up on the negative themes listed above.")
        if a["type"] == "high_refund_rate":
            recs.append("Refund rate is elevated: run a quality check on the most-returned products.")
    topics = {t["topic"]: t for t in k["negative_topics"] if t["share_pct"] >= 20}
    if "delivery" in topics:
        recs.append("Delivery is a leading complaint theme: review courier SLA performance and proactive tracking updates.")
    if "app_experience" in topics:
        recs.append("App and checkout issues appear in negative feedback: ask engineering to review crash and error logs.")
    if "customer_service" in topics:
        recs.append("Service quality complaints present: sample recent support tickets for coaching opportunities.")
    if "pricing" in topics:
        recs.append("Price perception is a leading complaint theme: benchmark key products against competitors.")
    if "product_quality" in topics:
        recs.append("Product quality complaints present: check supplier batches for the affected products.")
    if not recs:
        recs.append("Performance is stable: maintain current operations and continue monitoring.")
    return recs


@governed("draft_report")
def draft_report(kpis: dict) -> str:
    """Deterministic report writer (used offline and as the LLM fallback)."""
    k = kpis
    s, sp = k["sentiment"]["current"], k["sentiment"]["previous"]
    tp = k["top_products"]
    lines = [
        f"# Weekly Performance Report: {k['period']['start']} to {k['period']['end']}",
        "",
        "## Executive summary",
        f"Revenue was {_gbp(k['revenue']['current'])} ({_chg(k['revenue']['change_pct'])} week on week) from "
        f"{k['orders']['current']:,} orders. Average order value was {_gbp(k['aov']['current'])} "
        f"({_chg(k['aov']['change_pct'])}). Customer sentiment averaged {s['avg_score']:.3f} "
        f"(previous week {sp['avg_score']:.3f}) across {s['responses']} feedback responses.",
        "",
        "## Sales performance",
        "| Metric | This week | Previous week | Change |",
        "|---|---|---|---|",
        f"| Revenue | {_gbp(k['revenue']['current'])} | {_gbp(k['revenue']['previous'])} | {_chg(k['revenue']['change_pct'])} |",
        f"| Orders | {k['orders']['current']:,} | {k['orders']['previous']:,} | {_chg(k['orders']['change_pct'])} |",
        f"| Average order value | {_gbp(k['aov']['current'])} | {_gbp(k['aov']['previous'])} | {_chg(k['aov']['change_pct'])} |",
        f"| Refund rate | {k['refund_rate_pct']['current']:.1f}% | {k['refund_rate_pct']['previous']:.1f}% | |",
        "",
        "**Top products:** " + "; ".join(f"{p['name']} {_gbp(p['revenue'])} ({p['share_pct']:.1f}% share)" for p in tp) + ".",
        "",
        "**Regions:** " + "; ".join(f"{r['region']} {_gbp(r['revenue'])}" for r in k["regions"]) + ".",
        "",
        "**Channels:** " + "; ".join(f"{c['channel']} {c['share_pct']:.1f}%" for c in k["channels"]) + ".",
    ]
    if k["daily"]["best"]:
        lines += ["", f"Best day: {k['daily']['best']['date']} ({_gbp(k['daily']['best']['revenue'])}). "
                      f"Weakest day: {k['daily']['worst']['date']} ({_gbp(k['daily']['worst']['revenue'])}). "
                      f"Daily average: {_gbp(k['daily']['average'])}."]
    lines += [
        "",
        "## Customer sentiment",
        f"Positive {s['positive_pct']:.1f}%, neutral {s['neutral_pct']:.1f}%, negative {s['negative_pct']:.1f}% "
        f"(previous week negative {sp['negative_pct']:.1f}%). Average rating {s['avg_rating']:.2f} out of 5.",
        "",
        "**Top keywords:** " + ", ".join(f"{w['term']} ({w['count']})" for w in k["top_keywords"]) + ".",
    ]
    if k["negative_topics"]:
        lines += ["", "**Negative themes:** " + "; ".join(
            f"{t['topic'].replace('_', ' ')} {t['count']} ({t['share_pct']:.1f}%)" for t in k["negative_topics"]) + "."]
    g = k["guardrails"]
    if g["feedback_pii_redacted"] or g["feedback_flagged"]:
        lines += ["", f"_Guardrails: {g['feedback_pii_redacted']} feedback item(s) had personal data redacted and "
                      f"{g['feedback_flagged']} were flagged for suspected prompt injection and excluded from narrative use._"]
    lines += ["", "## Risks & recommended actions"] + [f"- {r}" for r in recommendations(k)]
    lines += ["", "_Generated by the BizOps virtual operations team. Figures are computed from the SQL store and "
                  "independently validated before publication._"]
    return "\n".join(lines)


REPLY_TEMPLATES = {
    "order_status": "Thanks for getting in touch. Your order {order_ref} ({product}) is currently **{status}**. "
                    "It was placed on {placed}. You can follow updates at https://help.example.com/track.",
    "order_status_unverified": "Thanks for getting in touch. For your security we can only share order details with "
                               "the email address used to place the order. Please reply from that address or visit "
                               "https://help.example.com/track.",
    "product_info": "Thanks for your question. Full specifications, sizes and compatibility details are listed on "
                    "each product page, and our team will confirm anything not covered there. See "
                    "https://help.example.com/products.",
    "account_billing": "Thanks for contacting us. You can reset your password, update billing details and download "
                       "invoices from your account page. If you are still unable to sign in, reply here and our "
                       "team will help. See https://help.example.com/account.",
    "refund_request": "We're sorry to hear about the problem with your order {order_ref}. A member of our team will "
                      "review your request against our returns policy and contact you within 2 working days. See "
                      "https://help.example.com/returns.",
    "complaint": "We're sorry about your experience and we take this seriously. Your message has been passed to a "
                 "senior member of our customer team, who will contact you personally.",
}


@governed("draft_reply")
def draft_reply(intent: str, order: dict | None, order_ref: str | None) -> str:
    key = intent
    if intent == "order_status" and not (order and order.get("verified")):
        key = "order_status_unverified"
    tpl = REPLY_TEMPLATES.get(key, REPLY_TEMPLATES["complaint"])
    o = order or {}
    return tpl.format(order_ref=order_ref or "your order", product=o.get("product", "your item"),
                      status=o.get("status", "being processed"), placed=(o.get("transaction_ts") or "")[:10])


# ============================================================ validation agent tools
@governed("validate_report")
def validate_report(markdown: str, kpis: dict) -> dict:
    return output_guard.validate_report(markdown, kpis).as_dict()


@governed("validate_reply")
def validate_reply(reply: str, order_ref: str | None, intent: str) -> dict:
    return output_guard.validate_reply(reply, order_ref, intent).as_dict()


# ============================================================ manager agent tools
@governed("publish_report")
def publish_report(report_id: int) -> None:
    identity.authorize("approve:report")
    with db.session() as conn:
        status = db.scalar(conn, "SELECT status FROM reports WHERE report_id=?", (report_id,))
        if status != "validated":
            raise PermissionDenied(f"report {report_id} is '{status}', only validated reports can be published")
        conn.execute("UPDATE reports SET status='published', approved_by=? WHERE report_id=?",
                     (identity.current().agent_id, report_id))


def kpis_json(k: dict) -> str:
    return json.dumps(k, default=str)
