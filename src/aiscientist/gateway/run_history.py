"""A run's messages, saved to its chat by the gateway itself.

A chat's messages used to be saved only by the page (``syncMessage`` in ``frontend/console/app.js``):
a run that ended while no window handled it — the network dropped, the tab was closed, or another tab
held the chat's run — left its chat with the question and the plan but no answer, though the run's
files were on disk. The gateway now saves every message a run adds to its chat, as the page builds it,
before it sends the event the message comes from: each step's record of the tools and skills it used
(``step_provenance``, ``stepProvenanceMarkdown``), the reply and the files the turn ends with
(``finishAssistantTurn`` and ``appendArtifacts``), and the run's resources and cost
(``run_usage``, ``runUsageMarkdown``), each then through ``serverMsgPayload``. Each carries the stream
id the page gives it, so the page's own save of the same message returns the one already saved instead
of adding a copy (``auth_routes._append_message``).

:func:`message_for` is pure: it reads the turn as ``Connection._track_stream`` keeps it.
"""

from __future__ import annotations

import math
import re
import time
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from . import run_steps

#: The events that end a turn: its reply is saved on the first of them.
TERMINAL = ("chat_done", "chat_stopped", "chat_error")

#: The events a message is saved on.
SAVED_TYPES = (*TERMINAL, "artifacts", "step_provenance", "run_usage")


def message_for(stream: dict[str, Any], payload: dict[str, Any], open_turn: bool,
                now: float | None = None) -> dict[str, Any] | None:
    """The message ``payload`` adds to the run's chat, or None. ``open_turn``: the turn was still open
    before this event (a reply is saved once, on the event that ends the turn)."""
    t = payload.get("type")
    if t == "artifacts":
        return artifacts_message(stream, payload)
    if t == "step_provenance":
        return provenance_message(stream, payload)
    if t == "run_usage":
        return usage_message(stream, payload)
    if t in TERMINAL and open_turn:
        return answer_message(stream, payload, now=now)
    return None


def _feed(progress: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The turn's progress lines and code, as the page keeps them: of code blocks in a row, the last."""
    feed: list[dict[str, Any]] = []
    for item in progress or []:
        if item.get("kind") == "code":
            if feed and feed[-1].get("kind") == "code":
                feed.pop()
            feed.append({"kind": "code", "code": item.get("code", "")})
        else:
            feed.append({"kind": "line", "text": item.get("text", ""), "level": item.get("level", "info")})
    return feed


def answer_message(stream: dict[str, Any], payload: dict[str, Any],
                   now: float | None = None) -> dict[str, Any] | None:
    """The turn's reply, saved when ``payload`` (a terminal event) ends it; None when the page would
    save nothing (the turn showed nothing) or the turn has no stream id to keep it single."""
    stream_id = stream.get("stream_id")
    if not stream_id:
        return None
    t = payload.get("type")
    awaiting_plan = t == "chat_stopped" and bool(payload.get("awaiting_plan"))
    text = stream.get("text") or ""
    outcome = "done"
    if t == "chat_stopped" and not awaiting_plan:
        text, outcome = text or "_⏹ Stopped._", "stopped"
    elif t == "chat_error":
        text, outcome = f"**Chat error:** {payload.get('message') or ''}", "error"
    thinking = stream.get("thinking") or ""
    feed = _feed(stream.get("progress") or [])
    jobs = [dict(rec) for rec in (stream.get("jobs") or {}).values()]
    steps = run_steps.ordered_steps(stream.get("steps") or {})
    if not (text or thinking or feed or jobs or steps):
        return None
    message: dict[str, Any] = {"role": "assistant", "content": text, "kind": "text"}
    meta: dict[str, Any] = {}
    if thinking or feed or jobs or steps:
        meta.update(thinking=thinking, feed=feed, jobs=jobs)
        if steps:
            meta["steps"] = steps
            if stream.get("run_id"):
                meta["steps_run"] = stream["run_id"]
        meta["outcome"] = outcome
        # A turn that ended for its plan to be reviewed ran nothing: the page counts no time for it.
        started = stream.get("started_at")
        meta["ms"] = (None if awaiting_plan or not isinstance(started, (int, float))
                      else max(0, int(((now if now is not None else time.time()) - started) * 1000)))
    meta["stream_id"] = stream_id
    message["meta"] = meta
    return message


def artifacts_message(stream: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any] | None:
    """The turn's files (an ``artifacts`` event), or None when it lists none or has no stream id."""
    items = payload.get("items") or []
    stream_id = stream.get("stream_id")
    if not items or not stream_id:
        return None
    return {"role": "assistant", "content": "", "kind": "artifacts",
            "meta": {"items": items, "bundleUrl": payload.get("bundle_url"), "stream_id": stream_id}}


# --- a step's record and the run's cost, as the page writes them --------------------------------------


def _js(value: Any) -> str:
    """``value`` as JavaScript's ``String(value)`` writes it, for the values these records hold."""
    if value is None:
        return "undefined"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer() and math.isfinite(value):
        return str(int(value))
    return str(value)


def _text(value: Any, default: str) -> str:
    """JavaScript's ``value || default`` in a template."""
    return _js(value) if value else default


def _skill_text(skill: dict[str, Any]) -> str:
    return f"{_text(skill.get('name'), 'unknown skill')} / version {_text(skill.get('version'), 'unknown')}"


def _tool_text(tool: dict[str, Any]) -> str:
    server, provider = tool.get("server"), tool.get("provider")
    local_server = f" {_js(server)}" if server and server not in ("local", "unknown") else ""
    who = (f"Local{local_server}" if provider == "local"
           else f"MCP {_text(server, 'unknown')}" if provider == "mcp" else "Unknown provider")
    return f"{_text(tool.get('tool'), 'unknown tool')} / {who} / version {_text(tool.get('version'), 'unknown')}"


def _setting_text(value: Any) -> str:
    if isinstance(value, list):
        return ", ".join(_setting_text(v) for v in value) if value else "(empty list)"
    if value is None:
        return "none"
    if isinstance(value, dict):
        return "; ".join(f"{k}: {_setting_text(v)}" for k, v in value.items())
    if value == "":
        return "(empty text)"
    return _js(value)


def provenance_markdown(record: dict[str, Any]) -> str:
    """A step's record of the tools and skills it used (``stepProvenanceMarkdown``)."""
    status = record.get("status")
    planned = record.get("planned_skills") or []
    used = record.get("skills") or []
    skills = [f"{_skill_text(s)} ("
              + ("recorded used" if status == "used" and s.get("status") == "used" else "failed; no successful use")
              + ")" for s in used]
    changed = [s for s in used if not any(p.get("name") == s.get("name") and p.get("version") == s.get("version")
                                          for p in planned)]
    tools = [f"{_tool_text(t)} ({'succeeded' if t.get('ok') is True else 'failed'})" for t in record.get("tools") or []]
    state = ("Skipped; no successful use" if status == "skipped"
             else "Failed; no successful skill use" if status == "failed" else "Recorded use")
    out = (f"**Step {_text(record.get('id'), '')}: {_text(record.get('step'), '')}**\n\n{state}\n"
           f"- Planned tools: {'; '.join(_tool_text(t) for t in record.get('planned_tools') or []) or 'None assigned'}\n"
           f"- Planned skills: {'; '.join(_skill_text(s) for s in planned) or 'No skill assigned'}\n"
           f"- Recorded tools: {'; '.join(tools) or 'None recorded'}\n"
           f"- Recorded skills: {'; '.join(skills) or 'None recorded'}")
    if changed:
        out += f"\n- Skill changed from approved plan: {'; '.join(_skill_text(s) for s in changed)}"
    if record.get("provider_changes"):
        out += f"\n- Provider changed from approved plan: {_setting_text(record['provider_changes'])}"
    return out


def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _number(value: Any) -> str:
    """``estimateNumber``: one decimal from 1 up, two below it, grouped, no trailing zeros."""
    if not _finite(value):
        return "—"
    places = Decimal(1).scaleb(-(1 if abs(value) >= 1 else 2))
    text = f"{Decimal(value).quantize(places, rounding=ROUND_HALF_UP):,f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _range(values: Any, time_: bool = False) -> str:
    """``estimateRange``."""
    if not (isinstance(values, list) and len(values) == 2 and all(_finite(v) for v in values)):
        return "—"
    divisor = (3600 if values[1] >= 3600 else 60) if time_ else 1
    lo, hi = (_number(v / divisor) for v in values)
    unit = (" hr" if divisor == 3600 else " min") if time_ else ""
    return ("~" if time_ else "") + (lo if lo == hi else f"{lo}–{hi}") + unit


def _cell(value: Any) -> str:
    return re.sub(r"[|\r\n]", " ", "" if value is None else _js(value))


def usage_markdown(msg: dict[str, Any]) -> str:
    """The run's resources and cost, estimated and actual (``runUsageMarkdown``)."""
    actual = msg.get("actual") or {}
    estimate = msg.get("estimate") or {}
    total = estimate.get("total") or {}
    rates = bool(estimate.get("rates_configured"))

    def cost(value: str) -> str:
        return f"{value} {_cell(estimate.get('currency') or 'USD')}" if rates else "—"

    seconds = actual.get("seconds")
    return ("**Run resources and cost**\n\n| | Estimated | Actual |\n| --- | --- | --- |\n"
            f"| Time | {'no estimate yet' if total.get('unknown') else _range(total.get('seconds'), True)} | "
            f"{_number(seconds / 60 if _finite(seconds) else None)} min |\n"
            f"| CPU hours | {_range(total.get('cpu_hours'))} | {_number(actual.get('cpu_hours'))} |\n"
            f"| GPU hours | {_range(total.get('gpu_hours'))} | {_number(actual.get('gpu_hours'))} |\n"
            f"| Cost | {'—' if total.get('unknown') else cost(_range(total.get('cost')))} | "
            f"{cost(_number(actual.get('cost')))} |\n\n"
            + ("No estimate: none of the plan's tools had a resource profile or an earlier run. "
               if total.get("unknown") else "Estimate: partial, without the steps that had no estimate yet. "
               if total.get("partial") else "Estimate: rough. " if total.get("rough") else "")
            + ("Actual resource accounting: rough. " if actual.get("rough") else "")
            + ("" if rates else "Rates not configured: no cost is shown. ")
            + "Time is summed tool compute time; model/report overhead and HPC3 queue wait time are excluded.")


def _run_key(stream: dict[str, Any], payload: dict[str, Any]) -> str:
    """What the page names a run's records by: ``msg.run_id || msg.stream_id || c.lastStreamId``."""
    return _js(payload.get("run_id") or payload.get("stream_id") or stream.get("stream_id"))


def provenance_message(stream: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    """A step's record (a ``step_provenance`` event). A retry that changes it is saved beside the first:
    its id carries the outcome."""
    step = payload.get("id") or payload.get("step")
    stream_id = (f"provenance:{_run_key(stream, payload)}:{_js(step)}:{_text(payload.get('status'), '')}"
                 f":{len(payload.get('tools') or [])}")
    return {"role": "assistant", "content": provenance_markdown(payload), "kind": "text",
            "meta": {"stream_id": stream_id}}


def usage_message(stream: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any] | None:
    """The run's resources and cost (a ``run_usage`` event), or None when it has no actual figures."""
    if not payload.get("actual"):
        return None
    return {"role": "assistant", "content": usage_markdown(payload), "kind": "text",
            "meta": {"stream_id": f"usage:{_run_key(stream, payload)}"}}
