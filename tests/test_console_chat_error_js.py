"""A chat error that arrives with no turn open is still shown in its chat, run under node.

A request the gateway refused before anything started ("No accepted source run was found in this
conversation …") sent only ``chat_error``. The console wrote an error into the open turn and had
none, so the chat showed nothing on three sends (RCHENLAB/AiScientist#152, item 5). This runs the
console's own ``handleRunEvent`` and turn functions and checks what the chat keeps. Skipped where
node is not installed.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

APP_JS = Path(__file__).resolve().parents[1] / "frontend" / "console" / "app.js"


def _block(js: str, start: str, end: str) -> str:
    i = js.index(start)
    return js[i:js.index(end, i)]


def _run(events: list[dict]) -> dict:
    js = APP_JS.read_text(encoding="utf-8")
    code = "\n".join([
        _block(js, "let runTicker = null;", "// Human elapsed"),
        _block(js, "function finishAssistantStream(c)", "// ---- the run's step records"),
        _block(js, "const STREAM_TYPES = new Set([", "// Run-SCOPED events"),
        _block(js, "function handleRunEvent", "// ---- actions"),
    ])
    harness = """
const saved = [];
const chats = new Map();
const state = {};
const chatVisible = () => false, ownerVisible = () => false, chatTitle = () => "chat";
const setChatRunning = () => {}, toast = () => {}, saveRunOwners = () => {}, rememberStream = () => {};
const dropPlanDraft = () => {}, finishSteps = () => {}, orderedSteps = () => [];
const pushToSession = (sid, m) => saved.push({sid, ...m});
const setInterval = () => 1, clearInterval = () => {};
%s
const c = {sid: "chat1"};
chats.set("chat1", c);
for (const ev of %s) handleRunEvent(c, ev);
console.log(JSON.stringify({saved, open: !!c.run}));
""" % (code, json.dumps(events))
    out = subprocess.run(["node", "-e", harness], capture_output=True, text=True, check=True).stdout
    return json.loads(out)


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_an_error_with_no_turn_open_is_kept_in_the_chat():
    out = _run([{"type": "chat_error", "message": "No accepted source run was found in this conversation."}])
    assert [(m["sid"], m["outcome"]) for m in out["saved"]] == [("chat1", "error")]
    assert "No accepted source run" in out["saved"][0]["content"]
    assert out["open"] is False


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_an_error_after_its_turn_started_is_shown_once():
    out = _run([{"type": "chat_start"}, {"type": "chat_error", "message": "refused"}])
    assert [m["content"] for m in out["saved"]] == ["**Chat error:** refused"]
    assert out["open"] is False
