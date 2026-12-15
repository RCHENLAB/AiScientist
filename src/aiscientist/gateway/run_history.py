"""A run's reply and its files, saved to its chat by the gateway itself.

A chat's messages used to be saved only by the page (``syncMessage`` in ``frontend/console/app.js``):
a run that ended while no window handled it — the network dropped, the tab was closed, or another tab
held the chat's run — left its chat with the question and the plan but no answer, though the run's
files were on disk. The gateway now saves the two messages a run ends with, as the page builds them
(``finishAssistantTurn`` and ``appendArtifacts``, then ``serverMsgPayload``), before it sends the
event that ends the turn. Both carry the turn's stream id, so the page's own save of the same message
returns the one already saved instead of adding a copy (``auth_routes._append_message``).

``message_for`` is pure: it reads the turn as ``Connection._track_stream`` keeps it.
"""

from __future__ import annotations

import time
from typing import Any

from . import run_steps

#: The events that end a turn: its reply is saved on the first of them.
TERMINAL = ("chat_done", "chat_stopped", "chat_error")

#: The events a message is saved on.
SAVED_TYPES = (*TERMINAL, "artifacts")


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
