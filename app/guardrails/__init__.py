"""Layered guardrails for the agentic platform.

Layer 1  input_guard   - size limits, PII redaction, prompt-injection & abuse detection
Layer 2  identity      - per-agent identity, RBAC permissions, HMAC-signed inter-agent messages
Layer 3  sql_guard     - read-only, allow-listed, single-statement SQL for agents
Layer 4  output_guard  - numeric grounding, PII leakage, policy checks on generated text
Layer 5  human-in-the-loop - low-confidence / high-risk actions are escalated for approval
Layer 6  audit         - every decision, tool call and guardrail trigger is persisted
"""
