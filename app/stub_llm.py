"""A scripted, offline LLM that plugs into CrewAI's ``BaseLLM`` interface.

Used by the test-suite and the Colab demo to exercise the *real* CrewAI execution path
(agents, tasks, task guardrails and retries) without network access or API keys.
With ``hallucinate_first=True`` the first draft contains a fabricated revenue figure so
you can watch the output guardrail reject it and CrewAI retry.
"""
from __future__ import annotations

import json
import re
from typing import Any

from crewai.llms.base_llm import BaseLLM


class ScriptedLLM(BaseLLM):
    hallucinate_first: bool = False
    calls: int = 0

    def __init__(self, hallucinate_first: bool = False, **kw: Any):
        super().__init__(model=kw.pop("model", "scripted/offline-llm"), **kw)
        self.hallucinate_first = hallucinate_first
        self.calls = 0

    def supports_function_calling(self) -> bool:
        return False

    def get_context_window_size(self) -> int:
        return 128_000

    def call(self, messages, tools=None, callbacks=None, available_functions=None, from_task=None,
             from_agent=None, response_model=None, **kwargs) -> str:
        self.calls += 1
        prompt = messages if isinstance(messages, str) else "\n".join(
            str(m.get("content", "")) for m in messages if isinstance(m, dict))
        answer = self._answer(prompt)
        return f"Thought: I now can give a great answer\nFinal Answer: {answer}"

    def _answer(self, prompt: str) -> str:
        from . import tools
        m = re.search(r"KPI JSON \(trusted[^\n]*\n(\{.*?\})\n", prompt, re.S)
        if m:
            kpis = json.loads(m.group(1))
            report = tools.draft_report.__wrapped__(kpis)
            if self.hallucinate_first and self.calls == 1:
                report = report.replace("## Executive summary\n",
                                        "## Executive summary\nRevenue is projected to reach £1,234,567.89 next quarter. ")
            return report
        f = re.search(r"FACTS \(trusted\): (\{.*?\})\n", prompt, re.S)
        if f:
            facts = json.loads(f.group(1))
            order = facts.get("order") or {}
            if facts["intent"] == "order_status" and order.get("verified"):
                return (f"Thanks for your message. Order {facts['order_ref']} is currently {order.get('status')}. "
                        "Track it any time at https://help.example.com/track.")
            return "Thanks for your message. A member of our team will look into this and get back to you shortly."
        return "No data available."


class FailingLLM(BaseLLM):
    """Simulates a provider outage (e.g. the primary model is down) to test the fallback chain."""

    def __init__(self, model: str = "anthropic/claude-sonnet-5-5", **kw: Any):
        super().__init__(model=model, **kw)

    def supports_function_calling(self) -> bool:
        return False

    def get_context_window_size(self) -> int:
        return 128_000

    def call(self, messages, *args, **kwargs) -> str:
        raise ConnectionError("simulated provider outage (HTTP 529 overloaded)")
